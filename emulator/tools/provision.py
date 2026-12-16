#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Provision a new local QEMU NAND backing file from a saved FS5 logical image.

No camera interface is used. QEMU's FS5 guest copies the read-only logical
image into a new virtual NAND. Failure preserves a distinct incomplete file.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import selectors
import shutil
import signal
import stat
import struct
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("fs5_prepare_inputs", Path(__file__).with_name("prepare.py"))
prepare = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(prepare)
InputError = prepare.InputError
LOGICAL_BYTES = 483 * 1024 * 1024
NAND_BYTES = (512 + 1) * 1024 * 1024 + 16 * 1024
TOKEN = "fs5.provision=logical"
MARKER = "FS5_NAND_PROVISION_OK"
FAILURE = "FS5_NAND_PROVISION_FAILED:"


def lexists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def sha256_file(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def file_identity(path: Path) -> tuple:
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def check_dump(path: Path) -> dict:
    if not path.is_file() or path.stat().st_size != LOGICAL_BYTES:
        raise InputError("logical dump must be a regular file of exactly 483 MiB")
    before = file_identity(path)
    with path.open("rb") as stream:
        if stream.read(8) != b"82461.00":
            raise InputError("logical dump lacks the Sony SDM 1.00 header")
    digest = sha256_file(path)
    if file_identity(path) != before:
        raise InputError("logical dump changed while it was being hashed")
    return {"path": str(path.resolve()), "bytes": LOGICAL_BYTES,
            "sha256": digest, "identity": before}


def read_cpio(data: bytes) -> dict:
    """Parse newc metadata without extracting links or device nodes on the host."""
    offset = 0
    entries = {}
    while offset + 110 <= len(data):
        header = data[offset:offset + 110]
        if header[:6] != b"070701":
            raise InputError("initramfs must be an uncompressed newc archive")
        try:
            values = [int(header[i:i + 8], 16) for i in range(6, 110, 8)]
        except ValueError as exc:
            raise InputError("invalid cpio header") from exc
        size, name_size = values[6], values[11]
        name_at = offset + 110
        name_end = name_at + name_size
        if not 1 <= name_size <= 4096 or name_end > len(data):
            raise InputError("invalid cpio filename size")
        name_data = data[name_at:name_end]
        if name_data[-1:] != b"\0" or b"\0" in name_data[:-1]:
            raise InputError("invalid cpio filename terminator")
        try:
            name = name_data[:-1].decode("ascii")
        except UnicodeError as exc:
            raise InputError("non-ASCII cpio path") from exc
        payload_at = (name_end + 3) & ~3
        end = payload_at + size
        if end > len(data):
            raise InputError("truncated cpio payload")
        payload = data[payload_at:end]
        next_offset = (end + 3) & ~3
        if name == "TRAILER!!!":
            if size or any(data[next_offset:]) or len(data) % 512:
                raise InputError("invalid cpio trailer or trailing content")
            return entries
        pure = PurePosixPath(name)
        if (not name or pure.is_absolute() or ".." in pure.parts
                or str(pure) != name or name in entries):
            raise InputError("unsafe or duplicate cpio path")
        entries[name] = {"path": name, "mode": oct(values[1]), "bytes": size,
                         "sha256": prepare.digest(payload), "device": [values[9], values[10]],
                         "payload": payload}
        offset = next_offset
    raise InputError("cpio trailer missing")


def check_initramfs(path: Path, inputs: dict) -> dict:
    archive = prepare.read_bounded(path, prepare.INITRD_LIMIT)
    manifest_path = path.with_suffix(path.suffix + ".json")
    try:
        manifest = json.loads(prepare.read_bounded(manifest_path, 1024 * 1024))
    except (ValueError, UnicodeError) as exc:
        raise InputError("invalid initramfs manifest") from exc
    if not isinstance(manifest, dict):
        raise InputError("initramfs manifest must be an object")
    if manifest.get("cpio_bytes") != len(archive) or manifest.get("cpio_sha256") != prepare.digest(archive):
        raise InputError("initramfs hash or size does not match its manifest")
    source = inputs["files"]["initrd.img"]
    if manifest.get("source_sha256") != source["sha256"] or manifest.get("source_bytes") != source["bytes"]:
        raise InputError("initramfs was generated from different FS5 inputs")
    if (manifest.get("physical_camera_access") is not False
            or manifest.get("required_cmdline_token") != TOKEN
            or manifest.get("logical_image_pa") != "0x40000000"
            or manifest.get("logical_image_bytes") != LOGICAL_BYTES):
        raise InputError("initramfs manifest lacks the expected virtual NAND contract")
    entries = read_cpio(archive)
    inventory = manifest.get("entries")
    if not isinstance(inventory, list) or len(inventory) != len(entries):
        raise InputError("initramfs inventory mismatch")
    expected = []
    for entry in entries.values():
        expected.append({key: value for key, value in entry.items() if key != "payload"})
    if expected != inventory:
        raise InputError("initramfs archive entries do not match the manifest")
    helper = entries.get("bin/fs5copy")
    if (not helper or not stat.S_ISREG(int(helper["mode"], 8))
            or not int(helper["mode"], 8) & 0o111
            or manifest.get("helper_sha256") != helper["sha256"]
            or manifest.get("helper_bytes") != helper["bytes"]):
        raise InputError("initramfs lacks the recorded fs5copy helper")
    payload = helper["payload"]
    if (len(payload) < 52 or payload[:7] != b"\x7fELF\x01\x01\x01"
            or struct.unpack_from("<HH", payload, 16) != (2, 40)):
        raise InputError("fs5copy helper must be an ARM32 little-endian executable")
    phoff = struct.unpack_from("<I", payload, 28)[0]
    phsize, phnum = struct.unpack_from("<HH", payload, 42)
    if phsize != 32 or not phnum or phoff + phsize * phnum > len(payload):
        raise InputError("fs5copy helper has invalid ELF program headers")
    if any(struct.unpack_from("<I", payload, phoff + phsize * i)[0] in (2, 3) for i in range(phnum)):
        raise InputError("fs5copy helper must be statically linked")
    guest = entries.get("init")
    source_script = (ROOT / "provision" / "init.sh").read_bytes().replace(b"\r\n", b"\n")
    if (not guest or not stat.S_ISREG(int(guest["mode"], 8))
            or not int(guest["mode"], 8) & 0o111 or guest["payload"] != source_script):
        raise InputError("initramfs guest script is stale; regenerate it with provision/mkinitramfs.py")
    for marker in (TOKEN.encode(), MARKER.encode(), FAILURE.encode()):
        if marker not in guest["payload"]:
            raise InputError("current provisioning guest script lacks required guards or markers")
    return {"path": str(path.resolve()), "bytes": len(archive),
            "sha256": prepare.digest(archive), "guest_script_sha256": guest["sha256"]}


def provisioning_cmdline(original: str) -> str:
    prefixes = ("init=", "console=", "amba2.console=", "fs5.provision=", "fs5.provlen=",
                "pcie.pwron=", "pcie.enable=")
    tokens = [token for token in original.split() if not token.startswith(prefixes)]
    # Provisioning exposes a read-only ROM at 0x40000000, which overlaps
    # Beaune BAR0. No PCIe endpoint is modeled; enumeration must be disabled.
    tokens += ["init=/init", "console=ttyAM0", "amba2.console=1", "pcie.pwron=N", "pcie.enable=N"]
    line = " ".join(tokens)
    # The board appends these tokens after parsing -M provision=. Reserve
    # their actual length here instead of accepting an oversized ATAG later.
    appended = f" {TOKEN} fs5.provlen=0x{LOGICAL_BYTES:x}"
    if len((line + appended).encode("ascii")) > prepare.CMDLINE_LIMIT:
        raise InputError("provisioning command line exceeds the ATAG limit")
    return line


def qemu_value(path: Path) -> str:
    # QemuOpts escapes commas inside a property value with a doubled comma.
    return str(path.resolve()).replace(",", ",,")


def build_command(qemu: str, inputs: Path, initramfs: Path, dump: Path, partial: Path) -> list[str]:
    cmdline = provisioning_cmdline((inputs / "cmdline.txt").read_text(encoding="ascii"))
    machine = (f"sony-fs5,nand={qemu_value(partial)},nand-bootstrap=on,"
               f"nand-snapshot=off,provision={qemu_value(dump)}")
    return [qemu, "-M", machine, "-m", "1G", "-kernel", str((inputs / "kernel.bin").resolve()),
            "-initrd", str(initramfs.resolve()), "-append", cmdline,
            "-display", "none", "-monitor", "none", "-serial", "stdio",
            "-nic", "none", "-icount", "shift=0,sleep=on", "-no-reboot"]


def classify(text: str) -> dict:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    byte_counts = [line.partition("=")[2] for line in lines if line.startswith("FS5_NAND_COPY_BYTES=")]
    verify_counts = [line.partition("=")[2] for line in lines if line.startswith("FS5_NAND_VERIFY_BYTES=")]
    return {
        "linux_boot_banner": any(re.match(r"(?:\[\s*\d+(?:\.\d+)?\]\s*)?Linux version \S+", line) for line in lines),
        "rom_header_checked": "FS5_PROVISION_ROM_OK" in lines,
        "copy_started": "FS5_NAND_COPY_START" in lines,
        "full_copy_bytes": byte_counts == [str(LOGICAL_BYTES)],
        "full_readback_verified": verify_counts == [str(LOGICAL_BYTES)],
        "provision_marker": MARKER in lines,
        "guest_failure": any(line.startswith(FAILURE) for line in lines),
        "kernel_panic": any("Kernel panic" in line for line in lines),
        "kernel_exception": any("Internal error: Oops:" in line or "Entering exception monitor." in line for line in lines),
    }


def completed(milestones: dict) -> bool:
    return (all(milestones[key] for key in ("linux_boot_banner", "rom_header_checked", "copy_started", "full_copy_bytes", "full_readback_verified", "provision_marker"))
            and not milestones["guest_failure"] and not milestones["kernel_panic"]
            and not milestones["kernel_exception"])


def run_guest(command: list[str], logs: Path, timeout: float) -> dict:
    if os.name != "posix":
        raise InputError("provisioning requires Linux/WSL")
    if not 0 < timeout <= 900:
        raise InputError("timeout must be greater than zero and at most 900 seconds")
    if lexists(logs):
        raise InputError("logs directory already exists")
    logs.mkdir(parents=True)
    started = time.monotonic()
    captured = bytearray()
    process = None
    reason = "launch_error"
    error = None
    with (logs / "serial.log").open("xb") as stream:
        try:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       bufsize=0, start_new_session=True)
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                reason = "timeout"
                while time.monotonic() - started < timeout:
                    events = selector.select(min(0.2, max(0, timeout - (time.monotonic() - started))))
                    eof = False
                    for key, _ in events:
                        block = os.read(key.fileobj.fileno(), 65536)
                        if not block:
                            eof = True
                            break
                        captured.extend(block)
                        stream.write(block)
                        stream.flush()
                    milestones = classify(captured.decode("utf-8", errors="replace"))
                    if completed(milestones):
                        reason = "guest_copy_complete"
                        break
                    if milestones["guest_failure"] or milestones["kernel_panic"] or milestones["kernel_exception"]:
                        reason = "guest_failure"
                        break
                    if eof:
                        reason = "qemu_exited"
                        break
        except OSError as exc:
            error = str(exc)
        finally:
            if process is not None:
                if process.poll() is None:
                    process.terminate()
                try:
                    tail, _ = process.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    # Kill the owned process group too: descendants retaining
                    # stdout must not keep communicate() waiting indefinitely.
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    try:
                        tail, _ = process.communicate(timeout=5)
                    except subprocess.TimeoutExpired as exc:
                        tail = exc.output or b""
                        error = "QEMU output pipe did not close after SIGKILL"
                        reason = "cleanup_timeout"
                        process.stdout.close()
                        try:
                            process.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            error += f"; process {process.pid} has not exited"
                if tail:
                    captured.extend(tail)
                    stream.write(tail)
    milestones = classify(captured.decode("utf-8", errors="replace"))
    # A forced kill is insufficient for publishing a persistent backing file:
    # QEMU may not have completed backend teardown despite the guest marker.
    normal_stop = process is not None and process.returncode in (0, -signal.SIGTERM)
    if reason == "guest_copy_complete" and not normal_stop:
        reason = "qemu_forced_kill" if process and process.returncode == -signal.SIGKILL else "qemu_failed_after_copy"
    result = {"passed": reason == "guest_copy_complete" and completed(milestones) and normal_stop,
              "reason": reason, "milestones": milestones,
              "elapsed_seconds": round(time.monotonic() - started, 3), "timeout_seconds": timeout,
              "qemu_returncode": process.returncode if process else None,
              "qemu_pid": process.pid if process else None,
              "cleanup_complete": process is None or process.poll() is not None}
    if error:
        result["error"] = error
    return result


