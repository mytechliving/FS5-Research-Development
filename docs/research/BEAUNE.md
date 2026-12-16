# Beaune is a separate codec coprocessor

The user identifies Beaune as Sony **CXD4236**. The local firmware independently
establishes a separate Beaune PCIe codec with big-endian MIPS code; the exact
physical package marking has not been verified from these binaries. The ARM
kernel's `ARM-CXD90014` machine name identifies its software platform and does
not by itself settle the physical imaging-SoC part number.

The existing evidence describes the FS5's internal UHD path as **XAVC-L in MXF**.
Do not replace that format with XAVC S in emulator descriptions. A6000 ARM
emulation alone cannot reproduce the FS5 codec's firmware or accelerators.

```text
Main ARM / av-cam                     Separate Beaune / CXD4236
  control messages ---- PCIe ----> mailbox + MIPS firmware
  YC frame buffers ---- VIO/AIF --> video-input/codec hardware
  shared DDR       <--- DMA -----> encoded output and metadata
  MXF writer -> virtual SD
```

This diagram distinguishes the control and video paths. It does not claim that
the AIF video interface is itself PCIe or that any codec hardware is emulated.

## Files and architecture

Sources are under the outer workspace's
`FS5_Extracted_Firmware/FS5_Firmware_Analysis/application/`.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `kmod/beaune_drv.ko` | 11736 | `3961e277a4f4e75ee5e8db3f7271928529c40cd6ac77f994dbe4e4fd144a3029` |
| `beaune/ipl.bin` | 20024 | `55515014b4128292fd22546061df8bedb9cd63ae041c3f18fb8b21943a147c3c` |
| `beaune/firmware.bin` | 1433540 | `d7bd3e40fb8d5d0590497580ba44f5d65af353bfdd6f09cfedb3055f303c4f55` |

The IPL and firmware hashes are identical to those used by the prior v4.02
Beaune analysis. Their version strings are `SW_VER_03_41_01` and
`HIF_VER_0541`. The IPL build path includes `Beaune4KLong` and `EVA_BEAUNE`.
`fs5-research/scripts/fs5_beaune_sps_probe.py` decodes the first compressed
section using the IPL's tables and executes isolated routines as
**MIPS32 big-endian**, with code at MIPS VA `0x80000000`. This is a working
routine-level precedent, not a booted MIPS machine or an encoder implementation.
The decoded first section's SHA-256 is
`50805e46da3d0f6f1dba33b8e8460aba5be15d1ac87803440cf717dba6ce0824`.

The firmware header at file `0x10` contains nine big-endian triples of
compressed file offset, compressed byte count, and MIPS load address:

| File offset | Compressed bytes | MIPS load address |
| --- | --- | --- |
| `0x100` | `0xd905c` | `0x80000000` |
| `0xd915c` | `0x238` | `0x802ba000` |
| `0xd9394` | `0x1f4b4` | `0x802bb000` |
| `0xf8848` | `0x238` | `0x80335000` |
| `0xf8a80` | `0x1f49c` | `0x80336000` |
| `0x117f1c` | `0x1f4` | `0x803b0000` |
| `0x118110` | `0x4481c` | `0x803b2000` |
| `0x15c92c` | `0x1548` | `0x804fd000` |
| `0x15de74` | `0x14c` | `0x804ff000` |

## PCIe enumeration and firmware boot

The driver's `__mod_pci_device_table`, file offset `0x18c8`, matches Sony
vendor **`0x104d`**, device **`0x9093`**. The ARM function
`bdrv_driver_boot_beaune` starts at `.text+0xcc` (file `0x100`):

1. Calls `pci_enable_device` and `pci_set_master`.
2. Maps three PCI resources with `__arm_ioremap`. The resource stride is
   `0x38`, consistent with the 64-bit BAR pairs BAR0/BAR2/BAR4.
3. Allocates a DMM buffer and loads `/usr/beaune/firmware.bin` into it.
4. Loads `/usr/beaune/ipl.bin` at third-window base + `0x1fc00000`.
5. Writes its boot descriptor in that same window at offsets
   `0x1fc05fd0` through `0x1fc05ff0`, including the shared firmware address,
   `0x04000000`, `0x80000000`, and `0x20000000` fields.
6. Registers an interrupt handler and writes zero to first-window offset
   `0x2000` to release/start the codec boot sequence.

These are observed writes, not a complete specification of each bitfield.
The IPL placement is consistent with a MIPS reset-area mapping; reset mode,
CPU model, clocking, and every address alias still need validation.

The saved FS5 DDR contains the driver at kernel VA `0x3f44a000`. All 3524
bytes of its `.text` match the stock file after masking its 113 four-byte
relocation sites. The `.bss` at VA `0x3f44b860` records:

| Window | Kernel VA in saved run | Host physical base | Size |
| --- | --- | --- | --- |
| First PCI resource | `0xc2b00000` | `0x40000000` | `0x02000000` |
| Second PCI resource | `0xc4b80000` | `0x42000000` | `0x02000000` |
| Third PCI resource | `0xc6c00000` | `0x60000000` | `0x20000000` |
| Shared firmware buffer | `0x94000000` | `0x94000000` | `0x04000000` |

Physical translations use the saved ARM page tables rooted at PA
`0x80034000`; these VAs are per-run allocations, not board constants.
All 1433540 bytes of the shared buffer match the stock `firmware.bin`
SHA-256 above. The
endpoint/IRAM contents themselves are outside the DDR-only capture.

