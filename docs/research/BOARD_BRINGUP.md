# FS5 board and interrupt implementation evidence

The `sony-fs5` machine reuses the CXD90014 board and devices from the pinned
A6000 overlay. Its separate profile supplies the FS5 boot contract and turns
off the A6000 camera-specific handoff and synthetic capture paths. All evidence
below was checked against local FS5 4.03 files; no camera access was required.
The boot-input and NAND-source details are in [BOOT_EVIDENCE.md](BOOT_EVIDENCE.md).

## Four CPU timer routing

The stock FS5 kernel's `ext_timer_setup` starts at virtual address
`0x4004f0e4`. It indexes a 96-byte table at VA `0x403492c0` by CPU number;
the table is at raw Image file offset `0x3112c0`. The channel number is added
to interrupt base 153 at VA `0x4004f138`. `local_timer_setup` at
`0x4025926c` passes the executing CPU number into this setup.

| CPU | Timer channel | Timer register base | GIC interrupt |
| ---: | ---: | --- | ---: |
| 0 | 0 | `0xf2403000` | 153 |
| 1 | 2 | `0xf2403200` | 155 |
| 2 | 3 | `0xf2403300` | 156 |
| 3 | 4 | `0xf2403400` | 157 |

The Sony kernel preserves the bootloader's GIC target assignments, so simply
targeting every interrupt to CPU 0 is insufficient for SMP. The FS5 stub
targets interrupts 155, 156 and 157 to CPUs 1, 2 and 3 respectively; interrupt
153 and the remaining shared interrupts initially target CPU 0. In the SPI
target table, words 30 and 31 are `0x02010101` and `0x01010804`.
The profile does not import the A6000's captured interrupt-edge table.

The run in `logs/quad-cpu-verified/` first verified the stock kernel and ext2
root with all four `/proc/cpuinfo` processor entries, with PCIe explicitly
disabled. `logs/pcie-enabled-verified/` then verified the same four processors
with the limited PCIe host below enabled. Both directories contain serial
transcripts, smoke results and a separate `quad-cpu-check.json`.

## PCIe host with an absent downstream device

This profile models enough of the local host controller for the stock kernel
to report an absent link and continue booting. It does not instantiate the
Sony `104d:9093` Beaune endpoint, execute its MIPS firmware, or provide its
BAR contents, DMA or codec engines.

The stock kernel functions `pcie_ctl_start` (`0x400513bc`),
`pcie_ctl_linkstart` (`0x40051824`) and `pcie_ctl_cfg_read` (`0x400512a8`)
establish the following register contract. The saved FS5 page table at PA
`0x80034000` also confirms that the `0xf0100000` and `0xf0101000` virtual
register addresses are physical addresses, through descriptor `0xf0111452`.

| Address/range | Implemented behavior | Evidence and scope |
| --- | --- | --- |
| `0xf0100000`, 8 KiB | Local register storage with byte, halfword and word access | Root setup writes class code at offset `0x0a`, capability fields at `0x82` and `0x94`, and control fields through `0x1048`. Unverified local identity reads all ones. |
| `0xf0101000` | PLL-ready bit 30 follows root-mode bit 31 and running bit 0 | Root mode polls PLL-ready and BUGs on timeout. The model clears readiness when the controller is stopped. Endpoint mode is unsupported. |
| `0xf0100844` | Always zero | Data-link active bit 6 and negotiated-speed bit 3 remain clear. Root-mode link setup tolerates the resulting timeout. |
| `0x3f000000`, 4 KiB | Remap and selector register storage | `pcie_ctl_init` at `0x400515e0` maps this region. |
| `0x3f000800` | Transaction-abort bit 9, write one to clear | Configuration reads clear this bit before a transaction, check it afterward, and clear the failure. |
| `0x3c000000`, 16 MiB | All-ones reads and failed writes; each sets abort bit 9 | Every downstream function is absent, regardless of bus selector. No successful endpoint transaction is fabricated. |

PLL timing, link training, hotplug, power sequencing, interrupts and successful
PCIe transactions are not modeled. Register storage does not establish those
features. The original kernel's root-mode/no-link path is the validated path.

Native `tests/test_pcie.py` executes qtest transactions against the compiled
QEMU to check PLL start/stop, unsupported endpoint mode, absent link and
configuration data, abort clearing, and preservation of neighboring bytes
during smaller writes. All three tests passed against this implementation.

The PCIe-enabled stock-kernel shell run in
`logs/pcie-enabled-verified/result.json` passed in 5.01 seconds. Its command
retains the FS5 `pcie.enable=Y` and `pcie.pwron=Y` settings. Diagnostic overrides
select `/bin/sh`, UART console and `log_buf_len=128K`; the larger log buffer
retains early messages until the UART console registers. Without it, the
shell still ran but the strict smoke classifier correctly failed because the
initial Linux banner had been overwritten.

## NAND register presence during kernel boot

