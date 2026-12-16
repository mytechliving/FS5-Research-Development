# SPDX-License-Identifier: GPL-2.0-or-later
"""Validate the FS5 v4.03 application images and their cold boot placement."""
from __future__ import annotations

import hashlib
from pathlib import Path
import struct

from prepare import InputError, check_inputs, read_bounded

BACKUP_ADDRESS = 0x82EC0000
BACKUP_BYTES = 707344
LOAD_TABLE = 0x00FA0080
LOAD_ROW_BYTES = 0x90

# Exact v4.03 files and memory windows checked against the FS5 load table.
STOCK_INPUTS = {
    "kernel.bin": "cf6ab98b18e3c3f3d4581e97c68734389e5aa7507f0350ea68df5fa7b4dace11",
    "initrd.img": "7e440b81d0bd44f18c08bc8765820c30a6b826d3647882a69dcecdbf20db1a88",
    "kemco.txt": "98fc48aec53fadd0c320ed2528f2cf56a10f755bc3882889660518564d9bd025",
}
APPLICATION_IMAGES = {
    "av-cam.bin": (0x83541000, 0x84240FFF,
                   "50b9fe88e23f0622517e94f27b1a5bfb1aa83f470f47ba16f85ee97f2ac33b5f"),
    "sabin/idt_cam.bin": (0x83501000, 0x83540FFF,
                         "c65f5f63a451535e96779b04432f1fbd1e66b35deb25fc5ffe5e4f3a0d993684"),
    "sabin/sa_dfdet.bin": (0x8A800000, 0x8A82FFFF,
                          "06894a4bd98f1c1088cfb095092879becd8a20f9af9dffe72ef460d6f4778896"),
    "bonobo.bin": (0x82E55000, 0x82E85FFF,
                   "8b92b2ab4236c9dd50e54ecd9a54d2810f9ce8eedaa3382e387a1078a6cca67a"),
    "cmrbnb.bin": (0x82E86000, 0x82EA5FFF,
                   "8b92b2ab4236c9dd50e54ecd9a54d2810f9ce8eedaa3382e387a1078a6cca67a"),
}


def backup_load_windows(data: bytes) -> dict[str, tuple[int, int]]:
    if (len(data) != BACKUP_BYTES or data[0x0C:0x10] != b"BK4\0" or
            struct.unpack_from("<II", data) != (BACKUP_ADDRESS, 0xAAAAAAAA)):
        raise InputError("Backup.bin must be the FS5 v4.03 BK4 image for PA 0x82ec0000")
    subsystems, properties, data_offset, data_size, checksum = struct.unpack_from("<5I", data, 0x10)
    end = data_offset + data_size
    table = 0x100 + subsystems * 6
    actual_checksum = (sum(data[:0x20]) + sum(data[0x24:])) & 0xFFFFFFFF
    if (subsystems <= LOAD_TABLE >> 16 or table + properties * 6 > data_offset or
            end != len(data) or actual_checksum != checksum):
        raise InputError("invalid FS5 Backup.bin layout or checksum")
    count, first = struct.unpack_from("<HI", data, 0x100 + (LOAD_TABLE >> 16) * 6)
    index = LOAD_TABLE & 0xFFFF
    if index >= count or first + index >= properties:
        raise InputError("FS5 Backup.bin is missing its boot image table")
    pointer, = struct.unpack_from("<I", data, table + (first + index) * 6 + 2)
    pos = pointer & 0xFFFFFF
    if pointer >> 24 != 0xFF or pos < data_offset or pos + 2 > end:
        raise InputError("invalid FS5 boot image table pointer")
    size, = struct.unpack_from("<H", data, pos)
    if size == 0 or size % LOAD_ROW_BYTES or pos + 2 + size > end:
        raise InputError("invalid FS5 boot image table length")

    windows: dict[str, tuple[int, int]] = {}
    for row in range(pos + 2, pos + 2 + size, LOAD_ROW_BYTES):
        kind, start, last = struct.unpack_from("<III", data, row)
        name = data[row + 16:row + LOAD_ROW_BYTES].split(b"\0", 1)[0]
        name = name.decode("ascii", errors="replace").replace("\\", "/").lstrip("/")
        if kind == 3 and name in APPLICATION_IMAGES:
            if name in windows:
                raise InputError(f"duplicate FS5 boot image row: {name}")
            windows[name] = (start, last)
    return windows


def validated_backup(path: Path) -> bytes:
    data = read_bounded(path, BACKUP_BYTES)
    windows = backup_load_windows(data)
    for name, (start, end, _) in APPLICATION_IMAGES.items():
        if windows.get(name) != (start, end):
            raise InputError(f"unexpected FS5 v4.03 load window for {name}")
    return data


def prepare_application_images(inputs: Path, firmware: Path, *,
                               mode96_image: Path | None = None) -> tuple[list[tuple[Path, int]], dict[str, str]]:
    """Return the RAM load list and the original image hashes for matching NAND."""
    manifest = check_inputs(inputs)
    for name, digest in STOCK_INPUTS.items():
        if manifest["files"][name]["sha256"] != digest:
            raise InputError(f"camera startup currently requires the FS5 v4.03 {name}")
    if "init=/sbin/init" not in (inputs / "cmdline.txt").read_text(encoding="ascii").split():
        raise InputError("camera startup requires the original init=/sbin/init setting")

    # Accept fwtool's partition names directly, without copying private images
    # or depending on the directory arrangement of a previous checkout.
    if (firmware / "nflasha2_unpacked").is_dir():
        settings = firmware / "nflasha2_unpacked"
        main_boot = firmware / "nflasha3_unpacked_unpacked"
    else:
        settings = firmware / "settings"
        main_boot = firmware / "main_boot"
    backup = settings / "Backup.bin"
    backup_data = validated_backup(backup)
    images = [(backup, BACKUP_ADDRESS)]
    hashes = {"backup": hashlib.sha1(backup_data).hexdigest()}
    for name, (start, end, digest) in APPLICATION_IMAGES.items():
        path = main_boot / name
        data = read_bounded(path, end - start + 1)
        if hashlib.sha256(data).hexdigest() != digest:
            raise InputError(f"not the verified FS5 v4.03 application image: {path}")
        if name == "av-cam.bin":
            hashes["avcam"] = hashlib.sha1(data).hexdigest()
            if mode96_image is not None:
                from avcam96 import create_candidate

                try:
                    create_candidate(path, mode96_image)
                except ValueError as exc:
                    raise InputError(f"could not prepare the mode 0x96 RAM image: {exc}") from exc
                path = mode96_image
        images.append((path, start))
    return images, hashes


def preload_args(images: list[tuple[Path, int]]) -> list[str]:
    arguments = []
    for path, address in images:
        escaped = str(path.resolve()).replace(",", ",,")
        arguments.extend(("-device", f"loader,file={escaped},addr={address:#x},force-raw=on"))
    return arguments
