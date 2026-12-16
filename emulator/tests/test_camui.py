# SPDX-License-Identifier: GPL-2.0-or-later
"""Browser input routing and pixel preservation checks."""
from contextlib import redirect_stderr
import http.client
import importlib.util
import io
import json
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest import mock
import zlib


SPEC = importlib.util.spec_from_file_location(
    "fs5_camui", Path(__file__).resolve().parents[1] / "tools" / "camui.py")
camui = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(camui)


class FrameTests(unittest.TestCase):
    def test_png_preserves_pixels_that_start_with_whitespace(self):
        pixels = b"\x0a\x20\x0d\x55\x66\x77"
        png, info = camui.panel_png(b"P6\n2 1\n255\n" + pixels)
        self.assertEqual(info, {"width": 2, "height": 1, "nonblack": True})
        length, kind = struct.unpack_from(">I4s", png, 33)
        self.assertEqual(kind, b"IDAT")
        self.assertEqual(zlib.decompress(png[41:41 + length]), b"\x00" + pixels)

    def test_viewfinder_shares_primary_scanout_and_hdmi_uses_line_output(self):
        def screenshot(command, *, filename, device, head, format):
            self.assertEqual((command, device, format), ("screendump", "vph", "ppm"))
            rgb = bytes((head * 255, 0, 0))
            Path(filename).write_bytes(b"P6\n1 1\n255\n" + rgb)

        qmp = mock.Mock()
        qmp.execute.side_effect = screenshot
        with tempfile.TemporaryDirectory() as directory:
            camera = camui.Camera(qmp, Path(directory))
            self.assertEqual(camera.panel("lcd"), camera.panel("viewfinder"))
            self.assertNotEqual(camera.panel("lcd"), camera.panel("hdmi"))
            self.assertEqual(camera.frame, {"width": 1, "height": 1, "nonblack": False})
        self.assertEqual([call.kwargs["head"] for call in qmp.execute.call_args_list], [0, 1])


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.camera = mock.Mock()
        self.server = camui.LocalServer(0, self.camera)
        worker = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)

    def send(self, path, body, **headers):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
        try:
            connection.request("POST", path, json.dumps(body),
                               {"Content-Type": "application/json", **headers})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_only_fixed_camera_buttons_reach_camera(self):
        keys = ("menu", "up", "down", "left", "right", "select", "status",
                "picture-profile", "display", "thumbnail", "record")
        for key in keys:
            with self.subTest(key=key):
                status, body = self.send("/key", {"key": key})
                self.assertEqual(status, 200)
                self.assertEqual(body["key"], key)
        self.assertEqual(self.send("/key", {"key": "space"})[0], 400)
        self.assertEqual(self.send("/hmp", {"cmd": "quit"})[0], 404)
        self.assertEqual(self.camera.key.call_args_list,
                         [mock.call(key) for key in keys])

    def test_cross_origin_cannot_send_input(self):
        status, _ = self.send("/key", {"key": "menu"}, Origin="https://example.invalid")
        self.assertEqual(status, 403)
        self.camera.key.assert_not_called()

    def test_rc_research_endpoint_only_reads_fixed_model_properties(self):
        self.camera.qmp.execute.return_value = 0
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
        try:
            connection.request('GET','/research/rc-stream?property=arbitrary')
            response=connection.getresponse();body=json.loads(response.read())
            self.assertEqual(response.status,200)
            self.assertEqual(len(body['rc_stream']),8)
            for call in self.camera.qmp.execute.call_args_list:
                self.assertEqual(call.args,('qom-get',))
                self.assertEqual(call.kwargs['path'],'/machine/rc-stream')
                self.assertIn(call.kwargs['property'],body['rc_stream'])
                self.assertNotEqual(call.kwargs['property'],'arbitrary')
            self.camera.key.assert_not_called()
        finally:
            connection.close()

    def test_debug_log_records_the_dispatched_camera_button(self):
        self.server.log_keys = True
        messages = io.StringIO()
        with redirect_stderr(messages):
            self.assertEqual(self.send("/key", {"key": "down"})[0], 200)
        self.assertIn("camui: sent down", messages.getvalue())


class NativeInitializationGateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        self.qmp = mock.Mock()
        self.gate = camui.NativeInitializationGate(self.path, timeout=10)

    def marker(self, name, data=b'\x01'):
        (self.path/name).write_bytes(data)

    def command(self):
        self.marker('native-result-00000001.ack')
        self.marker('native-command-00000001.bin', b'\x00\x00\x00\x0e'+bytes(60))

    def test_waits_for_command_without_stopping(self):
        self.assertIsNone(self.gate.poll(self.qmp,0))
        self.qmp.execute.assert_not_called()

    def test_consumption_and_result_alone_do_not_release_time(self):
        self.command()
        self.gate.poll(self.qmp,0)
        self.marker('native-command-00000001.ack')
        self.marker('native-result-00000002.bin',bytes(64))
        self.gate.poll(self.qmp,1)
        self.assertEqual(self.qmp.execute.call_args_list,[mock.call('stop')])
        self.marker('native-command-00000002.ready')
        self.gate.poll(self.qmp,2)
        self.assertTrue(self.gate.complete)
        self.assertEqual(self.qmp.execute.call_args_list,[mock.call('stop'),mock.call('cont')])

    def test_idle_without_result_does_not_release_time(self):
        self.command()
        self.marker('native-command-00000002.ready')
        self.gate.poll(self.qmp,0)
        self.assertFalse(self.gate.complete)
        self.qmp.execute.assert_called_once_with('stop')

    def test_already_settled_does_not_stop_or_repeat(self):
        self.command()
        self.marker('native-command-00000002.ready')
        self.marker('native-result-00000002.bin',bytes(64))
        self.gate.poll(self.qmp,0)
        self.assertTrue(self.gate.complete)
        self.gate.poll(self.qmp,1)
        self.qmp.execute.assert_not_called()

    def test_timeout_and_native_boundary_do_not_resume(self):
        self.command()
        self.gate.poll(self.qmp,0)
        with self.assertRaisesRegex(ValueError,'exceeded'):
            self.gate.poll(self.qmp,11)
        self.marker('native-peer-stopped.bin')
        with self.assertRaisesRegex(ValueError,'stopped'):
            self.gate.poll(self.qmp,12)
        self.assertEqual(self.qmp.execute.call_args_list,[mock.call('stop')])

    def test_wrong_command_and_unacknowledged_boot_are_rejected(self):
        self.marker('native-command-00000001.bin',bytes(64))
        with self.assertRaisesRegex(ValueError,'opcode0E'):
            self.gate.poll(self.qmp,0)
        self.marker('native-command-00000001.bin',b'\x00\x00\x00\x0e'+bytes(60))
        with self.assertRaisesRegex(ValueError,'startup acknowledgement'):
            self.gate.poll(self.qmp,1)
        self.qmp.execute.assert_not_called()

    def test_malformed_ready_marker_is_rejected(self):
        self.command()
        self.marker('native-command-00000002.ready',b'\x00')
        with self.assertRaisesRegex(ValueError,'ready marker'):
            self.gate.poll(self.qmp,0)
        self.qmp.execute.assert_not_called()
