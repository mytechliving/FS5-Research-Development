# Virtual NAND provisioning

This prepares a **QEMU guest** with stock FS5 4.03 BusyBox, libraries, and
NAND modules. It operates on an emulator backing file. It is not a physical
camera procedure and contains no USB or camera connection code.

Validated locally on 2026-11-28: the stock FS5 modules formatted the virtual
NAND, copied all 506,462,208 logical bytes, successfully flushed and invalidated
the block cache, and read back every byte identically. The run completed in
78.891 seconds with unchanged source SHA-256 and a 537,935,872-byte backing
file. Evidence is in `../logs/provision-sentinel-readback/result.json` and
`serial.log`. PCIe was explicitly disabled for this provisioning run.

Build the small guest helper in Linux/WSL with an ARM cross compiler. It uses
Linux EABI syscalls directly and needs no target libc or sysroot:

```sh
arm-linux-gnueabi-gcc -nostdlib -static -ffreestanding -fno-builtin \
  -fno-stack-protector -fomit-frame-pointer -march=armv7-a -marm \
  -Os -Wall -Wextra -Werror -Wl,--build-id=none,-Ttext-segment=0x10000 \
  -o state/fs5copy.elf provision/fs5copy.c
```

Generate the cpio directly from the intact ext2 initrd to preserve its Linux
symlinks without creating them on Windows:

```sh
python3 provision/mkinitramfs.py \
  --initrd state/v403/initrd.img \
  --fwtool /path/to/fwtool.py \
  --helper state/fs5copy.elf \
  --output state/provision-v403-cacheflush.cpio
```

The source is pinned to the reviewed 5,173,248-byte 4.03 initrd. An existing
output is refused. The adjacent `.cpio.json` records source and output hashes
and the contents of the archive, including helper identity. The generator
requires a static ARM EABI5 executable and does not execute guest binaries
on the host.

From `emulators/fs5/` in WSL, use the bounded host runner with the locally
saved logical image and the prepared inputs:

```sh
python3 tools/provision.py \
  --inputs state/v403 \
  --dump ../../../fs5-nflasha.bin \
  --initramfs state/provision-v403-cacheflush.cpio \
  --output state/fs5-v403.nand \
  --logs logs/provision-v403 \
  --timeout 300
```

The output NAND and log directory must be new. `FS5_QEMU` or `--qemu` selects
the Linux QEMU binary. The runner checks the 483 MiB Sony SDM input, input
hashes, cpio inventory, and the exact current `init.sh` before launching QEMU.
Regenerate the cpio if that script changes. The source image is opened only
for reading and hashed again after the guest exits.

Provisioning explicitly sets `pcie.pwron=N pcie.enable=N`. The Beaune PCIe
endpoint is not modeled, and the temporary source ROM at `0x40000000` overlaps
its BAR0 window. This configuration does not validate PCIe or the encoder.

Writes stay in a unique `.fs5-v403.nand.incomplete-*` directory beside the
requested output. The final name is published only after the guest's copy
markers for all 506,462,208 bytes copied and verified, a clean process stop, the expected
537,935,872-byte backing size, and unchanged source hashes. Publication
cannot replace an existing file. Timeout, forced kill, or failed
validation preserves the separate incomplete output and its serial log.
`result.json` records these checks, including the complete guest readback.

The board's explicit provisioning mode must expose the 483 MiB logical flash
file as a read-only ROM at PA `0x40000000` and create a new writable virtual
NAND backing file. Use this cpio as `-initrd`, the unmodified FS5 kernel as
`-kernel`, and a command line retaining the FS5 memory reservations with:

```text
init=/init console=ttyAM0 amba2.console=1 fs5.provision=logical
```

The machine options are `nand=<NEW-BACKING-FILE>,nand-bootstrap=on,`
`nand-snapshot=off,provision=<LOGICAL-FLASH-FILE>`. Normal emulator boots
should use snapshot mode. The board enforces that provisioning cannot
overwrite an existing backing file.

The guest first verifies the Sony SDM 1.00 header in the read-only source ROM.
It loads the stock NAND stack with `boot_mode=1`, allowing its MUMIN
layer to format the new virtual NAND. It checks `/proc/partitions` for an
exactly 483 MiB `nflasha0`, then uses `fs5copy --copy` to map the ROM in 1 MiB
windows and write the complete logical image. The helper flushes the target,
invalidates its block cache with `BLKFLSBUF`, closes and reopens it, and
compares every byte read back against the
ROM before reporting `FS5_NAND_VERIFY_BYTES=506462208`. Final success is
`FS5_NAND_PROVISION_OK`. Preserve the transcript and verify the mounted stock
files before treating the result as a complete boot image.

The helper's `mmap(/dev/mem)` is necessary: FS5 4.03 kernel
`valid_phys_addr_range` at VA `0x40047e7c` rejects physical addresses below
`0x80000000` for `read(/dev/mem)`, so BusyBox `dd` cannot read this provision
ROM. The kernel's separate mmap path supports the mapping. The helper accepts
only `--check` and `--copy`, checks the explicit provisioning marker, and has
fixed source address, length, and destination `/dev/nflasha`.

This does not yet implement the FS5 bootloader's MUMIN/Backup/av-cam handoff
or the two-stage camera boot. The saved camera RAM is a sequential capture
and must not be treated as a resumable emulator snapshot.

## Read the published image

Launch a diagnostic guest with the image in snapshot mode:

```powershell
.\run-fs5.ps1 -Shell -Nand .\state\fs5-v403.nand
```

Then run these commands **inside the emulator shell**. They load the shipped
drivers through their explicit initialization path and mount the camera
filesystems read-only:

```sh
mount -t proc proc /proc
insmod /kmod/devno.ko
insmod /kmod/dmac.ko pri_mode_ch_0_3=1 pri_mode_ch_4_7=1
insmod /kmod/ldec.ko
insmod /kmod/lld.ko
insmod /kmod/nand.ko boot_mode=1
mount -t vfat -o ro /dev/nflasha2 /setting
mount -t vfat -o ro /dev/dnflasha3 /system
mount -t ext2 -o ro /dev/dnflasha15 /usr
cat /proc/mounts
```

This passed in a fresh QEMU process: all three mounts succeeded, four guest
file hashes matched the extracted originals, and the NAND backing SHA-256
was unchanged. Evidence is in
`../logs/snapshot-storage-verified/storage-check.json`. The `dnflasha` devices
exercise the stock compressed-partition path. This remains a diagnostic
storage session; the original camera init expects a different bootloader
handoff before loading its applications.
