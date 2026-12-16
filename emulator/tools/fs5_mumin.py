#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Acquire an FS5 v4.03 MUMIN handoff from the supplied virtual NAND.

The original NAND module reconstructs its state in an isolated snapshot boot.
The state is copied unchanged; the original boot_mode=0 code relocates its own
internal header pointers when it consumes the copy at physical 0x80000000.
This is not a camera RAM importer or a replacement flash translation layer.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import socket
import struct
import subprocess
import tempfile
import time


HANDOFF_ADDRESS = 0x80000000
HANDOFF_BYTES = 0x20000
NAND_BYTES = 537935872
KERNEL_SHA256 = "cf6ab98b18e3c3f3d4581e97c68734389e5aa7507f0350ea68df5fa7b4dace11"
NAND_MODULE_SHA1 = "81e2d278136b241af83112e40f142768052ab489"
PAGE_DIRECTORY = 0x80034000
STATE_POINTER_BSS_OFFSET = 0xEC  # g_dev (0xB8) + muminmem (0x34)
STATE_SIZE_BSS_OFFSET = 0xF0
INTERNAL_POINTER_OFFSETS = (0x3C, 0x44, 0x4C, 0x54, 0x5C, 0x64, 0xA4, 0xA8, 0xAC)
READY = "FS5_MUMIN_CAPTURE_READY"
PROMPT = re.compile(r"(?m)(?:^|\n)(?:/[^\r\n]*)?[#$] ?$")


class CaptureError(RuntimeError):
    """The stock reconstruction or handoff validation failed."""


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _argument(command: list[str], name: str) -> str:
    if command.count(name) != 1:
        raise CaptureError(f"capture command requires exactly one {name}")
    try:
        return command[command.index(name) + 1]
    except IndexError as exc:
        raise CaptureError(f"missing value after {name}") from exc


def _nand_path(command: list[str]) -> Path:
    # QemuOpts escapes embedded commas by doubling them.
    machine = _argument(command, "-M")
    fields, field, index = [], [], 0
    while index < len(machine):
        if machine[index:index + 2] == ",,":
            field.append(",")
            index += 2
        elif machine[index] == ",":
            fields.append("".join(field))
            field = []
            index += 1
        else:
            field.append(machine[index])
            index += 1
    fields.append("".join(field))
    if fields[0] != "sony-fs5":
        raise CaptureError("capture requires the sony-fs5 machine")
    options = {}
    for field in fields[1:]:
        key, separator, value = field.partition("=")
        if not separator or key in options:
            raise CaptureError("invalid or duplicate machine option")
        options[key] = value
    if options.get("nand-snapshot") != "on" or options.get("nand-bootstrap") != "on":
        raise CaptureError("capture requires nand-snapshot=on,nand-bootstrap=on")
    if "nand" not in options or "provision" in options:
        raise CaptureError("capture requires existing NAND and cannot provision it")
    path = Path(options["nand"]).resolve()
    if not path.is_file() or path.stat().st_size != NAND_BYTES:
        raise CaptureError("capture NAND has the wrong backing-file size")
    return path


def validate_state(data: bytes, source_virtual: int) -> dict:
    """Validate only known v4.03 invariants; never rewrite pointer-like words."""
    if not 0xB4 <= len(data) <= HANDOFF_BYTES or len(data) % 4:
        raise CaptureError("invalid MUMIN state size")
    if struct.unpack_from("<I", data)[0] != 0x4D754D69:
        raise CaptureError("MUMIN magic is absent")
    status = struct.unpack_from("<H", data, 0xB0)[0]
    if status != 1:
        raise CaptureError(f"MUMIN is not mounted (state {status})")
    if not 0x40000000 <= source_virtual < source_virtual + len(data) <= 0x80000000:
        raise CaptureError("MUMIN source is outside the kernel direct RAM mapping")
    pointers = {f"0x{offset:x}": struct.unpack_from("<I", data, offset)[0]
                for offset in INTERNAL_POINTER_OFFSETS}
    for offset, pointer in pointers.items():
        if not source_virtual <= pointer < source_virtual + len(data):
            raise CaptureError(f"MUMIN internal pointer at {offset} is out of bounds")
    return {"bytes": len(data), "magic": "0x4d754d69", "status": status,
            "source_virtual": hex(source_virtual),
            "internal_pointer_offsets": {key: value - source_virtual
                                         for key, value in pointers.items()}}


