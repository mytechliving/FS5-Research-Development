# SPDX-License-Identifier: GPL-2.0-or-later
"""Runner controls. Fake child processes exercise the harness, not firmware boot."""
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from test_prepare import KEMCO, ext2_fixture, kernel_fixture, prepare

SPEC = importlib.util.spec_from_file_location(
    "fs5_run", Path(__file__).resolve().parents[1] / "tools" / "run.py")
run = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run)


class TranscriptTests(unittest.TestCase):
    def test_echoed_command_is_not_a_guest_result(self):
        text = "Linux version 3.0.27\r\n/# echo FS5_SMOKE_OK; uname -a\r\n"
        self.assertFalse(run.boot_succeeded(run.classify_transcript(text)))

    def test_marker_without_kernel_banner_does_not_pass(self):
        self.assertFalse(run.boot_succeeded(run.classify_transcript("FS5_SMOKE_OK\n")))

    def test_guest_result_requires_standalone_line(self):
        text = "[    0.000000] Linux version 3.0.27\r\nFS5_SMOKE_OK\r\nLinux sony 3.0.27 armv7l\r\n"
        self.assertTrue(run.boot_succeeded(run.classify_transcript(text)))

    def test_kernel_panic_overrides_marker(self):
        text = "Linux version 3.0.27\nFS5_SMOKE_OK\nKernel panic - not syncing\n"
        self.assertFalse(run.boot_succeeded(run.classify_transcript(text)))

    def test_kernel_exception_overrides_marker(self):
        text = "Linux version 3.0.27\nFS5_SMOKE_OK\nEntering exception monitor.\n"
        self.assertFalse(run.boot_succeeded(run.classify_transcript(text)))

    def test_shell_override_leaves_other_parameters_intact(self):
        result = run.command_line("mem=1024M@0x80000000@0 init=/sbin/init console=ttynull warm.mode=2", True)
        self.assertEqual(result.count("init="), 1)
        self.assertIn("init=/bin/sh", result)
        self.assertIn("mem=1024M@0x80000000@0", result)
        self.assertIn("warm.mode=2", result)
        self.assertIn("console=ttyAM0", result)
        self.assertIn("log_buf_len=128K", result)

    def test_shell_log_buffer_override_is_unique_and_stock_mode_preserves_it(self):
        original = "init=/sbin/init console=ttynull log_buf_len=64K warm.mode=2"
        self.assertEqual(run.command_line(original, False), original)
        result = run.command_line(original, True)
        self.assertEqual(result.count("log_buf_len="), 1)
        self.assertIn("log_buf_len=128K", result)
        self.assertIn("warm.mode=2", result)

    def test_shell_override_cannot_exceed_atag_limit(self):
        base = "init=/sbin/init console=ttynull x="
        text = base + "a" * (2999 - len(base))
        self.assertEqual(len(text), 2999)
        with self.assertRaisesRegex(ValueError, "ATAG limit"):
            run.command_line(text, True)

    def test_pcie_disable_is_explicit_and_limited_to_two_settings(self):
        original = "pcie.pwron=Y pcie.enable=Y pcie.refclk=9,2 mem=1024M@0x80000000@0"
        self.assertEqual(run.command_line(original, False), original)
        changed = run.command_line(original, False, True).split()
        self.assertEqual(set(changed), {"pcie.pwron=N", "pcie.enable=N", "pcie.refclk=9,2", "mem=1024M@0x80000000@0"})


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="fs5-runner-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name, data in (("kernel", kernel_fixture()), ("initrd", ext2_fixture()), ("kemco", KEMCO)):
            (self.root / name).write_bytes(data)
        self.inputs = self.root / "inputs"
        prepare.prepare(self.root / "kernel", self.root / "initrd", self.root / "kemco", self.inputs)

    def test_shell_command_does_not_modify_staged_inputs(self):
        before = (self.inputs / "cmdline.txt").read_bytes()
        command = run.build_command("/qemu path/qemu-system-arm", self.inputs, True)
        self.assertEqual(command[0], "/qemu path/qemu-system-arm")
        self.assertEqual(command[command.index("-M") + 1], "sony-fs5")
        self.assertIn("init=/bin/sh", command[command.index("-append") + 1])
        self.assertIn("-nic", command)
        self.assertEqual((self.inputs / "cmdline.txt").read_bytes(), before)
        prepare.check_inputs(self.inputs)

    def test_camera_command_keeps_stock_init_and_uses_uart2(self):
        kemco = self.root / "camera-kemco"
        kemco.write_bytes(KEMCO.replace(b"root=/dev/ram0", b"root=/dev/ram0 init=/sbin/init"))
        camera_inputs = self.root / "camera-inputs"
        prepare.prepare(self.root / "kernel", self.root / "initrd", kemco, camera_inputs)
        command = run.build_command("qemu", camera_inputs, camera_console=True)
        append = command[command.index("-append") + 1].split()
        self.assertIn("init=/sbin/init", append)
        self.assertEqual([value for value in append if value.startswith("console=")],
                         ["console=ttyAM1"])
        self.assertEqual([command[i + 1] for i, flag in enumerate(command) if flag == "-serial"],
                         ["null", "null", "stdio"])

    def test_camui_selects_stock_camera_with_browser_port(self):
        with mock.patch.object(run, "run_camera", return_value=0) as launch:
            self.assertEqual(run.main(["--qemu", sys.executable, "--camui"]), 0)
        self.assertEqual(launch.call_args.kwargs["camui_port"], 8765)
        self.assertFalse(launch.call_args.kwargs["display"])
        self.assertIsNone(launch.call_args.kwargs["output"])

    def test_panel_test_is_opt_in_for_the_camera_launch(self):
        with mock.patch.object(run, "run_camera", return_value=0) as launch:
            self.assertEqual(run.main(["--qemu", sys.executable, "--camui", "--panel-test"]), 0)
        self.assertTrue(launch.call_args.kwargs["panel_test"])
        stock = run.build_command("qemu", self.inputs, camera_console=True)
        test = run.build_command("qemu", self.inputs, camera_console=True, panel_test=True)
        self.assertNotIn("cxd90014-vph.panel-test=on", stock)
        self.assertEqual(test[test.index("-global") + 1], "cxd90014-vph.panel-test=on")

    def test_experimental_rc_stream_requires_explicit_opt_in(self):
        with mock.patch.object(run, "run_camera", return_value=0) as launch:
            self.assertEqual(run.main(["--qemu", sys.executable, "--camui",
                                       "--experimental-rc-stream"]), 0)
        self.assertTrue(launch.call_args.kwargs["experimental_rc_stream"])
        stock = run.build_command("qemu", self.inputs, camera_console=True)
        experimental = run.build_command("qemu", self.inputs, camera_console=True,
                                          experimental_rc_stream=True)
        options = [value for value in experimental if value.startswith((
            "cxd90014-mdma.", "fs5-rc-stream."))]
        self.assertEqual(options, [
            "cxd90014-mdma.linked-descriptors=on",
            "cxd90014-mdma.paced-requests=on",
            "fs5-rc-stream.enabled=on",
        ])
        self.assertFalse(any(value.startswith(("cxd90014-mdma.", "fs5-rc-stream."))
                             for value in stock))

    def test_virtual_imager_passes_camera_calibration_and_frame_timing(self):
        with mock.patch.object(run, "run_camera", return_value=0) as launch:
            self.assertEqual(run.main(["--qemu", sys.executable, "--camera", "--virtual-imager"]), 0)
        self.assertTrue(launch.call_args.kwargs["virtual_imager"])

        default = run.build_command("qemu", self.inputs, camera_console=True)
        virtual = run.build_command("qemu", self.inputs, camera_console=True, virtual_imager=True)
        self.assertEqual(default[default.index("-M") + 1], "sony-fs5")
        self.assertEqual(virtual[virtual.index("-M") + 1], "sony-fs5,virtual-imager=on")
        self.assertEqual([value for value in virtual if value.startswith("cxd90014-evsel.")], [
            "cxd90014-evsel.late-src=30", "cxd90014-evsel.late-us=500",
            "cxd90014-evsel.late-src2=23", "cxd90014-evsel.late-us2=250",
        ])

    def test_sensor_input_selects_chart_or_image_and_enables_virtual_imager(self):
        with mock.patch.object(run, "run_camera", return_value=0) as launch:
            self.assertEqual(run.main(["--qemu", sys.executable, "--camera", "--sensor-input"]), 0)
        self.assertEqual(launch.call_args.kwargs["sensor_input"], "chart")

        command = run.build_command("qemu", self.inputs, sensor_input="chart")
        self.assertEqual(command[command.index("-M") + 1],
                         "sony-fs5,sensor-input=chart,virtual-imager=on")
        image = self.root / "my,input.ppm"
        image.write_bytes(b"P6\n1 1\n255\n\xff\x00\xff")
        command = run.build_command("qemu", self.inputs, sensor_input=str(image))
        self.assertIn("my,,input.ppm,virtual-imager=on", command[command.index("-M") + 1])
        with self.assertRaisesRegex(ValueError, "sensor image must be an existing P6 PPM file"):
            run.build_command("qemu", self.inputs, sensor_input=str(self.root / "missing.ppm"))

    def test_camui_can_keep_sdl_windows_and_use_a_free_port(self):
        with mock.patch.object(run, "run_camera", return_value=0) as launch:
            self.assertEqual(run.main(["--qemu", sys.executable, "--camui", "--camui-port",
                                       "0", "--display"]), 0)
        self.assertEqual(launch.call_args.kwargs["camui_port"], 0)
        self.assertTrue(launch.call_args.kwargs["display"])

    def test_changed_input_prevents_command_generation(self):
        (self.inputs / "kernel.bin").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            run.build_command("qemu", self.inputs)

    def test_logical_camera_dump_is_not_accepted_as_qemu_nand(self):
        nand = self.root / "logical.bin"
        with nand.open("wb") as stream:
            stream.truncate(483 * 1024 * 1024)
        with self.assertRaisesRegex(ValueError, "logical camera dump"):
            run.build_command("qemu", self.inputs, nand=nand)

    def test_nand_directory_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "regular QEMU backing file"):
            run.build_command("qemu", self.inputs, nand=self.root)

    def test_existing_virtual_nand_always_uses_snapshot_and_escapes_commas(self):
        nand = self.root / "virtual,fs5.nand"
        with nand.open("wb") as stream:
            stream.truncate(run.NAND_BYTES)
        command = run.build_command("qemu", self.inputs, shell=True, nand=nand)
        machine = command[command.index("-M") + 1]
        self.assertIn("virtual,,fs5.nand", machine)
        self.assertIn(",nand-snapshot=on,nand-bootstrap=on", machine)
        self.assertNotIn("nand-snapshot=off", machine)
        self.assertNotIn("provision=", machine)
        self.assertEqual(nand.stat().st_size, 537_935_872)

    def test_session_options_reach_the_native_launch(self):
        nand = self.root / "profile.nand"
        with nand.open("wb") as stream:
            stream.truncate(run.NAND_BYTES)
        sd_card = self.root / "my,card.img"
        sd_card.write_bytes(bytes(512))
        command = run.build_command("qemu", self.inputs, nand=nand, writable_nand=True,
                                    video_signal=True, sd_card=sd_card, sd_class10=True)
        self.assertIn("nand-snapshot=off,nand-bootstrap=on,nand-persist=on",
                      command[command.index("-M") + 1])
        self.assertIn("cxd90014-vph.fs5-video-signal=on", command)
        self.assertTrue(command[command.index("-drive") + 1].endswith("my,,card.img"))
        self.assertIn("sd-card.speed-class=10", command)
        with self.assertRaisesRegex(ValueError, "different image files"):
            run.build_command("qemu", self.inputs, nand=nand, sd_card=nand)


