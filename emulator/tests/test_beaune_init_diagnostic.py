"""Fixture event ordering only; native firmware integration is tested separately."""
from pathlib import Path
from collections import Counter
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from beaune_gcs_fixture import InitializationDiagnostic


class InitializationEventTests(unittest.TestCase):
    def setUp(self):
        self.probe = SimpleNamespace(host_command=None, command_consumed=False,
            gcs_pending=False, enable_gcs_init_fixture=Mock(),
            receive_timer_expiration=Mock(return_value={}),
            receive_gcs_init_fixture=Mock(return_value={}))
        self.scheduler = SimpleNamespace(settle=Mock(return_value=True))
        self.diag = InitializationDiagnostic(self.probe,
            [SimpleNamespace() for _ in range(3)], self.scheduler, 1)

    def init_command(self):
        self.probe.host_command = bytes.fromhex('0000000e') + bytes(60)
        self.probe.command_consumed = True

    def test_no_timer_before_native_command_consumption(self):
        self.assertTrue(self.diag.settle())
        self.init_command()
        self.probe.command_consumed = False
        self.assertTrue(self.diag.settle())
        self.probe.receive_timer_expiration.assert_not_called()

    def test_repeated_poll_cannot_repeat_timer_or_requested_irq(self):
        self.init_command()
        self.probe.gcs_pending = True
        self.assertTrue(self.diag.settle())
        self.assertTrue(self.diag.settle())
        self.probe.receive_timer_expiration.assert_called_once()
        self.probe.receive_gcs_init_fixture.assert_called_once()

    def test_native_boundary_prevents_event_injection(self):
        self.init_command()
        self.scheduler.settle.return_value = False
        self.assertFalse(self.diag.settle())
        self.probe.receive_timer_expiration.assert_not_called()
        self.probe.receive_gcs_init_fixture.assert_not_called()

    def test_first_command_other_than_init_is_rejected(self):
        self.init_command()
        self.probe.host_command = bytes.fromhex('00000010') + bytes(60)
        self.assertFalse(self.diag.settle())
        self.probe.receive_timer_expiration.assert_not_called()
        self.assertEqual(self.diag.events[0]['kind'], 'unexpected_first_command')

    def test_no_gcs_event_without_native_request(self):
        self.init_command()
        self.assertTrue(self.diag.settle())
        self.probe.receive_timer_expiration.assert_called_once()
        self.probe.receive_gcs_init_fixture.assert_not_called()

    def test_unconsumed_command_timer_budget_is_finite(self):
        self.init_command()
        self.diag.deferred_timer_limit = 2
        self.assertTrue(self.diag.settle())
        self.probe.command_consumed = False
        for _ in range(5):
            self.assertTrue(self.diag.settle())
        self.assertEqual(self.diag.deferred_timers, 2)
        self.assertEqual(self.probe.receive_timer_expiration.call_count, 3)

    def test_default_does_not_advance_a_deferred_command(self):
        self.init_command()
        self.assertTrue(self.diag.settle())
        self.probe.command_consumed = False
        for _ in range(3):
            self.assertTrue(self.diag.settle())
        self.assertEqual(self.diag.deferred_timers, 0)
        self.probe.receive_timer_expiration.assert_called_once()

    def test_recording_guards_require_ready_initialization_and_remain_opt_in(self):
        self.assertFalse(self.probe.imola_nonzero_guard_fixture)
        self.assertFalse(self.probe.gcs_no_error_fixture)
        with self.assertRaises(ValueError):
            InitializationDiagnostic(self.probe, [SimpleNamespace() for _ in range(3)],
                self.scheduler, 0, recording_guard_fixtures=True)
        diag = InitializationDiagnostic(self.probe, [SimpleNamespace() for _ in range(3)],
            self.scheduler, 1, recording_guard_fixtures=True)
        self.assertTrue(diag.recording_guard_fixtures)
        self.assertTrue(self.probe.imola_nonzero_guard_fixture)
        self.assertTrue(self.probe.gcs_no_error_fixture)

    def query_diagnostic(self, bound=3):
        self.probe.host_results = []
        self.probe.reason = {'kind': 'wait_for_interrupt'}
        self.probe.boundary_ordinal = 0
        def boundary():
            self.probe.boundary_ordinal += 1
            return {'reason': dict(self.probe.reason)}
        self.probe.receive_boundary = Mock(side_effect=boundary)
        diag = InitializationDiagnostic(self.probe, [SimpleNamespace() for _ in range(3)],
            self.scheduler, 1, recording_guard_fixtures=True, time_query_boundaries=bound)
        diag.timer_used = True
        self.probe.host_command = bytes.fromhex('00000302') + bytes(60)
        return diag

    def test_query_boundary_waits_for_native_pop_and_has_finite_budget(self):
        diag = self.query_diagnostic()
        self.assertTrue(diag.settle())
        self.probe.receive_boundary.assert_not_called()
        self.probe.command_consumed = True
        for _ in range(4):
            self.assertTrue(diag.settle())
        self.assertEqual(self.probe.receive_boundary.call_count, 3)

    def test_query_boundary_stops_after_original_reply(self):
        diag = self.query_diagnostic()
        self.probe.command_consumed = True
        def boundary():
            self.probe.boundary_ordinal += 1
            self.probe.host_results.append({'raw_memory_hex': '00000403' + '00'*60})
            return {}
        self.probe.receive_boundary.side_effect = boundary
        self.assertTrue(diag.settle())
        self.probe.receive_boundary.assert_called_once()

    def test_query_boundary_does_not_run_for_other_consumed_commands(self):
        diag = self.query_diagnostic()
        self.probe.host_command = bytes.fromhex('00000502') + bytes(60)
        self.probe.command_consumed = True
        self.assertTrue(diag.settle())
        self.probe.receive_boundary.assert_not_called()

    def test_alternating_fields_require_declared_boundaries(self):
        with self.assertRaises(ValueError):
            InitializationDiagnostic(self.probe, [SimpleNamespace() for _ in range(3)],
                self.scheduler, 1, recording_guard_fixtures=True, alternating_query_fields=True)
        diag = self.query_diagnostic()
        self.assertFalse(diag.alternating_query_fields)
        self.assertFalse(self.probe.alternating_query_fields)

    def test_query_interval_timers_precede_boundary_and_do_not_repeat_on_poll(self):
        diag = self.query_diagnostic(bound=1)
        diag.timers_before_query_boundary = 8
        self.probe.command_consumed = True
        order = []
        self.probe.receive_timer_expiration.side_effect = lambda **kw: order.append('timer') or {}
        self.probe.receive_boundary.side_effect = lambda: order.append('field') or {}
        self.assertTrue(diag.settle())
        self.assertTrue(diag.settle())
        self.assertEqual(order, ['timer'] * 8 + ['field'])
        self.assertEqual(len(diag.query_interval_timer_events), 8)

    def test_failed_interval_prevents_later_timers_and_field(self):
        diag = self.query_diagnostic(bound=1)
        diag.timers_before_query_boundary = 8
        self.probe.command_consumed = True
        self.scheduler.settle.side_effect = [True, False]
        self.assertFalse(diag.settle())
        self.probe.receive_timer_expiration.assert_called_once()
        self.probe.receive_boundary.assert_not_called()

    def test_query_interval_requires_declared_boundary(self):
        with self.assertRaises(ValueError):
            InitializationDiagnostic(self.probe, [SimpleNamespace() for _ in range(3)],
                self.scheduler, 1, timers_before_query_boundary=8)

    def test_field_identity_fixture_preserves_irq_status_and_other_read_sites(self):
        from unittest.mock import patch
        from beaune_gcs_fixture import GcsInitProbe
        from beaune_vdi_fixture import VdiBoundaryProbe
        probe = VdiBoundaryProbe.__new__(VdiBoundaryProbe)
        probe.m = SimpleNamespace(UC_MIPS_REG_PC=1)
        probe.vdi_pending = True
        probe.alternating_query_fields = True
        probe.field_identity_reads = []
        cpu = SimpleNamespace(reg_read=Mock(return_value=0x800945ac))
        with patch.object(GcsInitProbe, '_io_read', return_value=0x12340000):
            for ordinal in range(1, 7):
                probe.boundary_ordinal = ordinal
                self.assertEqual(probe._io_read(cpu, 0xc, 4, 0x5c01e000),
                                 0x32340000 | ((ordinal - 1) & 1))
            probe.alternating_query_fields = False
            self.assertEqual(probe._io_read(cpu, 0xc, 4, 0x5c01e000), 0x32340000)
            cpu.reg_read.return_value = 0x800945a8
            probe.vdi_pending = False
            self.assertEqual(probe._io_read(cpu, 0xc, 4, 0x5c01e000), 0x12340000)
            self.assertEqual(len(probe.field_identity_reads), 7)
            del probe.field_identity_reads
            del probe.alternating_query_fields
            cpu.reg_read.return_value = 0x800945ac
            self.assertEqual(probe._io_read(cpu, 0xc, 4, 0x5c01e000), 0x12340000)
            self.assertFalse(probe.field_identity_reads[0]['authored_alternation'])


