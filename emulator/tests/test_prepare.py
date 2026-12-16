# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-only controls for wrong-platform, truncated and changed boot inputs."""
import gzip
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location(
    "fs5_prepare", Path(__file__).resolve().parents[1] / "tools" / "prepare.py")
prepare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(prepare)


def kernel_fixture():
    data = bytearray(4096)
    struct.pack_into("<I", data, 0, 0xE321F0D3)
    marker = b"Linux version fixture\0ARM-CXD90014\0"
    data[256:256 + len(marker)] = marker
    return bytes(data)


def ext2_fixture(blocks=8):
    data = bytearray(blocks * 1024)
    struct.pack_into("<I", data, 1028, blocks)
    data[1080:1082] = b"\x53\xef"
    return bytes(data)


KEMCO = b"""kemco
console=ttynull cxd90014.bam=N
rootfstype=ext2 root=/dev/ram0 initrd=0x80628000,8M
mem=1024M@0x80000000@0
memrsv=0x28000@0x80000000
*
"""


class PrepareTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="fs5-prepare-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.kernel = self.root / "original-kernel"
        self.initrd = self.root / "original-initrd"
        self.kemco = self.root / "original-kemco"
        self.output = self.root / "staged"
        self.kernel.write_bytes(kernel_fixture())
        self.initrd.write_bytes(ext2_fixture())
        self.kemco.write_bytes(KEMCO)

    def create(self, **kwargs):
        return prepare.prepare(self.kernel, self.initrd, self.kemco, self.output, **kwargs)

    def test_portable_roundtrip_preserves_source_and_memory_reservations(self):
        originals = [p.read_bytes() for p in (self.kernel, self.initrd, self.kemco)]
        manifest = self.create()
        moved = self.root / "moved"
        shutil.move(str(self.output), moved)
        self.assertEqual(prepare.check(moved), manifest)
        self.assertEqual(originals, [p.read_bytes() for p in (self.kernel, self.initrd, self.kemco)])
        cmdline = (moved / "cmdline.txt").read_text()
        self.assertIn("memrsv=0x28000@0x80000000", cmdline)
        self.assertIn("console=ttyAM0", cmdline)
        self.assertIn("amba2.console=1", cmdline)
        self.assertNotIn("console=ttynull", cmdline)

    def test_stock_console_changes_no_tokens(self):
        self.create(console="stock")
        self.assertEqual((self.output / "cmdline.txt").read_text().split(),
                         KEMCO.decode().split()[1:-1])

    def test_accepts_gzip_ext2(self):
        self.initrd.write_bytes(gzip.compress(ext2_fixture()))
        self.assertEqual(self.create()["initrd"]["compression"], "gzip")
        prepare.check(self.output)

    def test_wrong_platform_mem_is_rejected_before_output(self):
        self.kemco.write_bytes(KEMCO.replace(b"1024M@0x80000000@0", b"256M@0x80000000@0"))
        with self.assertRaisesRegex(prepare.InputError, "FS5 1 GiB"):
            self.create()
        self.assertFalse(self.output.exists())

    def test_duplicate_critical_argument_rejected(self):
        self.kemco.write_bytes(KEMCO.replace(b"\n*", b"\nroot=/dev/mtd0\n*"))
        with self.assertRaisesRegex(prepare.InputError, "root="):
            self.create()

    def test_missing_frame_rejected(self):
        self.kemco.write_bytes(KEMCO.replace(b"kemco\n", b""))
        with self.assertRaisesRegex(prepare.InputError, "start"):
            self.create()

    def test_control_character_rejected(self):
        self.kemco.write_bytes(KEMCO.replace(b"cxd90014", b"\x00cxd90014"))
        with self.assertRaisesRegex(prepare.InputError, "control"):
            self.create()

    def test_atag_command_line_boundary(self):
        base = " ".join(KEMCO.decode().split()[1:-1])
        padding = "x=" + "a" * (prepare.CMDLINE_LIMIT - len(base) - 3)
        self.kemco.write_text("kemco\n" + base + " " + padding + "\n*\n")
        self.assertEqual(len(prepare.make_cmdline(self.kemco.read_bytes(), "stock")), 3000)
        with self.assertRaisesRegex(prepare.InputError, "debug command line is too long"):
            self.create()
        self.create(console="stock")

    def test_oversized_atag_command_line_rejected(self):
        self.kemco.write_bytes(KEMCO.replace(b"\n*", b"\nx=" + b"a" * 3000 + b"\n*"))
        with self.assertRaisesRegex(prepare.InputError, "too long"):
            self.create()

    def test_elf_instead_of_raw_image_rejected(self):
        self.kernel.write_bytes(b"\x7fELF" + kernel_fixture()[4:])
        with self.assertRaisesRegex(prepare.InputError, "raw ARM"):
            self.create()

    def test_wrong_soc_kernel_rejected(self):
        self.kernel.write_bytes(kernel_fixture().replace(b"CXD90014", b"CXD90045"))
        with self.assertRaisesRegex(prepare.InputError, "identification"):
            self.create()

    def test_kernel_overlap_rejected(self):
        with self.kernel.open("r+b") as stream:
            stream.truncate(prepare.KERNEL_LIMIT + 1)
        with self.assertRaisesRegex(prepare.InputError, "exceeds"):
            self.create()

    def test_truncated_ext2_rejected(self):
        self.initrd.write_bytes(ext2_fixture()[:-1024])
        with self.assertRaisesRegex(prepare.InputError, "extends beyond"):
            self.create()

    def test_ext4_with_same_magic_rejected(self):
        image = bytearray(ext2_fixture())
        struct.pack_into("<I", image, 1120, 0x40)  # extents
        self.initrd.write_bytes(image)
        with self.assertRaisesRegex(prepare.InputError, "ext3/ext4"):
            self.create()

    def test_truncated_gzip_rejected(self):
        self.initrd.write_bytes(gzip.compress(ext2_fixture())[:-5])
        with self.assertRaisesRegex(prepare.InputError, "invalid gzip"):
            self.create()

    def test_expanded_gzip_limit(self):
        self.initrd.write_bytes(gzip.compress(b"\x00" * (prepare.INITRD_LIMIT + 1)))
        with self.assertRaisesRegex(prepare.InputError, "expanded initrd"):
            self.create()

    def test_existing_output_is_not_overwritten(self):
        self.create()
        marker = self.output / "owner-file"
        marker.write_text("preserve me")
        with self.assertRaisesRegex(prepare.InputError, "already exists"):
            self.create()
        self.assertEqual(marker.read_text(), "preserve me")

    def test_changed_kernel_hash_detected(self):
        self.create()
        path = self.output / "kernel.bin"
        data = bytearray(path.read_bytes())
        data[400] ^= 1
        path.write_bytes(data)
        with self.assertRaisesRegex(prepare.InputError, "integrity mismatch"):
            prepare.check(self.output)

    def edit_manifest(self, edit):
        path = self.output / "inputs.json"
        manifest = json.loads(path.read_text())
        edit(manifest)
        path.write_text(json.dumps(manifest))

    def test_manifest_path_escape_rejected(self):
        self.create()
        self.edit_manifest(lambda m: m["files"]["kernel.bin"].update(path="../original-kernel"))
        with self.assertRaisesRegex(prepare.InputError, "relative filename"):
            prepare.check(self.output)

    def test_wrong_manifest_metadata_detected(self):
        self.create()
        self.edit_manifest(lambda m: m["kernel"].update(load_address="0x1234"))
        with self.assertRaisesRegex(prepare.InputError, "metadata mismatch"):
            prepare.check(self.output)

    def test_rehashed_cmdline_with_wrong_memory_rejected(self):
        self.create()
        path = self.output / "cmdline.txt"
        changed = path.read_bytes().replace(b"1024M", b"2048M")
        path.write_bytes(changed)
        self.edit_manifest(lambda m: m["files"]["cmdline.txt"].update(
            bytes=len(changed), sha256=prepare.digest(changed)))
        with self.assertRaisesRegex(prepare.InputError, "does not match kemco"):
            prepare.check(self.output)


if __name__ == "__main__":
    unittest.main()
