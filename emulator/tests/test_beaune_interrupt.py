"""CPU fixtures for explicit CP0 shadowing and ESP mailbox behavior."""
import unittest
import struct
from pathlib import Path
import sys
import test_beaune_mips as base_tests
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from beaune_interrupt import SpuInterruptProbe
from beaune_esp import EspProbe
from beaune_esp_interrupt import EspCommandProbe
from beaune_system import ColdSpuProbe

m = getattr(base_tests,'m',None)


@unittest.skipUnless(base_tests.unicorn,'requires Unicorn with local virtual-TLB fix')
class InterruptTests(unittest.TestCase):
    def execute(self,words,stop,**kwargs):
        return base_tests.InstructionTests.execute(self,words,stop,harness_type=SpuInterruptProbe,
            initial_state={'pending':{0,1},'messages':{},'shadow_epc':0x12345678,
                           'cp0_accesses':[],'dispatch_calls':[],'exception_returns':[]},**kwargs)

    def test_cause_and_epc_reads_preserve_values(self):
        h = self.execute([0x40086800,0x40097000,0],0x1008)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T0),0x1000)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T1),0x12345678)

    def test_cp0_status_trace_records_mask_before_and_written_value(self):
        h = base_tests.InstructionTests.execute(self,
            [0x3c091001,0x35290401,0x40086000,0x40896000,0x400a6000,0],0x1018,
            harness_type=SpuInterruptProbe,
            initial_state={'pending':set(),'messages':{},'shadow_epc':0,
                'cp0_accesses':[],'cp0_status_accesses':[],'dispatch_calls':[],
                'exception_returns':[]})
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T0)&0x400,0)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T2)&0x400,0x400)
        self.assertEqual([(row['operation'],row['hcm_command_mask'])
                          for row in h.cp0_status_accesses],
                         [('mfc0',False),('mtc0',True),('mfc0',True)])

    def test_secondary_tx_free_and_rx_pending_are_independent(self):
        h = base_tests.InstructionTests.execute(self,
            [0x3c085c01,0x8d092010,0x240a0020,0xad0a2000,
             0x240b1234,0xad0b2004,0x240c0001,0xad0c2010,0],0x101c,
            harness_type=SpuInterruptProbe,mmio=True,stop_hook=False,
            extra_mmio=(0x5c012000,),initial_state={
                'pending':{0},'messages':{0:{'word0':0x100,'word1':0}},
                'consumed':[],'cp0_accesses':[],'dispatch_calls':[],
                'hcm_writes':[],'capture_host_result':False,'clock_gear_fixture':None})
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T1),10)
        self.assertEqual(h.reason['kind'],'secondary_command_emitted')
        self.assertFalse(h.reason['delivered_to_secondary'])
        self.assertEqual(h.outbound_messages,{0:{'word0':0x20,'word1':0x1234}})
        self.assertEqual(h._io_read(h.cpu,16,4,0x5c012000),8)
        h._io_write(h.cpu,16,4,4,0x5c012000)
        self.assertEqual(h._io_read(h.cpu,16,4,0x5c012000),0)
        self.assertEqual(h.consumed,[0])
        self.assertEqual(h._io_read(h.cpu,16,4,0x5c014000),2)

    def test_epc_write_in_jump_delay_preserves_target(self):
        h = self.execute([0x240a1234,0x0c000405,0x408a7000,0x2410ffff,0,
                          0x40097000,0],0x1018)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T1),0x1234)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_RA),0x100c)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),0)

    def test_exception_return_stops_before_native_cpu_uses_unset_epc(self):
        h = self.execute([0x42000018,0x24100007],0x1000,stop_hook=False)
        self.assertEqual(h.reason['kind'],'native_eret_boundary')
        self.assertEqual(h.reason['target'],'0x12345678')
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),0)

    def test_pending_router_bits_match_two_native_mbp_routes(self):
        h = self.execute([0x3c08b000,0x8d090030,0],0x1008,mmio=True)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T1),0xa0000)

    def test_vdi_slot_trace_captures_record_without_mutating_guest_memory(self):
        h = self.execute([0],0x1000)
        h.capture_vdi_slot_trace = True
        h.vdi_slot_trace = []
        obj, source = 0x1200, 0x1800
        slot = (obj + 0x26c) & 0x1fffffff
        payload = bytes(range(0x24))
        h.cpu.mem_write(slot, b'\x01' + bytes(0x23))
        h.cpu.mem_write(source & 0x1fffffff, payload)
        h.cpu.reg_write(m.UC_MIPS_REG_A0, obj)
        h.cpu.reg_write(m.UC_MIPS_REG_A1, source)
        h._trace_vdi_slot(h.cpu, 0x800929fc)
        event = h.vdi_slot_trace[0]
        self.assertEqual(event['event'], 'record_enqueue_entry')
        self.assertEqual(event['object'], '0x1200')
        self.assertEqual(event['slot_byte'], '01')
        self.assertEqual(event['record_0x24_hex'], payload.hex())
        self.assertEqual(bytes(h.cpu.mem_read(slot, 0x24)), b'\x01' + bytes(0x23))
        self.assertEqual(bytes(h.cpu.mem_read(source & 0x1fffffff, 0x24)), payload)

    def test_non_vdi_assertion_does_not_invent_vdi_slot(self):
        h = self.execute([0],0x1000)
        h.capture_vdi_slot_trace = True
        h.vdi_slot_trace = []
        h.cpu.reg_write(m.UC_MIPS_REG_S0,0x00f35494)
        h.cpu.reg_write(m.UC_MIPS_REG_A0,0x802071bc)
        h.cpu.reg_write(m.UC_MIPS_REG_A1,0x802071ac)
        h.cpu.reg_write(m.UC_MIPS_REG_A2,0x1bd)  # vdi_ctrl.cxx:445
        h._trace_vdi_slot(h.cpu,0x800033f0)
        event = h.vdi_slot_trace[0]
        self.assertEqual(event['event'],'assertion_handler')
        self.assertEqual(event['assertion_line'],0x1bd)
        self.assertIsNone(event['object'])
        self.assertIsNone(event['slot_address'])
        self.assertIsNone(event['slot_byte'])

    def test_vdi_line_313_assertion_retains_slot_correlation(self):
        h = self.execute([0],0x1000)
        h.capture_vdi_slot_trace = True
        h.vdi_slot_trace = []
        obj = 0x1200
        slot = (obj + 0x26c) & 0x1fffffff
        h.cpu.mem_write(slot,b'\x01')
        h.cpu.reg_write(m.UC_MIPS_REG_S0,obj + 0x26c)
        h.cpu.reg_write(m.UC_MIPS_REG_A2,0x139)  # vdi_ctrl.cxx:313
        h._trace_vdi_slot(h.cpu,0x800033f0)
        event = h.vdi_slot_trace[0]
        self.assertEqual(event['assertion_line'],0x139)
        self.assertEqual(event['object'],'0x1200')
        self.assertEqual(event['slot_address'],hex(slot))
        self.assertEqual(event['slot_byte'],'01')

    def test_vcap_gate_trace_reads_only_native_gate_fields(self):
        h = self.execute([0],0x1000)
        h.capture_vdi_slot_trace = True
        h.vdi_slot_trace = []
        arg = 0x1800
        h.cpu.mem_write(arg + 0x58,b'\x02\x00\x00\x00\x00\x00\x00\x02')
        h.cpu.reg_write(m.UC_MIPS_REG_A0,arg)
        h._trace_vdi_slot(h.cpu,0x800971b8)
        h.cpu.reg_write(m.UC_MIPS_REG_V0,1)
        h._trace_vdi_slot(h.cpu,0x80093948)
        h._trace_vdi_slot(h.cpu,0x80097294)
        entry, returned, credit_return = h.vdi_slot_trace
        self.assertEqual(entry['buffer_driver_argument'],'0x1800')
        self.assertEqual(entry['buffer_driver_credit_58'],2)
        self.assertEqual(entry['buffer_driver_mode_5c'],2)
        self.assertIsNone(entry['slot_address'])
        self.assertEqual(returned['buffer_driver_return_v0'],'0x1')
        self.assertEqual(returned['buffer_driver_argument'],'0x1800')
        self.assertEqual(credit_return['event'],'buffer_driver_credit_return_entry')
        self.assertEqual(credit_return['buffer_driver_gate_operation'],'return')
        self.assertEqual(credit_return['buffer_driver_credit_58'],2)

    def test_timer_acknowledgement_clears_only_timer_pending(self):
        h=base_tests.InstructionTests.execute(self,
            [0x3c08b000,0x8d090034,0x400a6800,0x3c0b5c03,
             0x8d6ca010,0xad60a00c,0x8d6da010,0x400e6800,0],0x1020,
            harness_type=SpuInterruptProbe,mmio=True,extra_mmio=(0x5c02a000,),
            initial_state={'pending':{0},'messages':{},'timer_model_enabled':True,
                'timer_pending':True,'cp0_accesses':[],'dispatch_calls':[],
                'capture_host_result':False,'clock_gear_fixture':None,'hcm_writes':[]})
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T1),1)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T2),0x5000)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T4),1)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T5),0)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T6),0x1000)
        self.assertEqual(h.pending,{0})
        self.assertFalse(h.timer_pending)

    def test_timer_rejects_unobserved_acknowledgement(self):
        h=base_tests.InstructionTests.execute(self,
            [0x3c085c03,0x24090001,0xad09a00c,0x24100007],0x1008,
            harness_type=SpuInterruptProbe,mmio=True,stop_hook=False,
            extra_mmio=(0x5c02a000,),initial_state={'pending':set(),'messages':{},
                'timer_model_enabled':True,'timer_pending':True,'cp0_accesses':[],
                'dispatch_calls':[],'capture_host_result':False,
                'clock_gear_fixture':None,'hcm_writes':[]})
        self.assertEqual(h.reason['kind'],'unsupported_timer_acknowledgement')
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),0)
        self.assertTrue(h.timer_pending)

    def test_host_command_does_not_hide_secondary_interrupts(self):
        for consumed,pending,expected in ((False,{0,1,2},0x10a0004),
                                           (True,{0},0x20000),(True,set(),0)):
            with self.subTest(consumed=consumed,pending=pending):
                h = base_tests.InstructionTests.execute(self,
                    [0x3c085c00,0x3c0a0400,0xad0a4020,
                     0x3c08b000,0x8d090030,0],0x1014,
                    harness_type=ColdSpuProbe,mmio=True,extra_mmio=(0x5c004000,),
                    initial_state={'irq_phase':True,'host_command':bytes(64),
                        'command_consumed':consumed,'pending':pending,'messages':{},
                        'cp0_accesses':[],'dispatch_calls':[],
                        'capture_host_result':False,'clock_gear_fixture':None,
                        'hcm_writes':[],'consumed':[]})
                self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T1),expected)

    def test_eret_continuation_clears_exl_and_resumes_saved_target(self):
        h = base_tests.InstructionTests.execute(self,
            [0x3c081000,0x35080002,0x40886000,0x42000018,0x2410ffff,0,
             0x24100007,0],0x101c,harness_type=SpuInterruptProbe,
            initial_state={'pending':set(),'messages':{},'shadow_epc':0x1018,
                           'cp0_accesses':[],'dispatch_calls':[],'exception_returns':[],
                           'continue_tasks':True})
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),7)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_CP0_STATUS)&2,0)
        self.assertEqual(h.exception_returns,[0x1018])

    def test_replay_crosses_slices_and_enforces_aggregate_budget(self):
        h = self.execute([0],0x1000)
        # Real guest loop: 131072 iterations, three instructions each. It must
        # outlive a 100000-instruction slice without being reported as halted.
        h.cpu.mem_write(0x1100,struct.pack('>6I',0x3c080002,0x2508ffff,
                                        0x1d00fffe,0,0,0))
        def done(cpu,address,size,data):
            h.reason = {'kind':'fixture_complete'}
            cpu.emu_stop()
        h.cpu.hook_add(base_tests.unicorn.UC_HOOK_CODE,done,begin=0x1110,end=0x1110)
        h.consumed = []
        h.continue_tasks = True
        h.clock_gear_fixture = 2
        h.capture_host_result = False
        h.hcm_writes = []
        h.host_result_acked_count = 0
        h.host_results = []
        # Report-only fields normally read firmware globals, absent in this fixture.
        h._read32 = lambda address: 0
        h._cpu_state = lambda: {}
        initial_instructions = h.instructions
        first = h.replay(0x1100,max_instructions=250000,timeout_seconds=5)
        self.assertEqual(first['reason']['kind'],'replay_execution_limit')
        self.assertEqual(first['instructions']-initial_instructions,250000)
        self.assertGreater(h.cpu.reg_read(m.UC_MIPS_REG_T0),0)
        h.reason = None
        second = h.replay(h.cpu.reg_read(m.UC_MIPS_REG_PC),max_instructions=200000,timeout_seconds=5)
        self.assertEqual(second['reason']['kind'],'fixture_complete')
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T0),0)
        h.hcm_writes.append({'fixture':'later mutation'})
        self.assertEqual(first['hcm_writes'],[])
        self.assertEqual(second['hcm_writes'],[])


