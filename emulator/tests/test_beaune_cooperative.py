"""Mailbox ownership/failure checks using authored CPU stubs, not native proof."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from beaune_cooperative import CooperativeScheduler


class CooperativeOwnershipTests(unittest.TestCase):
    def setUp(self):
        m=SimpleNamespace(UC_MIPS_REG_CP0_STATUS=0,UC_MIPS_REG_PC=1)
        regs={0:0x1001,1:0x800005a4}
        cpu=SimpleNamespace(reg_read=lambda r:regs[r],reg_write=lambda r,v:regs.__setitem__(r,v))
        self.h=SimpleNamespace(pending=set(),consumed=[0,1,2],outbound_messages={},messages={},
            reason={'kind':'wait_for_interrupt'},m=m,cpu=cpu,ic=1,replay=Mock())
        self.regs=regs
        self.cores=[SimpleNamespace(reason={'kind':'wait_for_interrupt'},incoming_consumed=False,
            outbound=[],outbound_acked_count=0,receive_spu_command=Mock(),
            resume_after_tx_consumption=Mock()) for _ in range(3)]
        self.scheduler=CooperativeScheduler(self.h,self.cores)
        self.scheduler.started=True # Isolate post-startup mailbox ownership.

    def command(self,consumed,kind):
        packet={'word0':0,'word1':0x80300000}
        self.h.outbound_messages[0]=packet.copy()
        self.h.reason={'kind':'secondary_command_emitted','core':0}
        def receive(message):
            self.assertEqual(message,packet)
            self.cores[0].incoming_consumed=consumed
            self.cores[0].reason={'kind':kind}
            return {'reason':self.cores[0].reason}
        self.cores[0].receive_spu_command.side_effect=receive
        return packet

    def test_unconsumed_command_keeps_original_slot_and_stops(self):
        packet=self.command(False,'unmodeled_mbp_accelerator_instruction')
        self.assertFalse(self.scheduler.settle())
        self.assertEqual(self.h.outbound_messages,{0:packet})
        self.assertEqual(self.scheduler.responses,{})
        self.assertEqual(self.scheduler.report['stopped']['reason'],'secondary_did_not_consume_command')
        self.h.replay.assert_not_called()

    def test_consumed_command_with_unsupported_execution_has_no_invented_reply(self):
        self.command(True,'unmodeled_mbp_control_register')
        self.assertFalse(self.scheduler.settle())
        self.assertEqual(self.h.outbound_messages,{})
        self.assertEqual(self.scheduler.responses,{})
        self.assertEqual(self.scheduler.inflight,{})
        self.assertEqual(self.scheduler.report['stopped']['reason'],'secondary_execution_boundary')
        self.h.replay.assert_not_called()

    def test_unconsumed_response_does_not_acknowledge_secondary(self):
        self.scheduler.responses[0]={'word0':0x100,'word1':0}
        def run(**kwargs):
            self.h.reason={'kind':'wait_for_interrupt'}
            return {'reason':self.h.reason}
        self.h.replay.side_effect=run
        self.assertFalse(self.scheduler.settle())
        self.assertEqual(self.h.pending,{0})
        self.assertIn(0,self.scheduler.inflight)
        self.cores[0].resume_after_tx_consumption.assert_not_called()
        self.assertEqual(self.cores[0].outbound_acked_count,0)

    def test_masked_spu_interrupt_preserves_undelivered_response(self):
        message={'word0':0x100,'word1':0}
        self.scheduler.responses[0]=message.copy()
        self.regs[0]=1
        self.assertFalse(self.scheduler.settle())
        self.assertEqual(self.scheduler.responses,{0:message})
        self.assertFalse(self.h.pending)
        self.h.replay.assert_not_called()

    def test_unsupported_spu_boundary_does_not_resume_it(self):
        self.h.reason={'kind':'unmodeled_mmio_read','address':0x5c000100}
        self.assertFalse(self.scheduler.settle())
        self.h.replay.assert_not_called()
        for core in self.cores:
            core.receive_spu_command.assert_not_called()

    def test_missing_native_startup_consumption_is_rejected(self):
        self.h.consumed=[0,1]
        with self.assertRaisesRegex(ValueError,'startup'):
            CooperativeScheduler(self.h,self.cores)


if __name__=='__main__':unittest.main()
