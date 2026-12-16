import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from beaune_mbp_descriptor_diagnostic import MbpDescriptorDiagnostic


class DescriptorTests(unittest.TestCase):
    def submit(self, port, first):
        if first:
            port.access(0x600,True,2)
            port.access(0x603,True,1)
        port.access(0x601,True,0x1234)
        port.access(0x602,True,0x5678)
        port.access(0x605,True,1)

    def test_finite_admission_does_not_complete_or_replenish(self):
        port=MbpDescriptorDiagnostic(1)
        self.assertEqual(port.access(0x600,False),1)
        self.submit(port,True)
        for _ in range(3):self.assertEqual(port.access(0x600,False),0)
        self.assertEqual(len(port.submissions),1)
        self.assertFalse(port.report()['processing_implemented'])
        with self.assertRaises(ValueError):port.access(0x601,True,0)

    def test_optional_second_submission_retains_configuration(self):
        port=MbpDescriptorDiagnostic(2)
        self.submit(port,True)
        with self.assertRaises(ValueError):port.access(0x605,True,1)
        self.submit(port,False)
        self.assertEqual(port.submissions[1]['fields']['0x600'],'0x2')
        self.assertEqual(port.credits,[0,2])
        port.access(0,True,1)
        with self.assertRaises(ValueError):port.access(0x605,True,1)
        self.submit(port,True)
        self.assertEqual(port.credits,[0,1])

    def test_unsupported_access_and_incomplete_commit_rejected(self):
        port=MbpDescriptorDiagnostic(1)
        for register,write,value in ((0,False,None),(0,True,2),(0x605,True,0),
                                     (0x601,False,None),(0x700,False,None),(0x605,True,1)):
            with self.subTest(register=register,write=write,value=value):
                with self.assertRaises(ValueError):port.access(register,write,value)
        self.assertEqual(port.submissions,[])