The controller exists even when no `nand=` backing is requested. FS5
`cxd90014_nandc_setconfig` at `0x40055bd4` accesses its register window at
physical `0x202a0` before the serial console is registered. Omitting the
controller caused an early kernel fault. Anonymous erased backing provides
the register device for diagnostic kernel boot; it does not constitute a
provisioned FS5 flash image or a complete stock-camera handoff.

The optional synthetic provisioning bootstrap uses the verified FS5
controller words and an empty factory-bad-block list. The stock FS5 module
adds its six reserved boot blocks. Complete logical-flash copy and readback
must pass their own provisioning check before a resulting image is usable.

The real run in `logs/provision-sentinel-readback/` passed that check in
78.891 seconds: the stock FS5 NAND stack copied all 506462208 logical bytes,
flushed the file and block cache, and read back every byte for comparison.
It produced `state/fs5-v403.nand`, 537935872 bytes, SHA-256
`6b365ee9be3f1f57ec2e44ede58e77e28e95ab47fab0a62358e75dab6341b1f8`.
This validates the synthetic NAND format/write/read route. Stock camera boot
still needs its bootloader-to-kernel state handoff and peripheral models.

`logs/snapshot-storage-verified/` separately reopens that published image in a
fresh QEMU process, with snapshot writes discarded. Loading the stock FS5 NAND
modules with `boot_mode=1` succeeds. Read-only mounts of `/setting` (raw FAT),
`/system` (LZPT-backed FAT), and `/usr` (LZPT-backed ext2) all succeed. The guest
hashes of `kemco.txt`, `vmlinux.bin`, `initrd.img` and `bootin.elf` match the
corresponding local extracted originals. The stock BusyBox has `sha1sum` but
not `sha256sum`, so those file comparisons use SHA-1. Independent host SHA-256
of the whole backing is unchanged before and after. `storage-check.json`
records each result; `.local/snapshot_storage.py` contains the bounded probe.

## The remaining stock-init handoff

The stock `/sbin/init` ELF's `drivers1` table at VA `0x12808` loads
`/kmod/nand.ko` with an empty module-parameter string. The NAND module's
`boot_mode` therefore defaults to zero. `mumindrv_init` at `.init.text+0x134`
then calls `muminblk_init(0x40000000, 0x20000, 1)`: an existing 128 KiB MUMIN
state at VA `0x40000000`, physical `0x80000000`. By contrast, its explicit
`boot_mode=1` path at `.init.text+0x11c` calls `muminblk_init(0, 0, 0)` to
mount and reconstruct the state from NAND.

The reuse path reaches `mumin_register_devctrl_info` at `.text+0x363c`, which
requires a nonzero halfword at state offset `0xb0` and the word `0x4d754d69`
at offset zero. The FS5 direct-boot profile does not fabricate that state.
Root's bounded stock-init observation in `logs/stock-init-with-nand/` reaches
the expected `Register devctrl info failed, stat 0` error, followed by failed
mounts and the stock init's fallback shell. The separate successful snapshot
storage probe shows that persisted NAND content and LZPT access work when the
stock module builds its state normally. A verified FS5 stage-one handoff is
the next stock-startup requirement; the A6000 boot descriptors are not reused.

## What stock init needs after NAND mounts

The FS5 `Backup.bin` BK4 header specifies physical address `0x82ec0000`.
Stock `/sbin/init` inserts `backup.ko` with `Backup_load=0`. The module reads
the file header to find the address, then initializes from the copy already
in RAM. The display memory allocator reads `/setting/DmmConfig.bin` and also
depends on the Backup driver. The existing NAND image contains both files.

The FS5 BK4 property `0x00fa0080` contains the image load table. The current
direct boot already places the kernel, initrd, and kemco from that table.
These are the additional application images used in the diagnostic run:

| File on `/system` | Physical destination |
| --- | --- |
| `av-cam.bin` | `0x83541000` |
| `sabin/idt_cam.bin` | `0x83501000` |
| `sabin/sa_dfdet.bin` | `0x8a800000` |
| `bonobo.bin` | `0x82e55000` |
| `cmrbnb.bin` | `0x82e86000` |

In regular startup, `im.elf` gets the LIRO image address from Backup
property `0x00fa007c` with fallback `0x00fa0076`. Both FS5 values point to
`0x83541000`. LIRO maps it at VA `0x43541000` and invokes the image's entry
points.

The stock v4.03 load table contains 64 slots, eight populated, with one
recorder image named `\av-cam.bin`. On the physical camera the startup log
showed LIRO entering this preloaded image at 4.68 seconds. Its file-load
parameter was zero and its filename was empty. Both were read-only when
the service shell opened. The file-loading branch in `im.elf` references
`/system/av-cam.bin` for the `qemu` target. The stock boot-mode script
stores selections under persistent `/setting/mode`. Neither identifies
a physical, single-boot SD or USB image selection. The capture excludes
boot ROM, so the capabilities of that earlier stage remain unknown.
Physical loader readback · Capture coverage

