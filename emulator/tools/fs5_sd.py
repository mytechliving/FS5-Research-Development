#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Create virtual SD media as a sparse raw image."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import struct
import time


SECTOR = 512
PARTITION_START = 8192
SECTORS_PER_CLUSTER = 64
SDXC_BYTES = 64 << 30
FAT32_SIZES_GIB = (4, 8, 16, 32, 64)


def set_sparse_size(output, size: int) -> None:
    if os.name != "nt":
        output.truncate(size)
        return

    import msvcrt

    # FSCTL_SET_SPARSE marks the new file before SetEndOfFile extends it.
    # Windows Python truncate would write zeros through the expansion.
    returned = ctypes.c_ulong()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.DeviceIoControl.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p]
    handle = msvcrt.get_osfhandle(output.fileno())
    if not kernel.DeviceIoControl(handle, 0x900C4, None, 0, None, 0,
                                  ctypes.byref(returned), None):
        raise OSError(ctypes.get_last_error(), "could not mark new image sparse")
    kernel.SetFilePointerEx.argtypes = [ctypes.c_void_p, ctypes.c_longlong,
                                       ctypes.c_void_p, ctypes.c_ulong]
    kernel.SetEndOfFile.argtypes = [ctypes.c_void_p]
    if not kernel.SetFilePointerEx(handle, size, None, 0) or not kernel.SetEndOfFile(handle):
        raise OSError(ctypes.get_last_error(), "could not size new sparse image")


def create_blank_sdxc(path: Path) -> dict:
    """Create a 64 GiB card with an empty sector zero and no filesystem."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as output:
        set_sparse_size(output, SDXC_BYTES)
        os.fsync(output.fileno())
    return {"path": str(path.resolve()), "size_bytes": SDXC_BYTES,
            "format": "raw", "filesystem": None}


def create_image(path: Path, *, size_gib: int = 4, label: str = "FS5 MEDIA") -> dict:
    """Create an exclusively new image. This never reformats an existing file."""
    path = Path(path)
    if size_gib not in FAT32_SIZES_GIB:
        raise ValueError("size must be 4, 8, 16, 32, or 64 GiB")
    if not label or len(label) > 11 or any(c not in " ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in label):
        raise ValueError("label must contain 1..11 uppercase ASCII letters, digits, spaces, '_' or '-'")
    size = size_gib << 30
    total = size // SECTOR
    partition_sectors = total - PARTITION_START
    fat_sectors = 1
    while True:
        reserved = 32 + (-(32 + 2 * fat_sectors) % 8192)
        clusters = (partition_sectors - reserved - 2 * fat_sectors) // SECTORS_PER_CLUSTER
        needed = ((clusters + 2) * 4 + SECTOR - 1) // SECTOR
        if needed <= fat_sectors:
            break
        fat_sectors = needed
    if not 65525 <= clusters < 0x0FFFFFF5:
        raise ValueError("image geometry is outside FAT32 cluster limits")

    mbr = bytearray(SECTOR)
    # Saturated CHS values are conventional for an LBA-addressed partition.
    mbr[446:462] = struct.pack("<B3sB3sII", 0, b"\xfe\xff\xff", 0x0C,
                              b"\xfe\xff\xff", PARTITION_START, partition_sectors)
    mbr[510:] = b"\x55\xaa"
    boot = bytearray(SECTOR)
    boot[:11] = b"\xeb\x58\x90MSDOS5.0"
    struct.pack_into("<HBHBHHBHHHII", boot, 11, SECTOR, SECTORS_PER_CLUSTER,
                     reserved, 2, 0, 0, 0xF8, 0, 63, 255,
                     PARTITION_START, partition_sectors)
    struct.pack_into("<IHHIHH", boot, 36, fat_sectors, 0, 0, 2, 1, 6)
    volume_id = int(time.time()) & 0xFFFFFFFF
    struct.pack_into("<BBBI11s8s", boot, 64, 0x80, 0, 0x29, volume_id,
                     label.encode().ljust(11), b"FAT32   ")
    boot[510:] = b"\x55\xaa"
    info = bytearray(SECTOR)
    struct.pack_into("<I", info, 0, 0x41615252)
    struct.pack_into("<III", info, 484, 0x61417272, clusters - 1, 3)
    struct.pack_into("<I", info, 508, 0xAA550000)
    fat = struct.pack("<III", 0x0FFFFFF8, 0x0FFFFFFF, 0x0FFFFFFF)
    root = label.encode().ljust(11) + b"\x08" + bytes(20)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as output:
        set_sparse_size(output, size)

        def put(sector, data):
            output.seek(sector * SECTOR)
            output.write(data)

        put(0, mbr)
        put(PARTITION_START, boot)
        put(PARTITION_START + 1, info)
        put(PARTITION_START + 6, boot)
        put(PARTITION_START + 7, info)
        put(PARTITION_START + reserved, fat)
        put(PARTITION_START + reserved + fat_sectors, fat)
        put(PARTITION_START + reserved + 2 * fat_sectors, root)
        output.flush()
        os.fsync(output.fileno())
    return {"path": str(path.resolve()), "size_bytes": size, "format": "raw",
            "filesystem": "FAT32", "partition_start_sector": PARTITION_START,
            "partition_sectors": partition_sectors, "clusters": clusters,
            "cluster_bytes": SECTORS_PER_CLUSTER * SECTOR, "label": label}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    create = sub.add_parser("create", help="create a new image; existing paths are rejected")
    create.add_argument("path", type=Path)
    create.add_argument("--size-gib", type=int, choices=FAT32_SIZES_GIB, default=4)
    create.add_argument("--label", default="FS5 MEDIA")
    blank = sub.add_parser("create-sdxc", help="create an unformatted 64 GiB SDXC image")
    blank.add_argument("path", type=Path)
    args = parser.parse_args()
    try:
        if args.operation == "create-sdxc":
            report = create_blank_sdxc(args.path)
        else:
            report = create_image(args.path, size_gib=args.size_gib, label=args.label)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"fs5_sd: {exc}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
