# SPDX-License-Identifier: GPL-2.0-or-later
"""Input guards and actual MIPS extension/delay-slot execution, without firmware."""
from collections import Counter, deque
import importlib.util
from pathlib import Path
import struct
import unittest

SPEC = importlib.util.spec_from_file_location("beaune_mips", Path(__file__).resolve().parents[1] / "tools/beaune_mips.py")
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)
try:
    import unicorn
    from unicorn import mips_const as m
except ImportError:
    unicorn = None


class DescriptorTests(unittest.TestCase):
    def test_arm_written_bytes_are_little_endian(self):
        words = [0x94000000, 0, 0x4000000, 0, 0x80000000, 0, 0x20000000, 0, 0]
        self.assertEqual(probe.descriptor_words(struct.pack("<9I", *words), 1433540), words)
        with self.assertRaises(ValueError):
            probe.descriptor_words(struct.pack(">9I", *words), 1433540)

    def test_descriptor_size_window_and_alignment_fail_closed(self):
        words = [0x94000000, 0, 0x4000000, 0, 0x80000000, 0, 0x20000000, 0, 0]
        with self.assertRaises(ValueError):
            probe.descriptor_words(b"\0" * 35, 1)
        for index, value in ((0, 0x94000004), (1, 1), (2, 0x1000), (8, 0x4000000)):
            changed = words.copy()
            changed[index] = value
            with self.assertRaises(ValueError):
                probe.descriptor_words(struct.pack("<9I", *changed), 1433540)

    def test_unknown_images_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "verified stock"):
            probe.checked_inputs(b"not IPL", b"not firmware", b"\0" * 36)

    def test_only_kseg_aliases_are_translated(self):
        self.assertEqual(probe.physical(0xBFC00000), 0x1FC00000)
        self.assertEqual(probe.physical(0x9FC00000), 0x1FC00000)
        self.assertEqual(probe.physical(0x5C018000), 0x5C018000)


