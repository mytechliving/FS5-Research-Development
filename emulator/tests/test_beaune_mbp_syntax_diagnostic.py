import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from beaune_mbp_syntax_diagnostic import MbpSyntaxDiagnostic


class SyntaxTests(unittest.TestCase):
    def test_fragments_cross_bytes_and_end_marker_does_not_add_bits(self):
        port=MbpSyntaxDiagnostic()
        self.assertEqual(port.access(0x3c1,False),1)
        port.access(0x3c1,True,0x10000)
        port.access(0x3c0,True,0x03000005)
        port.access(0x3c0,True,0x06000015)
        port.access(0x3c0,True,0x80000000)
        report=port.report()
        self.assertEqual(report['streams'][0],{'bank':0,'bit_count':9,'zero_padded_bytes_hex':'aa80'})
        self.assertEqual(report['boundaries'][0]['bit_offset'],9)
        self.assertFalse(report['processing_implemented'])

    def test_banks_and_configuration_are_separate(self):
        port=MbpSyntaxDiagnostic()
        port.access(0x3c1,True,0)
        port.access(0x3c0,True,0x18000001)
        port.bank=1
        with self.assertRaises(ValueError):port.access(0x3c0,False)
        port.access(0x3c1,True,0)
        port.access(0x3c0,True,0x08000067)
        self.assertEqual([s['zero_padded_bytes_hex'] for s in port.report()['streams']],['000001','67'])

    def test_unknown_commands_and_overflow_stop(self):
        port=MbpSyntaxDiagnostic(2)
        with self.assertRaises(ValueError):port.access(0x3c0,True,0x01000001)
        port.access(0x3c1,True,0)
        for command in (0x40000000,0x19000000,0x01000002):
            with self.assertRaises(ValueError):port.access(0x3c0,True,command)
        port.access(0x3c0,True,0)
        with self.assertRaises(ValueError):port.access(0x3c0,False)
