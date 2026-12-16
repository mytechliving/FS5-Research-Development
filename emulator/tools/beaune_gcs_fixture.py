"""Opt-in GCS initialization branch fixture; not a physical link model.

Derived from native SPU 8001C200, 8001DE6C and IRQ handler 80002EF0.
No pixels, DMA, frame events, or encoder completion are supplied.
"""
from beaune_system import ColdSpuProbe


class InitializationDiagnostic:
    """Reuse the bounded initialization experiment with actual ARM commands.

    These are deliberately authored register/IRQ inputs. The scheduler still
    executes all original firmware message handling and constructs no replies.
    """
    def __init__(self, probe, cores, scheduler, input_controls, deferred_timer_limit=0,
                 recording_guard_fixtures=False, time_query_boundaries=0, alternating_query_fields=False,
                 timers_before_query_boundary=0):
        if input_controls not in (0, 1) or len(cores) != 3:
            raise ValueError('initialization diagnostic needs three cores and input control 0/1')
        if not 0 <= deferred_timer_limit <= 64:
            raise ValueError('deferred timer bound must be between 0 and64')
        if recording_guard_fixtures and input_controls != 1:
            raise ValueError('recording guards require the ready initialization fixture')
        if not 0 <= time_query_boundaries <= 16 or (time_query_boundaries and not recording_guard_fixtures):
            raise ValueError('time-query boundary diagnostic needs recording guards and a bound0..16')
        if alternating_query_fields and not time_query_boundaries:
            raise ValueError('alternating query fields require explicit query boundaries')
        if (not 0 <= timers_before_query_boundary <= 64 or
                (timers_before_query_boundary and not time_query_boundaries)):
            raise ValueError('query interval timers require query boundaries and a bound0..64')
        self.probe, self.scheduler = probe, scheduler
        self.timer_used = False
        self.events = []
        self.input_controls = input_controls
        self.deferred_timer_limit = deferred_timer_limit
        self.deferred_timers = 0
        self.recording_guard_fixtures = recording_guard_fixtures
        self.time_query_boundaries = time_query_boundaries
        self.alternating_query_fields = alternating_query_fields
        self.timers_before_query_boundary = timers_before_query_boundary
        self.query_interval_timer_events = []
        self.last_boundary_command = None
        self.query_boundary_events = []
        probe.imola_nonzero_guard_fixture = recording_guard_fixtures
        probe.gcs_no_error_fixture = recording_guard_fixtures
        if time_query_boundaries:
            probe.boundary_tag_fixture = True
            probe.log_counter_fixture = True
            probe.observe_local_time_writes = True
            probe.alternating_query_fields = alternating_query_fields
        probe.configuration_reset_fixtures = {0x5c022004: 0, 0x5c022000: 0, 0x5c000044: 0}
        probe.field_update_reset_zero = True
        probe.enable_gcs_init_fixture('acknowledge')
        probe.vdi_control_reset_fixture = input_controls
        probe.imola_control_reset_fixture = input_controls
        self.vcap_result_checks = []
        if hasattr(probe, 'cpu'):
            probe.cpu.hook_add(probe.ucmod.UC_HOOK_CODE, self._observe_vcap_result,
                               begin=0x800973a4, end=0x800973a4)
        for core in cores[:2]:
            core.observe_control_writes = True
            core.empty_aux_mailbox = True
            core.buffer_configuration_fixture = {'bank': 0, 'pending': {}, 'committed': {}}

    def _observe_vcap_result(self, cpu, pc, size, unused):
        h = self.probe
        pointer = cpu.reg_read(h.m.UC_MIPS_REG_A1)
        if len(self.vcap_result_checks) >= 4096:
            raise RuntimeError('VCAP diagnostic trace bound exceeded')
        self.vcap_result_checks.append({
            'return_address': hex(cpu.reg_read(h.m.UC_MIPS_REG_RA)),
            'result': bytes(cpu.mem_read(pointer & 0x1fffffff, 1))[0],
            'host_command_header': h.host_command[:4].hex() if h.host_command else None,
            'imola_registers': {hex(a): hex(h.registers.get(a, 0))
                                for a in (0x5c00c080, 0x5c00c180, 0x5c00c100, 0x5c00c200)},
        })

    def settle(self):
        h = self.probe
        if not self.scheduler.settle():
            return False
        if h.host_command is not None and h.command_consumed and not self.timer_used:
            # The retained experiment qualifies only the first init command.
            if h.host_command[:4] != bytes.fromhex('0000000e'):
                self.events.append({'kind': 'unexpected_first_command',
                                    'wire_id_hex': h.host_command[:4].hex()})
                return False
            self.timer_used = True
            self.events.append({'kind': 'authored_single_timer_period',
                                'execution': h.receive_timer_expiration(timeout_seconds=30)})
            if not self.scheduler.settle():
                return False
            if h.gcs_pending:
                self.events.append({'kind': 'authored_requested_gcs_irq',
                                    'execution': h.receive_gcs_init_fixture(timeout_seconds=30)})
                if not self.scheduler.settle():
                    return False
        if (self.timer_used and h.host_command is not None and not h.command_consumed and
                self.deferred_timers < self.deferred_timer_limit):
            self.deferred_timers += 1
            self.events.append({'kind': 'authored_deferred_command_timer',
                                'ordinal': self.deferred_timers,
                                'execution': h.receive_timer_expiration(timeout_seconds=30)})
            if not self.scheduler.settle():
                return False
        if (self.time_query_boundaries and h.command_consumed and h.host_command is not None and
                h.host_command[:4] == bytes.fromhex('00000302') and
                self.last_boundary_command is not h.host_command):
            self.last_boundary_command = h.host_command
            start = len(h.host_results)
            for _ in range(self.time_query_boundaries):
                if h.reason['kind'] != 'wait_for_interrupt':
                    break
                for interval in range(self.timers_before_query_boundary):
                    if len(self.query_interval_timer_events) >= 65536:
                        raise RuntimeError('query interval timer observation limit exceeded')
                    execution = h.receive_timer_expiration(timeout_seconds=30)
                    self.query_interval_timer_events.append(dict(
                        kind='authored_timer_before_query_boundary',
                        next_boundary_ordinal=h.boundary_ordinal + 1,
                        interval_ordinal=interval + 1, execution=execution))
                    if not self.scheduler.settle():
                        return False
                execution = h.receive_boundary()
                self.query_boundary_events.append({'kind': 'authored_query_vdi_boundary',
                    'ordinal': h.boundary_ordinal, 'execution': execution})
                if not self.scheduler.settle():
                    return False
                if any(bytes.fromhex(r['raw_memory_hex'])[2] == 4 for r in h.host_results[start:]):
                    break
        return True

    def report(self):
        return {
            'kind': 'explicit-initialization-device-fixture',
            'input_controls': self.input_controls,
            'deferred_timer_limit': self.deferred_timer_limit,
            'deferred_timers': self.deferred_timers,
            'recording_guard_fixtures': {
                'enabled': self.recording_guard_fixtures,
                'imola_reads': getattr(self.probe, 'imola_guard_events', []),
                'gcs_reads': getattr(self.probe, 'gcs_health_events', []),
            },
            'events': self.events,
            'vcap_result_checks': self.vcap_result_checks,
            'time_query_boundaries': self.time_query_boundaries,
            'alternating_query_fields': self.alternating_query_fields,
            'timers_before_query_boundary': self.timers_before_query_boundary,
            'query_interval_timer_events': self.query_interval_timer_events,
            'field_identity_reads': getattr(self.probe, 'field_identity_reads', []),
            'query_boundary_events': self.query_boundary_events,
            'query_boundary_authored_reads': getattr(self.probe, 'authored_reads', []),
            'query_boundary_native_time_writes': getattr(self.probe, 'local_time_writes', []),
            'gcs': self.probe.gcs_fixture_report(),
            'recording_validated': False,
            'limitations': [
                'Authored configuration reset, VDI/Imola controls, GCS acknowledgement and MBP buffer ports.',
                'One explicit timer after init; optional bounded further periods only while a command remains unconsumed; no elapsed-clock model.',
                'Optional recording guards are authored Imola nonzero and GCS no-error reads at exact native PCs; not physical device behavior.',
                'Optional VDI boundaries after native time-query consumption use ordinal tags and a diagnostic zero log counter; no image completion, DMA or elapsed-clock accuracy.',
                'Optional alternating field identity is authored at the original field-reader PC; hardware timing and phase are unqualified.',
                'Optional fixed primary-timer periods before each query boundary test software-timer servicing; their ratio is authored, not measured frame timing.',
                'Actual ARM requests and original SPU/MBP/ESP replies, but hardware readiness is conditional on these fixtures.',
                'No sensor pixels, image DMA, encoder completion, or validated camera patch.'],
        }


