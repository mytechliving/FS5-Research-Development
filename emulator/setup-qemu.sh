#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Stage the pinned A6000 board and shared SoC models, then the FS5 profile.
set -euo pipefail
E="$(cd "$(dirname "$0")" && pwd)"
BASE_REV=e888e0ba2c6518e03c553de5609eacd8c0721d2c
BASE_URL=https://github.com/ivica00/bionz-x-research.git
R="${FS5_BASE_REPO:-${XDG_CACHE_HOME:-$HOME/.cache}/fs5-research/bionz-x-$BASE_REV}"
if [ ! -f "$R/tools/toolchain.json" ]; then
    if [ -n "${FS5_BASE_REPO:-}" ] || [ -e "$R" ]; then
        echo "Missing pinned base repository at $R. Check FS5_BASE_REPO." >&2
        exit 1
    fi
    mkdir -p "$(dirname "$R")"
    stage="$(mktemp -d "${R}.fetch.XXXXXX")"
    git -C "$stage" init --quiet
    git -C "$stage" fetch --depth=1 "$BASE_URL" "$BASE_REV"
    git -C "$stage" checkout --quiet --detach FETCH_HEAD
    if [ "$(git -C "$stage" rev-parse HEAD)" != "$BASE_REV" ]; then
        echo "Unexpected base repository revision at $stage" >&2
        exit 1
    fi
    mv -T --no-clobber "$stage" "$R"
fi
R="$(cd "$R" && pwd)"
VERSION="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["qemu"]["version"])' "$R/tools/toolchain.json")"
export A6400_QEMU_DIR="${FS5_QEMU_DIR:-${A6400_QEMU_DIR:-$HOME/sony-fs5-qemu-$VERSION}}"
PATCH="$E/patches/sony-fs5-profile.patch"
SD_PATCH="$E/patches/sd-bulk-zero-erase.patch"
AVIF_PATCH="$E/patches/avif-irq99-probe.patch"
VPH_TRACE_PATCH="$E/patches/vph-aif-trace.patch"
CCNR_TRACE_PATCH="$E/patches/ccnr-start-trace.patch"
MDMA_LINK_PATCH="$E/patches/mdma-linked-descriptors.patch"
MDMA_PACING_PATCH="$E/patches/mdma-request-pacing.patch"
RC_STREAM_PATCH="$E/patches/rc-command-stream.patch"
AIF_DATA_PATCH="$E/patches/fs5-aif-data.patch"
VFX_IIB_IRQ_PATCH="$E/patches/vfx-iib-irq.patch"
SPICA_ALT_PATCH="$E/patches/fs5-spica-alternate-data.patch"
PLUGIN_CPU_PATCH="$E/patches/plugin-runtime-vcpu-index.patch"
SOURCE="$R/emulators/a6000/qemu-overlay/hw/arm/sony_a6000.c"
EXPECTED=aec44ac0325e8482fc6a0d77095544448ec913e6086b3cd945f9967c67db4d10
ACTUAL="$(sha256sum "$SOURCE" | cut -d' ' -f1)"
if [ "$ACTUAL" != "$EXPECTED" ]; then
    echo "FS5 profile requires the reviewed A6000 source from bionz-x-research e888e0ba2c6518e03c553de5609eacd8c0721d2c." >&2
    echo "Unexpected sony_a6000.c SHA-256: $ACTUAL" >&2
    exit 1
fi
# A6000 setup recopies its pristine overlay, so reruns need no reverse FS5 patch.
# Undo our SD layer before the shared base setup reapplies its SD changes.
if [ -e "$A6400_QEMU_DIR/.git" ] && \
   git -C "$A6400_QEMU_DIR" apply --reverse --check "$SD_PATCH" 2>/dev/null; then
    git -C "$A6400_QEMU_DIR" apply --reverse "$SD_PATCH"
fi
bash "$R/emulators/a6000/setup-qemu.sh"
# This core fix survives overlay copies. Apply once without disturbing other
# local QEMU changes; an incompatible source revision must fail the check.
if ! git -C "$A6400_QEMU_DIR" apply --reverse --check "$PLUGIN_CPU_PATCH" 2>/dev/null; then
    git -C "$A6400_QEMU_DIR" apply --check "$PLUGIN_CPU_PATCH"
    git -C "$A6400_QEMU_DIR" apply "$PLUGIN_CPU_PATCH"
fi
if git -C "$A6400_QEMU_DIR" apply --reverse --check "$PATCH" 2>/dev/null; then
    git -C "$A6400_QEMU_DIR" apply --reverse "$PATCH"
fi
git -C "$A6400_QEMU_DIR" apply --check "$PATCH"
git -C "$A6400_QEMU_DIR" apply "$PATCH"
cp -R "$E/qemu-overlay/." "$A6400_QEMU_DIR/"
git -C "$A6400_QEMU_DIR" apply --check "$AVIF_PATCH"
git -C "$A6400_QEMU_DIR" apply "$AVIF_PATCH"
git -C "$A6400_QEMU_DIR" apply --check "$VPH_TRACE_PATCH"
git -C "$A6400_QEMU_DIR" apply "$VPH_TRACE_PATCH"
git -C "$A6400_QEMU_DIR" apply --check "$CCNR_TRACE_PATCH"
git -C "$A6400_QEMU_DIR" apply "$CCNR_TRACE_PATCH"
git -C "$A6400_QEMU_DIR" apply --check "$MDMA_LINK_PATCH"
git -C "$A6400_QEMU_DIR" apply "$MDMA_LINK_PATCH"
git -C "$A6400_QEMU_DIR" apply --check "$MDMA_PACING_PATCH"
git -C "$A6400_QEMU_DIR" apply "$MDMA_PACING_PATCH"
git -C "$A6400_QEMU_DIR" apply --check "$RC_STREAM_PATCH"
git -C "$A6400_QEMU_DIR" apply "$RC_STREAM_PATCH"

git -C "$A6400_QEMU_DIR" apply --check "$AIF_DATA_PATCH"
git -C "$A6400_QEMU_DIR" apply "$AIF_DATA_PATCH"

git -C "$A6400_QEMU_DIR" apply --check "$VFX_IIB_IRQ_PATCH"
git -C "$A6400_QEMU_DIR" apply "$VFX_IIB_IRQ_PATCH"
git -C "$A6400_QEMU_DIR" apply --check "$SPICA_ALT_PATCH"
git -C "$A6400_QEMU_DIR" apply "$SPICA_ALT_PATCH"
git -C "$A6400_QEMU_DIR" apply --check "$SD_PATCH"
git -C "$A6400_QEMU_DIR" apply "$SD_PATCH"
echo "FS5 QEMU source ready: $A6400_QEMU_DIR"
echo "Build: cd \"$A6400_QEMU_DIR/build\" && ../configure --target-list=arm-softmmu --disable-werror --disable-docs && ninja qemu-system-arm"
