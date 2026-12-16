# FS5 boot evidence

Checked offline on 2026-11-28 against the existing PXW-FS5 4.03 updater,
extracted flash, and saved RAM. Paths below are relative to the outer
`[local path removed]` workspace. No camera access was used.

## Stock boot inputs

The updater boot directory is
`fs5-research/firmware/unpacked-v403/firmware.tar_unpacked/0700_part_image/dev/nflasha3_unpacked_unpacked/`.

| Input | Bytes | SHA-256 |
| --- | ---: | --- |
| `vmlinux.bin` | 3278336 | `cf6ab98b18e3c3f3d4581e97c68734389e5aa7507f0350ea68df5fa7b4dace11` |
| `initrd.img` | 5173248 | `7e440b81d0bd44f18c08bc8765820c30a6b826d3647882a69dcecdbf20db1a88` |
| `0800_appli/setting/kemco.txt` (relative to `firmware.tar_unpacked`) | 1752 | `98fc48aec53fadd0c320ed2528f2cf56a10f755bc3882889660518564d9bd025` |

The kernel is an uncompressed little-endian ARM Image, version
`3.0.27_nl-rt106+`. The initrd is uncompressed ext2: magic `0xef53` at
file offset 1080, 5052 blocks of 1024 bytes. It includes BusyBox, glibc,
the executable `/sbin/init`, and the initial NAND kernel modules.

| Boot field | FS5 evidence |
| --- | --- |
| Main kernel PA | `0x80038000`; first 4096 bytes match saved RAM at offset `0x38000` |
| Main kernel virtual base | `0x40038000`; machine descriptor and its string pointer agree with this base |
| Machine ID | `0xDA8`; descriptor at kernel file offset `0x2eb844` |
| Machine name | Descriptor word 1 is VA `0x402cd53a`, pointing to `ARM-CXD90014` at file offset `0x29553a` |
| Cortex-A5 processor entry | MIDR `0x410fc050` at kernel file offset `0x227f38` |
| Initrd PA/reservation | `initrd=0x80628000,8M`, from stock `kemco.txt` |
| Root filesystem | `rootfstype=ext2 root=/dev/ram0 init=/sbin/init` |
| DDR | `mem=1024M@0x80000000@0` |
| Reserved ranges | `0x28000@0x80000000`, `0x14D1000@0x82D70000`, `0x24F80000@0x84380000` |
| Command-line handoff | Kernel contains `kemco` and literal PA `0x80033000` at file offset `0x2d4834`; A6000 uses the same handoff convention |
| Warm-boot handoff page | Stock `wbimem=0x1000@0x80021000`, `pm.resume=0x80021054`, `pm.sus_error=0x80021060` |

The kernel and initrd addresses match the A6000; the memory-bank declarations
and reserved ranges do not. `kemco.txt` starts with a standalone `kemco` line
and ends with `*`; neither is part of the kernel command line. The kernel
configuration in the flash extraction is byte-identical to the updater copy.
The old top-level firmware analysis has a typo: its `0x4030665c` kernel
literal is actually `0x4030605c` at file offset `0x48`.

## NAND and stock init

`fs5-nflasha.bin` is a **logical** 483 MiB `/dev/nflasha` image, size 506462208,
SHA-256 `894e4ceba815f9fd5fccb33e35d83f43ed744e06f8dfd65d49bc1a9626c0ddc3`.
It is Sony SDM, not a physical NAND image or the QEMU NAND backing format.
It cannot be passed directly as the A6000 model's `nand=` file.

The updater's `0300_partconf/partinf.conf` matches the dump's partition table.
The principal stock mounts, confirmed from the FS5 `/sbin/init`, are:

| Mount | Logical partition | Offset | Bytes | Format |
| --- | --- | --- | ---: | --- |
| updater | 1 | `0x00040000` | 6291456 | FAT, separate updater kernel/initrd |
| `/setting` | 2 | `0x00640000` | 13631488 | FAT |
| `/system` | 3 | `0x01340000` | 31457280 | LZPT to FAT, `dnflasha3` |
| warm image | 5 | `0x04540000` | 62914560 | WBI region; no usable WBI in the saved dump |
| `/rootfs` fallback | 7 | `0x08640000` | 4194304 | Entire saved partition is FF |
| `/tmp` | 10 | `0x08a40000` | 26214400 | FAT |
| `/log` | 11 | `0x0a340000` | 6291456 | FAT |
| `/usr` | 15 | `0x0a940000` | 104857600 | LZPT to ext2, `dnflasha15` |

The initial stock modules are `devno.ko`, `dmac.ko`, `ldec.ko`, `lld.ko`,
and `nand.ko`. The application-stage modules and programs are in `/usr`.
An unmodified kernel/ext2 initrd can be tested with a command-line
`init=/bin/sh` override before implementing these NAND mounts. This tests
Linux and its real userspace, not the camera application or capture pipeline.

## Saved FS5 NAND geometry

The existing `Sony-PMCA-RE-master/fs5-ram.bin` was read only. Its current
SHA-256 is `658c393edef0aabfb3829f1a8a8cb7b8c1affa4c28e55fb45dc368fa538de433`
and size is 1073741824. It was acquired sequentially, so it is not an atomic
machine checkpoint and cannot be resumed as one.

