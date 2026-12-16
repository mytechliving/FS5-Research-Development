#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Adapted from the local A6000 camui.py architecture, originally from
# voxivoid/a6000-qemu (commit 62cf3bc): serial QMP access and live panel capture.
"""Serve the FS5 panel and camera buttons on localhost.

The launcher owns QEMU. This process attaches to its private Unix QMP socket,
serves camui.html, and exits if that connection closes. It exposes no general
monitor commands and never launches or stops a camera/emulator itself.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import signal
import socket
import struct
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit
import zlib

HTML = Path(__file__).with_name("camui.html")
KEYS = {
    "menu": "m", "up": "up", "down": "down", "left": "left",
    "right": "right", "select": "ret", "status": "s", "picture-profile": "p",
    "display": "d", "thumbnail": "t", "record": "r",
}
# The removable LCD and viewfinder share the primary scanout. HDMI has its
# own line-output surface. Viewing a surface does not change guest routing.
DISPLAY_HEADS = {"lcd": 0, "viewfinder": 0, "hdmi": 1}
DISPLAY_PATHS = {f"/display/{name}.png": name for name in DISPLAY_HEADS}
HOLD_MS = 100
RECORD_HOLD_MS = int(os.environ.get('FS5_CAMUI_RECORD_HOLD_MS', HOLD_MS))
if not 50 <= RECORD_HOLD_MS <= 500:
    raise ValueError('Record hold time must be between 50 and 500 ms')
KEY_HOLDS = {'record': RECORD_HOLD_MS}
QMP_TIMEOUT = 3.0
MAX_FRAME_BYTES = 64 * 1024 * 1024


class NativeInitializationGate:
    """Opt-in host scheduling barrier, not a model of coprocessor latency.

    Command acknowledgement alone means FIFO consumption. The next ready
    marker is published only after native work returns to its idle boundary.
    Require its actual result as well before advancing ARM virtual time.
    """

    def __init__(self, directory, timeout=240):
        self.directory = Path(directory)
        self.timeout = timeout
        self.paused_at = None
        self.complete = False

    def _read(self, name, size):
        path = self.directory/name
        if not path.is_file():
            return None
        data = path.read_bytes()
        if len(data) != size:
            raise ValueError('invalid native initialization marker: '+name)
        return data

    def poll(self, qmp, now):
        if self.complete:
            return None
        command = self._read('native-command-00000001.bin', 64)
        if command is None:
            return None
        if int.from_bytes(command[:4], 'big') != 0x0e:
            raise ValueError('native initialization gate requires first command opcode0E')
        if self._read('native-result-00000001.ack', 1) != b'\x01':
            raise ValueError('native initialization began without startup acknowledgement')
        if self._read('native-peer-stopped.bin', 1) is not None:
            raise ValueError('native peer stopped before initialization gate completed')
        ready = self._read('native-command-00000002.ready', 1)
        if ready is not None and ready != b'\x01':
            raise ValueError('invalid native initialization ready marker')
        result = self._read('native-result-00000002.bin', 64)
        if ready and result is not None:
            if self.paused_at is not None:
                qmp.execute('cont')
            self.complete = True
            return 'native initialization settled; ARM virtual time released'
        if self.paused_at is None:
            qmp.execute('stop')
            self.paused_at = now
            return 'ARM virtual time paused for native initialization'
        if now-self.paused_at > self.timeout:
            raise ValueError('native initialization exceeded diagnostic wait')
        return None


class QMPError(RuntimeError):
    """A QEMU command failed while the QMP connection remains usable."""


class QMP:
    """One private connection, serialized commands and bounded response reads."""

    def __init__(self, path: Path):
        self.lock = threading.Lock()
        self.buffer = bytearray()
        self.sequence = 0
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(QMP_TIMEOUT)
        try:
            self.sock.connect(str(path))
            if "QMP" not in self._read(time.monotonic() + QMP_TIMEOUT):
                raise ConnectionError("QMP greeting is missing")
            self._execute("qmp_capabilities", {})
        except Exception:
            self.sock.close()
            self.sock = None
            raise

    def _close(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    def close(self):
        with self.lock:
            self._close()

    def _read(self, deadline):
        while b"\n" not in self.buffer:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("QMP response timed out")
            self.sock.settimeout(remaining)
            data = self.sock.recv(65536)
            if not data:
                raise ConnectionError("QMP connection closed")
            self.buffer.extend(data)
            if len(self.buffer) > 1024 * 1024:
                raise ValueError("QMP response exceeds the local size limit")
        line, _, remainder = self.buffer.partition(b"\n")
        self.buffer[:] = remainder
        result = json.loads(line)
        if not isinstance(result, dict):
            raise ValueError("QMP returned an invalid response")
        return result

    def _execute(self, name, arguments):
        if self.sock is None:
            raise ConnectionError("QMP connection is no longer available")
        self.sequence += 1
        ident = self.sequence
        request = {"execute": name, "id": ident}
        if arguments:
            request["arguments"] = arguments
        deadline = time.monotonic() + QMP_TIMEOUT
        self.sock.settimeout(QMP_TIMEOUT)
        self.sock.sendall(json.dumps(request).encode() + b"\n")
        while True:
            response = self._read(deadline)
            if "event" in response:
                continue
            if response.get("id") != ident:
                raise ValueError("QMP response did not match the request")
            if "error" in response:
                raise QMPError(response["error"].get("desc", "QEMU rejected the command"))
            if "return" not in response:
                raise ValueError("QMP response has no result")
            return response["return"]

    def execute(self, name, **arguments):
        with self.lock:
            try:
                return self._execute(name, arguments)
            except (OSError, ValueError):
                # A timed-out command is never replayed: replaying a key could
                # produce a second camera action. The owning launcher can stop.
                self._close()
                raise


def panel_png(data: bytes) -> tuple[bytes, dict]:
    """Convert QEMU's RGB P6 framebuffer to PNG using only the standard library."""
    if len(data) > MAX_FRAME_BYTES:
        raise ValueError("panel capture exceeds the local size limit")
    header = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255(?:\r\n|[ \t\r\n])", data)
    if header is None:
        raise ValueError("QEMU panel capture is not an 8-bit P6 image")
    width, height = map(int, header.groups())
    pixels = data[header.end():]
    if not (0 < width <= 8192 and 0 < height <= 8192) or len(pixels) != width * height * 3:
        raise ValueError("QEMU panel capture has invalid dimensions or truncated pixels")

    def chunk(kind, content):
        return (struct.pack(">I", len(content)) + kind + content +
                struct.pack(">I", zlib.crc32(kind + content) & 0xFFFFFFFF))

    stride = width * 3
    scanlines = b"".join(b"\0" + pixels[offset:offset + stride]
                         for offset in range(0, len(pixels), stride))
    png = (b"\x89PNG\r\n\x1a\n" +
           chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) +
           chunk(b"IDAT", zlib.compress(scanlines, 3)) + chunk(b"IEND", b""))
    return png, {"width": width, "height": height, "nonblack": any(pixels)}