class GcsInitProbe(ColdSpuProbe):
    def enable_gcs_init_fixture(self, mode):
        if mode not in ('hold-unready', 'acknowledge'):
            raise ValueError('unknown GCS diagnostic mode')
        self.gcs_fixture = mode
        self.gcs_pending = False
        self.gcs_ack_high = False
        self.gcs_events = []

    def _interrupt_cause(self):
        return super()._interrupt_cause() | (0x4000 if getattr(self, 'gcs_pending', False) else 0)

    def _io_read(self, cpu, offset, size, base):
        address = base + offset
        if (getattr(self,'gcs_no_error_fixture',False) and size==4 and
                {0x5c0235c0:0x8001df94,0x5c0235b4:0x8001dfbc}.get(address)==cpu.reg_read(self.m.UC_MIPS_REG_PC)):
            if not hasattr(self,'gcs_health_events'):self.gcs_health_events=[]
            self.gcs_health_events.append({'pc':hex(cpu.reg_read(self.m.UC_MIPS_REG_PC)),
                'address':hex(address),'authored_no_error_status':0})
            return 0
        imola_guards = {0x5c00c080:0x8008f64c, 0x5c00c180:0x8008f65c,
                        0x5c00c100:0x8008f66c, 0x5c00c200:0x8008f8cc}
        if (getattr(self,'imola_nonzero_guard_fixture',False) and size==4 and
                address in imola_guards and cpu.reg_read(self.m.UC_MIPS_REG_PC)==imola_guards[address] and
                self.registers.get(address)==0):
            if not hasattr(self,'imola_guard_events'):self.imola_guard_events=[]
            self.imola_guard_events.append({'pc':hex(imola_guards[address]),'address':hex(address),
                'stored_configuration':0,'authored_guard_read':1})
            return 1
        mode = getattr(self, 'gcs_fixture', None)
        if mode and size == 4:
            if (address in imola_guards and address not in self.written and
                    cpu.reg_read(self.m.UC_MIPS_REG_PC) == imola_guards[address] and
                    getattr(self, 'imola_control_reset_fixture', None) is not None):
                value = self.imola_control_reset_fixture
                self.gcs_events.append({'kind': 'authored_imola_control_reset', 'address': hex(address), 'value': value})
                return value
            if (address in (0x5c01e000,0x5c01e080,0x5c01e100,0x5c01e180) and address not in self.written and
                    cpu.reg_read(self.m.UC_MIPS_REG_PC) == 0x8009430c and
                    getattr(self, 'vdi_control_reset_fixture', None) is not None):
                value = self.vdi_control_reset_fixture
                self.gcs_events.append({'kind': 'authored_vdi_control_reset', 'address': hex(address), 'value': value})
                return value
            if (address == 0x5c023558 and address not in self.written and
                    cpu.reg_read(self.m.UC_MIPS_REG_PC) == 0x8001de48):
                self.gcs_events.append({'kind': 'authored_configuration_reset', 'address': hex(address), 'value': 0})
                return 0
            if address == 0x10000034:
                return int(getattr(self, 'timer_pending', False)) | (0x200 if self.gcs_pending else 0)
            if address in (0x5c023434, 0x5c02346c):
                request = {0x5c023434: 0x5c023430, 0x5c02346c: 0x5c023468}[address]
                if self.registers.get(request) != 1:
                    self._stop('gcs_fixture_status_without_native_request', address=hex(address))
                    return 0
                self.read_counts[address] += 1
                value = int(mode == 'acknowledge')
                self.gcs_events.append({'kind': 'authored_status', 'address': hex(address), 'value': value})
                return value
            if mode == 'hold-unready' and address in (0x5c0235c0, 0x5c0235b4):
                self.read_counts[address] += 1
                return 0
            if address == 0x5c022000 and self.gcs_pending:
                self.read_counts[address] += 1
                return (self.registers.get(address, 0) & ~0x300) | 0x100
        value=super()._io_read(cpu, offset, size, base)
        if getattr(self,'observe_hcm_reads',False) and 0x5c004000<=address<0x5c005400:
            if len(self.hcm_read_events)>=4096:raise RuntimeError('HCM read trace limit')
            self.hcm_read_events.append({'pc':hex(cpu.reg_read(self.m.UC_MIPS_REG_PC)),
                'address':hex(address),'value':hex(value),'consumed':self.command_consumed})
        return value

    def _mmio(self, cpu, access, address, size, value, data):
        super()._mmio(cpu, access, address, size, value, data)
        if not getattr(self, 'gcs_fixture', None) or access != self.ucmod.UC_MEM_WRITE or size != 4:
            return
        if address == 0x5c023468:
            # Native FUN_8001be88 (called by FUN_8001bc58) clears the same
            # request register during GCS teardown. Do not misclassify that
            # legitimate zero write as an attempted initialization start.
            if value == 0:
                self.gcs_pending = False
                self.gcs_events.append({'kind': 'native_gcs_reset_or_stop',
                                        'address': hex(address), 'value': value})
                return
            if (value != 1 or self.registers.get(0x5c023430) != 1 or
                    self.registers.get(0x5c0234e0) != 0x10 or self.gcs_fixture != 'acknowledge'):
                self._stop('gcs_fixture_unexpected_start', value=value)
                return
            self.gcs_pending = True
            self.gcs_events.append({'kind': 'authored_init_irq_pending', 'trigger': hex(address)})
        if address == 0x5c022000 and self.gcs_pending:
            if value & 1:
                self.gcs_ack_high = True
            elif self.gcs_ack_high:
                self.gcs_pending = False
                # Status bits are supplied only while the fixture event is pending.
                self.registers[address] &= ~0x300
                self.gcs_events.append({'kind': 'native_irq_acknowledged'})

    def receive_gcs_init_fixture(self, *, timeout_seconds=10):
        if not getattr(self, 'gcs_pending', False) or self.reason['kind'] != 'wait_for_interrupt':
            raise ValueError('GCS fixture delivery requires requested event and native idle')
        status = self.cpu.reg_read(self.m.UC_MIPS_REG_CP0_STATUS)
        if status & 7 != 1 or not status & 0x4000 or not self.ic:
            raise ValueError('native SPU has masked GCS interrupts')
        self.shadow_epc = self.cpu.reg_read(self.m.UC_MIPS_REG_PC) + 4
        self.cpu.reg_write(self.m.UC_MIPS_REG_CP0_STATUS, status | 2)
        self.reason = None
        return self.replay(timeout_seconds=timeout_seconds)

    def gcs_fixture_report(self):
        return {'mode': self.gcs_fixture, 'events': self.gcs_events,
                'pending_after': self.gcs_pending,
                'native_input_register_writes': {hex(k): hex(v) for k,v in self.registers.items()
                    if 0x5c01e000 <= k < 0x5c01e200 and k in self.written},
                'native_imola_register_writes': {hex(k): hex(v) for k,v in self.registers.items()
                    if 0x5c00c000 <= k < 0x5c00c400 and k in self.written},
                'limitation': 'Authored branch fixture, not measured PHY/link behavior; no input image, DMA or encoding.'}