The ARM short-descriptor page table at PA `0x80034000` maps the saved
kernel VA `0x40038000` to PA `0x80038000`. It maps module VA
`0x3f022800` to PA `0xbedd5800`. The MUMIN structure at PA `0x80000000`
contains pointers `0x3f0228a4` and `0x3f022834`, agreeing with the FS5
`lld.ko` device-info and operations structures in `.bss`.

The inferred `lld.ko` load base is VA `0x3f011000`, with `.bss` offset
`0x11800`. This mapping was checked against **all 41640 bytes** of the
stock module `.text`: after masking its 2048 four-byte relocation sites,
there were zero byte differences. The module SHA-256 is
`859a21ad9255abdd5725f5404b65c50492b090f46412252500ef5f4c72fd6444`.

Its 13-word copy of the bootloader SRAM device info is:

```text
00000000 c0000c00 00000006 00000001 00000800
0000002e 00000005 0000ea60 00000000 00000000
00000000 00000000 00000008
```

The A6000 model uses the same values except word 7 (`0xc350`) and word 12
(`4`). Those FS5 differences must be preserved rather than inferred away.
The derived FS5 structure at VA `0x3f0228a4` is:

```text
00000000 00000000 00000001 00000001 00000001
000010e0 00001000 00000008 00000040 00000000
00000800 0000002e 00000005 0000ea60
```

This is consistent with the shared model's 4096-byte data pages,
64 pages per block, and 2048 blocks. The model additionally represents
8 extra bytes per page and a programmed-page bitmap, making its backing
file 512 MiB + 1 MiB + 16 KiB. Compatibility of every FS5 ARM7 mailbox
operation remains untested.

FS5 `nand.ko` SHA-256 is
`0f9dbafd2e631ab1b20b7773570abf31fc36841457d66aab95d838d3758b7d1e`.
Its `g_dev` offset in the Linux module core layout is `0x1bf20`, different
from the A6000 example. Its `init_mumin` code references the same
`g_dev+0x34` / `+0x38` MUMIN memory pointer/size fields, but a complete
FS5 two-stage boot handoff still needs implementation and testing.

The saved `nand.ko` load base is VA `0x3f029000`. All 101628 bytes of its
`.text` match stock after masking 3364 four-byte relocations. Its
`init_param` at VA `0x3f045d38` (PA `0xbedaed38`) is
`[0, 0xc0000c00, 6, 8, 0x3f045d4c]`. The 50-word `init_reg_param`
at VA `0x3f045d4c` (PA `0xbedaed4c`) is:

```text
00000000 000001f4 000001f4 000001f4 000001f4
00000001 00000000 00000000 00000000 00000001
00000001 00000001 00000001 00000001 00001515
00000b1a 0000001a 0000000b 00000000 00000040
00000001 00001000 000000e0 00000000 00000000
00820010 00000000 00000000 00000000 00000007
00000004 00000001 0001a003 00000000 0000ffff
00000001 00000000 00000000 00000000 00000011
0014013b 0000ffff 0000002c 00000101 00000010
00000001 00000800 0000002e 00000005 0000ea60
```

The original IRAM bad-block list at `0xc0000c00` is outside this DDR
capture. A new synthetic NAND may explicitly model no factory bad blocks;
that is a chosen emulator property, not a recovered claim about the camera.
For `nand.ko boot_mode=1`, the initial table must contain **factory** bad
blocks terminated by `0xffff`, rather than the final reserved-block list.
FS5 `nand.ko` `.init.text+0x20..0x54` scans halfwords from `0xc0000c00`
until that sentinel or 768 entries, and records `ibb_num` in `.bss+4`.
`.init.text+0xc0..0xe4` then appends six boot-area blocks, adjusted around
any factory bad blocks. `set_devif_init_param` at `.text+0x18bd8` overwrites
the count with `ibb_num + 6`. `ibb_num` is not a supported module parameter;
the module exports only `boot_mode` in its parameter table.

Accordingly, the synthetic no-factory-bad-block policy initializes 768
halfwords to `0xffff`, leaving the stock module to append blocks 0 through 5.
The resulting count of six agrees with the captured runtime structure;
the factory table itself remains inferred. An initial implementation with
six entries and no sentinel produced the observed count 774 (768 + 6) and
failed MUMIN initialization. Preloading blocks 0 through 5 plus a sentinel
would instead double-count reserved blocks and is also incorrect.

Copying the logical flash contents does not reproduce the camera's physical
block assignments. The runtime `g_dev` at VA `0x3f044f20` records logical
size `0x1e300000` at offset `0x10`, matching the 483 MiB flash file.

The corrected synthetic table was tested with the stock FS5 modules in
QEMU on 2026-11-28. `logs/provision-sentinel-readback/result.json` records a
successful 483 MiB logical copy, successful `fsync` and `BLKFLSBUF`, and a
complete byte-identical guest readback after cache invalidation. The source
dump hash remained unchanged. The generated 537,935,872-byte NAND backend
has SHA-256
`6b365ee9be3f1f57ec2e44ede58e77e28e95ab47fab0a62358e75dab6341b1f8`.
This establishes virtual NAND provisioning with the chosen synthetic factory
table, not recovery of the original physical block layout.

## Remaining board work

Camera mode now reproduces the FS5 NAND handoff and application preloads. The
verified boot boundary is in [BOARD_BRINGUP.md](BOARD_BRINGUP.md). A rendered
stock LCD frame, submicro protocol, and PCIe/Beaune behavior still need work.
Successful Linux boot alone establishes none of these peripherals and
does not establish sensor, ISP, codec, or recording fidelity.
