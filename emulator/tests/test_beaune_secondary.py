"""Execute authored MBP control-register instruction fixtures, not firmware."""
from pathlib import Path
import sys
import unittest
import test_beaune_mips as base_tests
m = getattr(base_tests, 'm', None)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
from beaune_secondary import MbpProbe, OPAQUE_ACCELERATOR_WORDS
from beaune_mbp_interrupt import MbpCommandProbe
from beaune_mbp_descriptor_diagnostic import MbpDescriptorDiagnostic


@unittest.skipUnless(base_tests.unicorn, 'requires Unicorn with local virtual-TLB fix')
class MbpControlTests(unittest.TestCase):
    def test_opaque_accelerator_encodings_stop_at_original_instruction(self):
        for word in OPAQUE_ACCELERATOR_WORDS:
            with self.subTest(instruction=hex(word)):
                h=base_tests.InstructionTests.execute(self,[word,0x24100007],0x1000,
                    harness_type=MbpProbe,stop_hook=False,
                    initial_state={'core_control':{0x10:0,0x11:0},'events':[]})
                self.assertEqual(h.reason['kind'],'unmodeled_mbp_accelerator_instruction')
                self.assertEqual(h.reason['instruction'],hex(word))
                self.assertEqual(h.reason['pc'],0x1000)
                self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),0)
                self.assertEqual(h.events,[])

    def test_descriptor_diagnostic_preserves_bank_and_stops_replenishing(self):
        port=MbpDescriptorDiagnostic(1)
        configuration={'bank':0,'pending':{},'committed':{}}
        h=base_tests.InstructionTests.execute(self,
            [0x24030001,0xb0e30000,0x68e40600,0xb0e30600,0xb0e30601,
             0xb0e30602,0xb0e30603,0xb0e30605,0x68e50600,0],0x1024,
            harness_type=MbpProbe,
            initial_state={'descriptor_admission_diagnostic':port,
                'buffer_configuration_fixture':configuration,'events':[],
                'core_control':{0x10:0,0x11:0}})
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_A0),1)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_A1),0)
        self.assertEqual(configuration['bank'],1)
        self.assertEqual(port.submissions,[{'bank':1,'fields':{
            '0x600':'0x1','0x601':'0x1','0x602':'0x1','0x603':'0x1'}}])
        self.assertEqual(h.core_control,{0x10:0,0x11:0})

    def test_opaque_delay_slot_stops_at_slot_without_scheduling_target(self):
        h=base_tests.InstructionTests.execute(self,
            [0x0c000404,0x68006360,0x24100007,0,0x24110009],0x1004,
            harness_type=MbpProbe,stop_hook=False,
            initial_state={'core_control':{0x10:0,0x11:0},'events':[]})
        self.assertEqual(h.reason['kind'],'unmodeled_mbp_accelerator_instruction')
        self.assertEqual(h.reason['pc'],0x1004)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_PC),0x1004)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_RA),0x1008)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),0)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S1),0)
        self.assertIsNone(h.resume_pc)

    def test_annulled_opaque_delay_slot_does_not_stop(self):
        # BNEL zero,zero is not taken, so its slot must not be interpreted.
        h=base_tests.InstructionTests.execute(self,
            [0x54000002,0x68006360,0x24100007,0],0x100c,
            harness_type=MbpProbe,
            initial_state={'core_control':{0x10:0,0x11:0},'events':[]})
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),7)
        self.assertIsNone(h.reason)

    def execute(self, words, stop, *, capture=False, **kwargs):
        return base_tests.InstructionTests.execute(self, words, stop, harness_type=MbpProbe,
            initial_state={'core_control':{0x10:0,0x11:15},'events':[],
                           'capture_mailbox':capture,'outbound':[]}, **kwargs)

    def test_mask_write_in_jal_slot_preserves_return_and_reads_back(self):
        h = self.execute([0x24030005,0x0c000405,0xb0e30010,0x2410ffff,0,
                          0x68e40010,0], 0x1018)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_A0),5)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_RA),0x100c)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),0)

    def test_ack_clears_only_requested_flags(self):
        h = self.execute([0x24030005,0xb0e30011,0x68e40011,0],0x100c)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_A0),10)

    def test_unknown_control_access_stops_before_following_instruction(self):
        h = self.execute([0x68e40012,0x24100007],0x1000,stop_hook=False)
        self.assertEqual(h.reason['kind'],'unmodeled_mbp_control_register')
        self.assertEqual(h.reason['register'],0x12)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),0)

    def test_native_tx_commit_captures_words_without_host_reply(self):
        h = self.execute([0x3c08b800,0x8d090010,0x240a0100,0xad0a0000,
                          0xad000004,0x240b0001,0xad0b0010,0x24100007],
                         0x1018,mmio=True,capture=True,stop_hook=False)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T1),2)
        self.assertEqual(h.outbound,[{'word0':0x100,'word1':0}])
        self.assertEqual(h.reason['kind'],'mbp_message_emitted')
        self.assertFalse(h.reason['delivered_to_spu'])
        self.assertEqual(h.host_results,[])
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),0)

    def test_incoming_mailbox_pop_clears_irq_but_preserves_tx_free(self):
        h = base_tests.InstructionTests.execute(self,
            [0x3c08b800,0x8d090010,0x8d0a0008,0x8d0b000c,
             0x400c6800,0x240d0004,0xad0d0010,0x8d0e0010,0x400f6800,0],
            0x1024,harness_type=MbpCommandProbe,mmio=True,
            initial_state={'capture_mailbox':True,'outbound':[],'outbound_acked_count':0,
                'incoming':{'word0':0x20,'word1':0x1234},'incoming_consumed':False,
                'shadow_epc':0x1000,'cp0_accesses':[],'exception_returns':[]})
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T1),10)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T2),0x20)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T3),0x1234)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T4),0x800)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T6),2)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T7),0)
        self.assertTrue(h.incoming_consumed)

    def test_write_observation_does_not_supply_unmodeled_reads(self):
        h = base_tests.InstructionTests.execute(self,
            [0x24030020,0x0c000405,0xb0e30001,0x2410ffff,0,0x68e40001,0],
            0x1014,harness_type=MbpProbe,stop_hook=False,
            initial_state={'observe_control_writes':True,'events':[]})
        self.assertEqual(h.reason['kind'],'unmodeled_mbp_control_register')
        self.assertFalse(h.reason['write'])
        self.assertEqual(h.events[0]['register'],'0x1')
        self.assertEqual(h.events[0]['value'],'0x20')
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),0)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_RA),0x100c)

    def test_empty_aux_mailbox_cannot_supply_payload(self):
        h = base_tests.InstructionTests.execute(self,
            [0x3c08b800,0x8d090050,0x8d0a0048,0x24100007],0x1008,
            harness_type=MbpProbe,mmio=True,stop_hook=False,
            initial_state={'empty_aux_mailbox':True,'capture_mailbox':True,'outbound':[]})
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T1),0)
        self.assertEqual(h.reason['kind'],'empty_aux_mailbox_data_read')
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),0)

    def test_buffer_fixture_commits_descriptor_without_irq_and_rejects_reuse(self):
        fixture={'bank':0,'pending':{},'committed':{}}
        h=base_tests.InstructionTests.execute(self,
            [0x68e40500,0x24030020,0xb0e30500,0xb0e30501,0xb0e30508,
             0xb0e30509,0x24050001,0xb0e5050f,0x68e60500,0x24100007],0x1020,
            harness_type=MbpProbe,stop_hook=False,
            initial_state={'buffer_configuration_fixture':fixture,'events':[],
                           'core_control':{0x10:0,0x11:0}})
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_A0),1)
        self.assertEqual(fixture['committed'][0],{0x500:32,0x501:32,0x508:32,0x509:32})
        self.assertEqual(h.reason['kind'],'unsupported_buffer_configuration_fixture')
        self.assertEqual(h.core_control,{0x10:0,0x11:0})
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),0)

    def test_buffer_fixture_rejects_incomplete_commit(self):
        h=base_tests.InstructionTests.execute(self,[0x24030001,0xb0e3050f,0x24100007],0x1004,
            harness_type=MbpProbe,stop_hook=False,
            initial_state={'buffer_configuration_fixture':{'bank':0,'pending':{},'committed':{}},'events':[]})
        self.assertEqual(h.reason['kind'],'incomplete_buffer_configuration_fixture')
        self.assertEqual(h.buffer_configuration_fixture['committed'],{})

    def test_buffer_fixture_status_is_bank_specific(self):
        h=base_tests.InstructionTests.execute(self,
            [0x24030001,0xb0e30000,0x68e40500,0xb0e00000,0x68e50500],0x1010,
            harness_type=MbpProbe,stop_hook=False,
            initial_state={'buffer_configuration_fixture':{'bank':0,'pending':{},'committed':{0:{}}},'events':[]})
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_A0),1)
        self.assertEqual(h.reason['kind'],'unsupported_buffer_configuration_fixture')
        self.assertEqual(h.reason['bank'],0)