@unittest.skipUnless(unicorn, "requires optional Unicorn 2.1.4")
class InstructionTests(unittest.TestCase):
    def execute(self, words, stop, *, mmio=False, stop_hook=True,
                harness_type=probe.IplProbe, initial_state=None, extra_mmio=()):
        # Small authored instruction fixture; no Sony firmware is distributed.
        harness = object.__new__(harness_type)
        for key, value in (initial_state or {}).items():
            setattr(harness, key, value)
        harness.cpu = unicorn.Uc(unicorn.UC_ARCH_MIPS, unicorn.UC_MODE_MIPS32 | unicorn.UC_MODE_BIG_ENDIAN)
        harness.cpu.ctl_set_cpu_model(m.UC_CPU_MIPS32_24KC)
        harness.ucmod, harness.m = unicorn, m
        harness.cpu.ctl_set_tlb_mode(unicorn.UC_TLB_VIRTUAL)
        harness.cpu.hook_add(unicorn.UC_HOOK_TLB_FILL, harness._tlb)
        harness.cpu.mem_map(0, 0x2000)
        harness.cpu.mem_write(0x1000, struct.pack(">" + "I" * len(words), *words))
        harness.instructions, harness.ic, harness.reason = 0, 0, None
        harness.trace, harness.special_counts = deque(maxlen=48), Counter()
        harness.last_pc, harness.resume_pc = None, None
        harness.custom, harness.mmio_delay_slots = {}, {}
        harness.observing_result = False
        harness._index_instructions(struct.pack(">" + "I" * len(words), *words), 0x1000)
        if mmio:
            harness.registers, harness.write_counts = {}, Counter()
            harness.read_counts = Counter()
            harness.written, harness.progress = set(), []
            harness.events, harness.host_results = [], []
            harness.cpu.mmio_map(0x10000000, 0x1000, harness._io_read, 0x10000000, harness._io_write, 0x10000000)
            harness.cpu.mmio_map(probe.LOCAL_IO, 0x1000, harness._io_read, probe.LOCAL_IO, harness._io_write, probe.LOCAL_IO)
            if harness._is_mmio(0x18000000):
                harness.cpu.mmio_map(0x18000000, 0x1000, harness._io_read, 0x18000000,
                                     harness._io_write, 0x18000000)
        harness.cpu.hook_add(unicorn.UC_HOOK_CODE, harness._code)
        for region in extra_mmio:
            harness.cpu.mmio_map(region,0x1000,harness._io_read,region,harness._io_write,region)
        if stop_hook:
            harness.cpu.hook_add(unicorn.UC_HOOK_CODE, lambda cpu, address, size, data: cpu.emu_stop(), begin=stop, end=stop)
        address = 0x1000
        for _ in range(10):
            harness.resume_pc = None
            harness.cpu.emu_start(address, 0, count=100)
            if harness.resume_pc is None or harness.reason is not None:
                break
            address = harness.resume_pc
        self.assertEqual(harness.cpu.reg_read(m.UC_MIPS_REG_PC), stop)
        return harness

    def test_word_byte_swap_preserves_jal_delay_slot_and_return_address(self):
        h = self.execute([0x3C081234, 0x35085678, 0x0C000406, 0x7C0848E0,
                          0x2410FFFF, 0, 0x24100007, 0], 0x1020)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T1), 0x78563412)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0), 7)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_RA), 0x1010)

    def test_ram_store_in_branch_delay_then_jal(self):
        # Regression for the independently reproduced virtual-TLB exception.
        # BEQ not taken; SW in its delay slot; then JAL with ADDIU in its slot.
        h = self.execute([0x24100001, 0x24120800, 0x12000005, 0xAE50003C,
                          0x0C000408, 0x24040104, 0, 0, 0], 0x1020)
        self.assertEqual(bytes(h.cpu.mem_read(0x83C, 4)), b'\0\0\0\1')
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_A0), 0x104)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_RA), 0x1018)

    def test_allegrex_halt_waits_without_executing_the_following_instruction(self):
        h = self.execute([0x70000000, 0x24100007], 0x1000, stop_hook=False)
        self.assertEqual(h.reason['kind'], 'wait_for_interrupt')
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0), 0)
        self.assertEqual(h.special_counts['halt'], 1)

    def test_allegrex_madd_signed_accumulator_and_high_word(self):
        # LO=5, HI=0, -2*3 => HI:LO=-1.
        h = self.execute([0x24080005,0x01000013,0x00000011,0x2409fffe,
                          0x240a0003,0x012a001c,0x00008012,0x00008810,0],0x1020)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),0xffffffff)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S1),0xffffffff)

    def test_allegrex_minmax_signed_bounds_and_aliases(self):
        for left,right in ((0x80000000,0x7fffffff),(0xffffffff,1),(7,7)):
            for fn in (0x2c,0x2d):
                with self.subTest(left=left,right=right,fn=fn):
                    # Destination aliases RS, followed by a write to $zero.
                    h=self.execute([0x3c080000|(left>>16),0x35080000|(left&0xffff),
                        0x3c090000|(right>>16),0x35290000|(right&0xffff),
                        (8<<21)|(9<<16)|(8<<11)|fn,(8<<21)|(9<<16)|fn,0],0x1018)
                    signed=[v if v<0x80000000 else v-0x100000000 for v in (left,right)]
                    expected=(min(signed) if fn==0x2d else max(signed))&0xffffffff
                    self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T0),expected)
                    self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_0),0)

    def test_allegrex_min_in_jal_delay_preserves_control_flow(self):
        h=self.execute([0x2408fff4,0x24090033,0x0c000406,
            (8<<21)|(9<<16)|(16<<11)|0x2d,0x2411ffff,0,0x24110007,0],0x1020)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),0xfffffff4)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S1),7)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_RA),0x1010)

    def test_allegrex_min_conditional_delay_uses_pre_slot_operands_and_annul(self):
        # MIN overwrites the branch's RS, so evaluating the condition after it
        # would silently select a different path for several of these cases.
        for opcode in (4,5,6,7,20,21,22,23):
            for value in (-2,0,2):
                with self.subTest(opcode=opcode,value=value):
                    ordinary = opcode-16 if opcode>=20 else opcode
                    taken = {4:value==0,5:value!=0,6:value<=0,7:value>0}[ordinary]
                    executed = taken or opcode<20
                    branch=(opcode<<26)|(8<<21)|4
                    h=self.execute([0x24080000|(value&0xffff),0x2409fffd,branch,
                        (8<<21)|(9<<16)|(8<<11)|0x2d,
                        0x24100001,0x08000409,0,0x24100002,0,0],0x1024)
                    self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),2 if taken else 1)
                    self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T0),
                                     (-3 if executed else value)&0xffffffff)
                    self.assertEqual(h.special_counts['min_allegrex'],int(executed))

    def test_allegrex_min_regimm_delay_and_likely_annul(self):
        for condition in (0,1,2,3):
            for value in (-2,0,2):
                with self.subTest(condition=condition,value=value):
                    taken=value<0 if condition in (0,2) else value>=0
                    executed=taken or condition<2
                    h=self.execute([0x24080000|(value&0xffff),0x2409fffd,
                        (1<<26)|(8<<21)|(condition<<16)|4,
                        (8<<21)|(9<<16)|(8<<11)|0x2d,
                        0x24100001,0x08000409,0,0x24100002,0,0],0x1024)
                    self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),2 if taken else 1)
                    self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T0),
                                     (-3 if executed else value)&0xffffffff)
                    self.assertEqual(h.special_counts['min_allegrex'],int(executed))

    def test_allegrex_madd_carry_and_jump_delay(self):
        # HI:LO=2:FFFFFFFF; MADD 2*1 in JAL delay => 3:1.
        h = self.execute([0x2408ffff,0x01000013,0x24090002,0x01200011,
                          0x240a0001,0x0c000408,0x012a001c,0x2412ffff,
                          0x00008012,0x00008810,0],0x1028)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),1)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S1),3)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S2),0)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_RA),0x101c)

    def test_allegrex_msub_and_unsigned_accumulate_variants(self):
        # HI:LO=0:5; operand FFFFFFFE differs sharply signed versus unsigned.
        for function,expected in ((0x2e,11),(0x1d,12884901887),(0x2f,(-12884901877)&0xffffffffffffffff)):
            with self.subTest(function=hex(function)):
                h = self.execute([0x24080005,0x01000013,0x00000011,0x2409fffe,
                    0x240a0003,0x012a0000|function,0x00008012,0x00008810,0],0x1020)
                actual = h.cpu.reg_read(m.UC_MIPS_REG_S0) | (h.cpu.reg_read(m.UC_MIPS_REG_S1)<<32)
                self.assertEqual(actual,expected)

    def test_local_control_write_in_jal_delay_slot_preserves_flow(self):
        # Same write shape as stock SPU 0x800035ac/35b0, with authored target.
        h = self.execute([0x3C0BB100, 0x356B0044, 0x24020003,
                          0x0C000406, 0xAD620000, 0x2410FFFF,
                          0x24100007, 0], 0x1020, mmio=True)
        self.assertEqual(h.registers[0x11000044], 3)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_RA), 0x1014)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0), 7)
        self.assertIsNone(h.reason)
        self.assertEqual(h.host_results, [])
        self.assertFalse(h.events[-1]["interrupt_delivery"])

    def test_interrupt_control_storage_round_trip(self):
        h = self.execute([0x24080001, 0x70080026, 0x70090024, 0], 0x1010)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T1), 1)
        self.assertEqual(dict(h.special_counts), {"mtic": 1, "mfic": 1})

    def test_journal_clock_advances_without_synthesizing_results(self):
        h = self.execute([0x3C08B000, 0x8D090050, 0,
                          0x8D0A0050, 0], 0x1014, mmio=True)
        first = h.cpu.reg_read(m.UC_MIPS_REG_T1)
        second = h.cpu.reg_read(m.UC_MIPS_REG_T2)
        self.assertGreater(first, 0)
        self.assertGreater(second, first)
        self.assertIsNone(h.reason)
        self.assertEqual(h.host_results, [])

    def test_mmio_in_jal_delay_slot_does_not_execute_callee_twice(self):
        # Unicorn 2.1.4 otherwise executes the callee's first decrement twice.
        h = self.execute([0x3C08B000, 0x241D0800, 0x0C000406, 0xAD000004,
                          0x2410FFFF, 0, 0x27BDFFE0, 0], 0x1020, mmio=True)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_SP), 0x7E0)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_RA), 0x1010)
        self.assertEqual(h.write_counts[0x10000004], 1)
        self.assertEqual(h.special_counts["mmio_jump_delay"], 1)

    def test_conditional_mmio_delay_executes_once_taken_and_not_taken(self):
        for opcode, register, taken in ((4, 0, True), (4, 1, False),
                                       (5, 1, True), (5, 0, False)):
            with self.subTest(opcode=opcode, register=register):
                # Branch to 1020; the non-taken path additionally sets s0.
                branch = (opcode << 26) | (9 << 21) | 2
                h = self.execute([0x3C08B000, 0x241D0800, 0x24090000 | register,
                                  0, 0, branch, 0xAD000004, 0x24100007,
                                  0x27BDFFE0, 0], 0x1028, mmio=True)
                self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_SP), 0x7E0)
                self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0), 0 if taken else 7)
                self.assertEqual(h.write_counts[0x10000004], 1)

    def test_likely_branch_annuls_mmio_delay_when_not_taken(self):
        # BEQL t1,zero,+2 is false: the MMIO store must never occur.
        h = self.execute([0x3C08B000, 0x24090001, 0x51200002,
                          0xAD000004, 0x24100007, 0], 0x1018, mmio=True)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0), 7)
        self.assertEqual(h.write_counts[0x10000004], 0)


if __name__ == "__main__":
    unittest.main()