class Camera:
    def __init__(self, qmp: QMP, temporary: Path):
        self.qmp = qmp
        self.capture_path = temporary / "panel.ppm"
        self.frame_lock = threading.Lock()
        self.frames = {}

    @property
    def frame(self):
        captured = self.frames.get(DISPLAY_HEADS["lcd"])
        return captured[2] if captured else None

    def panel(self, output="lcd"):
        head = DISPLAY_HEADS[output]
        with self.frame_lock:
            captured = self.frames.get(head)
            if captured is None or time.monotonic() - captured[0] >= 0.1:
                self.qmp.execute("screendump", filename=str(self.capture_path),
                                 device="vph", head=head, format="ppm")
                if self.capture_path.stat().st_size > MAX_FRAME_BYTES:
                    raise ValueError("panel capture exceeds the local size limit")
                png, frame = panel_png(self.capture_path.read_bytes())
                captured = self.frames[head] = (time.monotonic(), png, frame)
            return captured[1]

    def key(self, name):
        # QEMU owns the release timer, so a browser disconnect cannot leave
        # a key held. Only the listed camera bindings are reachable by HTTP.
        self.qmp.execute("send-key", keys=[{"type": "qcode", "data": KEYS[name]}],
                         **{"hold-time": KEY_HOLDS.get(name, HOLD_MS)})


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False

    def __init__(self, port, camera, *, log_keys=False):
        super().__init__(("127.0.0.1", port), Handler)
        self.camera = camera
        self.log_keys = log_keys
        self.timeout = 0.25
        actual_port = self.server_address[1]
        self.allowed_hosts = {f"127.0.0.1:{actual_port}", f"localhost:{actual_port}"}