def publish(partial: Path, output: Path) -> dict:
    if partial.is_symlink() or not partial.is_file() or partial.stat().st_size != NAND_BYTES:
        raise InputError(f"virtual NAND output must be exactly {NAND_BYTES} bytes")
    if lexists(output):
        raise InputError("destination appeared during provisioning; it was not overwritten")
    digest = sha256_file(partial)
    # This is the newly generated output, never the source dump. A writable
    # descriptor also lets Windows flush the file in host-only unit checks.
    with partial.open("r+b") as stream:
        os.fsync(stream.fileno())
    # Both paths are on the output filesystem. link() atomically fails if
    # output already exists; rename() could silently replace it on Linux.
    os.link(partial, output)
    partial.unlink()
    return {"path": str(output.resolve()), "bytes": NAND_BYTES, "sha256": digest}


def provision(qemu: str, inputs: Path, dump: Path, initramfs: Path,
              output: Path, logs: Path, timeout: float = 180) -> dict:
    if os.name != "posix":
        raise InputError("provisioning requires Linux/WSL")
    if not 0 < timeout <= 900:
        raise InputError("timeout must be greater than zero and at most 900 seconds")
    if lexists(output) or lexists(logs):
        raise InputError("output NAND and logs directory must not already exist")
    inputs = inputs.resolve(strict=True)
    input_manifest = prepare.check_inputs(inputs)
    archive_info = check_initramfs(initramfs, input_manifest)
    provisioning_cmdline((inputs / "cmdline.txt").read_text(encoding="ascii"))
    dump_info = check_dump(dump)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{output.name}.incomplete-", dir=output.parent))
    partial = temporary / "nand.incomplete"
    command = build_command(qemu, inputs, initramfs, dump, partial)
    if file_identity(dump) != dump_info["identity"]:
        temporary.rmdir()
        raise InputError("logical dump changed before QEMU launch")
    result = run_guest(command, logs, timeout)
    result.update({"schema": "sony-fs5-virtual-nand-provision-v1", "command": command,
                   "logical_dump": {k: v for k, v in dump_info.items() if k != "identity"},
                   "initramfs": archive_info, "kernel": input_manifest["files"]["kernel.bin"],
                   "requested_output": str(output.resolve()), "transcript": "serial.log",
                   "physical_camera_access": False,
                   "configuration_limitations": ["PCIe power and enumeration disabled (pcie.pwron=N, pcie.enable=N). Beaune PCIe endpoint is not modeled; provisioning ROM at 0x40000000 overlaps its BAR0 window."],
                   "scope": "Checks virtual NAND copy and complete byte-identical guest readback. Camera UI, PCIe, encoder and recording require separate verification."})
    try:
        source_after = check_dump(dump)
        result["logical_dump_sha256_after"] = source_after["sha256"]
        unchanged = (source_after["sha256"] == dump_info["sha256"]
                     and source_after["identity"] == dump_info["identity"])
    except (InputError, OSError) as exc:
        unchanged = False
        result["source_verification_error"] = str(exc)
    result["logical_dump_unchanged"] = unchanged
    if not unchanged:
        result["passed"] = False
        result["reason"] = "logical_source_changed"
    if result["passed"]:
        try:
            result["output"] = publish(partial, output)
            temporary.rmdir()
        except (InputError, OSError) as exc:
            result["passed"] = False
            result["reason"] = "output_validation_failed"
            result["error"] = str(exc)
    if not result["passed"]:
        result["incomplete_output"] = str(partial.resolve()) if partial.exists() else None
    (logs / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dump", type=Path, required=True)
    parser.add_argument("--initramfs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="new virtual NAND file")
    parser.add_argument("--inputs", type=Path, default=ROOT / "state" / "v403")
    parser.add_argument("--logs", type=Path, help="new transcript/result directory")
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--qemu", default=os.environ.get("FS5_QEMU", "~/sony-fs5-qemu-11.1.3/build/qemu-system-arm"))
    args = parser.parse_args(argv)
    qemu = os.path.expanduser(args.qemu)
    if not Path(qemu).is_file():
        qemu = shutil.which(qemu)
    if not qemu:
        parser.error("QEMU binary not found; build it or set FS5_QEMU")
    logs = args.logs or ROOT / "logs" / datetime.now(timezone.utc).strftime("provision-%Y%m%dT%H%M%S%fZ")
    try:
        result = provision(qemu, args.inputs, args.dump, args.initramfs, args.output, logs, args.timeout)
    except (InputError, OSError) as exc:
        parser.exit(1, f"provision.py: {exc}\n")
    print(json.dumps({"passed": result["passed"], "reason": result["reason"], "logs": str(logs),
                      "output": result.get("output"), "incomplete_output": result.get("incomplete_output")}, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
