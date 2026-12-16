from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'Tools'),str(ROOT/'FS5 Emulator/tools')]
from beaune_secondary import MbpProbe
from build_mbp_result_trace_hook import build
from verify_mbp_trace_firmware_boot import TraceMbpProbe


class TraceIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory=ROOT/'Analysis/beaune-sections'
        cls.boot=(directory/'section-02-802ba000.bin').read_bytes()
        cls.original=(directory/'section-03-802bb000.bin').read_bytes()
        cls.candidate=build()[0]

    def test_stock_probe_still_rejects_candidate(self):
        MbpProbe._validate_images(None,self.boot,self.original,1,2)
        with self.assertRaises(ValueError):
            MbpProbe._validate_images(None,self.boot,self.candidate,1,2)

    def test_explicit_trace_probe_accepts_only_reproducible_bytes(self):
        TraceMbpProbe._validate_images(None,self.boot,self.candidate,1,2)
        for data in (self.original,self.candidate[:-1],self.candidate[:-1]+b'X'):
            with self.assertRaises(ValueError):
                TraceMbpProbe._validate_images(None,self.boot,data,1,2)

    def test_trace_probe_rejects_wrong_bootstrap_or_core(self):
        with self.assertRaises(ValueError):
            TraceMbpProbe._validate_images(None,self.boot[:-1],self.candidate,1,2)
        with self.assertRaises(ValueError):
            TraceMbpProbe._validate_images(None,self.boot,self.candidate,3,4)


if __name__=='__main__': unittest.main()
