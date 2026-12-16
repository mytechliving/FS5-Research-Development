#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Validate and stage local PXW-FS5 boot inputs without modifying the originals.

This checks image structure and records integrity, not Sony authenticity. It has
no camera or network interface. A manifest remains portable with its directory.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import zlib

KERNEL_ADDRESS = 0x80038000
INITRD_ADDRESS = 0x80628000
KERNEL_LIMIT = INITRD_ADDRESS - KERNEL_ADDRESS
INITRD_LIMIT = 8 * 1024 * 1024
# Shared ATAG writer accepts strlen(cmdline) + terminating NUL <= 3000.
CMDLINE_LIMIT = 2999
FILENAMES = ("kernel.bin", "initrd.img", "kemco.txt", "cmdline.txt")
SCHEMA = "sony-fs5-boot-inputs-v1"


class InputError(ValueError):
    """A supplied boot input cannot be accepted."""


def read_bounded(path: Path, limit: int) -> bytes:
    if not path.is_file():
        raise InputError(f"not a regular file: {path}")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise InputError(f"input exceeds {limit} bytes: {path}")
    if not data:
        raise InputError(f"empty input: {path}")
    return data


def validate_kernel(data: bytes) -> dict:
    if not 4096 <= len(data) <= KERNEL_LIMIT:
        raise InputError("raw kernel must fit between 0x80038000 and 0x80628000")
    # Stock FS5 raw Image starts with 'msr CPSR_c, #0xd3' (ARM SVC, IRQ/FIQ
    # masked). ELF, zImage and updater wrappers are not this boot format.
    if data[:4] != struct.pack("<I", 0xE321F0D3):
        raise InputError("kernel is not the supported raw ARM Image entry format")
    if b"Linux version " not in data or b"ARM-CXD90014\0" not in data:
        raise InputError("kernel is missing Linux / ARM-CXD90014 identification")
    return {"format": "raw-arm-image", "load_address": hex(KERNEL_ADDRESS)}


def validate_initrd(data: bytes) -> dict:
    if not 18 <= len(data) <= INITRD_LIMIT:
        raise InputError("initrd must fit the 8 MiB boot window")
    compression = "none"
    if data[:2] == b"\x1f\x8b":
        compression = "gzip"
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                unpacked = stream.read(INITRD_LIMIT + 1)
        except (OSError, EOFError, zlib.error) as exc:
            raise InputError(f"invalid gzip initrd: {exc}") from exc
        if len(unpacked) > INITRD_LIMIT:
            raise InputError("expanded initrd exceeds the 8 MiB ramdisk")
    else:
        unpacked = data
    if len(unpacked) < 2048 or unpacked[1080:1082] != b"\x53\xef":
        raise InputError("initrd is not an ext2 image (superblock magic missing)")
    blocks = struct.unpack_from("<I", unpacked, 1028)[0]
    log_block_size = struct.unpack_from("<I", unpacked, 1048)[0]
    if not blocks or log_block_size > 2:
        raise InputError("unsupported ext2 geometry")
    filesystem_bytes = blocks * (1024 << log_block_size)
    if filesystem_bytes > INITRD_LIMIT or filesystem_bytes > len(unpacked):
        raise InputError("ext2 filesystem extends beyond the supplied initrd")
    compatible, incompatible, readonly = struct.unpack_from("<III", unpacked, 1116)
    if compatible & 0x4 or incompatible & ~0x2 or readonly & ~0x7:
        raise InputError("initrd uses ext3/ext4 features unsupported by the ext2 boot profile")
    return {"format": "ext2", "compression": compression,
            "load_address": hex(INITRD_ADDRESS),
            "expanded_bytes": len(unpacked), "filesystem_bytes": filesystem_bytes}


def parse_kemco(data: bytes) -> list[str]:
    try:
        decoded = data.decode("ascii")
    except UnicodeError as exc:
        raise InputError("kemco must contain ASCII text") from exc
    if any(ord(c) < 32 and c not in "\r\n\t" for c in decoded):
        raise InputError("kemco contains control characters")
    lines = [line.strip() for line in decoded.splitlines() if line.strip()]
    if len(lines) < 3 or lines[0] != "kemco" or lines[-1] != "*":
        raise InputError("kemco must start with 'kemco' and end with '*'")
    tokens = " ".join(lines[1:-1]).split()
    if "kemco" in tokens or "*" in tokens:
        raise InputError("unexpected kemco framing inside command line")
    if not any(token.startswith("cxd90014.") for token in tokens):
        raise InputError("kemco does not identify CXD90014")
    memories = [token for token in tokens if token.startswith("mem=")]
    if memories != ["mem=1024M@0x80000000@0"]:
        raise InputError("kemco must use the FS5 1 GiB memory configuration")
    for key, value in (("initrd", "0x80628000,8M"),
                       ("root", "/dev/ram0"), ("rootfstype", "ext2")):
        values = [token for token in tokens if token.startswith(key + "=")]
        if values != [key + "=" + value]:
            raise InputError(f"kemco must specify {key}={value} exactly once")
    if len([token for token in tokens if token.startswith("console=")]) != 1:
        raise InputError("kemco must contain exactly one console setting")
    if len(" ".join(tokens).encode("ascii")) > CMDLINE_LIMIT:
        raise InputError("kemco command line is too long")
    return tokens


