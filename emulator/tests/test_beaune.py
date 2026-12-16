# SPDX-License-Identifier: GPL-2.0-or-later
"""Native opt-in PCI/BAR/loader checks; no codec success is synthesized."""
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import time
import unittest

from test_run import run

from fs5_test_inputs import BOOT_INPUTS, QEMU
ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "posix" and QEMU, "requires FS5_QEMU and staged FS5_TEST_INPUTS in Linux/WSL")
class BeauneTransportTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="fs5-beaune-")
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        nand = None
        if self._testMethodName == "test_ldec_raw_128k_extent_with_sector_257":
            nand = self.path / "synthetic.nand"
            self.ldec_output = bytes(range(256)) * 512
            chunks = [self.ldec_output[:65535], self.ldec_output[65535:131070],
                      self.ldec_output[131070:]]
            encoded = b"".join(b"\x0f\x00" + struct.pack("<H", len(c)) + c
                               for c in chunks)
            self.assertEqual((len(encoded) + 511) // 512, 257)
            with nand.open("wb") as stream:
                stream.truncate(537935872)
                stream.seek(6 * 64 * 4096)
                stream.write(encoded)
                stream.seek(512 * 1024 * 1024 + 1024 * 1024 + 6 * 8)
                stream.write((2**33 - 1).to_bytes(8, "little"))
        cmd = run.build_command(QEMU, BOOT_INPUTS, shell=True, nand=nand)
        # Tests explicitly drive QMP reset; the interactive runner exits on it.
        if '-no-reboot' in cmd:
            cmd.remove('-no-reboot')
        cmd[cmd.index("-M") + 1] += f",beaune=on,beaune-boot-dir={self.path}"
        if hasattr(self, 'command_fifo_slots'):
            cmd.extend(('-global', f'fs5-beaune.command-fifo-slots={self.command_fifo_slots}'))
        if getattr(self, 'shared_ddr', False):
            cmd.extend(('-global', 'fs5-beaune.shared-ddr=on'))
        cmd[cmd.index("-serial") + 1] = "null"
        cmd.extend(("-S", "-qtest", f"unix:{self.path}/qtest,server=on,wait=off"))
        cmd.extend(("-qmp", f"unix:{self.path}/qmp,server=on,wait=off"))
        self.errors = tempfile.TemporaryFile()
        self.addCleanup(self.errors.close)
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=self.errors)
        self.addCleanup(self.stop)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(self.sock.close)
        self.sock.settimeout(5)
        deadline = time.monotonic() + 5
        while True:
            try:
                self.sock.connect(str(self.path / "qtest"))
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if self.proc.poll() is not None or time.monotonic() >= deadline:
                    self.errors.seek(0)
                    self.fail(self.errors.read().decode(errors="replace"))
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

    def command(self, text):
        self.stream.write(text.encode() + b"\n")
        result = self.stream.readline().decode().strip()
        self.assertTrue(result.startswith("OK"), result)
        return int(result.split()[1], 0) if len(result.split()) > 1 else None

    def read(self, address):
        return self.command(f"readl {address:#x}")

    def write(self, address, value):
        self.command(f"writel {address:#x} {value:#x}")

    def map_bars(self):
        self.write(0xF0100018, 0x00010100)  # secondary/subordinate bus 1
        self.write(0xF0100020, 0x7FF04000)  # memory window 40000000..7fffffff
        self.write(0xF0100004, 2)
        self.write(0x3F000200, 0x100)  # bus 1, device 0, function 0
        for off, value in ((0x10, 0x40000000), (0x14, 0),
                           (0x18, 0x42000000), (0x1C, 0),
                           (0x20, 0x60000000), (0x24, 0), (4, 6)):
            self.write(0x3C000000 + off, value)

    def reset_machine(self):
        """Explicit QEMU reset; does not model a recovered camera reset API."""
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
            connection.settimeout(5)
            connection.connect(str(self.path/'qmp'))
            with connection.makefile('rwb',buffering=0) as stream:
                self.assertIn('QMP',json.loads(stream.readline()))
                for command in ('qmp_capabilities','system_reset'):
                    stream.write(json.dumps({'execute':command}).encode()+b'\n')
                    while True:
                        reply=json.loads(stream.readline())
                        self.assertNotIn('error',reply)
                        if 'return' in reply: break
        self.map_bars()

    def test_identity_bar_sizing_and_absent_other_function(self):
        self.assertEqual(self.read(0xF0100000), 0x00011B36)
        self.assertEqual(self.read(0xF0100844), 0x40)
        self.write(0x3F000200, 0x100)
        self.assertEqual(self.read(0x3C000000), 0x9093104D)
        for off, mask in ((0x10, 0xFE000004), (0x18, 0xFE000004), (0x20, 0xE0000004)):
            self.write(0x3C000000 + off, 0xFFFFFFFF)
            self.assertEqual(self.read(0x3C000000 + off), mask)
            self.write(0x3C000004 + off, 0xFFFFFFFF)
            self.assertEqual(self.read(0x3C000004 + off), 0xFFFFFFFF)
        self.write(0x3F000200, 0x101)
        self.assertEqual(self.read(0x3C000000), 0xFFFFFFFF)
        self.assertEqual(self.read(0x3F000800) & 0x200, 0x200)

    def test_uploaded_bytes_release_and_idle_mailbox(self):
        self.map_bars()
        self.write(0x7FC00000, 0x04030201)
        self.write(0x94000000, 0xAABBCCDD)
        descriptor = (0x94000000, 0, 0x04000000, 0, 0x80000000,
                      0, 0x20000000, 0, 0)
        for index, value in enumerate(descriptor):
            self.write(0x7FC05FD0 + index * 4, value)
        self.assertFalse((self.path / "boot.json").exists())
        self.write(0x40002000, 0)
        manifest = json.loads((self.path / "boot.json").read_text())
        self.assertEqual(manifest["firmware_address"], 0x94000000)
        self.assertFalse(manifest["peer_running"])
        self.assertEqual((self.path / "descriptor.bin").read_bytes(), struct.pack("<9I", *descriptor))
        ipl = (self.path / "ipl.bin").read_bytes()
        firmware = (self.path / "firmware.bin").read_bytes()
        self.assertEqual(len(ipl), 20024)
        self.assertEqual(len(firmware), 1433540)
        self.assertEqual(ipl[:4], b"\1\2\3\4")
        self.assertEqual(firmware[:4], b"\xdd\xcc\xbb\xaa")
        for off in (0x4000, 0x4008, 0x4080, 0x4088, 0x40B0):
            self.write(0x40000000 + off, 0xFFFFFFFF)
            self.assertEqual(self.read(0x40000000 + off), 0)
        self.write(0x40005200, 0x01020304)
        self.assertEqual(self.read(0x40005200), 0x01020304)
        self.assertEqual(self.read(0x40004088), 0)  # data write is not a result

    def test_invalid_descriptor_does_not_publish(self):
        self.map_bars()
        self.write(0x40002000, 0)
        self.assertFalse((self.path / "boot.json").exists())

    def publish_test_boot(self):
        self.map_bars()
        descriptor = (0x94000000,0,0x04000000,0,0x80000000,0,0x20000000,0,0)
        for index,value in enumerate(descriptor):
            self.write(0x7fc05fd0+index*4,value)
        self.write(0x40002000,0)
        self.assertTrue((self.path/'boot.json').exists())

    def test_peer_result_bytes_count_interrupt_mask_and_pop(self):
        self.publish_test_boot()
        payload = bytes(range(64))  # authored transport fixture, not Sony output
        temporary = self.path/'native-result-00000001.bin.tmp'
        temporary.write_bytes(payload)
        temporary.rename(self.path/'native-result-00000001.bin')
        deadline = time.monotonic()+3
        while self.read(0x40004088) == 0 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.read(0x40004088),1)
        self.assertEqual(self.read(0x400040b0),4)
        self.assertEqual(self.read(0x40004000),0)  # command transport unavailable
        self.assertEqual(b''.join(self.read(0x40005200+i*4).to_bytes(4,'little') for i in range(16)),payload)
        self.assertEqual(self.read(0x3c000004)&0x80000,0)
        self.write(0x400040a4,4)
        self.assertEqual(self.read(0x3c000004)&0x80000,0x80000)
        self.write(0x40004088,0xffffffff)
        self.assertEqual(self.read(0x40004088),1)
        self.write(0x4000408c,1)
        self.assertEqual(self.read(0x40004088),0)
        self.assertEqual((self.path/'native-result-00000001.ack').read_bytes(),b'\x01')
        self.assertEqual(self.read(0x400040b0),0)
        self.assertEqual(self.read(0x3c000004)&0x80000,0)
        time.sleep(0.04)
        self.assertEqual(self.read(0x40004088),0)  # retained file is not replayed

    def test_malformed_peer_result_does_not_raise_ready(self):
        self.publish_test_boot()
        (self.path/'native-result-00000001.bin').write_bytes(b'x'*65)
        self.write(0x400040a4,4)
        time.sleep(0.1)
        self.assertEqual(self.read(0x40004088),0)
        self.assertEqual(self.read(0x3c000004)&0x80000,0)

    def test_native_shared_enable_write_precedes_result_interrupt(self):
        self.publish_test_boot()
        # Authored fixture for SPU MMIO bytes 04 00 00 00, ARM reads integer 4.
        (self.path/'native-result-enable.bin').write_bytes(b'\x04\0\0\0')
        self.assertEqual(self.read(0x40004088),0)
        self.assertEqual(self.read(0x3c000004)&0x80000,0)
        (self.path/'native-result-00000001.bin').write_bytes(bytes(range(64)))
        deadline = time.monotonic()+3
        while self.read(0x40004088)==0 and time.monotonic()<deadline:
            time.sleep(0.02)
        self.assertEqual(self.read(0x400040a4),4)
        self.assertEqual(self.read(0x40004088),1)
        self.assertEqual(self.read(0x3c000004)&0x80000,0x80000)
        self.write(0x4000408c,1)
        self.assertEqual(self.read(0x3c000004)&0x80000,0)

    def test_native_command_slot_captures_exactly_one_committed_packet(self):
        self.publish_test_boot()
        self.write(0x40004004,1)
        command = self.path/'native-command-00000001.bin'
        self.assertFalse(command.exists())
        (self.path/'native-command-ready.bin').write_bytes(b'\x01')
        deadline = time.monotonic()+3
        while self.read(0x40004000)==0 and time.monotonic()<deadline:
            time.sleep(0.02)
        self.assertEqual(self.read(0x40004000),1)
        payload = bytes(range(64))
        for i in range(16):
            self.write(0x40005000+i*4,int.from_bytes(payload[i*4:i*4+4],'little'))
        self.assertFalse(command.exists())
        self.write(0x40004004,1)
        self.assertEqual(command.read_bytes(),payload)
        self.assertEqual(self.read(0x40004000),0)
        self.write(0x40005000,0xffffffff)
        self.write(0x40004004,1)
        time.sleep(0.04)
        self.assertEqual(command.read_bytes(),payload)
        self.assertEqual(self.read(0x40004000),0)

    def test_native_command_doorbell_trace_distinguishes_missing_credit(self):
        self.publish_test_boot()
        self.write(0x40004004,1)
        time.sleep(0.05)
        self.assertEqual(self.read(0x40004000),0)
        self.assertFalse((self.path/'native-command-00000001.bin').exists())
        (self.path/'native-command-ready.bin').write_bytes(b'\x01')
        deadline=time.monotonic()+3
        while self.read(0x40004000)==0 and time.monotonic()<deadline:
            time.sleep(0.02)
        self.assertEqual(self.read(0x40004000),1)
        self.write(0x40005000,0x12345678)
        for i in range(1,16):
            self.write(0x40005000+i*4,0)
        self.write(0x40004004,1)
        self.assertEqual((self.path/'native-command-00000001.bin').read_bytes()[:4],
                         b'\x78\x56\x34\x12')
        self.stop()
        self.errors.seek(0)
        log=self.errors.read().decode(errors='replace')
        self.assertIn('ARM command doorbell 1; ready=0; free=0',log)
        self.assertIn('ARM command doorbell 2; ready=1; free=1',log)

    def test_repeated_release_retains_existing_peer_and_upload(self):
        self.publish_test_boot()
        old_boot=(self.path/'boot.json').read_bytes()
        old_firmware=(self.path/'firmware.bin').read_bytes()
        (self.path/'native-result-enable.bin').write_bytes(b'\x04\0\0\0')
        (self.path/'native-result-00000001.bin').write_bytes(b'a'*64)
        deadline=time.monotonic()+3
        while self.read(0x40004088)==0 and time.monotonic()<deadline:
            time.sleep(0.02)
        self.assertEqual(self.read(0x40004088),1)
        self.write(0x94000000,0x12345678)
        self.write(0x40002000,0)
        time.sleep(0.04)
        self.assertFalse((self.path/'boot-00000002').exists())

        self.assertEqual((self.path/'boot.json').read_bytes(),old_boot)
        self.assertEqual((self.path/'firmware.bin').read_bytes(),old_firmware)
        self.assertEqual(self.read(0x40004088),1)
        self.assertEqual(self.read(0x40005200),0x61616161)
        self.write(0x4000408c,1)
        self.assertEqual((self.path/'native-result-00000001.ack').read_bytes(),b'\x01')
        self.write(0x40002000,0)
        time.sleep(0.04)
        self.assertEqual(self.read(0x40004088),0)
        self.assertFalse((self.path/'boot-00000002').exists())

    def test_sequenced_command_credits_preserve_bytes_and_do_not_reuse_old_credit(self):
        self.publish_test_boot()
        def await_credit():
            deadline = time.monotonic() + 3
            while not self.read(0x40004000) and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(self.read(0x40004000), 1)
        retained = []
        for ordinal in range(1, 4):
            time.sleep(0.03)
            self.assertEqual(self.read(0x40004000), 0)
            self.write(0x40004004, 1)
            target = self.path/f'native-command-{ordinal:08d}.bin'
            self.assertFalse(target.exists())
            (self.path/f'native-command-{ordinal:08d}.ready').write_bytes(b'\x01')
            await_credit()
            data = bytes((i + ordinal) & 255 for i in range(64))
            for i in range(16):
                self.write(0x40005000 + i*4, int.from_bytes(data[i*4:i*4+4], 'little'))
            self.write(0x40004004, 1)
            self.assertEqual(target.read_bytes(), data)
            self.assertEqual(self.read(0x40004000), 0)
            retained.append((target, data))
        for path, data in retained:
            self.assertEqual(path.read_bytes(), data)
        self.assertFalse(list(self.path.glob('native-command-*.tmp')))
        # Reset switches generations; retained numbered credits never reappear.
        self.reset_machine()
        self.write(0x40002000, 0)
        time.sleep(0.05)
        self.assertEqual(self.read(0x40004000), 0)
        second = self.path/'boot-00000002'
        (second/'native-command-00000001.ready').write_bytes(b'\x01')
        await_credit()
        (second/'native-peer-stopped.bin').write_bytes(b'\x01')
        deadline = time.monotonic() + 3
        while self.read(0x40004000) and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.read(0x40004000), 0)
        self.write(0x40004004, 1)
        self.assertFalse((second/'native-command-00000001.bin').exists())

    def test_invalid_numbered_credit_does_not_admit_command(self):
        self.publish_test_boot()
        (self.path/'native-command-00000001.ready').write_bytes(b'\x02')
        time.sleep(0.05)
        self.assertEqual(self.read(0x40004000), 0)
        self.write(0x40004004, 1)
        self.assertFalse((self.path/'native-command-00000001.bin').exists())

    def test_existing_command_payload_is_never_overwritten(self):
        self.publish_test_boot()
        target = self.path/'native-command-00000001.bin'
        target.write_bytes(b'x'*64)
        (self.path/'native-command-00000001.ready').write_bytes(b'\x01')
        deadline = time.monotonic() + 3
        while not self.read(0x40004000) and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.read(0x40004000), 1)
        self.write(0x40004004, 1)
        self.assertEqual(target.read_bytes(), b'x'*64)
        self.assertEqual(self.read(0x40004000), 0)

    def test_reset_then_release_isolates_old_peer_and_captures_new_upload(self):
        self.publish_test_boot()
        old_boot = (self.path/'boot.json').read_bytes()
        (self.path/'native-result-enable.bin').write_bytes(b'\x04\0\0\0')
        (self.path/'native-result-00000001.bin').write_bytes(b'a'*64)
        (self.path/'native-command-ready.bin').write_bytes(b'\x01')
        deadline = time.monotonic()+3
        while self.read(0x40004088)==0 and time.monotonic()<deadline:
            time.sleep(0.02)
        self.assertEqual(self.read(0x40004088),1)
        self.assertEqual(self.read(0x40004000),1)
        self.assertEqual(self.read(0x3c000004)&0x80000,0x80000)
        self.reset_machine()
        self.write(0x94000000,0x12345678)
        self.write(0x40002000,0)
        second = self.path/'boot-00000002'
        self.assertEqual(json.loads((second/'boot.json').read_bytes())['generation'],2)
        self.assertEqual((second/'firmware.bin').read_bytes()[:4],b'\x78\x56\x34\x12')
        self.assertEqual((self.path/'boot.json').read_bytes(),old_boot)
        # Late old results/readiness must not reappear in the new generation.
        (self.path/'native-result-00000002.bin').write_bytes(b'b'*64)
        time.sleep(0.08)
        for offset in (0x4000,0x4088,0x40a4,0x40b0,0x5200):
            self.assertEqual(self.read(0x40000000+offset),0)
        self.assertEqual(self.read(0x3c000004)&0x80000,0)
        (second/'native-result-00000001.bin').write_bytes(b'c'*64)
        deadline = time.monotonic()+3
        while self.read(0x40004088)==0 and time.monotonic()<deadline:
            time.sleep(0.02)
        self.assertEqual(self.read(0x40005200),0x63636363)
        self.write(0x4000408c,1)
        self.assertEqual((second/'native-result-00000001.ack').read_bytes(),b'\x01')
        self.assertFalse((self.path/'native-result-00000001.ack').exists())

    def test_invalid_descriptor_after_reset_does_not_publish(self):
        self.publish_test_boot()
        (self.path/'native-command-ready.bin').write_bytes(b'\x01')
        time.sleep(0.08)
        self.assertEqual(self.read(0x40004000),1)
        self.reset_machine()
        self.write(0x7fc05fd8,0)
        self.write(0x40002000,0)
        time.sleep(0.08)
        self.assertEqual(self.read(0x40004000),0)
        self.assertFalse((self.path/'boot-00000002'/'boot.json').exists())

    def test_parent_bus_reset_stops_at_unverified_core_boundary(self):
        self.publish_test_boot()
        original=(self.path/'boot.json').read_bytes()
        firmware=(self.path/'firmware.bin').read_bytes()
        (self.path/'native-result-00000001.bin').write_bytes(b'a'*64)
        deadline=time.monotonic()+3
        while self.read(0x40004088)==0 and time.monotonic()<deadline:
            time.sleep(0.02)
        self.assertEqual(self.read(0x40004088),1)
        # Original pci_parent_bus_reset uses the root bridge's control bit6.
        # Physical reset did not verify a new core boot. Stop native transport
        # at this unresolved boundary rather than fabricate a second startup.
        self.command('writew 0xf010003e 0x40')
        self.command('writew 0xf010003e 0x0')
        self.map_bars()
        self.write(0x94000000,0x12345678)
        self.write(0x40002000,0)
        second=self.path/'boot-00000002'
        time.sleep(0.08)
        self.assertFalse(second.exists())
        self.assertEqual((self.path/'firmware.bin').read_bytes(),firmware)
        self.assertEqual((self.path/'boot.json').read_bytes(),original)
        self.assertEqual(self.read(0x40004088),0)
        self.assertEqual(self.read(0x40004000),0)
        self.assertFalse((self.path/'native-result-00000001.ack').exists())
        # An explicit whole-machine reset is still available for offline
        # successive-boot experiments; it is not a camera reload procedure.
        self.reset_machine()
        self.write(0x40002000,0)
        self.assertEqual(json.loads((second/'boot.json').read_bytes())['generation'],2)
        self.assertEqual((second/'firmware.bin').read_bytes()[:4],b'\x78\x56\x34\x12')
        self.assertEqual((self.path/'boot.json').read_bytes(),original)

    def test_platform_perst_sequence_allows_fresh_upload_without_ready_result(self):
        self.publish_test_boot()
        original = (self.path/'boot.json').read_bytes()
        (self.path/'native-result-00000001.bin').write_bytes(b'a'*64)
        (self.path/'native-command-ready.bin').write_bytes(b'\x01')
        deadline = time.monotonic()+3
        while self.read(0x40004088) == 0 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.read(0x40004088), 1)
        self.command('writew 0xf010003e 0x40')
        self.write(0xf0100408, 0x20341)
        self.assertEqual(self.read(0xf0100844), 0)
        self.command('writew 0xf010003e 0x0')
        self.map_bars()
        self.write(0x94000000, 0x12345678)
        self.write(0x40002000, 0)
        second = self.path/'boot-00000002'
        self.assertFalse(second.exists())  # PERST still held
        # Byte writes preserve the other platform-control bits.
        self.command('writeb 0xf0100408 0x40')
        self.assertEqual(self.read(0xf0100408), 0x20340)
        self.assertEqual(self.read(0xf0100844), 0x40)
        self.assertFalse(second.exists())  # still requires ARM upload/release
        self.write(0x40002000, 0)
        manifest = json.loads((second/'boot.json').read_bytes())
        self.assertEqual(manifest['generation'], 2)
        self.assertTrue(manifest['platform_perst_sequence'])
        self.assertFalse(manifest['peer_running'])
        self.assertEqual((second/'firmware.bin').read_bytes()[:4], b'\x78\x56\x34\x12')
        self.assertEqual((self.path/'boot.json').read_bytes(), original)
        # Late output from the old core instance cannot satisfy the new load.
        (self.path/'native-result-00000002.bin').write_bytes(b'b'*64)
        time.sleep(0.08)
        for offset in (0x4000, 0x4088, 0x40a4, 0x40b0, 0x5200):
            self.assertEqual(self.read(0x40000000+offset), 0)
        self.assertFalse((self.path/'native-result-00000001.ack').exists())

    def test_platform_perst_deassert_without_assert_does_not_reload(self):
        self.publish_test_boot()
        self.write(0xf0100408, 0x20340)
        self.write(0x94000000, 0x12345678)
        self.write(0x40002000, 0)
        self.assertFalse((self.path/'boot-00000002').exists())

    def test_platform_perst_without_bridge_assertion_blocks_reload(self):
        self.publish_test_boot()
        self.write(0xf0100408, 0x20341)
        self.write(0xf0100408, 0x20340)
        self.write(0x40002000, 0)
        self.assertFalse((self.path/'boot-00000002').exists())
        self.assertEqual(self.read(0x40004000), 0)

    def test_platform_perst_deassert_before_bridge_release_blocks_reload(self):
        self.publish_test_boot()
        self.command('writew 0xf010003e 0x40')
        self.write(0xf0100408, 0x20341)
        self.write(0xf0100408, 0x20340)
        self.command('writew 0xf010003e 0x0')
        self.map_bars()
        self.write(0x40002000, 0)
        self.assertFalse((self.path/'boot-00000002').exists())
        self.assertEqual(self.read(0x40004000), 0)

    def test_ldec_raw_128k_extent_with_sector_257(self):
        # Authentic ARM7 request layout, split exactly 29+228 sectors as the
        # stock Beaune loader requested. Its decoded extent is 128 KiB.
        values = {
            0x81000000: 0x81000010,
            0x81000010: 2, 0x81000014: 0x81000040,
            0x81000018: 0, 0x8100001C: 0x20,
            0x81000020: 0x81200000, 0x81000024: 0x20000,
            0x81000040: 0x81000080, 0x81000044: 0, 0x81000048: 29,
            0x8100004C: 0x81000080, 0x81000050: 29, 0x81000054: 228,
            0x81000080: 0, 0x81000084: 0, 0x81000088: 0,
            0x8100008C: 0x810000A0,
            0x810000A4: 0x810000B0,
            0x810000B4: 1, 0x810000B8: 0x810000C0, 0x810000C0: 6,
            0x3F48: 0, 0x3F54: 0x81000000, 0x3F64: 0,
        }
        for address, value in values.items():
            self.write(address, value)
        self.write(0x11004, 1)
        self.assertEqual(self.read(0x3F5C), 0)  # AR_OK, previously AR_PARAM14
        self.stream.write(b"read 0x81200000 0x20000\n")
        response = self.stream.readline().decode().strip().split()
        self.assertEqual(response[0], "OK")
        self.assertEqual(bytes.fromhex(response[1].removeprefix("0x")), self.ldec_output)