@unittest.skipUnless(base_tests.unicorn,'requires Unicorn with local virtual-TLB fix')
class EspTests(unittest.TestCase):
    def test_native_esp_receive_shape_clears_only_rx(self):
        h = base_tests.InstructionTests.execute(self,
            [0x3c08b000,0x8d090010,0x8d0a0008,0x8d0b000c,
             0x400c6800,0x240d0004,0xad0d0010,0x8d0e0010,0x400f6800,0],
            0x1024,harness_type=EspCommandProbe,mmio=True,
            initial_state={'capture_mailbox':True,'outbound':[],'outbound_acked_count':0,
                'incoming':{'word0':0x30000,'word1':0x803610c0},'incoming_consumed':False,
                'shadow_epc':0x1000,'cp0_accesses':[],'exception_returns':[],
                'diagnostic_clock':False})
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T1),10)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T2),0x30000)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T3),0x803610c0)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T4),0x800)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T6),2)
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T7),0)
        self.assertTrue(h.incoming_consumed)
        self.assertEqual(h.outbound,[])

    def test_empty_esp_receive_stops_before_stale_payload_is_used(self):
        h = base_tests.InstructionTests.execute(self,
            [0x3c08b000,0x8d0a0008,0x24100007],0x1004,
            harness_type=EspCommandProbe,mmio=True,stop_hook=False,
            initial_state={'capture_mailbox':True,'outbound':[],'outbound_acked_count':0,
                'incoming':{'word0':0x30000,'word1':0x803610c0},'incoming_consumed':True,
                'shadow_epc':0x1000,'cp0_accesses':[],'exception_returns':[],
                'diagnostic_clock':False})
        self.assertEqual(h.reason['kind'],'empty_esp_mailbox_payload_read')
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),0)

    def test_native_esp_send_shape_captures_words_and_stops(self):
        h = base_tests.InstructionTests.execute(self,
            [0x3c08b000,0x8d090010,0x340a60c0,0xad0a0000,0xad000004,
             0x240b0001,0xad0b0010,0x24100007],0x1018,
            harness_type=EspProbe,mmio=True,stop_hook=False,
            initial_state={'capture_mailbox':True,'outbound':[],'outbound_acked_count':0,'diagnostic_clock':False})
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_T1),2)
        self.assertEqual(h.outbound,[{'word0':0x60c0,'word1':0}])
        self.assertFalse(h.reason['delivered_to_spu'])
        self.assertEqual(h.host_results,[])
        self.assertEqual(h.cpu.reg_read(m.UC_MIPS_REG_S0),0)
