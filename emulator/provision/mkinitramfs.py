#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build an FS5 QEMU provisioning initramfs from the intact stock ext2 image.

Host-only: Sony files are parsed as data, never executed on this host. Symlinks
and device nodes are encoded inside cpio, not created on Windows. The guest
script writes only the virtual NAND of an explicitly configured emulator.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
from pathlib import Path, PurePosixPath
import stat
import struct
import sys

INITRD_SHA256 = "7e440b81d0bd44f18c08bc8765820c30a6b826d3647882a69dcecdbf20db1a88"
INITRD_BYTES = 5_173_248
MODULES = ("devno", "dmac", "ldec", "lld", "nand")
APPLETS = ("sh", "mount", "insmod", "cat", "mknod", "sync")


class InputError(ValueError):
    pass


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_helper(data: bytes) -> None:
    """Require a bounded, static ARM EABI executable, not host-native code."""
    if len(data) < 52 or len(data) > 1024 * 1024 or data[:7] != b"\x7fELF\x01\x01\x01":
        raise InputError("helper must be a static 32-bit little-endian ARM ELF")
    elf_type, machine, version, entry, phoff = struct.unpack_from("<HHIII", data, 16)
    flags = struct.unpack_from("<I", data, 36)[0]
    phsize, phnum = struct.unpack_from("<HH", data, 42)
    if (elf_type, machine, version) != (2, 40, 1) or flags & 0xFF000000 != 0x05000000:
        raise InputError("helper must be an ARM EABI5 executable")
    if phsize != 32 or not phnum or phoff + phsize * phnum > len(data):
        raise InputError("helper has an invalid program-header table")
    entry_mapped = False
    for index in range(phnum):
        kind, offset, vaddr, _, filesz, memsz, permissions, _ = struct.unpack_from(
            "<8I", data, phoff + index * phsize)
        if kind in (2, 3):
            raise InputError("helper must not need an interpreter or dynamic linker")
        if kind == 1:
            if filesz > memsz or offset + filesz > len(data):
                raise InputError("helper has a truncated load segment")
            if permissions & 1 and vaddr <= entry < vaddr + filesz:
                entry_mapped = True
    if not entry_mapped:
        raise InputError("helper entry point is not in executable file data")


def check_initrd(path: Path) -> bytes:
    if not path.is_file():
        raise InputError(f"initrd is not a regular file: {path}")
    data = path.read_bytes()
    if len(data) != INITRD_BYTES or digest(data) != INITRD_SHA256:
        raise InputError("requires the reviewed, unmodified FS5 v4.03 ext2 initrd")
    if data[1080:1082] != b"\x53\xef":
        raise InputError("input is not ext2")
    return data


def cpio_entry(ino: int, name: str, mode: int, data: bytes = b"",
               device: tuple[int, int] = (0, 0)) -> bytes:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or not name or "\x00" in name:
        raise InputError(f"unsafe archive path: {name!r}")
    encoded = name.encode("ascii") + b"\x00"
    fields = (ino, mode, 0, 0, 2 if stat.S_ISDIR(mode) else 1, 0, len(data),
              0, 0, device[0], device[1], len(encoded), 0)
    header = b"070701" + b"".join(f"{value:08x}".encode("ascii") for value in fields)
    block = header + encoded
    block += b"\x00" * (-len(block) % 4)
    block += data
    return block + b"\x00" * (-len(data) % 4)


