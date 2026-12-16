#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
# Runs ONLY inside the FS5 QEMU provisioning guest. The destination is virtual
# NAND; this is not a procedure for a physical camera.
export PATH=/bin
fail() { echo "FS5_NAND_PROVISION_FAILED: $*"; exec /bin/sh; }
mount -t proc proc /proc || fail proc
case " $(cat /proc/cmdline) " in
    *" fs5.provision=logical "*) ;;
    *) fail "missing explicit QEMU provisioning marker" ;;
esac
/bin/fs5copy --check || fail "provision ROM unreadable or unrecognized"
echo "FS5 virtual NAND provisioning: guest-only write, 483 MiB logical image"
insmod /kmod/devno.ko || fail devno
insmod /kmod/dmac.ko pri_mode_ch_0_3=1 pri_mode_ch_4_7=1 || fail dmac
insmod /kmod/ldec.ko || fail ldec
insmod /kmod/lld.ko || fail lld
insmod /kmod/nand.ko boot_mode=1 || fail nand
cat /proc/partitions
major_found=
while read major minor blocks name; do
    if [ "$name" = nflasha0 ]; then
        [ "$minor" = 0 ] || fail "unexpected whole-device minor"
        [ "$blocks" = 494592 ] || fail "logical NAND is not 483 MiB"
        major_found=$major
    fi
done < /proc/partitions
[ -n "$major_found" ] || fail "nflasha0 absent"
mknod /dev/nflasha b "$major_found" 0 || fail mknod
# QEMU exposes the host logical image as a read-only ROM at PA 0x40000000.
# This input is not RAM owned by the physical FS5 and requires the board's
# explicit provision= option. The helper maps this ROM because this kernel's
# read(/dev/mem) supports only physical RAM at 0x80000000 and above.
echo FS5_NAND_COPY_START
/bin/fs5copy --copy || fail copy
sync || fail sync
echo FS5_NAND_PROVISION_OK
exec /bin/sh
