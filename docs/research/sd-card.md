# Virtual SD card

## Formatted 64 GiB card

`-Sd64` in PowerShell and `--sd64` with `tools/run.py` attach
`state/fs5-sdxc-fat32-64g.img` as a Class 10 card in slot A. Create an
image with `python tools/fs5_sd.py create state/fs5-sdxc-fat32-64g.img --size-gib 64`.

An ordinary stock camera session with this geometry and Class 10 reported
`ssr[55] = 04`, registered `mmca10p1`, and opened the shooting view and
menu. Sony's SYSTEM → STATUS CHECK → MEDIA INFO showed 0 MB used and
65,511 MB free for slot A. The blank card's `C:13:01` warning was absent
from the shooting captures. The shooting display reported `0min`.
This FAT32 image is for testing media detection and filesystem access.
Stock exFAT media initialization and recording readiness remain open.
The updated `-Sd64` launcher reproduced these readings.
See `logs/camera-session-20261129T212506Z-xkwv94ft/sd64-media-info.png`.

## Blank 64 GiB card

The local `state/fs5-sdxc-blank-64g.img` supplies slot A with
68,719,476,736 bytes. Attach it by path using `-SdCard` or `--sd-card`.
Create a fresh blank image with `python tools/fs5_sd.py create-sdxc PATH`.
The raw file starts sparse, with every sector empty.

Native QEMU tests verified slot presence, high-capacity initialization, and
64 GiB through the SD `SEND_CSD` response. They also read an all-zero sector
zero through SDHCI. An ordinary stock camera boot reported `67108864` KiB
for `mmca10` in `/proc/partitions`. It logged `unknown partition table`,
displayed `C:13:01`, and opened Sony's menu after clock setup.
See `logs/camera-session-20261129T200124Z-7_7y5bw5/`.

## FAT32 storage testing

Create an exclusively new sparse image from the `emulators/fs5` directory:

```powershell
python tools/fs5_sd.py create state/fs5-sd.img --size-gib 4
```

The helper accepts 4, 8, 16, 32, or 64 GiB, writes an MBR with one FAT32
partition, and refuses an existing output path. It uses only Python's standard
library. The default 4 GiB image has 32 KiB clusters and a partition starting
at sector 8192. Windows creation marks the file sparse before sizing it.
It does not copy camera files or manufacture a camera filesystem layout.

Attach an existing image with the launcher:

```powershell
.\run-fs5.ps1 -CamUi -SdCard .\state\fs5-sd.img
```

The Python equivalent is `tools/run.py --camui --sd-card PATH` together with
the usual local firmware and QEMU arguments. At QEMU level this is
`-drive if=sd,index=0,format=raw,file=PATH`. This selects the board's slot A
and its card-detect wiring. A standalone `-device sd-card` does not update
the board's separate card-detect input. The attached image is writable.
Use a copy when changes should be discarded.

## Hardware evidence

The FS5 4.03 kernel's resource records identify `mmc0` at `0xf0300000`,
size `0x1000`, IRQ 218. These match the inherited generic SDHCI device.
The records start at raw kernel file offset `0x31242c`. `mmc1` and `mmc2`
follow at `0x312488` and `0x3124e4`. Only slot A is attached here.

The actual FS5 `mcmn_drv.ko` functions `mcmnd_core_getmmccddata`
(`.text+0x5c4`) and `mcmnd_core_getmmcwpdata` (`.text+0x470`) read
`0xf2915010`. Slot A uses active-low detect bit 24 and write-protect bit 25.
The board already supplies `0x0c010000` for an inserted writable card and
`0x0d010000` for an empty slot.

Sony's storage driver is `mmc_drv.ko`. The stock device nodes are
`/dev/mmca-char`, `/dev/mmca`, and `/dev/mmca1`. The kernel reports the
corresponding disk as `mmca10` and its first partition as `mmca10p1`.
These are not the standard Linux `mmcblk0` names.

The FS5 front controller also reports removable-media state. In its CRC-valid
128-byte type `0x20` response, byte 2 bit 4 reports slot A presence and bit 0
acknowledges the hold request from transmitted byte 2 bit 0. This follows the
stock path `av-cam` `0x439baff8` → `0x439bb110` → `0x439bb3cc` →
`0x439baf74` → OSAL queue `0x0028017c` → `mcmnd_rm_callbackpoint_frontmedianotify`.
`libInfraMediaDetect.so`'s `InfraMediaDetectThreadRM::Update` at `0xde8c`
checks that presence before asking the driver to initialize the medium.
The FS5 front model now supplies those bits only when slot A has an attached
card. The empty-slot response remains zero. This supports insertion at
power-on. Runtime removal/insertion is not wired.

## Validation and current boundary

`tests/test_sd.py` checks exclusive image creation, FAT32 geometry, absent
and present card-detect states, and real SDHC commands. With `FS5_QEMU`
set in Linux/WSL, it initializes the card with CMD0/8/55/ACMD41/2/3/7,
reads the MBR using CMD17, writes a sector using CMD24, then checks the
persisted host bytes after QEMU exits. It does not inject a guest disk
success response. Additional checks exchange actual SIO packets, verify
their CRC, and check presence plus hold acknowledgement with and without
a card.

