# Sony PXW-FS5 QEMU emulator

The `sony-fs5` machine layers FS5-specific source and patches on the CXD90014 device models in the pinned A6000 base. It supports a stock kernel shell, virtual NAND provisioning, and an experimental application boot and browser panel. Firmware and camera data are supplied locally by the reader. [Base source](https://github.com/ivica00/bionz-x-research/tree/e888e0ba2c6518e03c553de5609eacd8c0721d2c/emulators/a6000)

## Build on Linux or WSL

Use a Linux filesystem for the build directories. Install Git, a C build toolchain, Python 3 with venv support, Ninja, pkg-config, GLib, Pixman, libfdt and libslirp development headers. Example for Debian/Ubuntu:

```sh
sudo apt-get install git build-essential python3 python3-venv ninja-build pkg-config \
  libglib2.0-dev libpixman-1-dev libfdt-dev libslirp-dev gcc-arm-linux-gnueabi
```

Run the following from the repository root. The first build fetches the pinned A6000 base and QEMU source. `FS5_BASE_REPO` can point to a local copy of the pinned base. Use a dedicated QEMU source directory.

```sh
export FS5_QEMU_DIR="$HOME/sony-fs5-qemu-11.1.3"
bash emulator/build.sh
export FS5_QEMU="$FS5_QEMU_DIR/build/qemu-system-arm"
"$FS5_QEMU" -machine help | grep sony-fs5
```

## Supply boot files and boot a stock shell

Obtain the PXW-FS5 v4.03 package separately in the correct model family, or use matching files extracted from your own device. The boot inputs are a raw ARM `vmlinux.bin`, the ext2 `initrd.img`, and the camera's `kemco.txt`. See filenames, expected stock hashes, and extraction paths in [boot evidence](../docs/research/BOOT_EVIDENCE.md). Sony's downloads page provides the official package. [PXW-FS5 downloads](https://www.sony.com/electronics/support/business-professional/pxw-fs5/downloads)

```sh
export FS5_DATA="$HOME/fs5-local-data"
mkdir -p "$FS5_DATA"
python3 emulator/tools/prepare.py prepare \
  --kernel "$FS5_DATA/original/vmlinux.bin" --initrd "$FS5_DATA/original/initrd.img" \
  --kemco "$FS5_DATA/original/kemco.txt" --console ttyAM1 --output "$FS5_DATA/boot"
python3 emulator/tools/prepare.py check "$FS5_DATA/boot"
bash emulator/run.sh --inputs "$FS5_DATA/boot" --smoke --no-pcie \
  --output "$FS5_DATA/stock-shell-smoke"
```

The shell does not require NAND or camera RAM. Use `--shell` for an interactive console. Use a new output directory for each smoke run. With SDL development headers installed, pass `--enable-sdl` to `emulator/build.sh` to build the optional `--display` window.

## Provision NAND and run the camera application

Application mode expects exact v4.03 boot components. Use your own 483 MiB logical `nflasha` backup. The provisioning tool converts that logical image to QEMU's NAND format through the guest driver. An SD card image or a raw chip dump with spare data is a different format.

Obtain [fwtool.py](https://github.com/ma1co/fwtool.py) separately. The provisioning helper needs its ext2 reader. Keep the clone and all supplied images in your local data folder.

```sh
git clone https://github.com/ma1co/fwtool.py.git "$FS5_DATA/fwtool.py"
git -C "$FS5_DATA/fwtool.py" checkout --detach cdba742b73eed5981480c326aeb30033aabf0223
python3 -m venv "$FS5_DATA/fwtool-venv"
"$FS5_DATA/fwtool-venv/bin/python" -m pip install pycryptodomex pyyaml
"$FS5_DATA/fwtool-venv/bin/python" "$FS5_DATA/fwtool.py/fwtool.py" unpack \
  -f "$FS5_DATA/original/fs5-nflasha.bin" -o "$FS5_DATA/camera-files"
arm-linux-gnueabi-gcc -nostdlib -static -ffreestanding -fno-builtin \
  -fno-stack-protector -fomit-frame-pointer -march=armv7-a -marm \
  -Os -Wall -Wextra -Werror -Wl,--build-id=none,-Ttext-segment=0x10000 \
  -o "$FS5_DATA/fs5copy.elf" emulator/provision/fs5copy.c
python3 emulator/provision/mkinitramfs.py \
  --initrd "$FS5_DATA/boot/initrd.img" --fwtool "$FS5_DATA/fwtool.py" \
  --helper "$FS5_DATA/fs5copy.elf" --output "$FS5_DATA/provision.cpio"
python3 emulator/tools/provision.py --inputs "$FS5_DATA/boot" \
  --dump "$FS5_DATA/original/fs5-nflasha.bin" --initramfs "$FS5_DATA/provision.cpio" \
  --output "$FS5_DATA/camera.nand" --logs "$FS5_DATA/provision-run" --timeout 300
```

If starting from a v4.03 logical dump, the same extraction also supplies the stock boot files. Use `camera-files/nflasha3_unpacked_unpacked/vmlinux.bin` and `initrd.img`, and `camera-files/nflasha2_unpacked/kemco.txt` in the `prepare.py` command. For this route, run the fwtool clone and unpack commands before preparing the boot directory. A separately obtained official package can supply the equivalent stock inputs shown in the boot evidence table.

In the extracted files, the runner expects `nflasha2_unpacked/Backup.bin` and `nflasha3_unpacked_unpacked/` containing `av-cam.bin`, `sabin/idt_cam.bin`, `sabin/sa_dfdet.bin`, `bonobo.bin` and `cmrbnb.bin`. fwtool unpacking can require a separate pass on an extracted TPZL partition and its filesystem, so check the result before launch. The same files can be arranged as `settings/Backup.bin` and `main_boot/`. These files and the logical NAND backup are separate from the stock shell inputs.

```sh
export FS5_SESSION_LOG_DIR="$FS5_DATA/sessions"
bash emulator/run.sh --camui --camui-port 8765 --sensor-input chart \
  --inputs "$FS5_DATA/boot" --nand "$FS5_DATA/camera.nand" \
  --camera-files "$FS5_DATA/camera-files"
```

Open `http://localhost:8765` and use the on-screen keys. Use `--camera-smoke --timeout 120 --output "$FS5_DATA/application-smoke"` in place of `--camui --camui-port 8765` for a bounded test. The Windows launcher also accepts `-Inputs`, `-Nand`, and `-CameraFiles`.

## Optional modes and tests

For the MIPS delay-slot backport, build Unicorn separately and point the Python binding at the resulting shared library. The ordinary ARM stock boot does not require Unicorn.

```sh
python3 -m venv "$FS5_DATA/beaune-venv"
"$FS5_DATA/beaune-venv/bin/python" -m pip install unicorn==2.1.4
git clone https://github.com/unicorn-engine/unicorn.git "$FS5_DATA/unicorn"
git -C "$FS5_DATA/unicorn" checkout --detach 8028ec436f2d9376525352dd38ed9ed6b9f6be10
git -C "$FS5_DATA/unicorn" apply "$PWD/emulator/patches/unicorn-delay-fix.patch"
cmake -S "$FS5_DATA/unicorn" -B "$FS5_DATA/unicorn/build" \
  -DCMAKE_BUILD_TYPE=Release '-DUNICORN_ARCH=mips;x86'
cmake --build "$FS5_DATA/unicorn/build" --parallel
export FS5_BEAUNE_PYTHON="$FS5_DATA/beaune-venv/bin/python"
export LIBUNICORN_PATH="$FS5_DATA/unicorn/build"
```

- `--sd-card` takes a local raw or QCOW2 image. Pass `--sd-card-format qcow2` for QCOW2 and optionally `--sd-class10` for a Class 10 trial. Use a disposable card image.
- `--beaune` enables the optional MIPS peer. Install Unicorn 2.1.4 in a Python venv and set `FS5_BEAUNE_PYTHON` to its interpreter. Some native MIPS experiments require the virtual-TLB delay-slot backport in `patches/unicorn-delay-fix.patch`. See [Beaune research](../docs/research/BEAUNE.md) and [emulator development notes](../docs/research/emulator-development.md).
- From the repository root under Linux, run `python3 -B -m unittest discover -s emulator/tests`. Set `FS5_QEMU` and `FS5_TEST_INPUTS` (the directory created by `prepare.py`) to enable guest integration cases. Tests under `emulator/tests/research/` document experiments that depend on private captures or companion research tools.
- Application startup and the generated preview are intermediate milestones. See [test status](../docs/status.md) for the missing path to a genuine UHD 10-bit file.

QEMU and the GPL-marked overlay files retain their license. [GPL text](COPYING)
