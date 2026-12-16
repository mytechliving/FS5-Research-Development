# SPDX-License-Identifier: GPL-2.0-or-later
"""Native MMIO checks for the FS5 PCIe root with no downstream endpoint."""
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest

from test_run import run

from fs5_test_inputs import BOOT_INPUTS, QEMU
ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "posix" and QEMU, "requires FS5_QEMU and staged FS5_TEST_INPUTS in Linux/WSL")
class PcieHostTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="fs5-pcie-")
        self.addCleanup(self.directory.cleanup)
        path = Path(self.directory.name) / "qtest.sock"
        cmd = run.build_command(QEMU, BOOT_INPUTS, shell=True)
        cmd[cmd.index("-serial") + 1] = "null"
        cmd.extend(("-S", "-qtest", f"unix:{path},server=on,wait=off"))
        self.errors = tempfile.TemporaryFile()
        self.addCleanup(self.errors.close)
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                     stderr=self.errors)
        self.addCleanup(self.stop)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(self.sock.close)
        self.sock.settimeout(5)
        deadline = time.monotonic() + 5
        while True:
            try:
                self.sock.connect(str(path))
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if self.proc.poll() is not None or time.monotonic() >= deadline:
                    self.errors.seek(0)
                    self.fail("QEMU qtest startup failed: " +
                              self.errors.read().decode(errors="replace"))
                time.sleep(0.02)
        self.stream = self.sock.makefile("rwb", buffering=0)
        self.addCleanup(self.stream.close)

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)

    def command(self, command):
        self.stream.write(command.encode() + b"\n")
        response = self.stream.readline().decode().strip()
        self.assertTrue(response.startswith("OK"), response)
        words = response.split()
        return int(words[1], 0) if len(words) > 1 else None

    def test_pll_ready_requires_root_start(self):
        self.assertEqual(self.command("readl 0xf0101000"), 0)
        self.command("writel 0xf0101000 0x80000001")
        self.assertEqual(self.command("readl 0xf0101000"), 0xc0000001)
        self.command("writel 0xf0101000 0")
        self.assertEqual(self.command("readl 0xf0101000"), 0)
        self.command("writel 0xf0101000 1")
        self.assertEqual(self.command("readl 0xf0101000") & 0x40000000, 0)

    def test_absent_link_and_config_abort(self):
        self.command("writel 0xf0100844 0xffffffff")
        self.assertEqual(self.command("readl 0xf0100844"), 0)
        for command, expected in (("readb", 0xff), ("readw", 0xffff),
                                  ("readl", 0xffffffff)):
            self.command("writel 0x3f000800 0x200")
            self.assertEqual(self.command(command + " 0x3c000000"), expected)
            self.assertEqual(self.command("readl 0x3f000800"), 0x200)
            self.command("writel 0x3f000800 0x200")
            self.assertEqual(self.command("readl 0x3f000800"), 0)

    def test_register_widths_preserve_neighbor_bytes(self):
        self.command("writel 0xf0100094 0x00080060")
        self.command("writeb 0xf0100095 0xab")
        self.assertEqual(self.command("readl 0xf0100094"), 0x0008ab60)
        self.command("writew 0xf0100096 0x1234")
        self.assertEqual(self.command("readl 0xf0100094"), 0x1234ab60)
        self.command("writel 0x3f000200 0x12345678")
        self.command("writeb 0x3f000201 0x9a")
        self.assertEqual(self.command("readl 0x3f000200"), 0x12349a78)
