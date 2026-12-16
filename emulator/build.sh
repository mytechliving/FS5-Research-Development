#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
E="$(cd "$(dirname "$0")" && pwd)"
export FS5_QEMU_DIR="${FS5_QEMU_DIR:-$HOME/sony-fs5-qemu-11.1.3}"
bash "$E/setup-qemu.sh"
cd "$FS5_QEMU_DIR/build"
../configure --target-list=arm-softmmu --disable-werror --disable-docs \
  --disable-gtk --disable-opengl --enable-pixman --enable-slirp "$@"
ninja -j"${FS5_BUILD_JOBS:-8}" qemu-system-arm qemu-img
