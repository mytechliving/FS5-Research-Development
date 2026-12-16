# SPDX-License-Identifier: GPL-2.0-or-later
"""Native checks for FS5 display sources and the modeled DCD handoff.

These test device-model routing, guest-memory composition, and source
priorities, not physical compressed-image decoding or the stock CAMERA/PAINT
colour-bar command.
"""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import test_input as harness


@unittest.skipUnless(os.name == "posix" and harness.QEMU,
                     "requires FS5_QEMU in Linux/WSL")
class NativeVideoTests(unittest.TestCase):
    connect = harness.NativeInputTests.connect
    stop = harness.NativeInputTests.stop
    receive_qmp = harness.NativeInputTests.receive_qmp
    execute = harness.NativeInputTests.execute
    qtest_command = harness.NativeInputTests.qtest_command

    def setUp(self):
        original = harness.run.build_command
        sensor_test = self._testMethodName == "test_sensor_dcd_handoff_preserves_osd_and_gates"

        def command(*args, **kwargs):
            if sensor_test:
                # The input harness creates its private directory before
                # building the command. No user image or session is touched.
                fixture = Path(self.directory.name) / "sensor.ppm"
                fixture.write_bytes(b"P6\n2 2\n255\n" + bytes((128, 128, 128)) * 4)
                kwargs["sensor_input"] = str(fixture)
            result = original(*args, **kwargs)
            if "-no-reboot" in result:
                result.remove("-no-reboot")
            if not sensor_test and self._testMethodName != "test_disabled_is_black_and_rejects_bars":
                result += ["-global", "cxd90014-vph.fs5-video-signal=on"]
            return result

        with patch.object(harness.run, "build_command", side_effect=command):
            harness.NativeInputTests.setUp(self)
        self.path = "/machine/peripheral/vph"

    def write(self, offset, value):
        self.qtest_command(f"writel {0xf3440000 + offset:#x} {value:#x}")

    def source(self):
        return self.execute("qom-get", {"path": self.path,
                                        "property": "fs5-video-source"})

    def bars(self, value):
        self.execute("qom-set", {"path": self.path,
                                  "property": "fs5-color-bars", "value": value})

    def frame(self):
        path = Path(self.directory.name) / "frame.ppm"
        self.execute("screendump", {"device": "vph", "head": 0,
                                    "filename": str(path), "format": "ppm"})
        raw = path.read_bytes()
        header, width, depth, pixels = raw.split(b"\n", 3)
        self.assertEqual((header, width, depth), (b"P6", b"640 480", b"255"))
        self.assertEqual(len(pixels), 640 * 480 * 3)
        return pixels

    def test_disabled_is_black_and_rejects_bars(self):
        self.write(0x144, 2)
        self.assertEqual(self.source(), "disabled")
        self.assertFalse(any(self.frame()))
        # HMP reports a QOM error without changing the property.
        result = self.execute("human-monitor-command", {
            "command-line": "qom-set /machine/peripheral/vph fs5-color-bars true"})
        self.assertIn("require", result)
        self.assertFalse(self.execute("qom-get", {
            "path": self.path, "property": "fs5-color-bars"}))

    def test_scene_preserves_native_osd_and_guest_registers(self):
        self.assertEqual(self.source(), "output-inactive")
        self.assertFalse(any(self.frame()))
        self.write(0x144, 2)
        scene = self.frame()
        self.assertEqual(self.source(), "simulated-scene")
        self.assertGreater(len(set(scene)), 32)
        self.qtest_command("writel 0xf3402010 1")
        self.qtest_command("clock_step 66734000")
        advanced = self.frame()
        self.assertNotEqual(scene, advanced, "scene must follow virtual frames")
        scene = advanced
        # One opaque red RGBA4444 pixel and one fully transparent pixel.
        self.qtest_command("write 0x90000000 4 0x0ff00000")
        for offset, value in ((0x1320, 0x90000000), (0x1324, 4),
                              (0x132c, 0), (0x1348, 4), (0x1300, 3)):
            self.write(offset, value)
        overlay = self.frame()
        self.assertEqual(overlay[:3], b"\xff\x00\x00")
        self.assertEqual(overlay[3:], scene[3:])
        self.assertEqual(self.qtest_command("readl 0x90000000"), 0x0000f00f)
        self.assertEqual(self.qtest_command("readl 0xf3441220"), 0)
        self.assertEqual(self.qtest_command("readl 0xf3440144"), 2)

    def test_sensor_dcd_handoff_preserves_osd_and_gates(self):
        def arm_iib(group, channel, control, line_bytes, lines):
            address = group + 0x200 + channel * 0x80
            for offset, value in ((0x20, 0x60000000), (0x24, line_bytes),
                                  (0x28, 0), (0x2c, lines - 1), (0, control)):
                self.qtest_command(f"writel {address + offset:#x} {value:#x}")

        # Native VPH reader IDs 51/56 are physical indices 0/6. Their
        # compressed row windows overlap by 128 bytes within a 1920-byte pitch.
        for channel, base in ((0, 0x90001000), (6, 0x90001380)):
            offset = 0x1200 + channel * 0x80
            for register, value in ((0x20, base), (0x24, 0x400),
                                     (0x28, 0x380), (0x2c, 539), (0, 2)):
                self.write(offset + register, value)
        for bank in (0x2000, 0x8000):
            for offset, value in ((0x18, 0), (0x28, 0x400),
                                  (0x2c, 540), (0x48, 1)):
                self.write(bank + offset, value)
        self.write(0x144, 3)
        for offset, expected in ((0x1200, 2), (0x1500, 2), (0x2048, 1),
                                 (0x8048, 1), (0x2018, 0), (0x8018, 0),
                                 (0x2028, 0x400), (0x8028, 0x400),
                                 (0x202c, 540), (0x802c, 540)):
            self.assertEqual(self.qtest_command(f"readl {0xf3440000 + offset:#x}"),
                             expected, f"paired DCD register {offset:#x}")
        self.assertEqual(self.source(), "dcd-awaiting-frame")
        self.assertFalse(any(self.frame()), "DCD must not invent a source frame")

        # Sensor availability alone does not complete the VFX display route.
        arm_iib(0xf3002000, 4, 0x803, 0x9a0, 1242)
        arm_iib(0xf3102000, 4, 0x10803, 0x9a0, 1242)
        self.qtest_command("clock_step 34000000")
        self.assertEqual(self.source(), "dcd-awaiting-frame")
        arm_iib(0xf3800000, 0, 0x30803, 1920, 540)
        arm_iib(0xf3800000, 3, 0x40803, 1920, 539)
        self.qtest_command("clock_step 3000000")
        self.assertEqual(self.source(), "dcd-awaiting-frame",
                         "mismatched VFX geometry must not publish a frame")

        arm_iib(0xf3800000, 0, 0x30803, 1920, 540)
        arm_iib(0xf3800000, 3, 0x40803, 1920, 540)
        self.qtest_command("clock_step 3000000")
        self.assertEqual(self.source(), "sensor-dcd")
        scene = bytes((128, 128, 128)) * (640 * 480)
        self.assertEqual(self.frame(), scene)

        self.write(0x8048, 0)
        self.assertNotEqual(self.source(), "sensor-dcd")
        self.assertFalse(any(self.frame()), "both DCD banks must be enabled")
        self.write(0x8048, 1)
        self.assertEqual(self.frame(), scene)

        # Real guest RGBA4444 pixels compose over the decoded sensor image.
        self.qtest_command("write 0x90000000 4 0x0ff00000")
        for offset, value in ((0x1320, 0x90000000), (0x1324, 4),
                              (0x132c, 0), (0x1348, 4), (0x1300, 3)):
            self.write(offset, value)
        overlay = self.frame()
        self.assertEqual(overlay[:3], b"\xff\x00\x00")
        self.assertEqual(overlay[3:], scene[3:])
        self.assertEqual(self.qtest_command("readl 0x90000000"), 0x0000f00f)
        self.assertEqual(self.qtest_command("readl 0x90001000"), 0)
        self.assertEqual(self.qtest_command("readl 0xf3441220"), 0x90001000)
        self.assertEqual(self.qtest_command("readl 0xf3441520"), 0x90001380)

        self.write(0x5100, 0x11)
        self.assertEqual(self.source(), "panel-test")
        bars = self.frame()
        expected = ((191, 191, 191), (191, 191, 0), (0, 191, 191),
                    (0, 191, 0), (191, 0, 191), (191, 0, 0),
                    (0, 0, 191), (0, 0, 0))
        for index, rgb in enumerate(expected):
            self.assertEqual(bars[index * 80 * 3:index * 80 * 3 + 3], bytes(rgb))
        self.write(0x5100, 0)
        self.assertEqual(self.frame(), overlay)

        # A stopped producer cannot leave a permanent sensor background.
        self.qtest_command("clock_step 151000000")
        self.assertEqual(self.source(), "dcd-awaiting-frame")
        expired = self.frame()
        self.assertEqual(expired[:3], b"\xff\x00\x00")
        self.assertFalse(any(expired[3:]), "native OSD survives source expiry")
        self.write(0x1320, 0)
        self.assertFalse(any(self.frame()))
        self.execute("system_reset")
        self.assertEqual(self.source(), "disabled")
        self.assertFalse(any(self.frame()))

    def test_runtime_bars_yuv_priority_and_panel_test_priority(self):
        self.write(0x144, 2)
        scene = self.frame()
        self.bars(True)
        bars = self.frame()
        self.assertEqual(self.source(), "simulated-bars")
        self.assertNotEqual(scene, bars)
        expected = ((191,191,191),(191,191,0),(0,191,191),(0,191,0),
                    (191,0,191),(191,0,0),(0,0,191),(0,0,0))
        for index, rgb in enumerate(expected):
            self.assertEqual(bars[index * 80 * 3:index * 80 * 3 + 3], bytes(rgb))
        self.bars(False)
        self.assertEqual(self.frame(), scene)
        # Actual guest luma replaces simulation, even with manual bars selected.
        self.qtest_command("write 0x90001000 2 0x2020")
        for offset, value in ((0x1220, 0x90001000), (0x1224, 2),
                              (0x122c, 0), (0x144, 3)):
            self.write(offset, value)
        self.bars(True)
        self.assertEqual(self.source(), "guest-yuv")
        self.assertEqual(self.frame(), bytes((32,32,32)) * (640 * 480))
        # Native panel-output diagnostic takes priority over either image source.
        self.write(0x5100, 0x11)
        self.assertEqual(self.source(), "panel-test")
        self.assertEqual(self.frame(), bars)
        self.write(0x5100, 0)
        self.assertEqual(self.source(), "guest-yuv")
        self.execute("system_reset")
        self.assertFalse(self.execute("qom-get", {
            "path": self.path, "property": "fs5-color-bars"}))
        self.assertEqual(self.source(), "output-inactive")


if __name__ == "__main__":
    unittest.main()
