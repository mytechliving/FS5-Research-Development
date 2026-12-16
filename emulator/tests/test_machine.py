# SPDX-License-Identifier: GPL-2.0-or-later
"""Checks the built QEMU machine, including its actual boot memory.

Set FS5_QEMU to the built Linux executable to enable these tests.
"""
import json
import os
from pathlib import Path
import select
import subprocess
import tempfile
import unittest

from test_run import run

from fs5_test_inputs import BOOT_INPUTS, QEMU
ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "posix" and QEMU, "requires FS5_QEMU and staged FS5_TEST_INPUTS in Linux/WSL")
class MachineTests(unittest.TestCase):
    def command(self):
        cmd = run.build_command(QEMU, BOOT_INPUTS, shell=True)
        cmd[cmd.index("-serial") + 1] = "null"
        return cmd

    def rejected(self, option, value, message):
        cmd = self.command()
        if option in cmd:
            cmd[cmd.index(option) + 1] = value
        else:
            cmd.extend((option, value))
        result = subprocess.run(cmd + ["-S"], capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr.decode(errors="replace"))

    def test_a6000_behaviors_are_rejected(self):
        for prop in ("submicro=on", "still-capture=on", "warm-resume=on"):
            with self.subTest(prop=prop):
                self.rejected("-M", "sony-fs5," + prop, "not FS5 models")

    def test_unverified_cpu_and_memory_shapes_are_rejected(self):
        self.rejected("-m", "512M", "RAM is fixed at 1G")
        self.rejected("-smp", "5", "max CPUs")

    def test_existing_provision_output_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "existing.nand"
            target.write_bytes(b"preserve this existing file")
            self.rejected("-M", "sony-fs5,nand=" + str(target)
                          + ",nand-bootstrap=on,nand-snapshot=off,provision=/missing/dump",
                          "output already exists")
            self.assertEqual(target.read_bytes(), b"preserve this existing file")

    def test_paused_machine_has_fs5_boot_inputs_and_four_cpus(self):
        cmd = self.command() + ["-S", "-qmp", "stdio"]
        with tempfile.TemporaryFile() as errors:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=errors, bufsize=0)
            pending = bytearray()

            def receive():
                while b"\n" not in pending:
                    if not select.select([proc.stdout], [], [], 10)[0]:
                        self.fail("QMP response timed out")
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    self.assertTrue(chunk, "QEMU exited before QMP response")
                    pending.extend(chunk)
                line, _, rest = pending.partition(b"\n")
                pending[:] = rest
                return json.loads(line)

            def execute(name, arguments=None):
                request = {"execute": name}
                if arguments is not None:
                    request["arguments"] = arguments
                proc.stdin.write(json.dumps(request).encode() + b"\n")
                while True:
                    response = receive()
                    if "event" in response:
                        continue
                    self.assertNotIn("error", response)
                    return response["return"]

            try:
                self.assertIn("QMP", receive())
                execute("qmp_capabilities")
                cpus = execute("query-cpus-fast")
                self.assertEqual(len(cpus), 4)
                for address, word in (("0x80038000", "0xe321f0d3"),
                                      ("0x80033000", "0x636d656b"),
                                      ("0x80024018", "0x54410002"),
                                      ("0x8002401c", "0x40000000"),
                                      ("0x80024020", "0x80000000"),
                                      ("0x80024028", "0x54420005")):
                    memory = execute("human-monitor-command", {"command-line": "xp /1wx " + address})
                    self.assertIn(word, memory.lower())
            finally:
                if proc.poll() is None:
                    proc.terminate()
                proc.communicate(timeout=5)
