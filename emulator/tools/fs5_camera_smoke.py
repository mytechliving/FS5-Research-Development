#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Observe stock FS5 startup and capture its panel without guest commands."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import selectors
import signal
import socket
import subprocess
import tempfile
import time

try:
    from prepare import InputError
except ModuleNotFoundError:
    import importlib.util
    _spec = importlib.util.spec_from_file_location(
        "fs5_prepare", Path(__file__).with_name("prepare.py"))
    _prepare = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_prepare)
    InputError = _prepare.InputError

POSTBOOT_SECONDS = 20.0
TIMESTAMP = re.compile(r"^\[\s*\d+(?:\.\d+)?\]\s*")


def classify_transcript(text: str) -> dict:
    """Recognize observed kernel/application milestones, including late faults."""
    lines = [TIMESTAMP.sub("", line).strip()
             for line in text.replace("\r", "").splitlines()]
    partitions = set()
    for line in lines:
        if line.startswith("nflasha0:"):
            partitions.update(int(value) for value in re.findall(r"\bp(\d+)", line))
    pre_start = next((i for i, line in enumerate(lines)
                      if line.startswith("start entry_pre(")), None)
    pre_end = next((i for i, line in enumerate(lines)
                    if line == "end entry_pre"), None)
    main_start = next((i for i, line in enumerate(lines)
                       if line.startswith("start entry_main(")), None)
    main_end = next((i for i, line in enumerate(lines)
                     if line == "end entry_main"), None)
    pre_returned = pre_start is not None and pre_end is not None and pre_start < pre_end
    main_returned = (pre_returned and main_start is not None and main_end is not None
                     and pre_end < main_start < main_end)
    handoff_errors = [line for line in lines if
                      "Register devctrl info failed" in line or
                      "backup_init() error" in line or
                      ("mount_partition" in line and "failed" in line and
                       any(f" -> /{name} " in line for name in ("usr", "system", "setting")))]
    return {
        "linux_boot_banner": any(line.startswith("Linux version ") for line in lines),
        "nand_partitions_registered": {2, 3, 15}.issubset(partitions),
        "nand_partition_numbers": sorted(partitions),
        "liro_recognized": any(line.startswith("LIRO (liro)") for line in lines),
        "liro_entry_pre_returned": pre_returned,
        "liro_entry_main_returned": main_returned,
        "kernel_panic": "Kernel panic" in text,
        "kernel_exception": any(value in text for value in (
            "Internal error: Oops:", "Entering exception monitor.", "Exception>")),
        "handoff_errors": handoff_errors,
        "beaune_result_published": "sony-fs5 Beaune: native peer result 1 published" in text,
        "beaune_result_consumed": "sony-fs5 Beaune: native peer result 1 consumed by ARM" in text,
        "beaune_command_captured": "sony-fs5 Beaune: ARM command 1 captured for native peer" in text,
    }


def handoff_succeeded(milestones: dict) -> bool:
    return all(milestones[name] for name in (
        "linux_boot_banner", "nand_partitions_registered", "liro_recognized",
        "liro_entry_pre_returned", "liro_entry_main_returned")) and not (
            milestones["kernel_panic"] or milestones["kernel_exception"] or
            milestones["handoff_errors"])


def inspect_panel(path: Path) -> dict:
    """Inspect QEMU's P6 screendump; nonblack pixels alone do not prove a UI."""
    if path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("panel screendump exceeds 64 MiB")
    data = path.read_bytes()
    header = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255(?:\r\n|[ \t\r\n])", data)
    if header is None:
        raise ValueError("panel screendump is not an 8-bit P6 image")
    width, height = map(int, header.groups())
    pixels = data[header.end():]
    if not (0 < width <= 8192 and 0 < height <= 8192) or len(pixels) != width * height * 3:
        raise ValueError("panel screendump dimensions or pixel length are invalid")
    nonblack = sum(bool(r | g | b) for r, g, b in zip(pixels[0::3], pixels[1::3], pixels[2::3]))
    return {"captured": True, "file": path.name, "width": width, "height": height,
            "nonblack": nonblack > 0, "nonblack_pixels": nonblack,
            "sha256": hashlib.sha256(data).hexdigest(), "camera_ui_verified": False}