class _QMP:
    def __init__(self, path: Path, scratch: Path):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(5)
        self.sock.connect(str(path))
        self.stream = self.sock.makefile("rwb", buffering=0)
        self.scratch = scratch
        self.sequence = 0
        if "QMP" not in self._read():
            raise CaptureError("QMP greeting is missing")
        self.execute("qmp_capabilities")

    def close(self):
        self.stream.close()
        self.sock.close()

    def _read(self):
        line = self.stream.readline()
        if not line:
            raise CaptureError("QMP closed during capture")
        return json.loads(line)

    def execute(self, name, **arguments):
        self.sequence += 1
        ident = self.sequence
        self.stream.write(json.dumps({"execute": name, "arguments": arguments,
                                      "id": ident}).encode() + b"\n")
        while True:
            response = self._read()
            if response.get("id") == ident:
                if "error" in response:
                    raise CaptureError(f"QMP {name}: {response['error']}")
                return response["return"]

    def physical(self, address: int, size: int) -> bytes:
        if not 0x80000000 <= address < address + size <= 0xC0000000:
            raise CaptureError("memory read lies outside FS5 RAM")
        dump = self.scratch / "memory.bin"
        self.execute("pmemsave", val=address, size=size, filename=str(dump))
        data = dump.read_bytes()
        dump.unlink()
        if len(data) != size:
            raise CaptureError("QMP returned a truncated memory dump")
        return data

    def translate(self, virtual: int, directory: bytes) -> int:
        first = struct.unpack_from("<I", directory, (virtual >> 20) * 4)[0]
        if first & 3 == 2:
            if first & (1 << 18):  # ARM short-descriptor 16 MiB supersection
                return (first & 0xFF000000) | (virtual & 0xFFFFFF)
            return (first & 0xFFF00000) | (virtual & 0xFFFFF)
        if first & 3 == 1:
            address = (first & 0xFFFFFC00) + ((virtual >> 12) & 0xFF) * 4
            second = struct.unpack("<I", self.physical(address, 4))[0]
            if second & 2:
                return (second & 0xFFFFF000) | (virtual & 0xFFF)
            if second & 3 == 1:
                return (second & 0xFFFF0000) | (virtual & 0xFFFF)
        raise CaptureError(f"unmapped guest virtual address {virtual:#x}")

    def virtual(self, address: int, size: int, directory: bytes) -> bytes:
        chunks = []
        while size:
            length = min(size, 4096 - (address & 4095))
            chunks.append(self.physical(self.translate(address, directory), length))
            address += length
            size -= length
        return b"".join(chunks)


def _guest_script(expected_backup_sha1, expected_avcam_sha1, export_backup=False) -> bytes:
    steps = ["mount -t proc proc /proc", "mount -t sysfs sysfs /sys",
             "/bin/busybox sha1sum /kmod/nand.ko",
             "insmod /kmod/devno.ko",
             "insmod /kmod/dmac.ko pri_mode_ch_0_3=1 pri_mode_ch_4_7=1",
             "insmod /kmod/ldec.ko", "insmod /kmod/lld.ko",
             "insmod /kmod/nand.ko boot_mode=1"]
    if expected_backup_sha1 or export_backup:
        steps += ["mount -t vfat -o ro /dev/nflasha2 /setting",
                  "/bin/busybox sha1sum /setting/Backup.bin"]
    if export_backup:
        from fs5_camera import BACKUP_ADDRESS, BACKUP_BYTES

        # The diagnostic boots without backup.ko. This is the v4.03
        # reserved Backup RAM window, which the application boot would use.
        steps += [f'[ "$(/bin/busybox wc -c < /setting/Backup.bin)" -eq {BACKUP_BYTES} ]',
                  "/bin/busybox dd if=/setting/Backup.bin of=/dev/mem bs=4096 "
                  f"seek={BACKUP_ADDRESS // 4096}"]
    if expected_avcam_sha1:
        steps += ["mount -t vfat -o ro /dev/dnflasha3 /system",
                  "/bin/busybox sha1sum /system/av-cam.bin"]
    steps += ["cat /proc/mounts", "echo FS5_MUMIN_BSS_BEGIN",
              "cat /sys/module/nand/sections/.bss", "echo FS5_MUMIN_BSS_END",
              "sync", f"echo {READY}"]
    return (" && ".join(steps) + " || echo FS5_MUMIN_CAPTURE_FAILED\n").encode("ascii")