To establish a physical one-boot path, the needed evidence is an FS5-specific
service procedure or pre-LIRO loader interface that selects the image for
one cold start without writing persistent camera settings or flash. A
control run would load an unmodified image, identify its selected source
independently in a boot trace, and check that the next ordinary cold
start selects internal storage again. A stock image digest alone cannot
distinguish those two sources.

The physical stock QFHD dump taken after a recording also shows why copying
the entire file over the running recorder would discard state. Across the
12,014,616-byte image, 410,601 bytes in the RAM capture differed from the
factory file. This includes 335 of the 1,200 bytes checked in the encoder
object. The candidate adds 11 file changes of its own. Both files contain
the same initial bytes for that encoder object. A whole-file copy at this
stage would restore those initial values while other tasks could still
refer to the active encoder. Offline RAM comparison

Three bounded QEMU runs used the stock FS5 kernel, initrd, and NAND modules.
Each used `boot_mode=1` in a diagnostic shell and then executed the original
`/sbin/init` as PID 1. The base NAND SHA-256 matched before and after each
run. The three serial transcripts show the effect of each preload:

| Log under `logs/` | Observation |
| --- | --- |
| `stock-init-after-nand-reconstruction` | The NAND driver initialized and init reached the application modules. `backup.ko` failed with `backup_init() error (file_load)`. DMM and UPM then failed to load, and `im.elf` faulted. |
| `stock-init-after-nand-reconstruction-and-backup` | Loading `Backup.bin` cleared the Backup, DMM and UPM errors. LIRO found zero at the av-cam address and rejected the image header. |
| `stock-init-after-nand-reconstruction-and-preloads` | LIRO recognized the stock image and ran both `entry_pre` and `entry_main` to return. The display enable register reached `0x230`. Both panel layer enable bits remained clear, and the logs show no panel buffer addresses being set. |

`run.sh --camera` and `run-fs5.ps1 -Display` now prepare that handoff. A
temporary QEMU instance reads the snapshot NAND with Sony's `boot_mode=1`
driver. The capture reads the initialized driver state via private QMP,
preserves the 78,004 captured bytes, and zero-fills the rest of the 128 KiB
region. It checks the NAND hash and the NAND copies of Backup and av-cam.
The subsequent process preloads that state at PA `0x80000000` alongside
the verified configuration and firmware images, and enters stock init with
the driver's normal `boot_mode=0` path.

The Windows `-CameraSmoke -Display` run validated NAND partition registration
and both stock LIRO entry returns. The camera terminal uses `ttyAM1` on UART2,
and the ring-dial count latch now clears its request bit at `0xf3c081e0` as
expected by the FS5 code at `0x43717d28`. The ADC0 channel 5 idle value of
330 reports an attached removable LCD through Backup key `0x70f9`.

The LCD capture still contained zero visible pixels. The stock firmware
programmed overlay channel 53 at `0x873c0000` and briefly enabled it. The
buffer remained empty and the firmware cleared the overlay enable bit. The
handoff and display search now have distinct milestones.

## Navigation inputs

FS5 `Backup.bin` property `0x01120000` contains the body button table. Its
MENU row emits Sony key `0x01ab` for ADC channel `0x10` in the `0xa5..0x110`
band. Its SEL/SET row emits `0x01ac` for channel `0x0f` in the `0x38..0x9f`
band. The FS5 av-cam ADC reader at VA `0x439bbfb0` and the ADC1 collector at
`0x439bbae0` place these in unit 1, channels 4 and 3 respectively. Host `M`
and Enter select the middle of each band, then restore the released level
when the key goes up.

The browser body controls use these rows of the same FS5 Backup property:

| Control | Row offset | Physical key | Pressed input |
| --- | --- | --- | --- |
| Display | `0x051c` | `0x01f9` | ADC1 channel 4, 107 |
| Thumbnail | `0x04dc` | `0x01f7` | ADC1 channel 4, 25 |
| Status Check | `0x0e1c` | `0x7047` (ASSIGN3) | ADC1 channel 9, 340 |
| Picture Profile | `0x0f1c` | `0x7046` (ASSIGN2) | ADC1 channel 10, 107 |
| Record | `0x101c` | `0x01f0` (START/STOP) | GPIO0.10, low |

The ADC inputs restore their idle level on release. MENU, Display, and
Thumbnail share one channel. The model selects the lowest pressed band
during overlap and restores the remaining held input after release.
The stock `input.ko` GPIO scan inverts the pin level before matching the
Record row, so the model starts GPIO0.10 high and restores high on release.

The arrows enter through the FS5 SIRCS remote receiver. The kernel's UDIF
descriptor maps it at PA `0xf2400000`, with receive interrupt 198. FS5 Backup
property `0x007d0000` enables remote category `0x45a`. The firmware key table
names its four 20-bit commands `0x22d79` through `0x22d7c` as Up, Down, Left,
and Right. The model feeds the corresponding pulses into the receiver FIFO
for the stock driver to decode. Holding an arrow sends repeat frames and
releasing it stops the repeats.
