import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from beaune_mbp_configuration_diagnostic import MbpConfigurationDiagnostic


class ConfigurationTests(unittest.TestCase):
    def test_native_setup_ports_consume_one_admission_each(self):
        port=MbpConfigurationDiagnostic()
        for start,(field,_,commit) in port.PORTS.items():
            with self.subTest(start=start):
                self.assertEqual(port.access(start,False),1)
                if start in (0x350,0x405):port.access(commit,True,0x10100)
                else:
                    port.access(field,True,0)
                    port.access(commit,True,1)
                self.assertEqual(port.access(start,False),0)
                with self.assertRaises(ValueError):port.access(commit,True,1)
        self.assertEqual(len(port.report()['committed']),8)
        self.assertFalse(port.report()['processing_implemented'])

    def test_unknown_results_and_empty_commit_are_rejected(self):
        port=MbpConfigurationDiagnostic()
        for register,write,value in ((0x702,False,None),(0x701,False,None),
                                     (0x71f,True,1),(0x700,True,0),(0x71f,True,0)):
            if register==0x700:
                port.access(register,write,value)
            else:
                with self.assertRaises(ValueError):port.access(register,write,value)
        self.assertEqual(port.committed,{})
        self.assertFalse(port.handles(0x720))

    def test_401_read_is_distinct_from_401_write(self):
        port=MbpConfigurationDiagnostic()
        port.access(0x401,True,0x12345678)
        port.access(0x41f,True,1)
        self.assertEqual(port.access(0x400,False),0)
        self.assertEqual(port.access(0x401,False),1)
        self.assertEqual(port.committed[0x400][0x401],0x12345678)
        port.access(0x420,True,2)
        port.access(0x43f,True,1)
        self.assertEqual(port.access(0x401,False),0)

    def test_405_status_does_not_read_back_written_configuration(self):
        port=MbpConfigurationDiagnostic()
        port.access(0x405,True,0)
        port.access(0x41f,True,1)
        self.assertEqual(port.access(0x405,False),1)
        port.access(0x478,True,0x66)
        self.assertEqual(port.access(0x405,False),0)
        self.assertEqual(port.committed[0x405],{0x478:0x66})