def capture_mumin(command: list[str], output: Path, *, timeout: float = 60,
                  expected_backup_sha1: str | None = None,
                  expected_avcam_sha1: str | None = None,
                  backup_output: Path | None = None) -> Path:
    """Create a new 128 KiB handoff, plus .json metadata and .serial.log.

    ``command`` must be a fresh run.build_command(shell=True, nand=...) command
    without another QMP endpoint. Only the child process created here is stopped.
    The adjacent metadata pairs the captured bytes with the NAND SHA-256 and
    records optional read-only filesystem comparisons for external preloads.
    A persistent profile can export its current size-checked Backup image.
    """
    if os.name != "posix" or not 0 < timeout <= 600:
        raise CaptureError("capture requires Linux and a timeout in (0, 600] seconds")
    command = list(command)
    nand = _nand_path(command)
    if "-qmp" in command or "init=/bin/sh" not in _argument(command, "-append").split():
        raise CaptureError("capture requires a diagnostic shell and its own QMP endpoint")
    kernel = Path(_argument(command, "-kernel"))
    if sha256_file(kernel) != KERNEL_SHA256:
        raise CaptureError("MUMIN offsets are verified only for the stock FS5 v4.03 kernel")
    expected = {"/kmod/nand.ko": NAND_MODULE_SHA1}
    for filename, value in (("/setting/Backup.bin", expected_backup_sha1),
                            ("/system/av-cam.bin", expected_avcam_sha1)):
        if value is not None:
            if not re.fullmatch(r"[0-9a-fA-F]{40}", value):
                raise CaptureError(f"invalid expected SHA-1 for {filename}")
            expected[filename] = value.lower()
    output = Path(output).resolve()
    metadata = output.with_name(output.name + ".json")
    serial_path = output.with_name(output.name + ".serial.log")
    artifacts = (output, metadata, serial_path)
    if backup_output is not None:
        backup_output = Path(backup_output).resolve()
        if backup_output in artifacts:
            raise CaptureError("Backup output must be separate from capture artifacts")
        artifacts += (backup_output,)
    if any(path.exists() for path in artifacts):
        raise CaptureError("capture output or adjacent evidence file already exists")
    output.parent.mkdir(parents=True, exist_ok=True)
    before = sha256_file(nand)
    report = {"schema": "sony-fs5-mumin-v1", "passed": False,
              "nand": {"path": str(nand), "bytes": NAND_BYTES, "sha256": before},
              "destination_physical": hex(HANDOFF_ADDRESS),
              "kernel_sha256": KERNEL_SHA256, "expected_file_sha1": expected}
    started = time.monotonic()
    process = None
    data = bytearray()
    handoff = None
    backup = None
    failure = None
    with tempfile.TemporaryDirectory(prefix="fs5-mumin-") as temporary:
        scratch = Path(temporary)
        command += ["-qmp", f"unix:{scratch / 'qmp'},server=on,wait=off"]
        try:
            with serial_path.open("xb") as serial:
                process = subprocess.Popen(command, stdin=subprocess.PIPE,
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                           bufsize=0, start_new_session=True)
                try:
                    sent = False
                    with selectors.DefaultSelector() as selector:
                        selector.register(process.stdout, selectors.EVENT_READ)
                        while time.monotonic() - started < timeout:
                            if not selector.select(0.1):
                                if process.poll() is not None:
                                    break
                                continue
                            chunk = os.read(process.stdout.fileno(), 65536)
                            if not chunk:
                                break
                            data.extend(chunk)
                            serial.write(chunk)
                            serial.flush()
                            text = data.decode(errors="replace").replace("\r", "")
                            if not sent and PROMPT.search(text):
                                process.stdin.write(_guest_script(expected_backup_sha1, expected_avcam_sha1,
                                                                  export_backup=backup_output is not None))
                                sent = True
                            if any(marker in text for marker in
                                   ("Kernel panic", "Internal error: Oops:", "Entering exception monitor.")):
                                raise CaptureError("stock reconstruction encountered a kernel exception")
                            if "FS5_MUMIN_CAPTURE_FAILED" in text.splitlines():
                                raise CaptureError("stock reconstruction command failed")
                            if READY in text.splitlines():
                                break
                    text = data.decode(errors="replace").replace("\r", "")
                    if READY not in text.splitlines():
                        raise CaptureError("stock NAND reconstruction did not finish before timeout/exit")
                    observed = {name: value.lower() for value, name in re.findall(
                        r"(?m)^([0-9a-fA-F]{40})  (/\S+)$", text)}
                    if any(observed.get(name) != value for name, value in expected.items()):
                        raise CaptureError("stock module or NAND-resident preload hash mismatch")
                    match = re.search(r"(?m)^FS5_MUMIN_BSS_BEGIN\n(0x[0-9a-fA-F]+)\nFS5_MUMIN_BSS_END$", text)
                    if not match:
                        raise CaptureError("stock nand.ko BSS address is unavailable")
                    bss = int(match[1], 16)
                    if not 0x3F000000 <= bss < 0x40000000:
                        raise CaptureError("nand.ko BSS is outside the FS5 module mapping")
                    qmp = _QMP(scratch / "qmp", scratch)
                    try:
                        qmp.execute("stop")
                        directory = qmp.physical(PAGE_DIRECTORY, 0x4000)
                        boot_mode = struct.unpack("<I", qmp.virtual(bss, 4, directory))[0]
                        mounted = struct.unpack("<I", qmp.virtual(bss + 0xB8, 4, directory))[0]
                        if boot_mode != 1 or mounted != 1:
                            raise CaptureError("stock module did not reconstruct a mounted MUMIN state")
                        pointer, size = struct.unpack("<II", qmp.virtual(
                            bss + STATE_POINTER_BSS_OFFSET, 8, directory))
                        if not 0xB4 <= size <= HANDOFF_BYTES:
                            raise CaptureError(f"invalid driver-reported MUMIN size {size}")
                        state = qmp.virtual(pointer, size, directory)
                        report["state"] = validate_state(state, pointer)
                        report["state"]["source_physical"] = hex(qmp.translate(pointer, directory))
                        report["nand_bss_virtual"] = hex(bss)
                        report["stock_boot_mode"] = boot_mode
                        report["observed_file_sha1"] = observed
                        handoff = state.ljust(HANDOFF_BYTES, b"\0")
                        if backup_output is not None:
                            from fs5_camera import BACKUP_ADDRESS, BACKUP_BYTES

                            backup = qmp.physical(BACKUP_ADDRESS, BACKUP_BYTES)
                            backup_hash = hashlib.sha1(backup).hexdigest()
                            if backup_hash != observed.get("/setting/Backup.bin"):
                                raise CaptureError("Backup RAM export does not match the saved NAND file")
                            report["exported_backup_sha1"] = backup_hash
                    finally:
                        qmp.close()
                finally:
                    if process.poll() is None:
                        process.terminate()
                    try:
                        tail, _ = process.communicate(timeout=4)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        tail, _ = process.communicate(timeout=4)
                    serial.write(tail)
        except (OSError, ValueError, CaptureError, subprocess.SubprocessError) as exc:
            failure = exc
    after = sha256_file(nand)
    report.update({"nand_sha256_after": after, "nand_unchanged": before == after,
                   "elapsed_seconds": round(time.monotonic() - started, 3),
                   "qemu_returncode": process.returncode if process else None,
                   "owned_process_stopped": process is None or process.poll() is not None})
    if before != after:
        failure = CaptureError("NAND backing changed during snapshot capture")
    if failure is None and handoff is not None:
        if backup_output is not None:
            with backup_output.open("xb") as stream:
                stream.write(backup)
        with output.open("xb") as stream:
            stream.write(handoff)
        report.update({"passed": True, "handoff_bytes": len(handoff),
                       "handoff_sha256": hashlib.sha256(handoff).hexdigest()})
    else:
        failure = failure or CaptureError("no MUMIN handoff was captured")
        report["error"] = str(failure)
    with metadata.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    if failure is not None:
        raise CaptureError(f"{failure}; evidence: {metadata}") from failure
    return output


def loader_arguments(handoff: Path, nand: Path) -> list[str]:
    """Verify the captured NAND pairing before loading the unchanged handoff."""
    handoff, nand = Path(handoff).resolve(), Path(nand).resolve()
    report = json.loads(handoff.with_name(handoff.name + ".json").read_text(encoding="utf-8"))
    if (report.get("schema") != "sony-fs5-mumin-v1" or not report.get("passed")
            or handoff.stat().st_size != HANDOFF_BYTES
            or sha256_file(handoff) != report.get("handoff_sha256")
            or nand.stat().st_size != NAND_BYTES
            or sha256_file(nand) != report.get("nand", {}).get("sha256")):
        raise CaptureError("handoff or paired NAND no longer matches its capture metadata")
    path = str(handoff).replace(",", ",,")
    return ["-device", f"loader,file={path},addr={HANDOFF_ADDRESS:#x},force-raw=on"]
