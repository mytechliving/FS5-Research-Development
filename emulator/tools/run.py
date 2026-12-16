#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run the FS5 QEMU profile with verified local inputs, or record a bounded boot test.

Shell/smoke modes override init, debug serial and log_buf_len=128K. The larger
log buffer preserves the early Linux banner during lengthy machine startup.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import selectors
import signal
import shutil
import subprocess
import sys
import tempfile
import time

try:
    from prepare import CMDLINE_LIMIT, InputError, check_inputs
except ModuleNotFoundError:  # Also support importing this module from a test/runner.
    import importlib.util
    _spec = importlib.util.spec_from_file_location("fs5_prepare", Path(__file__).with_name("prepare.py"))
    _prepare = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_prepare)
    InputError, check_inputs = _prepare.InputError, _prepare.check_inputs
    CMDLINE_LIMIT = _prepare.CMDLINE_LIMIT

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CAMERA_FILES = ROOT / "state" / "camera-files"
NAND_BYTES = (512 + 1) * 1024 * 1024 + 16 * 1024
DEFAULT_SD64 = ROOT / "state" / "fs5-sdxc-fat32-64g.img"
MARKER = "FS5_SMOKE_OK"
SMOKE_COMMAND = b"echo FS5_SMOKE_OK; uname -a\n"
LINUX_BANNER = re.compile(r"(?m)^(?:\[\s*\d+(?:\.\d+)?\]\s*)?Linux version \S+")
SHELL_PROMPT = re.compile(r"(?m)(?:^|\n)(?:/[^\r\n]*)?[#$] ?$")


