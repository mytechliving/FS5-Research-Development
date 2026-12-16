# SPDX-License-Identifier: GPL-2.0-or-later
"""FAT32 media creation and native SDHCI command/data-path checks."""
import importlib.util
import binascii
import ctypes
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import time
import unittest

from test_run import run

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("fs5_sd", ROOT / "tools/fs5_sd.py")
sd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sd)
from fs5_test_inputs import BOOT_INPUTS, QEMU
BASE = 0xF0300000


class MediaImageTests(unittest.TestCase):
    def test_new_fat32_geometry_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "new.raw"
            report = sd.create_image(path)
            self.assertEqual(path.stat().st_size, 4 << 30)
            if os.name == "nt":
                kernel = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel.GetCompressedFileSizeW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)]
                kernel.GetCompressedFileSizeW.restype = ctypes.c_ulong
                high = ctypes.c_ulong()
                low = kernel.GetCompressedFileSizeW(str(path), ctypes.byref(high))
                allocated = low | high.value << 32
                self.assertLess(allocated, 16 << 20, "new image must remain physically sparse")
            with path.open("rb") as stream:
                mbr = stream.read(512)
                self.assertEqual(mbr[510:], b"\x55\xaa")
                self.assertEqual(mbr[450], 0x0C)
                start, count = struct.unpack_from("<II", mbr, 454)
                self.assertEqual(start, 8192)
                self.assertEqual(start + count, (4 << 30) // 512)
                stream.seek(start * 512)
                boot = stream.read(512)
                self.assertEqual(boot[82:90], b"FAT32   ")
                reserved = struct.unpack_from("<H", boot, 14)[0]
                fat_sectors = struct.unpack_from("<I", boot, 36)[0]
                self.assertGreaterEqual(report["clusters"], 65525)
                self.assertGreaterEqual(fat_sectors * 128, report["clusters"] + 2)
                stream.seek((start + reserved) * 512)
                self.assertEqual(struct.unpack("<III", stream.read(12)),
                                 (0x0FFFFFF8, 0x0FFFFFFF, 0x0FFFFFFF))
                stream.seek((start + 6) * 512)
                self.assertEqual(stream.read(512), boot)
            with self.assertRaises(FileExistsError):
                sd.create_image(path)
            with path.open("rb") as stream:
                self.assertEqual(stream.read(512), mbr)

    def test_unsupported_capacity_rejected_before_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.raw"
            with self.assertRaises(ValueError):
                sd.create_image(path, size_gib=3)
            self.assertFalse(path.exists())

    def test_formatted_sd64_has_full_capacity_and_free_clusters(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / run.DEFAULT_SD64.name
            report = sd.create_image(path, size_gib=64)
            self.assertEqual(path.stat().st_size, sd.SDXC_BYTES)
            self.assertEqual(report["filesystem"], "FAT32")
            with path.open("rb") as stream:
                mbr = stream.read(sd.SECTOR)
                self.assertEqual(mbr[450], 0x0C)
                start, count = struct.unpack_from("<II", mbr, 454)
                self.assertEqual((start + count) * sd.SECTOR, sd.SDXC_BYTES)
                stream.seek(start * sd.SECTOR)
                boot = stream.read(sd.SECTOR)
                self.assertEqual(boot[82:90], b"FAT32   ")
                info = stream.read(sd.SECTOR)
                self.assertEqual(struct.unpack_from("<I", info, 488)[0],
                                 report["clusters"] - 1)

    def test_blank_sdxc_has_full_size_and_no_volume(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "new.raw"
            report = sd.create_blank_sdxc(path)
            self.assertEqual(report["size_bytes"], 64 << 30)
            self.assertEqual(path.stat().st_size, 64 << 30)
            self.assertIsNone(report["filesystem"])
            with path.open("rb") as stream:
                self.assertEqual(stream.read(512), bytes(512))
                stream.seek(-512, os.SEEK_END)
                self.assertEqual(stream.read(), bytes(512))
            with self.assertRaises(FileExistsError):
                sd.create_blank_sdxc(path)


@unittest.skipUnless(os.name == "posix" and QEMU, "requires FS5_QEMU and staged FS5_TEST_INPUTS in Linux/WSL")
class NativeSdTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="fs5-native-sd-")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.media = self.path / "card.raw"
        self.qcow2 = os.environ.get("FS5_SD_TEST_QCOW2") == "1"
        self.card = None
        if os.environ.get("FS5_SD_TEST_DIRECTORY"):
            # WSL's Windows mount can store the image but cannot bind a Unix socket.
            media_temp = tempfile.TemporaryDirectory(prefix="fs5-native-sd-media-",
                dir=os.environ["FS5_SD_TEST_DIRECTORY"])
            self.addCleanup(media_temp.cleanup)
            if self.qcow2:
                self.card = Path(media_temp.name) / "card.qcow2"
            else:
                self.media = Path(media_temp.name) / "card.raw"
        if self._testMethodName in ("test_unformatted_sdxc_reports_full_csd_capacity",
                                   "test_full_sdxc_zero_erase_remains_sparse_and_responsive"):
            sd.create_blank_sdxc(self.media)
        else:
            sd.create_image(self.media)
        if self.qcow2:
            self.card = self.card or self.path / "card.qcow2"
            subprocess.run([str(Path(QEMU).with_name("qemu-img")), "create", "-f", "qcow2",
                "-F", "raw", "-b", str(self.media), str(self.card)],
                check=True, capture_output=True, timeout=10)
        else:
            self.card = self.media
        command = run.build_command(QEMU, BOOT_INPUTS, shell=True)
        command[command.index("-serial") + 1] = "null"
        index = command.index("-icount")
        del command[index:index + 2]
        command += ["-accel", "qtest", "-qtest", f"unix:{self.path}/qtest,server=on,wait=off",
                    "-qtest-log", "/dev/null"]
        if self._testMethodName != "test_empty_slot_is_not_present":
            image_format = "qcow2" if self.qcow2 else "raw"
            command += ["-drive", f"if=sd,index=0,format={image_format},discard=unmap,file={self.card}"]
        if "zero_erase" in self._testMethodName:
            command += ["-global", "sd-card.erase-blocks-as-zero=on"]
        self.errors = tempfile.TemporaryFile()
        self.addCleanup(self.errors.close)
        self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=self.errors)
        self.addCleanup(self.stop)
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(self.socket.close)
        self.socket.settimeout(5)
        deadline = time.monotonic() + 5
        while True:
            try:
                self.socket.connect(str(self.path / "qtest"))
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if self.process.poll() is not None or time.monotonic() > deadline:
                    self.errors.seek(0)
                    self.fail(self.errors.read().decode(errors="replace"))
                time.sleep(.02)
        self.stream = self.socket.makefile("rwb", buffering=0)
        self.addCleanup(self.stream.close)

    def stop(self):
        if self.process.poll() is None:
            self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)

    def q(self, command):
        self.stream.write(command.encode() + b"\n")
        reply = self.stream.readline().decode().split()
        self.assertTrue(reply, "QEMU closed qtest")
        self.assertEqual(reply[0], "OK", reply)
        return int(reply[1], 0) if len(reply) == 2 else None

    def write(self, offset, value, width="l"):
        self.q(f"write{width} {BASE + offset:#x} {value:#x}")

    def read(self, offset, width="l"):
        return self.q(f"read{width} {BASE + offset:#x}")

    def command(self, number, argument=0, flags=0x1A):
        self.write(0x30, 0xFFFFFFFF)
        self.write(0x08, argument)
        self.write(0x0E, (number << 8) | flags, "w")
        self.q("clock_step 1000000")
        status = self.read(0x30)
        self.assertFalse(status & 0xFFFF8000, f"CMD{number}: status {status:#x}")
        self.assertTrue(status & 1, f"CMD{number} did not complete: {status:#x}")
        return self.read(0x10)

    def initialize_card(self):
        self.write(0x2F, 1, "b")
        self.q("clock_step 1000000")
        self.write(0x34, 0xFFFFFFFF)
        self.write(0x29, 0x0F, "b")
        self.write(0x2C, 7, "w")
        self.command(0, flags=0)
        self.assertEqual(self.command(8, 0x1AA) & 0xFFF, 0x1AA)
        for _ in range(5):
            self.command(55)
            ocr = self.command(41, 0x40FF8000, flags=2)
            if ocr & 0x80000000:
                break
        self.assertEqual(ocr & 0xC0000000, 0xC0000000, "ready, high-capacity card")
        self.command(2, flags=9)
        rca = self.command(3) & 0xFFFF0000
        self.rca = rca
        self.assertNotEqual(rca, 0)
        self.command(9, rca, flags=9)
        csd = self.read(0x1C).to_bytes(3, "big") + b"".join(
            self.read(offset).to_bytes(4, "big") for offset in (0x18, 0x14, 0x10))
        self.command(7, rca, flags=0x1B)
        return csd

    def front_exchange(self, hold):
        sio = 0xF2405600
        request = bytearray(128)
        request[0] = 0x21
        request[2] = hold
        request[-2:] = binascii.crc_hqx(request[:-2], 0xFFFF).to_bytes(2, "little")
        # A new transfer requires a rising edge on the SIO start bit.
        self.q(f"writel {sio:#x} 0xd8000000")
        self.q(f"writel {sio + 4:#x} 0x30000000")
        self.q(f"writel {sio + 12:#x} 0x7f000000")
        for offset in range(0, 128, 4):
            word = int.from_bytes(request[offset:offset + 4], "little")
            self.q(f"writel {sio + 0x100 + offset:#x} {word:#x}")
        self.q(f"writel {sio:#x} 0x38000000")
        response = b"".join(self.q(f"readl {sio + 0x100 + offset:#x}").to_bytes(4, "little")
                            for offset in range(0, 128, 4))
        self.assertEqual(response[0], 0x20)
        self.assertEqual(int.from_bytes(response[-2:], "little"),
                         binascii.crc_hqx(response[:-2], 0xFFFF))
        return response

    def test_empty_slot_is_not_present(self):
        self.assertTrue(self.q("readl 0xf2915010") & (1 << 24))
        self.assertFalse(self.read(0x24) & (1 << 16))
        self.assertEqual(self.front_exchange(0)[2], 0)
        self.assertEqual(self.front_exchange(1)[2], 0)

    def test_front_slot_a_presence_and_hold_acknowledgement(self):
        self.assertEqual(self.front_exchange(0)[2], 0x10)
        self.assertEqual(self.front_exchange(1)[2], 0x11)
        self.assertEqual(self.front_exchange(0)[2], 0x10)

    def test_real_sd_commands_read_fat32_and_persist_sector_write(self):
        self.assertFalse(self.q("readl 0xf2915010") & (1 << 24))
        self.assertTrue(self.read(0x24) & (1 << 16))
        self.initialize_card()
        self.write(0x04, 512, "w")
        self.write(0x06, 1, "w")
        self.write(0x0C, 0x10, "w")
        self.command(17, flags=0x3A)
        sector = b"".join(struct.pack("<I", self.read(0x20)) for _ in range(128))
        with self.media.open("rb") as stream:
            self.assertEqual(sector, stream.read(512))
        self.assertEqual(sector[510:], b"\x55\xaa")
        payload = bytes(range(256)) * 2
        # Sector 1024 is in the image's unallocated pre-partition gap.
        self.write(0x04, 512, "w")
        self.write(0x06, 1, "w")
        self.write(0x0C, 0, "w")
        self.command(24, 1024, flags=0x3A)
        for value, in struct.iter_unpack("<I", payload):
            self.write(0x20, value)
        self.q("clock_step 1000000")
        self.assertTrue(self.read(0x30) & 2, "write transfer completed")
        self.stop()
        with self.media.open("rb") as stream:
            stream.seek(1024 * 512)
            self.assertEqual(stream.read(512), payload)

    def test_unformatted_sdxc_reports_full_csd_capacity(self):
        self.assertEqual(self.front_exchange(0)[2], 0x10)
        csd = self.initialize_card()
        self.assertEqual(csd[0] >> 6, 1, "high-capacity CSD format")
        size_field = int.from_bytes(csd[7:10], "big") & 0x3FFFFF
        self.assertEqual((size_field + 1) * (512 << 10), 64 << 30)
        self.write(0x04, 512, "w")
        self.write(0x06, 1, "w")
        self.write(0x0C, 0x10, "w")
        self.command(17, flags=0x3A)
        self.assertEqual([self.read(0x20) for _ in range(128)], [0] * 128)

    def read_scr(self):
        self.command(55, self.rca)
        self.write(0x04, 8, "w")
        self.write(0x06, 1, "w")
        self.write(0x0C, 0x10, "w")
        self.command(51, flags=0x3A)
        return b"".join(self.read(0x20).to_bytes(4, "little") for _ in range(2))

    def erase(self, first, last):
        self.command(32, first)
        self.command(33, last)
        return self.command(38, flags=0x1B)

    def check_erase_extent(self, fill):
        with self.media.open("r+b") as stream:
            stream.seek(1023 * 512)
            stream.write(b"\xa5" * (4 * 512))
        self.initialize_card()
        self.assertEqual(bool(self.read_scr()[1] & 0x80), fill == 0xff)
        self.assertFalse(self.erase(1024, 1025) & 0xFFF80000)
        self.stop()
        with self.media.open("rb") as stream:
            stream.seek(1023 * 512)
            self.assertEqual(stream.read(4 * 512),
                b"\xa5" * 512 + bytes([fill]) * 1024 + b"\xa5" * 512)

    def test_legacy_erase_advertises_ones_and_preserves_neighbors(self):
        self.check_erase_extent(0xff)

    def test_zero_erase_advertises_zeros_and_preserves_neighbors(self):
        self.check_erase_extent(0)

    def test_zero_erase_rejects_reversed_range(self):
        with self.media.open("r+b") as stream:
            stream.seek(1024 * 512)
            stream.write(b"\xa5" * 1024)
        self.initialize_card()
        self.assertTrue(self.erase(1025, 1024) & (1 << 31))
        self.stop()
        with self.media.open("rb") as stream:
            stream.seek(1024 * 512)
            self.assertEqual(stream.read(1024), b"\xa5" * 1024)

    def test_zero_erase_rejects_end_at_capacity(self):
        self.initialize_card()
        capacity = self.media.stat().st_size
        self.assertTrue(self.erase(capacity // 512 - 1, capacity // 512) & (1 << 31))
        self.stop()
        self.assertEqual(self.media.stat().st_size, capacity)

    def test_full_sdxc_zero_erase_remains_sparse_and_responsive(self):
        capacity = self.media.stat().st_size
        offsets = (0, capacity // 2, capacity - 512)
        with self.media.open("r+b") as stream:
            for offset in offsets:
                stream.seek(offset)
                stream.write(b"\xa5" * 512)
        self.initialize_card()
        started = time.monotonic()
        self.assertFalse(self.erase(0, capacity // 512 - 1) & 0xFFF80000)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 3, "erase must finish before the camera UI QMP deadline")
        # A subsequent command also needs to work, rather than only changing the file.
        self.assertEqual(self.command(13, self.rca) & 0x1e00, 4 << 9)
        for offset in offsets:
            self.write(0x04, 512, "w")
            self.write(0x06, 1, "w")
            self.write(0x0C, 0x10, "w")
            self.command(17, offset // 512, flags=0x3A)
            self.assertEqual([self.read(0x20) for _ in range(128)], [0] * 128)
        self.stop()
        with self.media.open("rb") as stream:
            for offset in offsets:
                stream.seek(offset)
                self.assertEqual(stream.read(512), b"\xa5" * 512 if self.qcow2 else bytes(512))
        self.assertEqual(self.media.stat().st_size, capacity)
        allocated = self.card.stat().st_blocks * 512
        self.assertLess(allocated, 16 << 20 if self.qcow2 else 1 << 20)
        print(f"SDXC erase: {capacity} bytes, {elapsed:.6f}s, "
              f"{allocated} allocated bytes, qcow2={self.qcow2}", flush=True)


if __name__ == "__main__":
    unittest.main()
