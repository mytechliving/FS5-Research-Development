"""Instruction-level checks for the explicitly advanced native scheduler clock."""
import unittest
from pathlib import Path
import sys
import test_beaune_mips as base_tests
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from beaune_interrupt import SpuInterruptProbe
from beaune_scheduler_clock import SchedulerClockMixin


class Probe(SchedulerClockMixin, SpuInterruptProbe):
    pass


@unittest.skipUnless(base_tests.unicorn, 'requires patched Unicorn')
class SchedulerClockTests(unittest.TestCase):
    def execute(self, words, stop):
        return base_tests.InstructionTests.execute(self, words, stop, harness_type=Probe,
            initial_state=dict(scheduler_clock_enabled=True, scheduler_count=0x325aa0,
                scheduler_compare=0x325aa0, scheduler_pending=True, scheduler_accesses=[],
                pending={0}, cp0_accesses=[], dispatch_calls=[], exception_returns=[]))

    def test_compare_ack_clears_scheduler_only(self):
        # Pending IP7 and mailbox IP4; Count write alone does not acknowledge.
        h = self.execute([0x40086800, 0x40804800, 0x40096800,
                          0x240a0042, 0x408a5800, 0x400b6800, 0x400c5800, 0], 0x101c)
        m = base_tests.m
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T0), 0x9000)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T1), 0x9000)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T3), 0x1000)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T4), 0x42)
        self.assertEqual(h.scheduler_count, 0)
        self.assertFalse(h.scheduler_pending)
        self.assertEqual(h.pending, {0})

    def test_native_counter_remainder_sequence(self):
        # Equivalent to the original Count/Compare arithmetic at80000C40..C78.
        h = self.execute([0x40094800, 0x3c080032, 0x35085aa0, 0x0128001b,
                          0x00004810, 0x40885800, 0x40894800, 0x400a4800, 0], 0x1020)
        self.assertEqual(h.cpu.reg_read(base_tests.m.UC_MIPS_REG_T2), 0)
        self.assertEqual(h.scheduler_compare, 0x325aa0)
        self.assertFalse(h.scheduler_pending)

    def test_compare_write_in_delay_slot(self):
        h = self.execute([0x240a0077, 0x0c000405, 0x408a5800, 0x2410ffff,
                          0, 0x400b5800, 0], 0x1018)
        self.assertEqual(h.cpu.reg_read(base_tests.m.UC_MIPS_REG_T3), 0x77)
        self.assertEqual(h.cpu.reg_read(base_tests.m.UC_MIPS_REG_RA), 0x100c)
        self.assertEqual(h.cpu.reg_read(base_tests.m.UC_MIPS_REG_S0), 0)
        self.assertFalse(h.scheduler_pending)


if __name__ == '__main__':
    unittest.main()