def run_camera_smoke(command: list[str], output: Path, timeout: float,
                     require_beaune_result: bool = False, require_beaune_command: bool = False,
                     pause_beaune_startup: bool = False,
                     confirm_clock: bool = False) -> dict:
    """Run a private QEMU, observe stock startup, capture the panel, then stop."""
    if os.name != "posix":
        raise InputError("camera smoke requires Linux; run this command in WSL")
    if not math.isfinite(timeout) or not 0 < timeout <= 3600:
        raise InputError("camera smoke timeout must be finite and between 0 and 3600 seconds")
    if "-qmp" in command:
        raise InputError("camera smoke owns its private QMP connection")
    output = Path(output).resolve()
    try:
        output.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise InputError(f"output already exists; choose a new directory: {output}") from exc
    started = time.monotonic()
    collected = bytearray()
    reason = "launch_error"
    error = None
    proc = None
    qmp = None
    qmp_buffer = bytearray()
    qmp_ready = False
    capabilities_sent = False
    capture_sent = False
    postboot_started = None
    panel = {"captured": False, "nonblack": None, "camera_ui_verified": False}
    actual_command = list(command)
    with tempfile.TemporaryDirectory(prefix="fs5-camera-") as temporary, \
            (output / "serial.log").open("wb") as serial, \
            (output / "qmp.jsonl").open("w", encoding="utf-8") as qmp_log:
        qmp_path = Path(temporary) / "qmp.sock"
        actual_command.extend(("-qmp", f"unix:{qmp_path},server=on,wait=off"))

        def log_qmp(direction, message):
            qmp_log.write(json.dumps({"elapsed_seconds": round(time.monotonic() - started, 6),
                                      "direction": direction, "message": message}) + "\n")
            qmp_log.flush()

        def send_qmp(name, request_id, arguments=None):
            request = {"execute": name, "id": request_id}
            if arguments is not None:
                request["arguments"] = arguments
            qmp.sendall(json.dumps(request).encode() + b"\n")
            log_qmp("send", request)

        beaune_receive_time = None
        beaune_diagnostic_stages = set()
        beaune_pause_sent = False
        beaune_resume_sent = False
        clock_keys = ['ret'] * 8 + ['right']
        clock_key_count = 0
        clock_panel_captured = False
        try:
            proc = subprocess.Popen(actual_command, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    bufsize=0, start_new_session=True)
            reason = "timeout"
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ, "serial")
                while time.monotonic() - started < timeout:
                    now = time.monotonic()
                    if qmp is None and qmp_path.exists():
                        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                        connection.settimeout(min(0.1, max(0.001, timeout - (now - started))))
                        try:
                            connection.connect(str(qmp_path))
                        except (FileNotFoundError, ConnectionRefusedError):
                            connection.close()
                        except OSError:
                            connection.close()
                            raise
                        else:
                            qmp = connection
                            qmp.setblocking(False)
                            selector.register(qmp, selectors.EVENT_READ, "qmp")
                    events = selector.select(min(0.1, max(0, timeout - (time.monotonic() - started))))
                    eof = False
                    for key, _ in events:
                        data = os.read(key.fileobj.fileno(), 65536)
                        if not data:
                            selector.unregister(key.fileobj)
                            if key.data == "serial":
                                eof = True
                            continue
                        if key.data == "serial":
                            collected.extend(data)
                            serial.write(data)
                            serial.flush()
                        else:
                            qmp_buffer.extend(data)
                            while b"\n" in qmp_buffer:
                                line, _, rest = qmp_buffer.partition(b"\n")
                                qmp_buffer[:] = rest
                                response = json.loads(line)
                                log_qmp("receive", response)
                                if "QMP" in response and not capabilities_sent:
                                    send_qmp("qmp_capabilities", "capabilities")
                                    capabilities_sent = True
                                elif response.get("id") == "capabilities":
                                    if "error" in response:
                                        raise RuntimeError(f"QMP capabilities failed: {response['error']}")
                                    qmp_ready = True
                                elif response.get("id") == "panel":
                                    if "error" in response:
                                        raise RuntimeError(f"panel capture failed: {response['error']}")
                                    panel = inspect_panel(output / "panel.ppm")
                                elif response.get('id') in ('beaune-pause','beaune-resume') and 'error' in response:
                                    raise RuntimeError(f"native startup scheduling failed: {response['error']}")
                    milestones = classify_transcript(collected.decode("utf-8", errors="replace"))
                    if pause_beaune_startup and qmp_ready:
                        if not beaune_pause_sent and b'authentic ARM uploads captured' in collected:
                            send_qmp('stop','beaune-pause')
                            beaune_pause_sent = True
                        if beaune_pause_sent and not beaune_resume_sent and milestones['beaune_result_published']:
                            send_qmp('cont','beaune-resume')
                            beaune_resume_sent = True
                    if require_beaune_command and milestones['beaune_result_consumed']:
                        if beaune_receive_time is None:
                            beaune_receive_time = time.monotonic()
                        diagnostic_age = time.monotonic()-beaune_receive_time
                        if confirm_clock and qmp_ready:
                            if clock_key_count < len(clock_keys) and diagnostic_age >= 5 + clock_key_count * 2:
                                send_qmp('send-key',f'clock-key-{clock_key_count}',
                                    {'keys':[{'type':'qcode','data':clock_keys[clock_key_count]}], 'hold-time':100})
                                clock_key_count += 1
                            if diagnostic_age >= 27 and not clock_panel_captured:
                                send_qmp('screendump','clock-panel',{'filename':str(output/'clock-panel.ppm'),
                                    'device':'vph','head':0,'format':'ppm'})
                                clock_panel_captured = True
                        diagnostic_stage = 30 if diagnostic_age >= 30 else 5
                        if qmp_ready and diagnostic_age >= 5 and diagnostic_stage not in beaune_diagnostic_stages:
                            # Audited v4.03 static encoder object and PCIe parameter
                            # globals. Physical DDR, read-only observation.
                            for label,address,size in (('encoder',0x83e18a00,0x500),
                                    ('decoder',0x83e0a500,0x500),('backend',0x83e1a400,0x200),
                                    ('pcie',0x83eb2480,0x100)):
                                target = str(output / (f'native-arm-{label}-{diagnostic_stage}s.bin'))
                                send_qmp('human-monitor-command',f'beaune-{label}-{diagnostic_stage}',
                                    {'command-line':f'pmemsave {address:#x} {size:#x} "{target}"'})
                            beaune_diagnostic_stages.add(diagnostic_stage)
                    if milestones["kernel_panic"] or milestones["kernel_exception"] or milestones["handoff_errors"]:
                        reason = ("kernel_panic" if milestones["kernel_panic"] else
                                  "kernel_exception" if milestones["kernel_exception"] else "handoff_error")
                        break
                    if handoff_succeeded(milestones) and postboot_started is None:
                        postboot_started = time.monotonic()
                    if (postboot_started is not None and
                            time.monotonic() - postboot_started >= POSTBOOT_SECONDS and
                            (not require_beaune_result or milestones['beaune_result_consumed']) and
                            (not require_beaune_command or milestones['beaune_command_captured'])):
                        if panel["captured"]:
                            reason = "handoff_verified"
                            break
                        if qmp_ready and not capture_sent:
                            send_qmp("screendump", "panel", {
                                "filename": str(output / "panel.ppm"),
                                "device": "vph", "head": 0, "format": "ppm"})
                            capture_sent = True
                    if eof or proc.poll() is not None:
                        reason = "qemu_exited"
                        break
        except (OSError, ValueError, RuntimeError) as exc:
            error = str(exc)
            reason = "observation_error" if proc is not None else "launch_error"
        finally:
            if qmp is not None:
                qmp.close()
            if proc is not None:
                if proc.poll() is None:
                    try:
                        proc.terminate()
                    except ProcessLookupError:
                        pass
                try:
                    tail, _ = proc.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    try:
                        tail, _ = proc.communicate(timeout=5)
                    except subprocess.TimeoutExpired as exc:
                        tail = exc.output or b""
                        reason = "cleanup_timeout"
                        error = "QEMU output pipe did not close after SIGKILL"
                        proc.stdout.close()
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            error += f"; process {proc.pid} has not exited"
                if tail:
                    collected.extend(tail)
                    serial.write(tail)
    milestones = classify_transcript(collected.decode("utf-8", errors="replace"))
    verified = handoff_succeeded(milestones)
    normal_stop = proc is not None and proc.returncode in (0, -signal.SIGTERM)
    passed = verified and panel["captured"] and reason == "handoff_verified" and normal_stop
    if reason == "handoff_verified" and not verified:
        reason = "guest_failed_during_shutdown"
    elif reason == "handoff_verified" and not normal_stop:
        reason = "qemu_failed_after_handoff"
    limitations = ["Boot milestones do not establish an interactive camera UI or recording."]
    if pause_beaune_startup:
        limitations.append('ARM virtual time paused while native Beaune cold-boots on the host; elapsed physical coprocessor startup time is not modeled.')
    if panel["captured"]:
        limitations.append("The captured panel contains nonblack pixels; its content and input response are unverified."
                           if panel["nonblack"] else "The captured panel framebuffer is entirely black.")
    else:
        limitations.append("A panel framebuffer capture was not completed.")
    result = {
        "schema": "sony-fs5-camera-smoke-v1", "passed": passed, "reason": reason,
        "handoff_verified": verified, "milestones": milestones, "panel": panel,
        "elapsed_seconds": round(time.monotonic() - started, 3), "timeout_seconds": timeout,
        "postboot_wait_seconds": POSTBOOT_SECONDS, "guest_commands_sent": 0,
        "clock_setup_input": {"requested":confirm_clock,"keys_sent":clock_key_count,
            "completion_verified":False},
        "native_startup_scheduling": {"pause_requested":pause_beaune_startup,
            "stop_sent":beaune_pause_sent,"continue_sent":beaune_resume_sent},
        "qemu_returncode": proc.returncode if proc is not None else None,
        "qemu_pid": proc.pid if proc is not None else None,
        "cleanup_complete": proc is None or proc.poll() is not None,
        "command": actual_command, "transcript": "serial.log", "qmp_log": "qmp.jsonl",
        "limitations": limitations,
        "scope": "Stock Linux boot, NAND partition registration and LIRO entry return, followed by a bounded panel observation. Pixel presence is reported independently of application/UI correctness.",
    }
    if error is not None:
        result["error"] = error
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result