def build_archive(source_entries, guest_script: bytes, helper: bytes) -> tuple[bytes, list[dict]]:
    """Select intact ELF files and library symlinks from an ext2 iterator."""
    check_helper(helper)
    selected = {}
    required = {"bin/busybox", "lib/libc-2.11.2.so", "lib/ld-2.11.2.so",
                "lib/ld-linux.so.3", "lib/libc.so.6"}
    required.update(f"kmod/{name}.ko" for name in MODULES)
    for item in source_entries:
        name = item.path.lstrip("/")
        keep = name in required or (name.startswith("lib/") and name.count("/") == 1)
        if not keep or not (stat.S_ISREG(item.mode) or stat.S_ISLNK(item.mode)):
            continue
        if name in selected:
            raise InputError(f"duplicate source entry: {name}")
        payload = item.contents.read()
        if len(payload) != item.size:
            raise InputError(f"truncated source entry: {name}")
        if stat.S_ISLNK(item.mode):
            target = payload.decode("ascii")
            if target.startswith("/") or ".." in PurePosixPath(target).parts:
                raise InputError(f"unexpected library symlink: {name}")
        elif (name == "bin/busybox" or name.startswith("kmod/")) and payload[:4] != b"\x7fELF":
            raise InputError(f"expected ARM ELF: {name}")
        selected[name] = (item.mode, payload)
    missing = required - selected.keys()
    if missing:
        raise InputError("source initrd missing: " + ", ".join(sorted(missing)))

    entries = []
    for name in ("bin", "dev", "kmod", "lib", "proc", "sys", "tmp"):
        entries.append((name, stat.S_IFDIR | 0o755, b"", (0, 0)))
    for name, (mode, payload) in sorted(selected.items()):
        entries.append((name, mode, payload, (0, 0)))
    for applet in APPLETS:
        entries.append((f"bin/{applet}", stat.S_IFLNK | 0o777, b"busybox", (0, 0)))
    entries.extend((
        ("bin/fs5copy", stat.S_IFREG | 0o755, helper, (0, 0)),
        ("init", stat.S_IFREG | 0o755, guest_script, (0, 0)),
        ("dev/console", stat.S_IFCHR | 0o600, b"", (5, 1)),
        ("dev/mem", stat.S_IFCHR | 0o600, b"", (1, 1)),
        ("dev/null", stat.S_IFCHR | 0o666, b"", (1, 3)),
    ))
    archive = bytearray()
    inventory = []
    for ino, (name, mode, payload, device) in enumerate(entries, 1):
        archive.extend(cpio_entry(ino, name, mode, payload, device))
        inventory.append({"path": name, "mode": oct(mode), "bytes": len(payload),
                          "sha256": digest(payload), "device": list(device)})
    archive.extend(cpio_entry(0, "TRAILER!!!", 0))
    archive.extend(b"\x00" * (-len(archive) % 512))
    return bytes(archive), inventory


def generate(initrd: Path, fwtool: Path, output: Path, helper: Path) -> dict:
    initrd = initrd.resolve(strict=True)
    source = check_initrd(initrd)
    helper_data = helper.read_bytes()
    check_helper(helper_data)
    fwtool = fwtool.resolve(strict=True)
    if not (fwtool / "fwtool/archive/ext2.py").is_file():
        raise InputError("--fwtool must name the fwtool.py checkout directory")
    output = output.resolve()
    manifest_path = output.with_suffix(output.suffix + ".json")
    if output.exists() or manifest_path.exists():
        raise InputError("output or manifest already exists; choose new filenames")
    sys.path.insert(0, str(fwtool))
    ext2 = importlib.import_module("fwtool.archive.ext2")
    script = Path(__file__).with_name("init.sh").read_bytes().replace(b"\r\n", b"\n")
    with initrd.open("rb") as stream:
        archive, inventory = build_archive(ext2.readExt2(stream), script, helper_data)
    manifest = {
        "purpose": "FS5 QEMU guest-only virtual NAND provisioning",
        "source_initrd": str(initrd), "source_bytes": len(source),
        "source_sha256": digest(source), "cpio_bytes": len(archive),
        "cpio_sha256": digest(archive), "physical_camera_access": False,
        "helper_sha256": digest(helper_data), "helper_bytes": len(helper_data),
        "helper_source_sha256": digest(Path(__file__).with_name("fs5copy.c").read_bytes()),
        "logical_image_pa": "0x40000000", "logical_image_bytes": 506_462_208,
        "required_cmdline_token": "fs5.provision=logical", "entries": inventory,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as stream:
        stream.write(archive)
    with manifest_path.open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, indent=2)
        stream.write("\n")
    return manifest


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--initrd", required=True, type=Path)
    parser.add_argument("--fwtool", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--helper", required=True, type=Path,
                        help="static ARM EABI fs5copy ELF built from provision/fs5copy.c")
    args = parser.parse_args(argv)
    try:
        manifest = generate(args.initrd, args.fwtool, args.output, args.helper)
    except (InputError, OSError, ImportError) as exc:
        parser.exit(1, f"mkinitramfs: {exc}\n")
    print(f"Created {args.output}: {manifest['cpio_bytes']} bytes, SHA256 {manifest['cpio_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