On 2026-11-29, an isolated stock-camera boot loaded the real `mmc_drv.ko`.
A small authored userspace diagnostic called its native character-device
initialization command (`ioctl(fd, 1, &result)`), whose implementation is
`mmcd_char_ioctl` at `.text+0x3be4`. The driver initialized a 4 GiB card,
returned success, and registered its partition. The stock kernel mounted
that partition as FAT32, wrote `FS5TEST.TXT`, synced, unmounted, remounted,
and read the same content. The host then independently read the FAT directory
and persisted file bytes after QEMU exited. This also passed with an image
created by this repository's new helper. Evidence is in ignored local logs
`sd-mount-native-1795977773` and `sd-created-native-1795978082`.
Both owned QEMU processes exited cleanly and left the base NAND unchanged.

The subsequent isolated normal-stock boot with the front-controller change
automatically initialized the card at guest time 1.69 seconds and registered
the disk and partition, without the diagnostic ioctl or modified initrd.
Reading `/dev/mmca` then succeeded. After ordinary clock setup, the genuine
shooting screen displayed the slot A card icon, XAVC status, audio meters,
and `0min`. Evidence is in `logs/sd-front-native-1795978324`.
The zero remaining-time indication means camera recording readiness is not
established. Camera formatting, recording, and successful video encoding
remain separate application-level checks.

## Optional SDXC experiment

`state/fs5-sdxc-64g.img` is a separate 64 GiB exFAT image created during the
local investigation. It has an MBR partition starting at sector 8192 and
128 KiB clusters. Its verified NTFS physical allocation is 12,976,128 bytes.
Ubuntu's `exfatprogs` 1.3.2-1 package was downloaded through
APT and its SHA-256 matched the configured package index. The package was
extracted into a private directory without installing it. The formatter's
metadata read-back passed. `fsck.exfat -n` reported a clean filesystem before
the camera test. `state/fs5-sdxc-64g.json` records the package and filesystem
provenance.

The production emulator registered the full 67,108,864 KiB card and its
partition automatically. A guest read of its partition boot sector succeeded.
The camera process opened `/dev/mmca` through its own filesystem path. It
then logged `xbdIoctl() 155: input error: xbd_id:NULL`. After clock setup the
panel stayed black and MENU did not reopen during the bounded observation.
No recording-time indication or completed camera media initialization was
verified. The image remains an optional diagnostic artifact.

Evidence is in `logs/sdxc-camera-native-1795978793`. The owned QEMU process
exited with code 0 and the base NAND hash remained unchanged. The existing
`state/fs5-sd.img` was not modified by this experiment.

A subsequent Class 10 exFAT test registered the partition and reproduced
the same application behavior. A passive trace identified two calls in
`libdiablo.so`. `ExfatDevCreate` received `/SlotA:exfat` and an open
descriptor. Later, `cardMediaCommandCancel` at `+0x1C5C0A` called
`xbdIoctl` with a null handle and command `0xF7`. The message records
a failed cancellation at the Sony XBD layer. The initial cause of the
exFAT media stall remains unresolved.
`logs/sdxc-xbd-trace-1795987373/serial.log` contains the invocation evidence.

Sony's SYSTEM → MEDIA FORMAT reached slot A's confirmation screen on a
disposable blank card. It stayed at `Checking process time...` with OK
disabled. The image remained sparse with no allocated sectors at shutdown.
See `logs/camera-session-20261129T205842Z-crdo_iyh/media-format-time-settled.png`.

## UHS and exFAT interoperability test

The current QEMU SD card model supports UHS-I negotiation and UHS speed
grades. UHS-II requires the separate second-row interface and QEMU marks
that interface unsupported. U3 is the speed class Sony specifies for
100 Mb/s XAVC QFHD. A UHS-II card can use its first-row interface in a
compatible host. [Sony operating instructions](https://pro.sony/s3/2018/06/15102616/45818491M.pdf), [SD Association interface overview](https://www.sdcard.org/developers/sd-standard-overview/)

Two stock-firmware sessions attached disposable overlays of the same
64 GiB exFAT image. The test checked the MBR extent, both exFAT boot
checksums, and a clear volume-flags field before boot.

| Card setting | Observed result |
| --- | --- |
| Class 10, conventional SD signaling | The driver registered `mmca10p1`. The MD5 of a sector read through guest `/dev/mmca1` matched the exFAT boot sector. Sony's media layer subsequently logged `xbd_id:NULL`. The sensor preview came up without the normal shooting overlay. |
| UHS-I negotiation with U3 speed grade | The card answered CMD11 on all four attempts. The stock driver then timed out with `mmc_mmcp_detect_uhs err= 0x-4` on each attempt. The kernel did not register the partition. |

A repeat of the Class 10 test sent the stock Record and Status button
inputs after SD detection. The panel stayed on the simulated sensor
preview. The camera did not show REC or a usable media status screen.

The inherited FS5 host reports capabilities `0x017834b4` and has
`uhs=0`. The stock `mmc_drv.ko` routine at `.text+0xF040` expects
two Fujitsu F_SDH30 status events during the voltage-and-clock switch.
The IRQ handler at `.text+0x7E98` reads controller offset `+0x118`.
Bits 0 and 1 acknowledge the two stages. The current generic SDHCI
mapping lacks those vendor registers. The U3 test isolates this
transport issue ahead of Sony's separate exFAT media initialization.

Evidence is in
`logs/sd-exfat-interoperability-20261130T020505615Z`.