The virtual NAND provisioner temporarily maps its source ROM at PA
`0x40000000`. That is also the observed Beaune first-resource address.
Provisioning and a future active Beaune device must therefore use mutually
exclusive machine configurations, or relocate the provisioning-only input.

## Mailbox and shared data

In FS5 v4.03 `av-cam.bin`, file offset `0xd5c40` initializes/sends through
the external-codec PCIe API. Its default literals at `0xd5e04..0xd5e0c`
are `0xc3004000`, `0xc3005000`, and `0xc3005200`. They are fallback virtual
addresses, not stable physical BAR addresses. The current values in the saved
run at ARM VA `0x43eb248c` instead refer to the mapped first PCI resource:

| Register or buffer | First-resource offset | Saved ARM VA |
| --- | --- | --- |
| Number of free command slots | `0x4000` | `0xc2b04000` |
| Push command | `0x4004` | `0xc2b04004` |
| Free-slot interrupt enable | `0x4024` | `0xc2b04024` |
| Free-slot condition | `0x4030` | `0xc2b04030` |
| Number of result messages | `0x4088` | `0xc2b04088` |
| Pop result | `0x408c` | `0xc2b0408c` |
| Result interrupt enable | `0x40a4` | `0xc2b040a4` |
| Result condition | `0x40b0` | `0xc2b040b0` |
| Command buffer | `0x5000` | `0xc2b05000` |
| Result buffer | `0x5200` | `0xc2b05200` |

Names are corroborated by the firmware's adjacent
`s_pcie_param.reg_*` diagnostic strings. The kernel
`bdrv_driver_result_handler`, `.text+0x468` (file `0x49c`), independently
reads first-resource offsets `0x4088`, `0x40b0`, and `0x40a4`, copies a
64-byte message from `0x5200`, and acknowledges it at `0x408c`.
Its helper at `.text+0x454` executes a data synchronization barrier and
returns the value; it does not swap bytes. Wire/buffer endianness must be
specified separately from the processor instruction endianness. The exact
command/result state machine, interrupt
timing, DMA ownership, and error paths still require a device implementation.

## AIF video path and main-kernel PCIe dependency

The existing `fs5-research/analysis/retool/FS5_V402_UHD_BEAUNE_TRACE.md`
traces the frame path through `McPinMain::SetYcData`, `McVioCtrlEnc`,
4K VIO and AIF into the external codec. The command path selects codec
1 = Beaune for the XAVC-L UHD primary stream. It does not establish the
upstream surface's precision, complete packing/stride, or physical AIF
register semantics. Those uncertainties must remain explicit.

Stock FS5 `kemco.txt` enables `pcie.pwron=Y`, `pcie.enable=Y`,
`pcie_ports=native`, and three GPIO power controls. A6000's default command
line does not enable this path. The FS5 kernel has its own PCIe controller
initialization before the camera application starts:

| Symbol | Kernel VA | Observation |
| --- | --- | --- |
| `pcie_ctl_init` | `0x400515e0` | Maps PA `0x3f000000`, size `0x1000`; sets fixed register bases `0xf0100000` and `0xf0101000` |
| `pcie_ctl_start` | `0x40051364` | In one mode polls control bit `0x40000000` at `0xf0101000`; in the other polls bit `0x40` at `0xf0100844` |
| `pcie_ctl_wait_dl_active` | `0x400517d4` | Polls `0xf0100844 & 0x40` with a bounded retry loop |
| `pcie_ctl_linkstart` | `0x40051824` | Link-start entry point |
| `__boottime_f_pcie2_dmx_init` | `0x4030df98` | PCI bus initialization |

Addresses come from decoding 21084 stock kallsyms and checking the relevant
ARM instructions. A boot wait must be attributed using the actual PC/log;
the existence of this dependency alone does not prove every stall is PCIe.

## Opt-in boot transport

`run-fs5.ps1 -CamUi -Beaune` enables a `104d:9093` endpoint behind a
generic QEMU PCI bridge. The bridge identity and endpoint class are
emulator choices. The endpoint uses the three observed 64-bit BAR sizes.
Stock Linux assigns the addresses dynamically and the original driver
maps the resources it discovers.

The driver reads both stock images from virtual NAND, writes its
little-endian boot descriptor into BAR4, then releases MIPS reset by
writing zero to BAR0 offset `0x2000`. The endpoint publishes those
original bytes to a private temporary directory. The runner verifies
both image hashes and passes the upload to the big-endian MIPS loader
runner. It records the upload and loader reports in `logs/beaune-*/`.

The first stock upload exposed a 256-sector limit in the inherited NAND
LDEC model. The FS5 profile now accepts the observed 257-sector request
for a 128 KiB output block. The stock driver completed its upload after
that correction, with the original NAND image opened in snapshot mode.
`logs/beaune-llxjp6g5/handoff.json`.

The ARM-side mailbox reports an idle peer. On hardware, the first result
interrupt can release the DMA buffer holding the compressed firmware.
The boot probe captures that buffer at reset release and leaves the ARM
interrupt clear.

## Emulator scope

A complete FS5 model needs a main ARM machine, a PCIe host controller,
the Beaune endpoint and its address windows, an independently executed
MIPS firmware environment, and the codec/video/DMA engines behind it.
The standard ARM-only QEMU build does not gain a MIPS processor by renaming
the A6000 board. Heterogeneous execution and synchronization need explicit
engineering.

The current port must keep successful Linux boot, mailbox-level boot,
camera UI, and actual frame encoding as separate milestones. Returning
synthetic success or producing AVC headers does not establish codec behavior.
No fake codec implementation is supplied by this evidence document.
