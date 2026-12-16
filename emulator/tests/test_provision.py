"""Archive integrity and input guards for FS5 virtual NAND provisioning."""
import importlib.util
import io
from pathlib import Path
import stat
import struct
import tempfile
from types import SimpleNamespace
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "provision/mkinitramfs.py"
SPEC = importlib.util.spec_from_file_location("fs5_provision", MODULE_PATH)
provision = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(provision)


def read_newc(data):
    entries = {}
    offset = 0
    while True:
        header = data[offset:offset + 110]
        if header[:6] != b"070701":
            raise AssertionError("invalid newc header")
        fields = [int(header[i:i + 8], 16) for i in range(6, 110, 8)]
        size, name_size = fields[6], fields[11]
        start = offset + 110
        name_data = data[start:start + name_size]
        if name_data[-1:] != b"\x00":
            raise AssertionError("unterminated newc name")
        name = name_data[:-1].decode("ascii")
        payload_start = (start + name_size + 3) & ~3
        payload = data[payload_start:payload_start + size]
        if len(payload) != size:
            raise AssertionError("truncated cpio payload")
        if name == "TRAILER!!!":
            break
        if name in entries:
            raise AssertionError("duplicate cpio path")
        entries[name] = {"mode": fields[1], "payload": payload,
                         "major": fields[9], "minor": fields[10]}
        offset = (payload_start + size + 3) & ~3
    if len(data) % 512:
        raise AssertionError("archive not block aligned")
    return entries


def fixture_entries():
    files = {"bin/busybox": b"\x7fELFbusybox", "lib/libc-2.11.2.so": b"libc bytes",
             "lib/ld-2.11.2.so": b"loader bytes"}
    files.update({f"kmod/{name}.ko": b"\x7fELF" + name.encode()
                  for name in provision.MODULES})
    entries = [SimpleNamespace(path="/" + name, mode=stat.S_IFREG | 0o755,
                               size=len(payload), contents=io.BytesIO(payload))
               for name, payload in files.items()]
    for name, target in (("ld-linux.so.3", b"ld-2.11.2.so"), ("libc.so.6", b"libc-2.11.2.so")):
        entries.append(SimpleNamespace(path="/lib/" + name, mode=stat.S_IFLNK | 0o777,
                                       size=len(target), contents=io.BytesIO(target)))
    return entries


def fixture_helper():
    data = bytearray(88)
    data[:7] = b"\x7fELF\x01\x01\x01"
    struct.pack_into("<HHIIIIIHHHHHH", data, 16, 2, 40, 1, 0x10054, 52, 0,
                     0x05000200, 52, 32, 1, 0, 0, 0)
    struct.pack_into("<8I", data, 52, 1, 0, 0x10000, 0x10000, 88, 88, 5, 4096)
    return bytes(data)


class ProvisionTests(unittest.TestCase):
    def test_archive_preserves_library_symlinks_and_module_bytes(self):
        archive, inventory = provision.build_archive(fixture_entries(), b"#!/bin/sh\n", fixture_helper())
        files = read_newc(archive)
        self.assertEqual(files["lib/ld-linux.so.3"]["payload"], b"ld-2.11.2.so")
        self.assertTrue(stat.S_ISLNK(files["lib/ld-linux.so.3"]["mode"]))
        self.assertEqual(files["kmod/nand.ko"]["payload"], b"\x7fELFnand")
        self.assertEqual(files["bin/fs5copy"]["payload"], fixture_helper())
        self.assertEqual(len(files), len(inventory))

    def test_devices_are_archive_metadata_with_correct_major_minor(self):
        archive, _ = provision.build_archive(fixture_entries(), b"#!/bin/sh\n", fixture_helper())
        files = read_newc(archive)
        self.assertTrue(stat.S_ISCHR(files["dev/mem"]["mode"]))
        self.assertEqual((files["dev/mem"]["major"], files["dev/mem"]["minor"]), (1, 1))
        self.assertEqual((files["dev/console"]["major"], files["dev/console"]["minor"]), (5, 1))

    def test_duplicate_module_is_rejected(self):
        entries = fixture_entries()
        entries.append(SimpleNamespace(path="/kmod/nand.ko", mode=stat.S_IFREG | 0o644,
                                       size=4, contents=io.BytesIO(b"\x7fELF")))
        with self.assertRaisesRegex(provision.InputError, "duplicate"):
            provision.build_archive(entries, b"script", fixture_helper())

    def test_missing_dynamic_loader_link_is_rejected(self):
        entries = [e for e in fixture_entries() if e.path != "/lib/ld-linux.so.3"]
        with self.assertRaisesRegex(provision.InputError, "missing"):
            provision.build_archive(entries, b"script", fixture_helper())

    def test_truncated_source_module_is_rejected(self):
        entries = fixture_entries()
        entries[0].size += 1
        with self.assertRaisesRegex(provision.InputError, "truncated"):
            provision.build_archive(entries, b"script", fixture_helper())

    def test_unexpected_symlink_target_is_rejected(self):
        entries = fixture_entries()
        entries[-1].contents = io.BytesIO(b"../../escape")
        entries[-1].size = len(b"../../escape")
        with self.assertRaisesRegex(provision.InputError, "unexpected library symlink"):
            provision.build_archive(entries, b"script", fixture_helper())

    def test_helper_rejects_host_elf_dynamic_linker_and_truncation(self):
        invalid = [b"not an ELF", fixture_helper()[:-1]]
        for offset, value, fmt in ((18, 62, "<H"), (52, 3, "<I"),
                                   (24, 0x99999, "<I"), (36, 0, "<I")):
            data = bytearray(fixture_helper())
            struct.pack_into(fmt, data, offset, value)
            invalid.append(bytes(data))
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(provision.InputError):
                provision.check_helper(data)

    def test_unsafe_cpio_path_is_rejected(self):
        for name in ("/dev/mem", "../escape", "lib/../../escape", "", "a\x00b"):
            with self.subTest(name=name), self.assertRaises(provision.InputError):
                provision.cpio_entry(1, name, stat.S_IFREG | 0o644, b"bytes")

    def test_wrong_firmware_input_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "initrd.img"
            path.write_bytes(b"not the stock FS5 ext2 image")
            with self.assertRaisesRegex(provision.InputError, "unmodified FS5"):
                provision.check_initrd(path)


if __name__ == "__main__":
    unittest.main()
