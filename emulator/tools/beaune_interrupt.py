"""Bounded SPU external-interrupt replay using original handlers and queue words.

The interrupt entry is a modeled CPU boundary, not a hardware observation.
Cause/EPC are shadowed because Unicorn's public MIPS API omits them. The
original firmware performs its own register save, routing, enqueue and restore.
"""
from beaune_mips import IplProbe, SECTIONS, physical, sha256
from copy import deepcopy
import time


class SpuInterruptProbe(IplProbe):
    def __init__(self, ipl, firmware, descriptor, memory, metadata, messages, continue_tasks=False,
                 clock_gear_fixture=None, capture_host_result=False):
        super().__init__(ipl, firmware, descriptor)
        if (len(memory) != 0x800000 or sha256(memory) != metadata['sha256'] or
            metadata['kind'] != 'partial-emulator-runtime-diagnostic' or
            metadata['reason']['kind'] != 'wait_for_interrupt'):
            raise ValueError('expected verified partial SPU idle snapshot')
        if any(core not in (0,1,2) for core in messages):
            raise ValueError('unknown secondary core')
        self.messages = {core:dict(value) for core,value in messages.items()}
        self.pending = set(messages)
        self.continue_tasks = continue_tasks
        if clock_gear_fixture is not None and not 2 <= clock_gear_fixture <= 16:
            raise ValueError('clock gear fixture outside native supported range 2..16')
        self.clock_gear_fixture = clock_gear_fixture
        self.capture_host_result = capture_host_result
        self.host_result_acked_count = 0
        self.hcm_writes = []
        self.consumed, self.dispatch_calls, self.exception_returns = [], [], []
        self.cpu.mem_write(0, memory)
        self._index_instructions(memory[:SECTIONS[0][1]],0)
        self.registers = {int(k,0):v for k,v in metadata['mmio_words'].items()}
        self.written = set(self.registers)
        for n,v in enumerate(metadata['cpu']['gpr']):
            self.cpu.reg_write(self.m.UC_MIPS_REG_0+n,v)
        status = metadata['cpu']['cp0']['UC_MIPS_REG_CP0_STATUS']
        required_mask = (0x1000 if any(core in messages for core in (0,1)) else 0) | (0x2000 if 2 in messages else 0)
        if not status&1 or status&6 or status&required_mask != required_mask:
            raise ValueError('SPU external IRQ is masked at saved idle state')
        self.cpu.reg_write(self.m.UC_MIPS_REG_CP0_STATUS,status|2)
        self.ic = metadata['reason']['interrupt_control']
        if not self.ic:
            raise ValueError('Allegrex interrupt control disabled')
        # SPU image at 80000000 starts with a native jump to 80000B6C.
        if self._read32(0x80000000) != 0x080002db:
            raise ValueError('exception vector differs from audited source')
        self.shadow_epc = metadata['cpu']['pc'] + 4
        self.cp0_accesses = []
        self.cp0_status_accesses = []

    def _index_instructions(self, image, base):
        super()._index_instructions(image,base)
        for off in range(0,len(image)-3,4):
            word = int.from_bytes(image[off:off+4],'big')
            if word & 0xffe007ff in (0x40000000,0x40800000) and (word>>11)&31 in (13,14):
                self.custom[base+off] = word

    def _custom_instruction(self, word):
        kind, rd, rt = word&0xffe007ff, (word>>11)&31, (word>>16)&31
        if kind not in (0x40000000,0x40800000) or rd not in (13,14):
            return super()._custom_instruction(word)
        if kind == 0x40800000:
            value = self.cpu.reg_read(self.m.UC_MIPS_REG_0+rt)
            if rd != 14:
                self._stop('unsupported_shadow_cause_write',value=value)
                return
            self.shadow_epc = value
        else:
            value = self.shadow_epc if rd == 14 else self._interrupt_cause()
            self.cpu.reg_write(self.m.UC_MIPS_REG_0+rt,value)
        self.cp0_accesses.append({'register':rd,'write':kind==0x40800000,'value':hex(value)})

    def _interrupt_cause(self):
        return ((0x1000 if self.pending.intersection((0,1)) else 0) |
                (0x2000 if 2 in self.pending else 0) |
                (0x4000 if getattr(self,'timer_pending',False) else 0))

    def _trace_vdi_slot(self, cpu, address):
        if not getattr(self, 'capture_vdi_slot_trace', False):
            return
        sites = {
            0x80092784: 'completion_handler_entry',
            0x80092818: 'completion_callback_dispatch',
            0x8009282c: 'slot_clear_before',
            0x80092830: 'slot_clear_after',
            0x800929fc: 'record_enqueue_entry',
            0x80092a10: 'record_slot_check',
            0x800971b8: 'buffer_driver_gate_entry',
            0x80097294: 'buffer_driver_credit_return_entry',
            0x80093948: 'buffer_driver_gate_return',
            0x800033f0: 'assertion_handler',
        }
        name = sites.get(address)
        if name is None:
            return
        gpr = lambda index: cpu.reg_read(self.m.UC_MIPS_REG_0 + index)
        if address == 0x80092784:
            obj = gpr(4)
        elif address in (0x80092818, 0x8009282c, 0x80092830):
            obj = gpr(17)  # s1 is the VDI control object in this native routine.
        elif address in (0x800971b8, 0x80097294, 0x80093948):
            obj = None
        elif address == 0x800033f0:
            # This handler is shared by every native SPU assertion.  s0 is
            # the VDI object only at the known vdi_ctrl.cxx:313 site; using it
            # for unrelated assertions (for example line 445) fabricates a
            # slot address from an unrelated register value.
            obj = ((gpr(16) - 0x26c) & 0xffffffff) if gpr(6) == 0x139 else None
        else:
            obj = gpr(4)
        row = {
            'sequence': len(self.vdi_slot_trace) + 1,
            'event': name,
            'pc': hex(address),
            'object': hex(obj) if obj is not None else None,
            'slot_address': hex((obj + 0x26c) & 0xffffffff) if obj is not None else None,
            'slot_byte': None,
            'arguments': [hex(gpr(n)) for n in range(4, 8)],
        }
        slot_sites = (0x80092784, 0x80092818, 0x8009282c, 0x80092830,
                      0x800929fc, 0x80092a10)
        if obj is not None and (address in slot_sites or
                                (address == 0x800033f0 and gpr(6) == 0x139)):
            try:
                row['slot_byte'] = self.cpu.mem_read(physical(obj + 0x26c), 1).hex()
            except self.ucmod.UcError as exc:
                row['slot_read_error'] = str(exc)
        if address in (0x800929fc, 0x80092a10):
            source = gpr(5)
            row['record_source'] = hex(source)
            try:
                row['record_0x24_hex'] = self.cpu.mem_read(physical(source), 0x24).hex()
            except self.ucmod.UcError as exc:
                row['record_read_error'] = str(exc)
        if address == 0x80092818:
            row['callback'] = hex(gpr(6))
        if address in (0x800971b8, 0x80097294):
            arg = gpr(4)
            row['buffer_driver_argument'] = hex(arg)
            try:
                fields = bytes(self.cpu.mem_read(physical(arg + 0x58), 8))
                row['buffer_driver_gate_bytes_58_5f'] = fields.hex()
                row['buffer_driver_credit_58'] = fields[0]
                row['buffer_driver_mode_5c'] = int.from_bytes(fields[4:8], 'big')
            except self.ucmod.UcError as exc:
                row['buffer_driver_gate_read_error'] = str(exc)
            row['buffer_driver_gate_operation'] = (
                'consume' if address == 0x800971b8 else 'return'
            )
            self.vdi_buffer_driver_argument = arg
        if address == 0x80093948:
            row['buffer_driver_argument'] = hex(getattr(self, 'vdi_buffer_driver_argument', 0))
            row['buffer_driver_return_v0'] = hex(gpr(2))
        if address == 0x800033f0:
            row['assertion_args'] = [hex(gpr(n)) for n in range(4, 8)]
            row['assertion_line'] = gpr(6)
        self.vdi_slot_trace.append(row)

    def receive_timer_expiration(self,*,timeout_seconds=10):
        """Deliver one explicitly advanced programmed period, through original IP6.

        This is a bounded timer event, not a real-time clock or codec-ready signal.
        Only the observed timer-0 configuration is supported. Firmware clears its
        pending status and performs its own software timers and hardware checks.
        """
        if self.reason['kind']!='wait_for_interrupt' or getattr(self,'timer_pending',False):
            raise ValueError('timer expiration requires native idle with no pending timer')
        status=self.cpu.reg_read(self.m.UC_MIPS_REG_CP0_STATUS)
        if status&7!=1 or not status&0x4000 or not self.ic:
            raise ValueError('native SPU has masked timer interrupts')
        config=self.registers.get(0x5c02a008,0)
        period=self.registers.get(0x5c02a000,0)
        if config!=0xe2 or not period or self.registers.get(0x5c02a028,0)&0x80:
            raise ValueError('unsupported timer configuration')
        self.timer_pending=True
        self.timer_model_enabled=True
        self.timer_expirations=getattr(self,'timer_expirations',0)+1
        self.shadow_epc=self.cpu.reg_read(self.m.UC_MIPS_REG_PC)+4
        self.cpu.reg_write(self.m.UC_MIPS_REG_CP0_STATUS,status|2)
        self.reason=None
        result=self.replay(timeout_seconds=timeout_seconds)
        result['timer_event']={'ordinal':self.timer_expirations,'programmed_period':period,
            'configuration':hex(config),'pending_after':self.timer_pending,
            'limitation':'Explicit period advancement; elapsed wall time and input clock are not modeled.'}
        return result

    def _io_read(self,cpu,offset,size,base):
        address = base+offset
        if size == 4:
            if getattr(self,'timer_model_enabled',False):
                if address in (0x10000034,0x5c02a010):
                    self.read_counts[address]+=1
                    return int(self.timer_pending)
                if address==0x5c02a030:
                    self.read_counts[address]+=1
                    if self.registers.get(0x5c02a028,0)&0x80:
                        self._stop('unsupported_second_timer')
                    return 0
            if address == 0x5c004080 and self.capture_host_result:
                # HCM numeric registers are little-endian: native WSBW
                # converts this raw MIPS load to one available result slot.
                self.read_counts[address] += 1
                return 0x01000000 if len(self.host_results)==self.host_result_acked_count else 0
            if address == 0x5c000008 and self.clock_gear_fixture is not None:
                self.read_counts[address] += 1
                return self.registers.get(address,self.clock_gear_fixture)
            if address == 0x10000030:
                self.read_counts[address] += 1
                return sum((0x20000,0x80000,0x1000000)[core] for core in self.pending)
            for core in range(3):
                port = 0x5c012000+core*0x2000
                if address == port+16:
                    # Opposite directions share one status word: RX-present
                    # bit 3, TX-free bit 1. Native MBP sender 800E8DDC polls
                    # bit 1 before writing +0/+4 and committing with +16=1.
                    self.read_counts[address] += 1
                    return ((8 if core in self.pending else 0) |
                            (0 if core in getattr(self,'outbound_messages',{}) else 2))
                if core in self.messages and address in (port+8,port+12):
                    message = self.messages[core]
                    self.read_counts[address] += 1
                    return ({port+8:message['word0'],port+12:message['word1'],
                             port+16:8 if core in self.pending else 0})[address]
        return super()._io_read(cpu,offset,size,base)

    def _mmio(self,cpu,access,address,size,value,data):
        super()._mmio(cpu,access,address,size,value,data)
        if access == self.ucmod.UC_MEM_WRITE and size == 4:
            if address==0x5c02a00c and getattr(self,'timer_model_enabled',False):
                if value!=0:
                    self._stop('unsupported_timer_acknowledgement',value=value)
                    return
                self.timer_pending=False
            if 0x5c004000 <= address < 0x5c005400:
                self.hcm_writes.append({'pc':hex(cpu.reg_read(self.m.UC_MIPS_REG_PC)),
                                        'address':hex(address),'value':hex(value)})
            for core in list(self.pending):
                if address == 0x5c012010+core*0x2000 and value == 4:
                    self.pending.remove(core)
                    self.consumed.append(core)
            for core in range(3):
                port = 0x5c012000+core*0x2000
                if address == port+16 and value == 1:
                    if not hasattr(self,'outbound_messages'):
                        self.outbound_messages = {}
                    if core in self.outbound_messages:
                        self._stop('secondary_mailbox_overflow',core=core)
                        return
                    message = {'word0':self.registers.get(port,0),
                               'word1':self.registers.get(port+4,0)}
                    self.outbound_messages[core] = message
                    self._stop('secondary_command_emitted',core=core,message=message,
                               delivered_to_secondary=False)

    def _code(self,cpu,address,size,data):
        instruction = self._read32(address)
        if instruction >> 26 == 0x10:
            rs, rt, rd = (instruction >> 21) & 31, (instruction >> 16) & 31, (instruction >> 11) & 31
            if rd == 12 and rs in (0, 4):
                status = cpu.reg_read(self.m.UC_MIPS_REG_CP0_STATUS)
                source = cpu.reg_read(self.m.UC_MIPS_REG_0 + rt) if rs == 4 else status
                trace = getattr(self, 'cp0_status_accesses', None)
                if trace is None:
                    trace = self.cp0_status_accesses = []
                if len(trace) >= 32768:
                    raise RuntimeError('CP0 status trace bound exceeded')
                trace.append({
                    'sequence': len(trace) + 1,
                    'pc': hex(address),
                    'operation': 'mtc0' if rs == 4 else 'mfc0',
                    'status_before': hex(status),
                    'value': hex(source),
                    'hcm_command_mask': bool(source & 0x400),
                })
        self._trace_vdi_slot(cpu, address)
        if instruction>>26 in (0x30,0x38):
            # Native ERET also clears LL/SC reservations. This bounded shadow
            # model does not expose that internal CPU state; fail if needed.
            self._stop('unsupported_llsc_with_shadow_eret',instruction=hex(instruction))
            return
        if address == 0x800033f0:
            self._stop('native_diagnostic_call',arguments=[cpu.reg_read(self.m.UC_MIPS_REG_0+n) for n in range(4,8)])
            return
        if address == 0x80005aa4:
            self.dispatch_calls.append({'pc':hex(address),'task':cpu.reg_read(self.m.UC_MIPS_REG_A0),
                                        'message':cpu.reg_read(self.m.UC_MIPS_REG_A1),
                                        'interrupt_depth':self._read32(0x802091d8)})
        if instruction == 0x42000018:
            self.exception_returns.append(self.shadow_epc)
            if getattr(self,'continue_tasks',False):
                status = cpu.reg_read(self.m.UC_MIPS_REG_CP0_STATUS)
                if status&4 or not status&2:
                    self._stop('unsupported_eret_status',status=hex(status))
                    return
                cpu.reg_write(self.m.UC_MIPS_REG_CP0_STATUS,status&~2)
                self.resume_pc = self.shadow_epc
                cpu.emu_stop()
                return
            self._stop('native_eret_boundary',target=hex(self.shadow_epc),
                       pending_cores=sorted(self.pending))
            return
        super()._code(cpu,address,size,data)

    def replay(self, pc=0x80000000, max_instructions=5_000_000, timeout_seconds=10):
        initial_instructions = self.instructions
        deadline = time.monotonic()+timeout_seconds
        try:
            while self.instructions-initial_instructions < max_instructions and time.monotonic() < deadline:
                self.resume_pc = None
                remaining = max_instructions-(self.instructions-initial_instructions)
                self.cpu.emu_start(pc,0,count=min(100000,remaining),timeout=1000000)
                if self.reason is not None:
                    break
                # A count/time slice ending is not a guest halt. Continue the
                # same CPU under the aggregate bound, including long memcpy.
                pc = self.resume_pc if self.resume_pc is not None else self.cpu.reg_read(self.m.UC_MIPS_REG_PC)
                if pc == 0:
                    self.reason = {'kind':'unexpected_zero_pc'}
                    break
        except self.ucmod.UcError as exc:
            if self.reason is None:
                self.reason = {'kind':'cpu_exception','error':str(exc)}
        if self.reason is None:
            self.reason = {'kind':'replay_execution_limit',
                           'pc':self.cpu.reg_read(self.m.UC_MIPS_REG_PC),
                           'instructions':self.instructions}
        return deepcopy({'reason':self.reason,'instructions':self.instructions,
                'consumed_cores':self.consumed,'pending_cores':sorted(self.pending),
                'dispatch_calls':self.dispatch_calls,'cp0_accesses':self.cp0_accesses,
                'eret_targets':list(map(hex,self.exception_returns)),
                'continued_tasks':self.continue_tasks,
                'clock_gear_fixture':self.clock_gear_fixture,
                'host_result_capture':self.capture_host_result,'hcm_writes':self.hcm_writes,
                'host_result_acked_count':self.host_result_acked_count,
                'current_task_pointer':hex(self._read32(0x8020ad88)),
                'interrupt_depth':self._read32(0x802091d8),
                'cpu_state':self._cpu_state(),'host_results':self.host_results,
                'outbound_secondary_messages':getattr(self,'outbound_messages',{}),
                'limitations':['Modeled external IRQ at native vector 80000000, CP0 Cause.IP4/IP5 and EPC shadowed.',
                               'Queue pending bits and consume-on-write-4 semantics inferred from native receiver.',
                               ('ERET modeled as clear Status.EXL and resume shadow EPC; no automatic IRQ re-entry.' if self.continue_tasks else
                                'Stops at original ERET; CPU return and task continuation not executed.'),
                               'Partial emulator snapshot; no live QEMU connection or video encoding.']})
