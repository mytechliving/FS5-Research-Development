"""Transport rejection/cleanup checks; the real CPU integration is a separate probe."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from beaune_transport import NativeFileTransport


class NativeFileTransportGuards(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        (self.path/'boot.json').write_text('{}')
        self.h = SimpleNamespace(host_result_acked_count=0,host_results=[],
            registers={0x5c0040a4:0x04000000},reason={'kind':'wait_for_interrupt'},
            receive_host_result_pop=Mock(),receive_host_command=Mock())

    def bridge(self):
        return NativeFileTransport(self.h,self.path,command_limit=2,ready_irq_fixture=True)

    def test_unpublished_result_ack_cannot_advance_native_counter(self):
        bridge = self.bridge()
        (self.path/'native-result-00000001.ack').write_bytes(b'\x01')
        report = bridge.run(0.01)
        self.assertEqual(report['stop_reason'],'transport_error')
        self.assertIn('never published',report['error'])
        self.h.receive_host_result_pop.assert_not_called()
        self.assertEqual(self.h.host_result_acked_count,0)
        self.assertFalse(list(self.path.glob('*.ready')))

    def test_malformed_ack_is_not_consumption(self):
        self.h.host_results = [dict(raw_memory_hex=bytes(64).hex(),pc=0x8001b3d8)]
        bridge = self.bridge()
        (self.path/'native-result-00000001.ack').write_bytes(b'\x02')
        report = bridge.run(0.01)
        self.assertFalse(report['completed'])
        self.assertIn('invalid transport payload',report['error'])
        self.h.receive_host_result_pop.assert_not_called()
        self.assertEqual(self.h.host_result_acked_count,0)
        self.assertEqual((self.path/'native-peer-stopped.bin').read_bytes(),b'\x01')

    def test_partial_command_never_reaches_cpu(self):
        bridge = self.bridge()
        bridge.poll()
        (self.path/'native-command-00000001.bin').write_bytes(bytes(63))
        report = bridge.run(0.01)
        self.assertIn('invalid transport size',report['error'])
        self.h.receive_host_command.assert_not_called()
        self.assertFalse((self.path/'native-command-00000002.ready').exists())

    def test_native_execution_boundary_withdraws_admission(self):
        bridge = self.bridge()
        bridge.poll()
        def blocked(payload,**kwargs):
            self.h.command_consumed = True
            self.h.reason = {'kind':'unmodeled_hardware_read','address':0x5c000100}
            return {'reason':self.h.reason}
        self.h.receive_host_command.side_effect = blocked
        (self.path/'native-command-00000001.bin').write_bytes(bytes(64))
        report = bridge.run(0.01)
        self.assertEqual(report['stop_reason'],'native_execution_boundary')
        self.assertFalse(report['completed'])
        self.assertFalse((self.path/'native-command-00000002.ready').exists())
        self.assertEqual((self.path/'native-peer-stopped.bin').read_bytes(),b'\x01')

    def test_inactivity_closes_outstanding_credit(self):
        bridge = self.bridge()
        report = bridge.run(0)
        self.assertEqual(report['stop_reason'],'transport_inactivity_timeout')
        self.assertFalse(report['completed'])
        self.assertTrue((self.path/'native-command-00000001.ready').exists())
        self.assertEqual((self.path/'native-peer-stopped.bin').read_bytes(),b'\x01')
        self.h.receive_host_command.assert_not_called()

    def test_supervisor_stop_preserves_an_unconsumed_command(self):
        bridge = self.bridge()
        bridge.poll()
        self.h.command_consumed = False
        self.h.receive_host_command.return_value = {'reason': self.h.reason}
        data = bytes(range(64))
        (self.path/'native-command-00000001.bin').write_bytes(data)
        bridge.poll()
        (self.path/'native-stop-request.bin').write_bytes(b'\x01')
        self.assertTrue(bridge.poll())
        self.assertEqual(bridge.report['stop_reason'], 'supervisor_stop_requested')
        self.assertEqual(bridge.report['pending_command_sequence'], 1)
        self.assertFalse(bridge.report['completed'])
        self.assertFalse((self.path/'native-command-00000001.ack').exists())
        self.assertFalse((self.path/'native-command-00000002.ready').exists())
        self.assertEqual((self.path/'native-command-00000001.bin').read_bytes(), data)

    def test_old_transport_files_cannot_be_reused(self):
        (self.path/'native-command-00000001.ready').write_bytes(b'\x01')
        with self.assertRaisesRegex(ValueError,'fresh'):
            self.bridge()
        self.h.receive_host_command.assert_not_called()

    def test_deferred_native_command_retains_packet_and_withholds_next_credit(self):
        bridge = self.bridge()
        bridge.poll()
        def deferred(payload,**kwargs):
            self.h.command_consumed = False
            return {'reason':self.h.reason,'host_command_consumed':False}
        self.h.receive_host_command.side_effect = deferred
        data=bytes(range(64))
        (self.path/'native-command-00000001.bin').write_bytes(data)
        self.assertTrue(bridge.poll())
        self.assertFalse(bridge.closed)
        self.assertEqual(bridge.pending_command['payload_hex'],data.hex())
        self.assertFalse((self.path/'native-command-00000001.ack').exists())
        self.assertFalse((self.path/'native-command-00000002.ready').exists())
        self.assertFalse(bridge.poll())
        # An external native event later consumed the existing slot.
        self.h.command_consumed = True
        self.assertTrue(bridge.poll())
        self.assertEqual(self.h.receive_host_command.call_count,1)
        self.assertIsNone(bridge.pending_command)
        self.assertEqual((self.path/'native-command-00000001.ack').read_bytes(),b'\x01')
        self.assertEqual((self.path/'native-command-00000002.ready').read_bytes(),b'\x01')
        self.assertTrue(bridge.report['commands'][0]['native_consumed'])

    def test_final_deferred_command_cannot_complete_transport_bound(self):
        bridge=NativeFileTransport(self.h,self.path,command_limit=1,ready_irq_fixture=True)
        bridge.poll()
        self.h.command_consumed=False
        self.h.receive_host_command.return_value={'reason':self.h.reason,'host_command_consumed':False}
        (self.path/'native-command-00000001.bin').write_bytes(bytes(64))
        bridge.poll()
        self.assertFalse(bridge.closed)
        report=bridge.run(0)
        self.assertFalse(report['completed'])
        self.assertEqual(report['consumed_command_count'],0)
        self.assertEqual(report['pending_command_sequence'],1)
        self.assertFalse((self.path/'native-command-00000001.ack').exists())

    def test_late_consumption_is_recorded_even_if_following_native_work_blocks(self):
        def settle():
            if self.h.receive_host_command.called:
                self.h.command_consumed=True
                self.h.reason={'kind':'unmodeled_mmio_read'}
                return False
            return True
        bridge=NativeFileTransport(self.h,self.path,command_limit=1,ready_irq_fixture=True,settle_native=settle)
        bridge.poll()
        self.h.command_consumed=False
        self.h.receive_host_command.return_value={'reason':self.h.reason,'host_command_consumed':False}
        (self.path/'native-command-00000001.bin').write_bytes(bytes(64))
        bridge.poll()
        self.assertTrue(bridge.closed)
        self.assertFalse(bridge.report['completed'])
        self.assertEqual(bridge.report['consumed_command_count'],1)
        self.assertIsNone(bridge.report['pending_command_sequence'])
        self.assertEqual((self.path/'native-command-00000001.ack').read_bytes(),b'\x01')


if __name__ == '__main__':
    unittest.main()