def make_cmdline(kemco: bytes, console: str) -> bytes:
    tokens = parse_kemco(kemco)
    if console != "stock":
        tokens = ["console=" + console if token.startswith("console=") else token
                  for token in tokens if not token.startswith("amba2.console=")]
        tokens.append("amba2.console=1")
    cmdline = " ".join(tokens).encode("ascii")
    if len(cmdline) > CMDLINE_LIMIT:
        raise InputError("debug command line is too long")
    return cmdline + b"\n"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def prepare(kernel: Path, initrd: Path, kemco: Path, output: Path,
            console: str = "ttyAM0") -> dict:
    if console not in ("ttyAM0", "ttyAM1", "stock"):
        raise InputError("unsupported console")
    if output.exists():
        raise InputError(f"output already exists; choose a new directory: {output}")
    kernel_data = read_bounded(kernel, KERNEL_LIMIT)
    initrd_data = read_bounded(initrd, INITRD_LIMIT)
    kemco_data = read_bounded(kemco, 16384)
    kernel_info = validate_kernel(kernel_data)
    initrd_info = validate_initrd(initrd_data)
    cmdline = make_cmdline(kemco_data, console)
    files = dict(zip(FILENAMES, (kernel_data, initrd_data, kemco_data, cmdline)))
    manifest = {
        "schema": SCHEMA, "machine": "sony-fs5", "console": console,
        "kernel": kernel_info, "initrd": initrd_info,
        "files": {name: {"path": name, "bytes": len(data), "sha256": digest(data)}
                  for name, data in files.items()},
        "limitations": "Structural validation and integrity only; no firmware authenticity or full camera emulation claim.",
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".fs5-inputs-", dir=output.parent))
    try:
        for name, data in files.items():
            (temporary / name).write_bytes(data)
        (temporary / "inputs.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        # Refuse an existing destination even on platforms where rename can
        # replace an empty directory. Source inputs have never been opened for write.
        if output.exists():
            raise InputError(f"output appeared while preparing inputs: {output}")
        temporary.rename(output)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    return manifest


def check(directory: Path) -> dict:
    try:
        manifest = json.loads(read_bounded(directory / "inputs.json", 65536))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise InputError(f"invalid manifest: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA:
        raise InputError("unsupported input manifest schema")
    if manifest.get("machine") != "sony-fs5":
        raise InputError("manifest is not for sony-fs5")
    console = manifest.get("console")
    if console not in ("stock", "ttyAM0", "ttyAM1"):
        raise InputError("invalid manifest console")
    records = manifest.get("files")
    if not isinstance(records, dict) or set(records) != set(FILENAMES):
        raise InputError("manifest does not list exactly the required boot files")
    loaded = {}
    limits = {"kernel.bin": KERNEL_LIMIT, "initrd.img": INITRD_LIMIT,
              "kemco.txt": 16384, "cmdline.txt": CMDLINE_LIMIT + 1}
    for name in FILENAMES:
        record = records[name]
        if not isinstance(record, dict) or record.get("path") != name:
            raise InputError(f"manifest path must be relative filename {name}")
        path = directory / name
        if path.is_symlink():
            raise InputError(f"staged input must not be a symbolic link: {name}")
        data = read_bounded(path, limits[name])
        if len(data) != record.get("bytes") or digest(data) != record.get("sha256"):
            raise InputError(f"integrity mismatch: {name}")
        loaded[name] = data
    if validate_kernel(loaded["kernel.bin"]) != manifest.get("kernel"):
        raise InputError("kernel metadata mismatch")
    if validate_initrd(loaded["initrd.img"]) != manifest.get("initrd"):
        raise InputError("initrd metadata mismatch")
    if make_cmdline(loaded["kemco.txt"], console) != loaded["cmdline.txt"]:
        raise InputError("command line does not match kemco and selected console")
    return manifest


def check_inputs(directory: Path) -> dict:
    """Public runner API: verify staged files and return their manifest."""
    return check(Path(directory))


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0].startswith("--") and argv[0] not in ("--help", "-h"):
        argv.insert(0, "prepare")
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("prepare", help="validate and stage boot inputs")
    for arg in ("kernel", "initrd", "kemco", "output"):
        create.add_argument("--" + arg, type=Path, required=True)
    create.add_argument("--console", choices=("ttyAM0", "ttyAM1", "stock"), default="ttyAM0")
    verify = commands.add_parser("check", help="verify a portable staged input directory")
    verify.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            manifest = prepare(args.kernel, args.initrd, args.kemco, args.output, args.console)
            directory = args.output
        else:
            manifest = check(args.directory)
            directory = args.directory
    except (InputError, OSError) as exc:
        parser.exit(1, f"prepare.py: {exc}\n")
    print(json.dumps({"status": "verified", "directory": str(directory),
                      "machine": manifest["machine"], "console": manifest["console"],
                      "files": {name: item["sha256"] for name, item in manifest["files"].items()}}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
