"""Reject unowned/misaligned buffers before copying either diagnostic plane."""
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'Tools'), str(ROOT / 'FS5 Emulator/tools')]
from hd_captured_input_fixture import HdCapturedInputFixture
from beaune_hd_input import SLOT_BYTES


class SparseCpu:
    def __init__(self):
        self.metadata = bytearray(0x300000)
        self.planes = {}

    def mem_read(self, at, size):
        if at + size <= len(self.metadata):
            return self.metadata[at:at + size]
        for base, value in self.planes.items():
            if base <= at and at + size <= base + len(value):
                return value[at - base:at - base + size]
        raise ValueError('unmapped test read')

    def mem_write(self, at, data):
        self.planes[at] = bytes(data)


class CapturedInputGuards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = bytes([0x24]) * (6 * SLOT_BYTES)

    def setUp(self):
        cpu = SparseCpu()
        self.h = SimpleNamespace(cpu=cpu, shared=range(0x8000000),
            _read32=lambda at: int.from_bytes(cpu.mem_read(at & 0x1fffffff, 4), 'big'))
        self.words(0x8021c10c, 0x80223800, 74)
        self.words(0x80259348, 0x07800438)
        self.words(0x802593a8, 0x00010000)
        self.records = []
        for pool, base, owner, records in ((0x17, 0x800000, 0x80224000, 0x80225000),
                                          (0x22, 0x5987800, 0x80224100, 0x80225100)):
            self.words(0x80223800 + pool * 4, owner)
            self.words(owner, 0x801f6b88, pool, 1, base, 6 * SLOT_BYTES, 6, 0, 0, 0, records, 0, 5, 0, 0, 0, 0)
            self.words(records, owner, base, SLOT_BYTES, 0x01000000)
            self.records.append(records)
        self.fixture = HdCapturedInputFixture.__new__(HdCapturedInputFixture)
        self.fixture.sources = [('synthetic-test', 'test', self.source)] * 2
        self.fixture.frames = ((0, 0),)
        self.fixture.writes = []
        self.submission = {'pc': '0x8009451c', 'memory': [None,
            struct.pack('>6I', 0, 0, 0xa30f00, 0, 0, 0).hex()]}
        self.cores = [SimpleNamespace(shared_base=0, exception_alias=0x8000000, cpu=cpu)] * 2

    def words(self, at, *values):
        struct.pack_into('>' + str(len(values)) + 'I', self.h.cpu.metadata, at & 0x1fffffff, *values)

    def test_owned_pair_copied(self):
        row = self.fixture.inject(self.h, self.cores, self.submission, 0)
        self.assertEqual(set(self.h.cpu.planes), {0x800000, 0x5987800})
        self.assertTrue(all(p['spu_and_both_mbp_views_match'] for p in row['planes']))

    def test_unowned_second_plane_prevents_first_write(self):
        self.words(self.records[1] + 12, 0)
        with self.assertRaisesRegex(ValueError, 'allocation and reference'):
            self.fixture.inject(self.h, self.cores, self.submission, 0)
        self.assertFalse(self.h.cpu.planes)

    def test_invalid_geometry_and_addresses(self):
        cases = [(0x0f000870, (0, 0, 0xa30f00, 0)),
                 (0x07800438, (1, 0, 0xa30f00, 0)),
                 (0x07800438, (0, 1, 0xa30f00, 0)),
                 (0x07800438, (6 * SLOT_BYTES // 8, 0, 0xa30f00, 0))]
        for geometry, words in cases:
            with self.subTest(geometry=geometry, words=words):
                self.words(0x80259348, geometry)
                self.submission['memory'][1] = struct.pack('>4I', *words).hex()
                with self.assertRaises(ValueError):
                    self.fixture.inject(self.h, self.cores, self.submission, 0)
                self.assertFalse(self.h.cpu.planes)

    def test_no_implicit_frame_repetition(self):
        with self.assertRaisesRegex(ValueError, 'exhausted'):
            self.fixture.inject(self.h, self.cores, self.submission, 1)
        self.assertFalse(self.h.cpu.planes)


if __name__ == '__main__':
    unittest.main()
