"""Test the public MXF parser with generated metadata and no video material."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/media/fs5_mxf_headers.py"
sys.path.insert(0, str(TOOL.parent))
from fs5_mxf_headers import HEADER_KEY, PICTURE_KEY, read_xavc


def unsigned_exp_golomb(value):
    binary = f"{value + 1:b}"
    return "0" * (len(binary) - 1) + binary


def picture_metadata():
    ue = unsigned_exp_golomb
    fields = "".join((
        f"{122:08b}{0:08b}{51:08b}", ue(0), ue(2), ue(2), ue(2), "00",
        ue(0), ue(0), ue(0), ue(1), "0", ue(239), ue(134), "110", "01",
    ))
    padded = fields + "0" * (-len(fields) % 8)
    units = bytes.fromhex("0000000167") + int(padded, 2).to_bytes(len(padded) // 8, "big")
    units += bytes.fromhex("0000000109f0")
    header = HEADER_KEY.ljust(16, b"\0") + b"\0"
    return header + PICTURE_KEY.ljust(16, b"\0") + bytes([len(units)]) + units


class FormatParserTests(unittest.TestCase):
    def test_reads_synthetic_uhd_422_10bit_sps(self):
        with tempfile.TemporaryDirectory() as folder:
            clip = Path(folder) / "metadata-only.mxf"
            clip.write_bytes(picture_metadata())
            expected = {
                "width": 3840, "height": 2160, "profile_idc": 122, "level_idc": 51,
                "chroma": "4:2:2", "luma_bits": 10, "chroma_bits": 10,
            }
            self.assertEqual(read_xavc(clip), expected)
            output = subprocess.check_output([sys.executable, "-B", str(TOOL), folder], text=True)
            self.assertEqual(json.loads(output)["avc_formats"], [dict(expected, clips=1)])

    def test_rejects_non_mxf_file(self):
        with tempfile.TemporaryDirectory() as folder:
            clip = Path(folder) / "invalid.mxf"
            clip.write_bytes(b"not a container")
            with self.assertRaisesRegex(ValueError, "MXF header"):
                read_xavc(clip)


if __name__ == "__main__":
    unittest.main()