class GcsRegisterWriteTests(unittest.TestCase):
    def make_probe(self):
        from beaune_gcs_fixture import GcsInitProbe
        probe = GcsInitProbe.__new__(GcsInitProbe)
        probe.ucmod = SimpleNamespace(UC_MEM_WRITE=1)
        probe.irq_phase = False
        probe.registers = {}
        probe.read_counts = Counter()
        probe.write_counts = Counter()
        probe.written = set()
        probe.events = []
        probe.reason = None
        probe.gcs_fixture = 'acknowledge'
        probe.gcs_pending = False
        probe.gcs_ack_high = False
        probe.gcs_events = []
        probe._stop = Mock()
        return probe

    def test_zero_request_write_is_native_gcs_teardown(self):
        probe = self.make_probe()
        cpu = SimpleNamespace(reg_read=Mock(return_value=0x8001be88))
        probe._mmio(cpu, 1, 0x5c023468, 4, 0, None)
        self.assertFalse(probe.gcs_pending)
        self.assertEqual(probe.gcs_events, [{
            'kind': 'native_gcs_reset_or_stop', 'address': '0x5c023468', 'value': 0}])
        probe._stop.assert_not_called()

    def test_one_request_write_still_requires_native_configuration(self):
        probe = self.make_probe()
        cpu = SimpleNamespace(reg_read=Mock(return_value=0x8001c2c0))
        probe.registers.update({0x5c023430: 1, 0x5c0234e0: 0x10})
        probe._mmio(cpu, 1, 0x5c023468, 4, 1, None)
        self.assertTrue(probe.gcs_pending)
        self.assertEqual(probe.gcs_events[-1]['kind'], 'authored_init_irq_pending')
        probe._stop.assert_not_called()


if __name__ == '__main__':
    unittest.main()
