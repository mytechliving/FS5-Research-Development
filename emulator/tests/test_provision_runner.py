# SPDX-License-Identifier: GPL-2.0-or-later
"""Host preflight and bounded-process controls; no physical camera access."""
import importlib.util
import json
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from test_prepare import prepare, kernel_fixture, ext2_fixture, KEMCO
from test_provision import provision as builder, fixture_entries

SPEC = importlib.util.spec_from_file_location(
    "fs5_host_provision", Path(__file__).resolve().parents[1] / "tools" / "provision.py")
host = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(host)
SUCCESS = "Linux version 3.0.27\nFS5_PROVISION_ROM_OK\nFS5_NAND_COPY_START\nFS5_NAND_COPY_BYTES=506462208\nFS5_NAND_VERIFY_BYTES=506462208\nFS5_NAND_PROVISION_OK\n"


def helper_fixture():
    data = bytearray(88)
    data[:7] = b"\x7fELF\x01\x01\x01"
    struct.pack_into("<HHIII", data, 16, 2, 40, 1, 0x10054, 52)
    struct.pack_into("<I", data, 36, 0x05000000)
    struct.pack_into("<HHH", data, 40, 52, 32, 1)
    struct.pack_into("<8I", data, 52, 1, 0, 0x10000, 0x10000, 88, 88, 5, 4096)
    data[84:] = b"\x1e\xff\x2f\xe1"
    return bytes(data)


class ProvisionPreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="fs5-provision-preflight-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.inputs = self.root / "inputs"
        for name, data in (("kernel", kernel_fixture()), ("initrd", ext2_fixture()), ("kemco", KEMCO)):
            (self.root / name).write_bytes(data)
        self.manifest = prepare.prepare(self.root / "kernel", self.root / "initrd", self.root / "kemco", self.inputs)
        self.cpio = self.root / "provision.cpio"
        script = (host.ROOT / "provision" / "init.sh").read_bytes().replace(b"\r\n", b"\n")
        self.write_cpio(script)

    def write_cpio(self, script):
        helper = helper_fixture()
        archive, entries = builder.build_archive(fixture_entries(), script, helper)
        self.cpio.write_bytes(archive)
        source = self.manifest["files"]["initrd.img"]
        info = {"cpio_bytes": len(archive), "cpio_sha256": prepare.digest(archive),
                "source_bytes": source["bytes"], "source_sha256": source["sha256"],
                "physical_camera_access": False, "required_cmdline_token": host.TOKEN,
                "logical_image_pa": "0x40000000", "logical_image_bytes": host.LOGICAL_BYTES,
                "helper_bytes": len(helper), "helper_sha256": prepare.digest(helper),
                "entries": entries}
        self.cpio.with_suffix(".cpio.json").write_text(json.dumps(info))

    def test_cpio_manifest_and_current_guarded_script_validate(self):
        result = host.check_initramfs(self.cpio, self.manifest)
        self.assertEqual(result["sha256"], prepare.digest(self.cpio.read_bytes()))

    def test_stale_guest_script_requires_regeneration(self):
        self.write_cpio(b"#!/bin/sh\necho FS5_NAND_PROVISION_OK\n")
        with self.assertRaisesRegex(ValueError, "stale"):
            host.check_initramfs(self.cpio, self.manifest)

    def test_tampered_cpio_rejected(self):
        data = bytearray(self.cpio.read_bytes())
        data[200] ^= 1
        self.cpio.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "hash or size"):
            host.check_initramfs(self.cpio, self.manifest)

    def test_wrong_source_initrd_rejected(self):
        self.manifest["files"]["initrd.img"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "different FS5 inputs"):
            host.check_initramfs(self.cpio, self.manifest)

    def test_short_dump_rejected(self):
        dump = self.root / "short-dump"
        dump.write_bytes(b"82461.00")
        with self.assertRaisesRegex(ValueError, "483 MiB"):
            host.check_dump(dump)

    def test_wrong_sdm_header_rejected_before_hashing(self):
        dump = self.root / "wrong-header"
        with dump.open("wb") as stream:
            stream.truncate(host.LOGICAL_BYTES)
        with self.assertRaisesRegex(ValueError, "SDM 1.00"):
            host.check_dump(dump)

    def test_model_geometry_constant(self):
        self.assertEqual(host.NAND_BYTES, 537_935_872)
        self.assertEqual(host.LOGICAL_BYTES, 506_462_208)

    def test_commas_in_qemu_properties_are_escaped(self):
        command = host.build_command("qemu", self.inputs, self.cpio, self.root / "dump,a.bin", self.root / "partial,b")
        machine = command[command.index("-M") + 1]
        self.assertIn("dump,,a.bin", machine)
        self.assertIn("partial,,b", machine)
        self.assertIn("nand-snapshot=off", machine)
        cmdline = command[command.index("-append") + 1]
        self.assertIn("init=/init", cmdline)
        self.assertIn("console=ttyAM0", cmdline)
        self.assertIn("pcie.pwron=N", cmdline)
        self.assertIn("pcie.enable=N", cmdline)
        self.assertNotIn("init=/sbin/init", cmdline)

    @unittest.skipUnless(os.name == "posix", "host runner requires WSL/Linux")
    def test_existing_output_rejected_before_any_launch_or_logs(self):
        output, logs = self.root / "preserve.nand", self.root / "logs"
        output.write_bytes(b"keep original")
        with mock.patch.object(host, "run_guest") as launch:
            with self.assertRaisesRegex(ValueError, "must not already exist"):
                host.provision("qemu", self.inputs, self.root / "missing", self.cpio, output, logs)
        launch.assert_not_called()
        self.assertEqual(output.read_bytes(), b"keep original")
        self.assertFalse(logs.exists())

    def test_publishing_never_overwrites_new_destination(self):
        partial, output = self.root / "partial", self.root / "existing"
        partial.write_bytes(b"candidate")
        output.write_bytes(b"keep original")
        with mock.patch.object(host, "NAND_BYTES", len(b"candidate")):
            with self.assertRaisesRegex(ValueError, "not overwritten"):
                host.publish(partial, output)
        self.assertEqual(output.read_bytes(), b"keep original")
        self.assertEqual(partial.read_bytes(), b"candidate")

    def test_successful_publication_is_exclusive_and_preserves_bytes(self):
        partial, output = self.root / "partial", self.root / "final.nand"
        partial.write_bytes(b"candidate")
        with mock.patch.object(host, "NAND_BYTES", len(b"candidate")):
            result = host.publish(partial, output)
        self.assertFalse(partial.exists())
        self.assertEqual(output.read_bytes(), b"candidate")
        self.assertEqual(result["sha256"], prepare.digest(b"candidate"))

    def test_publication_collision_after_precheck_does_not_overwrite(self):
        partial, output = self.root / "partial", self.root / "collision.nand"
        partial.write_bytes(b"candidate")
        real_link = os.link
        def colliding_link(source, destination):
            Path(destination).write_bytes(b"created concurrently")
            return real_link(source, destination)
        with mock.patch.object(host, "NAND_BYTES", len(b"candidate")), mock.patch.object(host.os, "link", side_effect=colliding_link):
            with self.assertRaises(FileExistsError):
                host.publish(partial, output)
        self.assertEqual(output.read_bytes(), b"created concurrently")
        self.assertEqual(partial.read_bytes(), b"candidate")


