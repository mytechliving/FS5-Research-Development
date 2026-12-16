# SPDX-License-Identifier: GPL-2.0-or-later
"""Native FS5 input delivery and sensor-control register checks.

These checks exercise QEMU's input routing without running guest code. They
do not establish that the stock camera application consumes the key events.
Set FS5_QEMU to the built Linux executable to enable them.
"""
import binascii
import json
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
MENU_ADC = 0xF2407024  # FS5 ADC1 channel 4
SET_ADC = 0xF2407020   # FS5 ADC1 channel 3
STATUS_ADC = 0xF2407038   # FS5 ADC1 channel 9, ASSIGN3
PROFILE_ADC = 0xF240703C  # FS5 ADC1 channel 10, ASSIGN2
GPIO0_INPUT = 0xF2910010
RECORD_PIN = 1 << 10
RELEASED = 1023
SIRCS = 0xF2400000


@unittest.skipUnless(os.name == "posix" and QEMU, "requires FS5_QEMU and staged FS5_TEST_INPUTS in Linux/WSL")
class NativeInputTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="fs5-input-")
        self.addCleanup(self.directory.cleanup)
        qtest_path = Path(self.directory.name) / "qtest.sock"
        qmp_path = Path(self.directory.name) / "qmp.sock"
        command = run.build_command(QEMU, BOOT_INPUTS, shell=True)
        command[command.index("-serial") + 1] = "null"
        index = command.index("-icount")
        del command[index:index + 2]
        # The qtest accelerator does not execute guest instructions. Leave the
        # VM running: QMP input-send-event rejects a paused (-S) machine.
        command.extend(("-accel", "qtest", "-qtest",
                        f"unix:{qtest_path},server=on,wait=off",
                        "-qtest-log", "/dev/null", "-qmp",
                        f"unix:{qmp_path},server=on,wait=off"))
        self.errors = tempfile.TemporaryFile()
        self.addCleanup(self.errors.close)
        self.proc = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=self.errors)
        self.addCleanup(self.stop)
        self.qtest = self.connect(qtest_path)
        self.qmp = self.connect(qmp_path)
        self.request_id = 0
        self.assertIn("QMP", self.receive_qmp())
        self.execute("qmp_capabilities")

    def connect(self, path):
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(connection.close)
        connection.settimeout(5)
        deadline = time.monotonic() + 5
        while True:
            try:
                connection.connect(str(path))
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if self.proc.poll() is not None or time.monotonic() >= deadline:
                    self.errors.seek(0)
                    self.fail("QEMU input test startup failed: " +
                              self.errors.read().decode(errors="replace"))
                time.sleep(0.02)
        stream = connection.makefile("rwb", buffering=0)
        self.addCleanup(stream.close)
        return stream

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)

    def receive_qmp(self):
        line = self.qmp.readline()
        self.assertTrue(line, "QEMU closed the private QMP connection")
        return json.loads(line)

    def execute(self, name, arguments=None):
        self.request_id += 1
        request = {"execute": name, "id": self.request_id}
        if arguments is not None:
            request["arguments"] = arguments
        self.qmp.write(json.dumps(request).encode() + b"\n")
        while True:
            response = self.receive_qmp()
            if "event" in response:
                continue
            self.assertEqual(response.get("id"), self.request_id, response)
            self.assertNotIn("error", response, response)
            return response["return"]

    def key(self, qcode, down):
        self.execute("input-send-event", {
            "device": "vph", "head": 0,
            "events": [{"type": "key", "data": {
                "down": down, "key": {"type": "qcode", "data": qcode}}}],
        })

    def qtest_command(self, command):
        self.qtest.write(command.encode() + b"\n")
        response = self.qtest.readline().decode().strip()
        words = response.split()
        self.assertTrue(words, "QEMU closed the private qtest connection")
        self.assertEqual(words[0], "OK", response)
        self.assertLessEqual(len(words), 2, response)
        return int(words[1], 0) if len(words) == 2 else None

    def read_adc(self, address):
        return self.qtest_command(f"readl {address:#x}")

    def read_ir(self, offset):
        return self.qtest_command(f"readl {SIRCS + offset:#x}")

    def read_ir_frame(self):
        self.assertEqual(self.read_ir(0x18), 2, "receiver IRQ status")
        self.assertEqual(self.read_ir(0x10), 0, "receiver FIFO must be pending")
        self.assertEqual(self.read_ir(0x14), 0x60, "SIRCS guide pulse")
        frame = 0
        # The stock receiver decodes twenty data bits, least significant
        # first, with opposite-edge gaps between the short/long pulses.
        for bit in range(20):
            self.assertEqual(self.read_ir(0x14), 0x10010, f"gap before bit {bit}")
            pulse = self.read_ir(0x14)
            self.assertIn(pulse, (0x10, 0x30), f"data pulse for bit {bit}")
            if pulse == 0x30:
                frame |= 1 << bit
        self.assertEqual(self.read_ir(0x14), 0x10010, "final SIRCS gap")
        self.assertEqual(self.read_ir(0x10), 0x10, "frame must drain the FIFO")
        self.assertEqual(self.read_ir(0x18), 0, "draining FIFO must clear IRQ status")
        return frame

    def adc_values(self):
        return tuple(self.read_adc(0xF2406000 + unit * 0x1000 + 0x14 + channel * 4)
                     for unit in range(2) for channel in range(12))

    def test_menu_and_set_press_release_are_independent(self):
        self.assertEqual(self.read_adc(MENU_ADC), RELEASED)
        self.assertEqual(self.read_adc(SET_ADC), RELEASED)
        self.key("m", True)
        self.assertEqual(self.read_adc(MENU_ADC), 218)
        self.assertEqual(self.read_adc(SET_ADC), RELEASED)
        self.key("ret", True)
        self.assertEqual(self.read_adc(MENU_ADC), 218)
        self.assertEqual(self.read_adc(SET_ADC), 107)
        self.key("m", False)
        self.assertEqual(self.read_adc(MENU_ADC), RELEASED)
        self.assertEqual(self.read_adc(SET_ADC), 107)
        self.key("ret", False)
        self.assertEqual(self.read_adc(SET_ADC), RELEASED)

    def test_unmapped_key_leaves_adc_channels_unchanged(self):
        # A is an A6000 ladder binding. It must not leak into the FS5 map,
        # including while an independently supported FS5 key is held.
        self.key("m", True)
        before = self.adc_values()
        for down in (True, False):
            self.key("a", down)
            self.assertEqual(self.adc_values(), before)
        self.key("m", False)
        self.assertEqual(self.read_adc(MENU_ADC), RELEASED)

    def test_body_buttons_on_shared_ladder_restore_held_keys(self):
        self.key("m", True)
        self.key("d", True)
        self.assertEqual(self.read_adc(MENU_ADC), 107)
        self.key("t", True)
        self.assertEqual(self.read_adc(MENU_ADC), 25)
        self.key("d", False)
        self.assertEqual(self.read_adc(MENU_ADC), 25)
        self.key("t", False)
        self.assertEqual(self.read_adc(MENU_ADC), 218)
        self.key("m", False)
        self.assertEqual(self.read_adc(MENU_ADC), RELEASED)

    def test_assign_buttons_use_independent_adc_channels(self):
        self.key("s", True)
        self.key("p", True)
        self.assertEqual(self.read_adc(STATUS_ADC), 340)
        self.assertEqual(self.read_adc(PROFILE_ADC), 107)
        self.key("s", False)
        self.assertEqual(self.read_adc(STATUS_ADC), RELEASED)
        self.assertEqual(self.read_adc(PROFILE_ADC), 107)
        self.key("p", False)
        self.assertEqual(self.read_adc(PROFILE_ADC), RELEASED)

    def test_record_drives_only_its_active_low_gpio(self):
        initial = self.read_adc(GPIO0_INPUT)
        self.assertTrue(initial & RECORD_PIN)
        self.key("r", True)
        self.assertEqual(self.read_adc(GPIO0_INPUT), initial & ~RECORD_PIN)
        self.key("r", False)
        self.assertEqual(self.read_adc(GPIO0_INPUT), initial)

    def test_arrow_frames_repeat_until_key_release(self):
        # These are the writes performed by the stock FS5 sircs.ko startup.
        for offset, value in ((0x00, 0x654C), (0x08, 0x12),
                              (0x1C, 1), (0x20, 0xA01)):
            self.qtest_command(f"writel {SIRCS + offset:#x} {value:#x}")
        self.assertEqual(self.read_ir(0x10), 0x10)
        self.assertEqual(self.read_ir(0x18), 0)
        # Full frame values come from the FS5 DVD2 cursor command table.
        for key, expected in (("up", 0x22D79), ("down", 0x22D7A),
                              ("left", 0x22D7B), ("right", 0x22D7C)):
            with self.subTest(key=key):
                self.key(key, True)
                self.assertEqual(self.read_ir_frame(), expected)
                self.qtest_command("clock_step 500000000")
                self.assertEqual(self.read_ir_frame(), expected)
                self.key(key, False)
                self.qtest_command("clock_step 500000000")
                self.assertEqual(self.read_ir(0x10), 0x10,
                                 "key release must stop repeated frames")
                self.assertEqual(self.read_ir(0x18), 0)

    def test_ring_dial_latch_preserves_other_bits_and_neighbors(self):
        # The FS5 polls this bit for a ring-dial counter snapshot.
        address = 0xF3C081E0
        neighbors = ((address - 4, 0x13579BDF), (address + 4, 0x2468ACE0))
        for neighbor, value in neighbors:
            self.qtest_command(f"writel {neighbor:#x} {value:#x}")
        for value, expected in ((1, 0), (0xA5000081, 0xA5000080)):
            self.qtest_command(f"writel {address:#x} {value:#x}")
            self.assertEqual(self.qtest_command(f"readl {address:#x}"), expected)
            for neighbor, preserved in neighbors:
                self.assertEqual(self.qtest_command(f"readl {neighbor:#x}"), preserved)

    def test_removable_lcd_starts_connected(self):
        # FS5 Backup maps ADC0 ch5 levels 261..392 to attached.
        self.assertIn(self.read_adc(0xF2406028), range(261, 393))

    def test_hold_switch_starts_unlocked(self):
        # FS5 Backup key 0x70c8 maps ADC1 ch8 levels 56..159 to unlocked.
        self.assertEqual(self.read_adc(0xF2407034), 107)

    def test_handle_zoom_rocker_starts_centered(self):
        # FS5 Backup key 0x70e6 maps ADC1 ch5 levels 0x18f..0x270 to idle.
        self.assertIn(self.read_adc(0xF2407028), range(0x18F, 0x271))

    def test_front_controller_replies_to_the_stock_sio_exchange(self):
        sio3 = 0xF2405600
        request = bytearray(128)
        request[0] = 0x21
        request[19] = 1
        request[21] = 0x1F
        request[-2:] = binascii.crc_hqx(request[:-2], 0xFFFF).to_bytes(2, "little")
        self.qtest_command(f"writel {sio3 + 4:#x} 0x30000000")
        self.qtest_command(f"writel {sio3 + 12:#x} 0x7f000000")
        for offset in range(0, 128, 4):
            word = int.from_bytes(request[offset:offset + 4], "little")
            self.qtest_command(f"writel {sio3 + 0x100 + offset:#x} {word:#x}")
        self.qtest_command(f"writel {sio3:#x} 0x38000000")
        response = b"".join(
            self.qtest_command(f"readl {sio3 + 0x100 + offset:#x}").to_bytes(4, "little")
            for offset in range(0, 128, 4)
        )
        self.assertEqual(response[0], 0x20)
        self.assertEqual(response[6], 2)
        self.assertEqual(response[28] & 1, 1)
        self.assertGreater(response[4], 0x51)
        self.assertGreater(response[5], 0x5C)
        self.assertEqual(response[95] & 1, 1)
        self.assertEqual(int.from_bytes(response[-2:], "little"),
                         binascii.crc_hqx(response[:-2], 0xFFFF))
