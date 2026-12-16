import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from beaune_mbp_initial_work_diagnostic import MbpInitialWorkDiagnostic


class InitialWorkTests(unittest.TestCase):
    def test_hd_site_must_be_selected_explicitly(self):
        with self.assertRaises(ValueError):
            MbpInitialWorkDiagnostic().admit(0x68006404, 0x8fd3043c)
        port = MbpInitialWorkDiagnostic('hd')
        with self.assertRaises(ValueError):
            port.admit(0x68006404, 0x8001dc80)
        port.admit(0x68006404, 0x8fd3043c)
        for register in port.REGISTERS:
            port.access(register, True, 0, 0)
        self.assertTrue(port.report()['complete'])
        self.assertEqual(port.report()['entry'], '0x8fd3043c')
        with self.assertRaises(ValueError):
            port.admit(0x68006404, 0x8fd3043c)
        with self.assertRaises(ValueError):
            MbpInitialWorkDiagnostic('automatic')

    def test_admission_is_bound_to_one_original_site(self):
        port = MbpInitialWorkDiagnostic()
        for word, pc in ((0x68006407, 0x8001dc80), (0x68006404, 0x1000)):
            with self.assertRaises(ValueError):
                port.admit(word, pc)
        self.assertFalse(port.admitted)
        self.assertFalse(port.handles(0x42e))
        port.admit(0x68006404, 0x8001dc80)
        with self.assertRaises(ValueError):
            port.admit(0x68006404, 0x8001dc80)

    def test_no_results_or_out_of_order_writes_are_invented(self):
        port = MbpInitialWorkDiagnostic()
        port.admit(0x68006404, 0x8001dc80)
        with self.assertRaises(ValueError):
            port.access(0x460, False, None, 0)
        with self.assertRaises(ValueError):
            port.access(0x461, True, 0, 0)
        self.assertEqual(port.writes, [])
        self.assertFalse(port.handles(0x901))

    def test_completed_transaction_cannot_replenish_itself(self):
        port = MbpInitialWorkDiagnostic()
        port.admit(0x68006404, 0x8001dc80)
        for register in port.REGISTERS:
            port.access(register, True, 0, 0)
        self.assertTrue(port.report()['complete'])
        with self.assertRaises(ValueError):
            port.access(0x460, True, 0, 0)