class ProvisionMarkerTests(unittest.TestCase):
    def test_complete_copy_evidence(self):
        self.assertTrue(host.completed(host.classify(SUCCESS)))

    def test_echoed_success_command_does_not_count(self):
        text = SUCCESS.replace("\nFS5_NAND_PROVISION_OK\n", "\n/# echo FS5_NAND_PROVISION_OK\n")
        self.assertFalse(host.completed(host.classify(text)))

    def test_short_copy_cannot_pass(self):
        self.assertFalse(host.completed(host.classify(SUCCESS.replace("COPY_BYTES=506462208", "COPY_BYTES=506462207"))))

    def test_missing_full_readback_cannot_pass(self):
        self.assertFalse(host.completed(host.classify(SUCCESS.replace("FS5_NAND_VERIFY_BYTES=506462208\n", ""))))

    def test_short_readback_cannot_pass(self):
        self.assertFalse(host.completed(host.classify(SUCCESS.replace("VERIFY_BYTES=506462208", "VERIFY_BYTES=506462207"))))

    def test_failure_overrides_marker(self):
        self.assertFalse(host.completed(host.classify(SUCCESS + "FS5_NAND_PROVISION_FAILED: copy\n")))

    def test_kernel_exception_overrides_markers(self):
        self.assertFalse(host.completed(host.classify(SUCCESS + "Internal error: Oops: 5 [#1] PREEMPT SMP\n")))


@unittest.skipUnless(os.name == "posix", "child pipe selector tests require WSL/Linux")
class ProvisionProcessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="fs5-provision-child-")
        self.addCleanup(self.temp.cleanup)
        self.logs = Path(self.temp.name) / "logs"

    def test_child_copy_completion_is_detected(self):
        code = "import time; print(" + repr(SUCCESS) + ",flush=True); time.sleep(10)"
        result = host.run_guest([sys.executable, "-u", "-c", code], self.logs, 1)
        self.assertTrue(result["passed"])
        self.assertEqual(result["reason"], "guest_copy_complete")

    def test_exception_monitor_stops_before_timeout(self):
        code = "import time; print('Entering exception monitor.',flush=True); time.sleep(10)"
        result = host.run_guest([sys.executable, "-u", "-c", code], self.logs, 5)
        self.assertFalse(result["passed"])
        self.assertEqual(result["reason"], "guest_failure")
        self.assertLess(result["elapsed_seconds"], 2)

    def test_timeout_retains_log_and_cannot_become_success(self):
        code = ("import os,signal,sys,time; signal.signal(signal.SIGTERM, lambda *args: "
                "(print(" + repr(SUCCESS) + ",flush=True),sys.exit(0))); print('CHILD_PID='+str(os.getpid()),flush=True); time.sleep(10)")
        result = host.run_guest([sys.executable, "-u", "-c", code], self.logs, 0.2)
        self.assertFalse(result["passed"])
        self.assertEqual(result["reason"], "timeout")
        self.assertTrue(result["milestones"]["provision_marker"])
        self.assertTrue((self.logs / "serial.log").is_file())
        pid_line = next(line for line in (self.logs / "serial.log").read_text().splitlines() if line.startswith("CHILD_PID="))
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid_line.split("=", 1)[1]), 0)

    def test_forced_kill_after_marker_does_not_pass(self):
        code = "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print(" + repr(SUCCESS) + ",flush=True); time.sleep(10)"
        result = host.run_guest([sys.executable, "-u", "-c", code], self.logs, 1)
        self.assertFalse(result["passed"])
        self.assertEqual(result["reason"], "qemu_forced_kill")
        self.assertEqual(result["qemu_returncode"], -signal.SIGKILL)

    def test_second_cleanup_timeout_is_reported_not_raised(self):
        code = "import time; print('FS5_NAND_PROVISION_FAILED: test',flush=True); time.sleep(10)"
        timeouts = [subprocess.TimeoutExpired("child", 2), subprocess.TimeoutExpired("child", 5)]
        with mock.patch.object(host.subprocess.Popen, "communicate", side_effect=timeouts):
            result = host.run_guest([sys.executable, "-u", "-c", code], self.logs, 1)
        self.assertFalse(result["passed"])
        self.assertEqual(result["reason"], "cleanup_timeout")
        self.assertTrue(result["cleanup_complete"])
        self.assertIn("output pipe", result["error"])


if __name__ == "__main__":
    unittest.main()
