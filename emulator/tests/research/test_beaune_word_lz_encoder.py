from pathlib import Path
import random
import struct
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'Tools'))
from build_compact_beaune_candidate import encode, build
from extract_beaune_sections import decode


class EncoderTests(unittest.TestCase):
    ENDS = (19, 50, 211, 461)
    EXTENDED = (28, 106, 448, 1792)

    def check(self, words):
        raw = struct.pack(f'>{len(words)}H', *words)
        packed = encode(raw, self.ENDS, self.EXTENDED)
        self.assertEqual(decode(packed, self.ENDS, self.EXTENDED, len(raw)), raw)
        return packed

    def test_overlapping_runs_and_phase_transitions(self):
        for size in (2, 15, 16, 17, 28, 106, 448, 1792, 8192):
            with self.subTest(size=size): self.check([0x4321] * size)
        self.assertLess(len(self.check([0] * 16384)), 512)

    def test_window_eviction_and_literal_reset(self):
        rng = random.Random(13)
        noise = [rng.randrange(65536) for _ in range(5000)]
        self.check([7] * 3000 + noise + [7] * 3000 + noise[:128])

    def test_partial_control_group_and_end_of_input(self):
        for length in range(1, 65):
            self.check(list(range(length)))
            self.check([0, 1] * length + [0])

    def test_image_end_marker_and_unchanged_compressed_sections(self):
        image, manifest = build()
        stock = (ROOT / 'Camera Firmware Dumps/unpacked-local/nflasha15_unpacked_unpacked/beaune/firmware.bin').read_bytes()
        self.assertEqual(len(image), len(stock))
        end_offset, size, address = struct.unpack_from('>3I', image, 0x10 + 9 * 12)
        self.assertEqual((end_offset, size, address), (len(image) - 4, 0, 0))
        self.assertEqual(image[end_offset:end_offset + 4], b'EndM')
        for index, section in enumerate(manifest['sections']):
            self.assertEqual(section['offset'] % 4, 0)
            if index:
                offset, length, _ = struct.unpack_from('>3I', stock, 0x10 + index * 12)
                self.assertEqual(image[section['offset']:section['offset'] + section['compressed_bytes']],
                                 stock[offset:offset + length])


if __name__ == '__main__': unittest.main()