def classify_transcript(text: str) -> dict:
    """Require actual output, not a marker appearing in an echoed shell command."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return {
        "linux_boot_banner": bool(LINUX_BANNER.search(normalized)),
        "cxd90014_machine": bool(re.search(r"Machine:\s*ARM-CXD90014", normalized)),
        "root_filesystem_mounted": "VFS: Mounted root" in normalized,
        "guest_shell_marker": MARKER in normalized.splitlines(),
        "kernel_panic": "Kernel panic" in normalized,
        "kernel_exception": "Internal error: Oops:" in normalized or "Entering exception monitor." in normalized,
    }


def boot_succeeded(milestones: dict) -> bool:
    return (milestones["linux_boot_banner"] and milestones["guest_shell_marker"]
            and not milestones["kernel_panic"] and not milestones["kernel_exception"])


def command_line(original: str, shell: bool, no_pcie: bool = False,
                 *, camera_console: bool = False) -> str:
    tokens = original.split()
    if shell:
        tokens = [token for token in tokens
                  if not token.startswith(("init=", "console=", "amba2.console=", "log_buf_len="))]
        tokens.extend(("init=/bin/sh", "console=ttyAM0", "amba2.console=1", "log_buf_len=128K"))
    elif camera_console:
        tokens = [token for token in tokens
                  if not token.startswith(("console=", "amba2.console=", "log_buf_len=", "loglevel="))]
        # The stock application uses UART0. Keeping the terminal on UART2
        # lets stock init and the camera tasks use their own serial ports.
        tokens.extend(("console=ttyAM1", "amba2.console=1", "log_buf_len=128K", "loglevel=7"))
    if no_pcie:
        tokens = [token for token in tokens if not token.startswith(("pcie.pwron=", "pcie.enable="))]
        tokens.extend(("pcie.pwron=N", "pcie.enable=N"))
    result = " ".join(tokens)
    if len(result.encode("ascii")) > CMDLINE_LIMIT:
        raise InputError("launch command line exceeds the 2999-byte ATAG limit")
    return result


def validate_nand(nand: Path) -> None:
    if not nand.is_file() or nand.stat().st_size != NAND_BYTES:
        raise InputError(f"NAND must be a regular QEMU backing file of exactly {NAND_BYTES} bytes; a logical camera dump is not this format")


@contextmanager
def persistent_nand(seed: Path, profile: Path):
    """Keep one exclusive writer on a separate, provisioned session image."""
    import fcntl

    validate_nand(seed)
    profile.mkdir(parents=True, exist_ok=True)
    nand = profile / "fs5.nand"
    with (profile / "session.lock").open("a+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise InputError(f"persistent camera profile is already in use: {profile}") from exc
        if nand.is_symlink() or (nand.exists() and nand.samefile(seed)):
            raise InputError("persistent NAND must be separate from the input image")
        if not nand.exists():
            # Publish the full image only after the copy has reached disk.
            with tempfile.NamedTemporaryFile(dir=profile, prefix=".nand-") as staging:
                with seed.open("rb") as source:
                    shutil.copyfileobj(source, staging, length=1024 * 1024)
                staging.flush()
                os.fsync(staging.fileno())
                # link() does not overwrite an image published externally.
                os.link(staging.name, nand)
        validate_nand(nand)
        print(f"Persistent camera NAND: {nand}", file=sys.stderr, flush=True)
        try:
            yield nand
        finally:
            with nand.open("rb") as written:
                os.fsync(written.fileno())


def build_command(qemu: str, inputs: Path, shell: bool = False, no_pcie: bool = False,
                  nand: Path | None = None, *, display: bool = False,
                  camera_console: bool = False, panel_test: bool = False,
                  video_signal: bool = False, writable_nand: bool = False,
                  sd_card: Path | None = None, sd_class10: bool = False,
                  sd_card_format: str = "raw",
                  virtual_imager: bool = False, sensor_input: str | None = None,
                  experimental_rc_stream: bool = False) -> list[str]:
    manifest = check_inputs(inputs)
    cmdline = command_line((inputs / "cmdline.txt").read_text(encoding="ascii"), shell, no_pcie,
                           camera_console=camera_console)
    console = manifest["console"]
    if shell:
        console = "ttyAM0"
    elif camera_console:
        console = "ttyAM1"
    # CXD90014 ttyAM1 is UART2. UART0 is the debug console for the smoke test.
    serial = ["-serial", "stdio"]
    if console == "ttyAM1":
        serial = ["-serial", "null", "-serial", "null", "-serial", "stdio"]
    machine = "sony-fs5"
    if nand is not None:
        nand = Path(nand)
        validate_nand(nand)
        # QemuOpts doubles commas inside property values.
        escaped = str(nand.resolve()).replace(",", ",,")
        snapshot = "off" if writable_nand else "on"
        machine += f",nand={escaped},nand-snapshot={snapshot},nand-bootstrap=on"
        if writable_nand:
            machine += ",nand-persist=on"
    video = ["-display", "sdl,gl=off", "-name", "Sony PXW-FS5"] if display else ["-display", "none"]
    if panel_test:
        video.extend(("-global", "cxd90014-vph.panel-test=on"))
    if video_signal:
        video.extend(("-global", "cxd90014-vph.fs5-video-signal=on"))
    if experimental_rc_stream:
        video.extend(("-global", "cxd90014-mdma.linked-descriptors=on",
                      "-global", "cxd90014-mdma.paced-requests=on",
                      "-global", "fs5-rc-stream.enabled=on"))
    if sensor_input is not None:
        source = "chart"
        if sensor_input != "chart":
            image = Path(sensor_input)
            if not image.is_file():
                raise InputError("sensor image must be an existing P6 PPM file")
            source = "file:" + str(image.resolve()).replace(",", ",,")
        machine += ",sensor-input=" + source
    if virtual_imager or sensor_input is not None:
        machine += ",virtual-imager=on"
        # Phase CAMOUT and HS relative to the native line and frame callbacks.
        video.extend(("-global", "cxd90014-evsel.late-src=30",
                      "-global", "cxd90014-evsel.late-us=500",
                      "-global", "cxd90014-evsel.late-src2=23",
                      "-global", "cxd90014-evsel.late-us2=250"))
    storage = []
    if sd_card is not None:
        if sd_card_format not in ("raw", "qcow2"):
            raise InputError("SD card format must be raw or qcow2")
        sd_card = Path(sd_card)
        if not sd_card.is_file() or sd_card.stat().st_size == 0:
            raise InputError("SD card must be an existing, nonempty raw image file")
        if nand is not None and sd_card.samefile(nand):
            raise InputError("SD card and NAND must be different image files")
        escaped = str(sd_card.resolve()).replace(",", ",,")
        storage.extend(("-drive", f"if=sd,index=0,format={sd_card_format},discard=unmap,file={escaped}",
                        "-global", "sd-card.erase-blocks-as-zero=on"))
        if sd_class10:
            storage.extend(("-global", "sd-card.speed-class=10"))
    return [qemu, "-M", machine, "-m", "1G",
            "-kernel", str((inputs / "kernel.bin").resolve()),
            "-initrd", str((inputs / "initrd.img").resolve()),
            "-append", cmdline, *video, "-monitor", "none",
            *serial, *storage, "-nic", "none", "-icount", "shift=0,sleep=on", "-no-reboot"]


def run_smoke(command: list[str], output: Path, timeout: float = 45, *, success_gate=None) -> dict:
    if os.name != "posix":
        raise InputError("smoke pipe polling requires Linux; run this command in WSL")
    if timeout <= 0:
        raise InputError("smoke timeout must be positive")
    if output.exists():
        raise InputError(f"output already exists; choose a new directory: {output}")
    output.mkdir(parents=True)
    transcript_path = output / "serial.log"
    started = time.monotonic()
    collected = bytearray()
    proc = None
    reason = "launch_error"
    launch_error = None
    sends = 0
    last_send = -float("inf")
    with transcript_path.open("wb") as transcript:
        try:
            proc = subprocess.Popen(command, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    bufsize=0, start_new_session=True)
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                reason = "timeout"
                while time.monotonic() - started < timeout:
                    remaining = timeout - (time.monotonic() - started)
                    events = selector.select(min(0.1, max(0, remaining)))
                    eof = False
                    for key, _ in events:
                        data = os.read(key.fileobj.fileno(), 65536)
                        if not data:
                            eof = True
                            break
                        collected.extend(data)
                        transcript.write(data)
                        transcript.flush()
                    text = collected.decode("utf-8", errors="replace")
                    milestones = classify_transcript(text)
                    if boot_succeeded(milestones) and (success_gate is None or success_gate()):
                        reason = "guest_shell_verified"
                        break
                    if milestones["kernel_panic"] or milestones["kernel_exception"]:
                        reason = "kernel_panic" if milestones["kernel_panic"] else "kernel_exception"
                        break
                    now = time.monotonic()
                    # Wait for ash's prompt. The kernel banner appears before
                    # UART input is ready, so sending then loses characters.
                    ready = SHELL_PROMPT.search(text.replace("\r\n", "\n"))
                    if ready and now - last_send >= 2:
                        try:
                            proc.stdin.write(SMOKE_COMMAND)
                            proc.stdin.flush()
                            sends += 1
                        except (BrokenPipeError, OSError):
                            pass
                        last_send = now
                    if eof:
                        reason = "qemu_exited"
                        break
        except OSError as exc:
            launch_error = str(exc)
        finally:
            if proc is not None:
                if proc.poll() is None:
                    proc.terminate()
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
                        launch_error = "QEMU output pipe did not close after SIGKILL"
                        reason = "cleanup_timeout"
                        proc.stdout.close()
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            launch_error += f"; process {proc.pid} has not exited"
                if tail:
                    collected.extend(tail)
                    transcript.write(tail)
    milestones = classify_transcript(collected.decode("utf-8", errors="replace"))
    # A marker observed only while shutting down after the deadline is useful
    # evidence, but it must not turn a timed-out test into a pass.
    normal_stop = proc is not None and proc.returncode in (0, -signal.SIGTERM, -signal.SIGKILL)
    passed = boot_succeeded(milestones) and reason == "guest_shell_verified" and normal_stop
    if reason == "guest_shell_verified" and not normal_stop:
        reason = "qemu_failed_after_marker"
    result = {
        "schema": "sony-fs5-smoke-v1", "passed": passed, "reason": reason,
        "milestones": milestones, "elapsed_seconds": round(time.monotonic() - started, 3),
        "timeout_seconds": timeout, "commands_sent": sends,
        "qemu_returncode": proc.returncode if proc is not None else None,
        "qemu_pid": proc.pid if proc is not None else None,
        "cleanup_complete": proc is None or proc.poll() is not None,
        "command": command, "transcript": "serial.log",
        "scope": "Stock FS5 kernel/initrd with diagnostic init=/bin/sh, serial console and log_buf_len=128K to preserve early boot logs. An optional NAND backing file uses read-only snapshot mode. Camera UI, capture, NAND filesystem access and peripherals are not validated by this shell test.",
    }
    if launch_error:
        result["error"] = launch_error
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def _stop_owned_process(process: subprocess.Popen | None) -> bool:
    """Stop only a child session created by this runner, including descendants."""
    if process is None:
        return True
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=3)
        return True
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=3)
            return True
        except subprocess.TimeoutExpired:
            print(f"run.py: child process {process.pid} did not stop", file=sys.stderr)
            return False


def _interrupt_camera_launch(_signum, _frame):
    # Let the existing capture finally blocks stop their own QEMU child even
    # if the terminal is closed before the HTTP server has been started.
    raise KeyboardInterrupt


@contextmanager
def beaune_boot(python: str, directory: Path):
    """Own the stock Beaune upload receiver for as long as the ARM guest runs."""
    source = directory / "beaune-upload"
    source.mkdir()
    logs = Path(os.environ.get("FS5_SESSION_LOG_DIR", ROOT / "logs")).resolve()
    logs.mkdir(exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="beaune-", dir=logs))
    helper = Path(__file__).with_name("fs5_beaune_boot.py")
    process = subprocess.Popen([python, str(helper), str(source), str(output)],
                               stdin=subprocess.DEVNULL, start_new_session=True)
    print(f"Beaune endpoint and stock IPL boot probe enabled. Results: {output}",
          file=sys.stderr, flush=True)
    try:
        yield source, output, process
    finally:
        if process.poll() is None and (source / 'native-result-enable.bin').is_file():
            request = source / 'native-stop-request.bin'
            staged = request.with_suffix('.tmp')
            try:
                staged.write_bytes(b'\x01')
                staged.replace(request)
                process.wait(timeout=8)
            except OSError as error:
                print(f"Could not request Beaune peer shutdown: {error}", file=sys.stderr)
            except subprocess.TimeoutExpired:
                pass
        if process.poll() is None and not _stop_owned_process(process):
            raise InputError("Beaune boot process did not stop")


def _relay_logs(selector: selectors.BaseSelector, timeout: float) -> None:
    for key, _ in selector.select(timeout):
        data = os.read(key.fd, 65536)
        if not data:
            selector.unregister(key.fileobj)
            key.fileobj.close()
            continue
        key.data.write(data)
        try:
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
        except BrokenPipeError:
            # An output consumer may close while the session log is still useful.
            pass


def run_session(command: list[str], output: Path, *, port: int | None = None,
                debug_log: bool = False, native_boot_dir: Path | None = None) -> int:
    """Run QEMU and optional localhost controls with one session log and lifecycle."""
    if os.name != "posix":
        raise InputError("logged sessions require Linux; use run-fs5.ps1 in Windows")
    if port is not None and not 0 <= port <= 65535:
        raise InputError("browser port must be between 0 and 65535")
    if port is not None and "-qmp" in command:
        raise InputError("browser controls require their own private QMP socket")
    backend = Path(__file__).with_name("camui.py")
    if port is not None and not backend.is_file():
        raise InputError(f"camera browser backend is missing: {backend}")
    qemu = None
    server = None
    received_signal = None
    previous_handlers = {}
    started = time.monotonic()
    reason = "launch_error"
    error = None
    returncode = 1

    def request_stop(signum, _frame):
        nonlocal received_signal
        received_signal = signum

    with ExitStack() as session:
        selector = session.enter_context(selectors.DefaultSelector())
        qemu_command = command
        if port is not None:
            directory = session.enter_context(tempfile.TemporaryDirectory(prefix="fs5-camui-"))
            socket_path = Path(directory) / "qmp"
            qemu_command = [*command, "-qmp", f"unix:{socket_path},server=on,wait=off"]
            if os.environ.get("FS5_QEMU_OBSERVER") == "1":
                observer_path = Path(directory) / "observer"
                qemu_command += ["-qtest", f"unix:{observer_path},server=on,wait=off",
                                 "-qtest-log", "/dev/null"]
                observer_control = os.environ.get("FS5_QEMU_OBSERVER_CONTROL")
                if observer_control not in (None, "1"):
                    raise InputError("observer control requires value1")
                observer_metadata = {
                    "socket": str(observer_path),
                    "scope": "Local research interface; guest remains running. Reads are sequential.",
                }
                if observer_control == "1":
                    # camui keeps its QMP connection open. A second client on
                    # that socket cannot receive a greeting until it disconnects.
                    control_path = Path(directory) / "observer-qmp"
                    qemu_command += ["-qmp", f"unix:{control_path},server=on,wait=off"]
                    observer_metadata["control_socket"] = str(control_path)
                    observer_metadata["control_scope"] = "Opt-in private QMP for stopping/resuming this owned guest during evidence capture."
                (output / "observer.json").write_text(json.dumps({
                    **observer_metadata,
                }, indent=2) + "\n", encoding="utf-8")
            server_command = [sys.executable, str(backend), "--qmp", str(socket_path),
                              "--port", str(port), "--startup-timeout", "30"]
            if debug_log:
                server_command.append("--log-keys")
            if native_boot_dir is not None:
                server_command.extend(['--native-boot-dir',str(native_boot_dir)])

        if 'FS5_BEAUNE_PAUSE_INITIALIZATION' in os.environ:
            if (os.environ['FS5_BEAUNE_PAUSE_INITIALIZATION'] != '1' or
                    native_boot_dir is None or port is None):
                raise InputError('initialization pause requires value1, native startup coordination, and camui')
            server_command.append('--pause-native-initialization')
            (output/'native-initialization-gate.json').write_text(json.dumps({
                'enabled': True, 'scope': 'Host execution scheduling diagnostic only.',
                'pause': 'First native opcode0E command publication.',
                'release': 'Native result2 and next-command-ready2 after native idle settlement.',
                'authored_codec_results': False,
                'limitation': 'No measured hardware latency or image-processing completion.'
            }, indent=2)+'\n')

        if os.environ.get("FS5_QEMU_AVIF_IRQ99_PROBE") == "1":
            qemu_command = [*qemu_command, "-global", "cxd90014-vph.fs5-avif-irq99-probe=on"]
            (output / "avif-irq99-probe.json").write_text(json.dumps({
                "enabled": True,
                "scope": "Timing experiment: IRQ99 once per existing model SYSV V after native initialization writes.",
                "boot_trigger": "FS5 IRQ98/99/101/102 edge modes match physical ICFGR6 evidence; pulse timing remains experimental.",
                "limitation": "SYSV+44 frequency and phase selections are not modeled or hardware-qualified.",
                "authored_codec_results": False,
            }, indent=2) + "\n", encoding="utf-8")
        if "FS5_QEMU_BEAUNE_COMMAND_SLOTS" in os.environ:
            try:
                slots = int(os.environ["FS5_QEMU_BEAUNE_COMMAND_SLOTS"])
            except ValueError as exc:
                raise InputError("Beaune command slots must be an integer") from exc
            if not 1 <= slots <= 256 or native_boot_dir is None:
                raise InputError("Beaune command slots require native transport and a capacity from1 to256")
            qemu_command += ["-global", f"fs5-beaune.command-fifo-slots={slots}"]
            (output / "beaune-command-fifo.json").write_text(json.dumps({
                "slots": slots,
                "evidence": "Analysis/fs5-physical-hcm-command-capacity-20261204.json",
                "scope": "Physical standby reports10 free commands. FIFO frees entries only on native pop receipts.",
                "limitation": "Result FIFO and clock synchronization remain separate models; no encoding claim.",
            }, indent=2) + "\n", encoding="utf-8")

        if "FS5_QEMU_BEAUNE_SHARED_DDR" in os.environ:
            if os.environ["FS5_QEMU_BEAUNE_SHARED_DDR"] != '1' or native_boot_dir is None:
                raise InputError('shared Beaune DDR requires explicit value1 and native transport')
            qemu_command += ['-global', 'fs5-beaune.shared-ddr=on']
            (output/'beaune-shared-ddr.json').write_text(json.dumps({
                'enabled':True,'file_bytes':0x20000000,'native_local_bytes':0x10000000,
                'limitation':'Shared bytes only; fresh machine required. No pixel DMA or encoding completion.'
            },indent=2)+'\n',encoding='utf-8')

        def launch(arguments, log_name, stdin=None):
            transcript = session.enter_context((output / log_name).open("xb", buffering=0))
            process = subprocess.Popen(arguments, stdin=stdin, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, start_new_session=True)
            selector.register(process.stdout, selectors.EVENT_READ, transcript)
            return process

        try:
            for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                previous_handlers[signum] = signal.signal(signum, request_stop)
            qemu = launch(qemu_command, "serial.log")
            if port is not None:
                server = launch(server_command, "camui.log", stdin=subprocess.DEVNULL)
                print("Camera browser controls are starting; press Ctrl+C to stop the session.",
                      file=sys.stderr, flush=True)
            while received_signal is None:
                _relay_logs(selector, 0.1)
                qemu_status = qemu.poll()
                if qemu_status is not None:
                    reason = "qemu_exited"
                    returncode = qemu_status if qemu_status >= 0 else 128 - qemu_status
                    break
                if server is not None and (server_status := server.poll()) is not None:
                    reason = "camui_exited"
                    raise InputError(f"camera browser server exited with status {server_status}; "
                                     "the emulator has been stopped")
            else:
                reason = "session_stopped"
                returncode = 128 + received_signal
        except KeyboardInterrupt:
            reason = "session_stopped"
            returncode = 130
        except (InputError, OSError) as exc:
            error = str(exc)
            raise
        finally:
            try:
                # Stop HTTP first so new requests cannot race QEMU teardown.
                server_stopped = _stop_owned_process(server)
                qemu_stopped = _stop_owned_process(qemu)
                cleanup_ok = server_stopped and qemu_stopped
                deadline = time.monotonic() + 1
                while selector.get_map() and time.monotonic() < deadline:
                    _relay_logs(selector, 0.05)
            finally:
                for signum, previous in previous_handlers.items():
                    signal.signal(signum, previous)
            report = {"reason": reason, "exit_code": returncode, "error": error,
                      "qemu_returncode": qemu.returncode if qemu is not None else None,
                      "camui_returncode": server.returncode if server is not None else None,
                      "elapsed_seconds": round(time.monotonic() - started, 3),
                      "cleanup_complete": cleanup_ok, "command": command}
            (output / "result.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not cleanup_ok:
        raise InputError("camera session cleanup did not finish")
    return returncode


def new_session_log(prefix: str) -> Path:
    logs = Path(os.environ.get("FS5_SESSION_LOG_DIR", ROOT / "logs")).resolve()
    logs.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = Path(tempfile.mkdtemp(prefix=f"{prefix}-{stamp}-", dir=logs))
    print(f"FS5 session logs: {output}", file=sys.stderr, flush=True)
    return output


def qemu_debug_arguments(path: Path) -> list[str]:
    return ["-d", "guest_errors,unimp", "-D", str(path)]


def copy_handoff_logs(stage: Path, output: Path) -> None:
    for path in stage.glob("mumin.bin.*"):
        if path.suffix in (".log", ".json"):
            shutil.copyfile(path, output / ("handoff-" + path.name))


@contextmanager
def record_launch_failure(output: Path):
    try:
        yield
    except (InputError, OSError, KeyboardInterrupt) as exc:
        result = output / "result.json"
        if not result.exists():
            output.mkdir(parents=True, exist_ok=True)
            interrupted = isinstance(exc, KeyboardInterrupt)
            result.write_text(json.dumps({
                "reason": "session_stopped" if interrupted else "camera_launch_failed",
                "exit_code": 130 if interrupted else 1, "error": str(exc) or None,
            }, indent=2) + "\n", encoding="utf-8")
        raise


def run_camera(qemu: str, inputs: Path, nand: Path, firmware: Path, *, no_pcie: bool,
               display: bool, output: Path | None, timeout: float,
               camui_port: int | None = None, panel_test: bool = False,
               beaune_python: str | None = None, video_signal: bool = False,
               persist: Path | None = None, sd_card: Path | None = None,
               sd_class10: bool = False, debug_log: bool = False,
               sd_card_format: str = "raw",
               virtual_imager: bool = False, sensor_input: str | None = None,
               mode96: bool = False, experimental_rc_stream: bool = False) -> int:
    from fs5_camera import BACKUP_ADDRESS, preload_args, prepare_application_images, validated_backup
    from fs5_mumin import CaptureError, capture_mumin, loader_arguments

    if output is not None and output.exists():
        raise InputError(f"output already exists; choose a new directory: {output}")
    log = new_session_log("camera-session") if output is None else None
    with record_launch_failure(log or output), ExitStack() as session:
        directory = session.enter_context(tempfile.TemporaryDirectory(prefix="fs5-handoff-"))
        stage = Path(directory)
        images, hashes = prepare_application_images(
            inputs, firmware, mode96_image=stage / "av-cam-mode96.bin" if mode96 else None)
        if persist is not None:
            if sd_card is not None and sd_card.is_file() and sd_card.samefile(nand):
                raise InputError("SD card and NAND must be different image files")
            nand = session.enter_context(persistent_nand(nand, persist))
        capture = build_command(qemu, inputs, shell=True, no_pcie=no_pcie, nand=nand)
        command = build_command(qemu, inputs, no_pcie=no_pcie, nand=nand, display=display,
                                camera_console=True, panel_test=panel_test,
                                video_signal=video_signal, writable_nand=persist is not None,
                                sd_card=sd_card, sd_class10=sd_class10,
                                sd_card_format=sd_card_format,
                                virtual_imager=virtual_imager, sensor_input=sensor_input,
                                experimental_rc_stream=experimental_rc_stream)
        if debug_log:
            command += qemu_debug_arguments((log or stage) / "qemu.log")
        saved_backup = stage / "session-backup.bin" if persist is not None else None
        print("Preparing the FS5 boot handoff from the virtual NAND...", file=sys.stderr,
              flush=True)
        try:
            mumin = capture_mumin(capture, stage / "mumin.bin",
                                  expected_backup_sha1=hashes["backup"] if saved_backup is None else None,
                                  expected_avcam_sha1=hashes["avcam"],
                                  backup_output=saved_backup)
            command += loader_arguments(mumin, nand)
        except CaptureError as exc:
            evidence = log or output
            evidence.mkdir(parents=True, exist_ok=True)
            copy_handoff_logs(stage, evidence)
            (evidence / "result.json").write_text(json.dumps({
                "passed": False, "reason": "nand_handoff_failed", "error": str(exc)
            }, indent=2) + "\n", encoding="utf-8")
            raise InputError(f"could not prepare the FS5 NAND handoff: {exc}") from exc
        if log is not None:
            copy_handoff_logs(stage, log)
        if saved_backup is not None:
            validated_backup(saved_backup)
            images[0] = (saved_backup, BACKUP_ADDRESS)
        command += preload_args(images)
        if beaune_python is not None:
            boot_dir, beaune_logs, beaune_process = session.enter_context(
                beaune_boot(beaune_python, stage))
            escaped = str(boot_dir).replace(",", ",,")
            command[command.index("-M") + 1] += f",beaune=on,beaune-boot-dir={escaped}"
        if mode96:
            print("Starting the FS5 with the temporary mode 0x96 callback and "
                  "QFHD 24p 100 Mb/s, profile 110, 8-bit 4:2:0 preset.",
                  file=sys.stderr, flush=True)
        else:
            print("Starting the stock FS5 camera application...", file=sys.stderr, flush=True)
        if panel_test:
            print("Enabling the primary LCD/Viewfinder hardware test pattern.",
                  file=sys.stderr, flush=True)
        if output is None:
            return run_session(command, log, port=camui_port, debug_log=debug_log,
                native_boot_dir=(boot_dir if beaune_python is not None and
                    os.environ.get('FS5_BEAUNE_PAUSE_STARTUP') == '1' else None))

        from fs5_camera_smoke import run_camera_smoke
        if beaune_python is not None and os.environ.get('FS5_BEAUNE_NATIVE_STARTUP') == '1':
            result = run_camera_smoke(command, output, timeout, require_beaune_result=True,
                require_beaune_command=os.environ.get('FS5_BEAUNE_NATIVE_COMMAND') == '1',
                pause_beaune_startup=os.environ.get('FS5_BEAUNE_PAUSE_STARTUP') == '1',
                confirm_clock=os.environ.get('FS5_BEAUNE_CONFIRM_CLOCK') == '1')
        else:
            result = run_camera_smoke(command, output, timeout)
        if beaune_python is not None:
            # The capture is complete once the ARM endpoint publishes boot.json.
            # The MIPS process can finish reading that snapshot after QEMU exits.
            beaune_passed = False
            if (boot_dir / "boot.json").is_file():
                try:
                    beaune_passed = beaune_process.wait(timeout=190) == 0
                except subprocess.TimeoutExpired:
                    pass
            result["beaune"] = {"passed": beaune_passed, "output": str(beaune_logs)}
            if os.environ.get('FS5_BEAUNE_NATIVE_COMMAND') == '1':
                command_report = beaune_logs / 'mips.json'
                native_report = json.loads(command_report.read_text()) if command_report.is_file() else {}
                command_received = bool(native_report.get('actual_arm_command'))
                command_execution = native_report.get('host_command_execution',{})
                result['beaune'].update(command_received=command_received,
                    command_consumed=bool(command_execution.get('host_command_consumed')),
                    command_stop=command_execution.get('reason'))
                if result['passed'] and not command_received:
                    result.update(passed=False,reason='native_peer_did_not_receive_command')
            if result["passed"] and not beaune_passed:
                result.update(passed=False, reason="beaune_boot_unverified")
            (output / "result.json").write_text(json.dumps(result, indent=2) + "\n",
                                                encoding="utf-8")
        copy_handoff_logs(stage, output)
        if debug_log and (stage / "qemu.log").is_file():
            shutil.copyfile(stage / "qemu.log", output / "qemu.log")
        summary = {"passed": result["passed"], "reason": result["reason"],
                   "milestones": result["milestones"], "panel": result["panel"],
                   "output": str(output)}
        if "beaune" in result:
            summary["beaune"] = result["beaune"]
        print(json.dumps(summary, indent=2))
        return 0 if result["passed"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, default=ROOT / "state" / "v403")
    parser.add_argument("--qemu", default=os.environ.get(
        "FS5_QEMU", "~/sony-fs5-qemu-11.1.3/build/qemu-system-arm"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--shell", action="store_true", help="boot init=/bin/sh with the stock kernel/initrd")
    mode.add_argument("--stock", action="store_true", help="start stock init without preparing its handoff, for comparison")
    mode.add_argument("--smoke", action="store_true", help="record a bounded stock-kernel shell boot test")
    mode.add_argument("--camera", action="store_true", help="prepare the FS5 handoff and boot the camera application")
    mode.add_argument("--camera-smoke", action="store_true", help="record a bounded stock camera handoff and LCD test")
    mode.add_argument("--camui", action="store_true", help="boot the stock camera with local browser controls")
    parser.add_argument("--no-pcie", action="store_true", help="explicitly disable PCIe power and enumeration")
    parser.add_argument("--beaune", action="store_true",
                        help="enable the Beaune PCIe endpoint and run the stock MIPS IPL boot probe")
    parser.add_argument("--mode96", action="store_true",
                        help="load a temporary v4.03 mode 0x96 callback and QFHD 24p 100 Mb/s preset into guest RAM")
    parser.add_argument("--display", action="store_true", help="open QEMU's SDL windows while keeping the serial console in this terminal")
    parser.add_argument("--panel-test", action="store_true",
                        help="enable the emulated primary LCD/Viewfinder hardware test pattern")
    parser.add_argument("--video-signal", action="store_true",
                        help="enable a simulated camera preview beneath the stock display overlays")
    parser.add_argument("--virtual-imager", action="store_true",
                        help="enable virtual receiver calibration for native picture profile controls")
    parser.add_argument("--experimental-rc-stream", action="store_true",
                        help="enable the opt-in RC/MDMA transport models; no pixel consumer or frame completion is modeled")
    parser.add_argument("--sensor-input", nargs="?", const="chart", metavar="IMAGE.ppm",
                        help="feed the FS5 virtual sensor from a test chart or P6 PPM image")
    parser.add_argument("--debug-log", action="store_true",
                        help="save QEMU guest errors and unimplemented-device diagnostics")
    parser.add_argument("--nand", type=Path, help="existing provisioned QEMU NAND input image")
    parser.add_argument("--persist", nargs="?", type=Path, const=ROOT / "state" / "persistent",
                        help="reuse a writable camera profile (default directory: state/persistent)")
    media = parser.add_mutually_exclusive_group()
    media.add_argument("--sd-card", type=Path, help="attach a writable raw SD card image in slot A")
    media.add_argument("--sd64", action="store_true",
                       help="attach the local 64 GiB FAT32 card image in slot A")
    parser.add_argument("--sd-class10", action="store_true",
                        help="advertise Class 10 for the selected virtual SD card")
    parser.add_argument("--sd-card-format", choices=("raw", "qcow2"), default="raw",
                        help="format of an explicitly selected SD image (default raw)")
    parser.add_argument("--camera-files", type=Path, default=DEFAULT_CAMERA_FILES,
                        help="v4.03 fwtool dump extraction, or directory containing settings/ and main_boot/")
    parser.add_argument("--camui-port", type=int,
                        help="localhost browser port for --camui (default 8765; 0 chooses a free port)")
    parser.add_argument("--timeout", type=float, default=45, help="smoke timeout in seconds (default 45)")
    parser.add_argument("--output", type=Path, help="new directory for smoke test artifacts")
    args = parser.parse_args(argv)
    if args.sd_class10 and not (args.sd_card or args.sd64):
        parser.error("--sd-class10 requires --sd-card or --sd64")
    if args.sd_card_format != "raw" and not args.sd_card:
        parser.error("--sd-card-format qcow2 requires --sd-card")
    if args.output and not (args.smoke or args.camera_smoke):
        parser.error("--output is only used with --smoke or --camera-smoke")
    if args.camui_port is not None and not args.camui:
        parser.error("--camui-port requires --camui")
    if args.camui_port is not None and not 0 <= args.camui_port <= 65535:
        parser.error("--camui-port must be between 0 and 65535")
    if args.camui and os.name != "posix":
        parser.error("--camui requires Linux; use run-fs5.ps1 in Windows")
    if not 0 < args.timeout <= 3600:
        parser.error("--timeout must be between 0 and 3600 seconds")
    implicit_camera = args.display and not (args.shell or args.smoke or args.stock)
    camera_mode = args.camera or args.camera_smoke or args.camui or implicit_camera
    if args.mode96 and not camera_mode:
        parser.error("--mode96 requires a camera launch")
    if args.panel_test and not camera_mode:
        parser.error("--panel-test requires a camera launch (--camui, --camera, --camera-smoke or --display)")
    if args.video_signal and not camera_mode:
        parser.error("--video-signal requires a camera launch")
    if args.virtual_imager and not camera_mode:
        parser.error("--virtual-imager requires a camera launch")
    if args.sensor_input is not None and not camera_mode:
        parser.error("--sensor-input requires a camera launch")
    if args.experimental_rc_stream and not camera_mode:
        parser.error("--experimental-rc-stream requires a camera launch")
    if args.persist is not None and (not camera_mode or os.name != "posix"):
        parser.error("--persist requires a Linux camera launch")
    if args.debug_log and not camera_mode:
        parser.error("--debug-log requires a camera launch")
    if args.beaune and (not camera_mode or args.no_pcie or os.name != "posix"):
        parser.error("--beaune requires a Linux camera launch with PCIe enabled")
    qemu = os.path.expanduser(args.qemu)
    if not Path(qemu).is_file():
        qemu = shutil.which(qemu)
    if not qemu:
        parser.error("QEMU binary not found; build with setup-qemu.sh or set FS5_QEMU")
    try:
        sd_card = args.sd_card
        if args.sd64:
            from fs5_sd import SDXC_BYTES

            sd_card = DEFAULT_SD64
            if not sd_card.is_file() or sd_card.stat().st_size != SDXC_BYTES:
                raise InputError(
                    'create the 64 GiB formatted card with tools/fs5_sd.py create '
                    f'"{sd_card}" --size-gib 64'
                )
        if camera_mode:
            beaune_python = None
            if args.beaune:
                from fs5_beaune_boot import select_python
                beaune_python = select_python()
            nand = args.nand or ROOT / "state" / "fs5-v403.nand"
            output = None
            if args.camera_smoke:
                stamp = datetime.now(timezone.utc).strftime("camera-smoke-%Y%m%dT%H%M%S%fZ")
                output = args.output or ROOT / "logs" / stamp
            previous_handlers = {}
            try:
                if os.name == "posix":
                    for signum in (signal.SIGTERM, signal.SIGHUP):
                        previous_handlers[signum] = signal.signal(signum, _interrupt_camera_launch)
                return run_camera(qemu, args.inputs.resolve(), nand, args.camera_files.resolve(),
                                  no_pcie=args.no_pcie, display=args.display,
                                  output=output, timeout=args.timeout,
                                  panel_test=args.panel_test, beaune_python=beaune_python,
                                  video_signal=args.video_signal, debug_log=args.debug_log,
                                  persist=args.persist, sd_card=sd_card,
                                  sd_class10=args.sd64 or args.sd_class10,
                                  sd_card_format=args.sd_card_format,
                                  virtual_imager=args.virtual_imager,
                                  sensor_input=args.sensor_input, mode96=args.mode96,
                                  experimental_rc_stream=args.experimental_rc_stream,
                                  camui_port=(8765 if args.camui_port is None else args.camui_port)
                                  if args.camui else None)
            finally:
                for signum, previous in previous_handlers.items():
                    signal.signal(signum, previous)

        command = build_command(qemu, args.inputs.resolve(), args.shell or args.smoke,
                                args.no_pcie, args.nand, display=args.display,
                                sd_card=sd_card, sd_class10=args.sd64 or args.sd_class10,
                                sd_card_format=args.sd_card_format)
        if args.smoke:
            output = args.output or ROOT / "logs" / datetime.now(timezone.utc).strftime("smoke-%Y%m%dT%H%M%S%fZ")
            result = run_smoke(command, output, args.timeout)
            print(json.dumps({"passed": result["passed"], "reason": result["reason"],
                              "milestones": result["milestones"], "output": str(output)}, indent=2))
            return 0 if result["passed"] else 1
        return subprocess.call(command)
    except (InputError, OSError) as exc:
        parser.exit(1, f"run.py: {exc}\n")
    except KeyboardInterrupt:
        parser.exit(130, "\nFS5 session stopped.\n")


if __name__ == "__main__":
    raise SystemExit(main())