class Handler(BaseHTTPRequestHandler):
    server_version = "FS5LocalUI"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(3)

    def log_message(self, *_):
        pass

    def send_bytes(self, status, body, content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_json(self, status, body):
        self.send_bytes(status, json.dumps(body).encode())

    def local_request(self):
        if self.headers.get("Host", "").lower() not in self.server.allowed_hosts:
            self.send_json(403, {"ok": False, "error": "Use the localhost URL printed by the launcher."})
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin not in {f"http://{host}" for host in self.server.allowed_hosts}:
            self.send_json(403, {"ok": False, "error": "Cross-origin requests are not accepted."})
            return False
        return True

    def do_GET(self):
        if not self.local_request():
            return
        path = urlsplit(self.path).path
        try:
            if path == "/":
                self.send_bytes(200, HTML.read_bytes(), "text/html; charset=utf-8")
            elif path == "/lcd.png":
                self.send_bytes(200, self.server.camera.panel(), "image/png")
            elif path in DISPLAY_PATHS:
                self.send_bytes(200, self.server.camera.panel(DISPLAY_PATHS[path]), "image/png")
            elif path == "/status":
                status = self.server.camera.qmp.execute("query-status")
                self.send_json(200, {"ok": True, "status": status.get("status"),
                       "panel": self.server.camera.frame, "hold_ms": HOLD_MS})
            elif path == "/research/rc-stream":
                # Fixed, read-only model observations. No arbitrary QMP or
                # synthetic consumer acknowledgement is exposed over HTTP.
                names = ("enabled", "remaining-requests", "received-words",
                         "waiting-for-consumer", "fault", "request-count",
                         "command-count", "consumed-count")
                values = {name: self.server.camera.qmp.execute(
                    "qom-get", path="/machine/rc-stream", property=name)
                    for name in names}
                self.send_json(200, {"ok": True, "scope": "Sequential model observations; no pixel completion proof.",
                                     "rc_stream": values})
            else:
                self.send_json(404, {"ok": False, "error": "Endpoint not found."})
        except (OSError, ValueError, QMPError) as exc:
            print(f"camui: GET {path} failed: {exc}", file=sys.stderr, flush=True)
            self.send_json(503, {"ok": False, "error": str(exc)})

    def do_POST(self):
        if not self.local_request():
            return
        if urlsplit(self.path).path != "/key":
            self.send_json(404, {"ok": False, "error": "Endpoint not found."})
            return
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            self.send_json(415, {"ok": False, "error": "Send application/json."})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 1024:
                self.send_json(400, {"ok": False, "error": "Invalid request body length."})
                return
            request = json.loads(self.rfile.read(size))
            if (not isinstance(request, dict) or set(request) != {"key"} or
                    not isinstance(request["key"], str) or request["key"] not in KEYS):
                self.send_json(400, {"ok": False, "error": "Unknown camera button."})
                return
        except (ValueError, UnicodeError):
            self.send_json(400, {"ok": False, "error": "Invalid JSON request."})
            return
        except OSError:
            self.send_json(408, {"ok": False, "error": "Request body timed out."})
            return
        try:
            self.server.camera.key(request["key"])
            if self.server.log_keys:
                stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
                print(f"{stamp} camui: sent {request['key']}", file=sys.stderr, flush=True)
            self.send_json(200, {"ok": True, "key": request["key"],
                                 "hold_ms": KEY_HOLDS.get(request["key"], HOLD_MS)})
        except (OSError, ValueError, QMPError) as exc:
            print(f"camui: camera key {request['key']} failed: {exc}", file=sys.stderr, flush=True)
            self.send_json(503, {"ok": False, "error": str(exc)})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qmp", required=True, type=Path, help="private QEMU Unix socket")
    parser.add_argument("--port", default=8765, type=int, help="localhost port; 0 selects a free port")
    parser.add_argument("--startup-timeout", default=30.0, type=float)
    parser.add_argument("--log-keys", action="store_true", help="record the dispatched camera buttons")
    parser.add_argument('--native-boot-dir',type=Path,help='diagnostic: pause ARM virtual time while the native Beaune peer boots')
    parser.add_argument('--pause-native-initialization', action='store_true',
                        help='diagnostic: also pause ARM for the first native initialization command')
    args = parser.parse_args(argv)
    if args.pause_native_initialization and args.native_boot_dir is None:
        parser.error('native initialization pause requires --native-boot-dir')
    if not hasattr(socket, "AF_UNIX") or sys.platform == "win32":
        parser.error("run this backend in Linux/WSL with the QEMU process")
    if not 0 <= args.port <= 65535:
        parser.error("port must be between 0 and 65535")
    if not math.isfinite(args.startup_timeout) or not 0 < args.startup_timeout <= 120:
        parser.error("startup timeout must be between 0 and 120 seconds")
    stopped = threading.Event()
    disconnected = threading.Event()
    previous_handlers = {}
    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        previous_handlers[signum] = signal.signal(signum, lambda *_: stopped.set())
    qmp = None
    try:
        deadline = time.monotonic() + args.startup_timeout
        while not stopped.is_set():
            try:
                qmp = QMP(args.qmp)
                break
            except (OSError, ValueError, QMPError) as exc:
                if time.monotonic() >= deadline:
                    print(f"camui: QMP startup failed: {exc}", file=sys.stderr, flush=True)
                    return 1
                stopped.wait(0.1)
        if qmp is None:
            return 0

        def monitor_connection():
            native_paused = False
            native_resumed = False
            pause_started = None
            gate = NativeInitializationGate(args.native_boot_dir) if args.pause_native_initialization else None
            while not stopped.wait(0.05 if args.native_boot_dir and
                                   (not native_resumed or (gate and not gate.complete)) else 0.75):
                try:
                    if args.native_boot_dir and not native_resumed:
                        if not native_paused and (args.native_boot_dir/'boot.json').is_file():
                            qmp.execute('stop')
                            native_paused = True
                            pause_started = time.monotonic()
                            print('camui: ARM virtual time paused for native Beaune startup',flush=True)
                        if native_paused and (args.native_boot_dir/'native-result-00000001.bin').is_file():
                            qmp.execute('cont')
                            native_resumed = True
                            print('camui: ARM resumed after native Beaune result publication',flush=True)
                        if native_paused and not native_resumed and time.monotonic()-pause_started > 240:
                            raise ValueError('native Beaune startup exceeded diagnostic wait')
                    if gate and native_resumed:
                        transition = gate.poll(qmp, time.monotonic())
                        if transition:
                            print('camui: '+transition, flush=True)
                    qmp.execute("query-status")
                except (OSError, ValueError, QMPError) as exc:
                    print(f"camui: QMP connection ended: {exc}", file=sys.stderr, flush=True)
                    disconnected.set()
                    stopped.set()

        with tempfile.TemporaryDirectory(prefix="fs5-camui-") as temporary:
            camera = Camera(qmp, Path(temporary))
            with LocalServer(args.port, camera, log_keys=args.log_keys) as server:
                monitor = threading.Thread(target=monitor_connection, daemon=True)
                monitor.start()
                print(f"FS5 camera UI: http://127.0.0.1:{server.server_address[1]}/", flush=True)
                try:
                    while not stopped.is_set():
                        server.handle_request()
                finally:
                    stopped.set()
                    monitor.join(timeout=QMP_TIMEOUT + 1)
        return 1 if disconnected.is_set() else 0
    except OSError as exc:
        print(f"camui: {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        stopped.set()
        if qmp is not None:
            qmp.close()
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)


if __name__ == "__main__":
    raise SystemExit(main())