@unittest.skipUnless(os.name == "posix", "selectors on child pipes require Linux/WSL")
class ProcessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="fs5-smoke-control-")
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name) / "result"

    def child(self, code, timeout=2):
        return run.run_smoke([sys.executable, "-u", "-c", code], self.output, timeout)

    def test_persistent_profile_uses_a_separate_exclusive_image(self):
        seed = self.output.with_suffix(".nand")
        seed.write_bytes(b"seed")
        with mock.patch.object(run, "NAND_BYTES", 4):
            with run.persistent_nand(seed, self.output) as nand:
                self.assertEqual(nand.read_bytes(), b"seed")
                with self.assertRaisesRegex(ValueError, "already in use"):
                    with run.persistent_nand(seed, self.output):
                        self.fail("second writer acquired the profile")
                nand.write_bytes(b"save")
            with run.persistent_nand(seed, self.output) as nand:
                self.assertEqual(nand.read_bytes(), b"save")
        self.assertEqual(seed.read_bytes(), b"seed")

    def test_interactive_failure_preserves_serial_and_exit_status(self):
        self.output.mkdir()
        command = [sys.executable, "-c", "import sys; sys.stderr.write('device failed\\n'); sys.exit(3)"]
        terminal = io.BytesIO()
        with mock.patch.object(run.sys, "stdout", mock.Mock(buffer=terminal)):
            self.assertEqual(run.run_session(command, self.output), 3)
        self.assertEqual(terminal.getvalue(), b"device failed\n")
        self.assertEqual((self.output / "serial.log").read_bytes(), terminal.getvalue())
        report = json.loads((self.output / "result.json").read_text())
        self.assertEqual(report["reason"], "qemu_exited")
        self.assertEqual(report["exit_code"], 3)
        self.assertTrue(report["cleanup_complete"])

    def test_interactive_child_success_is_recorded(self):
        result = self.child("import sys,time; print('Linux version 3.0.27'); print('/ # ',end='',flush=True); command=sys.stdin.readline(); print(command.strip()); print('FS5_SMOKE_OK'); time.sleep(10)")
        self.assertTrue(result["passed"])
        self.assertEqual(result["reason"], "guest_shell_verified")
        self.assertGreater(result["commands_sent"], 0)
        self.assertEqual(json.loads((self.output / "result.json").read_text())["passed"], True)
        self.assertIn("FS5_SMOKE_OK", (self.output / "serial.log").read_text())

    def test_echo_only_child_times_out_and_is_stopped(self):
        before = time.monotonic()
        result = self.child("import sys,time; print('Linux version 3.0.27'); print('/ # ',end='',flush=True); print(sys.stdin.readline().strip()); time.sleep(10)", timeout=0.3)
        self.assertFalse(result["passed"])
        self.assertEqual(result["reason"], "timeout")
        self.assertLess(time.monotonic() - before, 3)
        self.assertIsNotNone(result["qemu_returncode"])

    def test_early_failure_captured(self):
        result = self.child("import sys; print('qemu: unknown machine'); sys.exit(2)")
        self.assertFalse(result["passed"])
        self.assertEqual(result["reason"], "qemu_exited")
        self.assertEqual(result["qemu_returncode"], 2)

    def test_root_mount_without_shell_is_not_success(self):
        result = self.child("print('Linux version 3.0.27'); print('VFS: Mounted root (ext2 filesystem)');")
        self.assertFalse(result["passed"])
        self.assertTrue(result["milestones"]["root_filesystem_mounted"])

    def test_kernel_banner_does_not_trigger_early_input(self):
        code = ("import select,sys; print('Linux version 3.0.27',flush=True); "
                "early=bool(select.select([sys.stdin],[],[],0.2)[0]); "
                "print('EARLY_INPUT='+str(early)); print('/ # ',end='',flush=True); "
                "command=sys.stdin.readline(); print(command.strip()); print('FS5_SMOKE_OK',flush=True)")
        result = self.child(code)
        self.assertTrue(result["passed"])
        self.assertIn("EARLY_INPUT=False", (self.output / "serial.log").read_text())

    def test_marker_during_timeout_cleanup_does_not_pass(self):
        code = ("import signal,sys,time; "
                "signal.signal(signal.SIGTERM, lambda *args: (print('FS5_SMOKE_OK', flush=True),sys.exit(0))); "
                "print('Linux version 3.0.27',flush=True); time.sleep(10)")
        result = self.child(code, timeout=0.3)
        self.assertEqual(result["reason"], "timeout")
        self.assertTrue(result["milestones"]["guest_shell_marker"])
        self.assertFalse(result["passed"])

    def test_failed_process_after_marker_does_not_pass(self):
        result = self.child("import signal,sys,time; signal.signal(signal.SIGTERM, lambda *args: sys.exit(3)); print('Linux version 3.0.27'); print('FS5_SMOKE_OK'); time.sleep(10)")
        self.assertFalse(result["passed"])
        self.assertEqual(result["reason"], "qemu_failed_after_marker")

    def test_missing_binary_records_launch_error(self):
        result = run.run_smoke(["/no/such/fs5/qemu"], self.output, timeout=1)
        self.assertFalse(result["passed"])
        self.assertEqual(result["reason"], "launch_error")
        self.assertIn("error", result)

    def test_second_cleanup_timeout_preserves_result(self):
        code = "import time; print('Entering exception monitor.',flush=True); time.sleep(10)"
        timeouts = [subprocess.TimeoutExpired("child", 2), subprocess.TimeoutExpired("child", 5)]
        with mock.patch.object(run.subprocess.Popen, "communicate", side_effect=timeouts):
            result = self.child(code)
        self.assertFalse(result["passed"])
        self.assertEqual(result["reason"], "cleanup_timeout")
        self.assertTrue(result["cleanup_complete"])
        self.assertEqual(json.loads((self.output / "result.json").read_text())["passed"], False)


if __name__ == "__main__":
    unittest.main()
