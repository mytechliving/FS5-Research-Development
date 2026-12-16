"""Cold-execute original IPL/SPU and all secondary bootstraps through first HCM result.

Optional file transport connects native startup and bounded host commands to QEMU.
All cores share a live RAM backing. Device assumptions remain explicit; no
saved SPU runtime or precomputed startup messages are used.
"""
import argparse
import ctypes
import json
import os
from pathlib import Path
import time

from beaune_mips import IplProbe, RAM_SIZE, SECTIONS, sha256
from beaune_secondary import MbpProbe
from beaune_esp import EspProbe
from beaune_interrupt import SpuInterruptProbe


class ColdSpuProbe(SpuInterruptProbe):
    def __init__(self,ipl,firmware,descriptor,shared_ddr=None):
        self.irq_phase = False
        self.shared_register_writes = []
        self.host_command = None
        self.command_consumed = False
        IplProbe.__init__(self,ipl,firmware,descriptor,continue_spu=True,
                          max_instructions=50_000_000,timeout_seconds=180)
        self.shared_ddr_backing = None
        if shared_ddr is None:
            self.shared = ctypes.create_string_buffer(RAM_SIZE)
        else:
            from beaune_shared_ddr import SharedBeauneDdr
            self.shared_ddr_backing = SharedBeauneDdr(shared_ddr,ipl,descriptor)
            self.shared = self.shared_ddr_backing.local
            self.cpu.mem_unmap(0x1fc00000,0x10000)
            self.cpu.mem_map_ptr(0x1fc00000,0x10000,self.ucmod.UC_PROT_ALL,
                                ctypes.addressof(self.shared_ddr_backing.ipl))
        self.cpu.mem_unmap(0,RAM_SIZE)
        self.cpu.mem_map_ptr(0,RAM_SIZE,self.ucmod.UC_PROT_ALL,ctypes.addressof(self.shared))

    def _index_instructions(self,image,base):
        if self.irq_phase:
            return SpuInterruptProbe._index_instructions(self,image,base)
        return IplProbe._index_instructions(self,image,base)

    def _custom_instruction(self,word):
        if self.irq_phase:
            return SpuInterruptProbe._custom_instruction(self,word)
        return IplProbe._custom_instruction(self,word)

    def _code(self,cpu,address,size,data):
        if self.irq_phase:
            return SpuInterruptProbe._code(self,cpu,address,size,data)
        return IplProbe._code(self,cpu,address,size,data)

    def _io_read(self,cpu,offset,size,base):
        address = base+offset
        if self.irq_phase and size == 4:
            if address == 0x10000030:
                return (SpuInterruptProbe._io_read(self,cpu,offset,size,base) |
                        (4 if self._command_irq() or self._result_ready_irq() else 0))
            if address == 0x5c0040ac:
                return 0x01000000 if self._result_ready_irq() else 0
            if address == 0x5c00402c:
                return 0x04000000 if self._command_irq() else 0
        if self.irq_phase and size == 4 and self.host_command is not None:
            if address == 0x5c004008:
                return 0 if self.command_consumed else 0x01000000
            # Native 8001AA38 uses table 801FC990: buffer offset 0x100
            # from HCM's 5C005000 window, distinct from ARM's 5000 port.
            if 0x5c005100 <= address < 0x5c005140:
                start = address-0x5c005100
                return int.from_bytes(self.host_command[start:start+4],'big')
        if self.irq_phase:
            fixtures = getattr(self,'configuration_reset_fixtures',{})
            if (getattr(self,'field_update_reset_zero',False) and size == 4 and
                    0x5c000000 <= address < 0x5c100000 and address not in self.written and
                    cpu.reg_read(self.m.UC_MIPS_REG_PC) == 0x8001bcac):
                # Optional structural walk only: audited generic RMW field setter.
                # No other read site or hardware-ready poll is supplied a value.
                fixtures[address] = 0
            if size == 4 and address in fixtures and address not in self.written:
                self.read_counts[address] += 1
                return fixtures[address]
            return SpuInterruptProbe._io_read(self,cpu,offset,size,base)
        return IplProbe._io_read(self,cpu,offset,size,base)

    def _mmio(self,cpu,access,address,size,value,data):
        if access == self.ucmod.UC_MEM_WRITE and address == 0x5c0040a4:
            self.shared_register_writes.append({'pc':hex(cpu.reg_read(self.m.UC_MIPS_REG_PC)),
                                               'address':hex(address),'value':hex(value)})
        if self.irq_phase:
            result = SpuInterruptProbe._mmio(self,cpu,access,address,size,value,data)
            if access == self.ucmod.UC_MEM_WRITE and address == 0x5c00400c and value == 0x01000000:
                self.command_consumed = True
            return result
        return IplProbe._mmio(self,cpu,access,address,size,value,data)

    def _command_irq(self):
        return (self.host_command is not None and not self.command_consumed and
                bool(self.registers.get(0x5c004020,0)&0x04000000))

    def _interrupt_cause(self):
        return super()._interrupt_cause() | (0x400 if self._command_irq() or self._result_ready_irq() else 0)

    def _result_ready_irq(self):
        # Explicit one-slot diagnostic, disabled until requested by the caller.
        # Native 80001D6C reads AC.bit0, disables A0.bit0, and sends task4/B01.
        # The physical meaning of the separately programmed A4=4 is unverified.
        return (getattr(self,'host_result_ready_fixture',False) and self.capture_host_result and
                len(self.host_results)==self.host_result_acked_count and
                bool(self.registers.get(0x5c0040a0,0)&0x01000000))

    def receive_host_result_pop(self,*,ready_irq_fixture=False,timeout_seconds=10):
        """Consume one modeled result at native idle, optionally signal ready IRQ.

        The optional signal is an authored hardware boundary. Firmware performs
        the interrupt acknowledgement and software-queue drain itself. It does
        not establish physical FIFO capacity or A4 threshold semantics.
        """
        if not self.reason or self.reason['kind']!='wait_for_interrupt' or not getattr(self,'capture_host_result',False):
            raise ValueError('host result pop requires native idle with result capture')
        if len(self.host_results)-self.host_result_acked_count!=1:
            raise ValueError('one-slot host result pop requires exactly one unconsumed result')
        status=self.cpu.reg_read(self.m.UC_MIPS_REG_CP0_STATUS)
        enabled=bool(self.registers.get(0x5c0040a0,0)&0x01000000)
        if ready_irq_fixture:
            if self.registers.get(0x5c0040a4)!=0x04000000:
                raise ValueError('unrecognized native HCM ready configuration')
            if enabled and (status&7!=1 or not status&0x400 or not self.ic):
                raise ValueError('native SPU has masked the HCM external interrupt')
        self.host_result_acked_count+=1
        self.host_result_ready_fixture=ready_irq_fixture
        report={'acked_count':self.host_result_acked_count,'ready_irq_fixture':ready_irq_fixture,
                'interrupt_delivered':False,'execution':None,
                'limitation':'Authored one-slot ready signal; physical FIFO capacity and A4 threshold are unverified.'}
        if ready_irq_fixture and enabled:
            self.shadow_epc=self.cpu.reg_read(self.m.UC_MIPS_REG_PC)+4
            self.cpu.reg_write(self.m.UC_MIPS_REG_CP0_STATUS,status|2)
            self.reason=None
            report['interrupt_delivered']=True
            report['execution']=self.replay(timeout_seconds=timeout_seconds)
        return report

    def receive_host_command(self,payload,*,timeout_seconds=10):
        if len(payload) != 64 or self.reason['kind'] != 'wait_for_interrupt':
            raise ValueError('one 64-byte command requires native idle SPU')
        status = self.cpu.reg_read(self.m.UC_MIPS_REG_CP0_STATUS)
        if status&7 != 1 or not status&0x400 or not self.ic:
            raise ValueError('native SPU has masked host command interrupts')
        self.host_command = payload
        self.command_consumed = False
        self.shadow_epc = self.cpu.reg_read(self.m.UC_MIPS_REG_PC)+4
        self.cpu.reg_write(self.m.UC_MIPS_REG_CP0_STATUS,status|2)
        self.reason = None
        result = self.replay(timeout_seconds=timeout_seconds)
        result['host_command_consumed'] = self.command_consumed
        status_after = self.cpu.reg_read(self.m.UC_MIPS_REG_CP0_STATUS)
        result['cp0_status'] = {
            'before_interrupt': hex(status),
            'after_execution': hex(status_after),
            'hcm_command_mask_after_execution': bool(status_after & 0x400),
        }
        return result

    def receive_boot_messages(self,messages,clock_gear):
        if self.reason['kind'] != 'wait_for_interrupt' or not self.ic:
            raise ValueError('SPU did not reach its interrupt-enabled idle state')
        status = self.cpu.reg_read(self.m.UC_MIPS_REG_CP0_STATUS)
        if status&7 != 1 or status&0x3000 != 0x3000:
            raise ValueError('SPU masked the required external interrupts')
        self.irq_phase = True
        self.messages = messages
        self.pending = set(messages)
        self.continue_tasks = True
        self.clock_gear_fixture = clock_gear
        self.capture_host_result = True
        self.host_result_acked_count = 0
        self.hcm_writes, self.consumed, self.dispatch_calls = [], [], []
        self.exception_returns, self.cp0_accesses = [], []
        self.shadow_epc = self.cpu.reg_read(self.m.UC_MIPS_REG_PC)+4
        self.cpu.reg_write(self.m.UC_MIPS_REG_CP0_STATUS,status|2)
        self._index_instructions(bytes(self.cpu.mem_read(0,SECTIONS[0][1])),0)
        self.reason = None
        return self.replay()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('ipl','firmware','descriptor','output'):
        p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--clock-gear-fixture',type=int,choices=range(2,17),required=True)
    p.add_argument('--drain-boot-results',action='store_true',help='modeled host consumes each emitted result and allows native SPU continuation to HALT')
    p.add_argument('--publish-results-dir',type=Path,help='publish the first native 64-byte result to the same QEMU upload directory; command transport remains unavailable')
    p.add_argument('--capture-host-command',action='store_true',help='wait for actual ARM pop, resume SPU to idle, then accept and execute one actual ARM command')
    p.add_argument('--transport-command-limit',type=int,choices=range(1,257),
                   help='opt-in sequenced command/reply bridge; requires command capture and explicit ready IRQ fixture')
    p.add_argument('--host-result-ready-fixture',action='store_true',
                   help='explicit one-slot ready IRQ after actual QEMU result pop; physical threshold unverified')
    p.add_argument('--schedule-secondary-commands',action='store_true',
                   help='route committed native SPU/MBP/ESP commands and replies')
    p.add_argument('--initialization-device-fixture',type=int,choices=(0,1),
                   help='explicit GCS/reset/timer/MBP diagnostic with authored VDI/Imola control; not hardware validation')
    p.add_argument('--initialization-deferred-timers',type=int,choices=range(65),default=0,
                   help='explicit maximum further timer periods for unconsumed commands; requires initialization fixture')
    p.add_argument('--recording-start-guard-fixtures',action='store_true',
                   help='explicit Imola nonzero and GCS no-error branch guards; no hardware validation')
    p.add_argument('--time-query-boundaries',type=int,choices=range(17),default=0,
                   help='explicit bounded VDI events after query03, with ordinal tag/log fixtures; no pixels')
    p.add_argument('--alternating-query-fields',action='store_true',
                   help='authored alternating interlaced identity at the native VDI field read; requires query boundaries')
    p.add_argument('--timers-before-query-boundary',type=int,choices=range(65),default=0,
                   help='authored primary timer periods before each query boundary; no synchronized clock')
    p.add_argument('--vdi-slot-trace',action='store_true',
                   help='read-only trace of native VDI record enqueue, completion callback and slot clear')
    p.add_argument('--shared-ddr',type=Path,help='fresh QEMU PCI DDR backing; byte coherence only, no image DMA')
    p.add_argument('--transport-wait-seconds',type=int,default=60,choices=range(1,601),help='bounded wall-clock wait for each live ARM transport action')
    args = p.parse_args()
    if args.output.exists():
        p.error('choose a new output file')
    if args.capture_host_command and not args.publish_results_dir:
        p.error('command capture requires live result publication')
    if args.transport_command_limit and not (args.capture_host_command and args.host_result_ready_fixture):
        p.error('bounded transport requires command capture and the explicit host result ready fixture')
    if args.host_result_ready_fixture and not args.transport_command_limit:
        p.error('host result ready fixture requires bounded transport')
    if args.schedule_secondary_commands and not args.transport_command_limit:
        p.error('secondary scheduling requires bounded native transport')
    if args.initialization_device_fixture is not None and not args.schedule_secondary_commands:
        p.error('initialization device fixture requires bounded secondary scheduling')
    if args.initialization_deferred_timers and args.initialization_device_fixture is None:
        p.error('deferred initialization timers require the explicit device fixture')
    if args.recording_start_guard_fixtures and args.initialization_device_fixture != 1:
        p.error('recording guards require initialization-device-fixture 1')
    if args.time_query_boundaries and not args.recording_start_guard_fixtures:
        p.error('time-query boundaries require recording guard fixtures')
    if args.alternating_query_fields and not args.time_query_boundaries:
        p.error('alternating fields require explicit query boundaries')
    if args.timers_before_query_boundary and not args.time_query_boundaries:
        p.error('query interval timers require explicit query boundaries')
    if args.publish_results_dir:
        if args.drain_boot_results:
            p.error('real transport publication cannot use simulated host consumption')
        if (args.publish_results_dir.resolve() != args.descriptor.resolve().parent or
            not (args.publish_results_dir/'boot.json').is_file()):
            p.error('result publication requires the corresponding fresh QEMU boot upload directory')
    started = time.monotonic()
    probe_type = ColdSpuProbe
    if args.initialization_device_fixture is not None:
        from beaune_gcs_fixture import GcsInitProbe
        probe_type = GcsInitProbe
    if args.time_query_boundaries:
        from beaune_vdi_fixture import VdiBoundaryProbe
        probe_type = VdiBoundaryProbe
    h = probe_type(args.ipl.read_bytes(),args.firmware.read_bytes(),args.descriptor.read_bytes(),args.shared_ddr)
    h.capture_vdi_slot_trace = args.vdi_slot_trace
    h.vdi_slot_trace = []
    boot = h.run()
    report = {'kind':'cooperative-original-firmware-cold-boot','loader_and_spu':boot,
              'secondary_cores':[],'native_messages':{},'spu_result':None,
              'codec_ready':False,'recording_validated':False,
              'clock_gear_fixture':args.clock_gear_fixture,
              'requested_initialization_device_fixture':args.initialization_device_fixture,
              'limitations':['Sequential cooperative execution; all CPUs halted between stages.',
                             'Shared live modeled DDR and separately mapped MBP copied execution regions.',
                             'Single empty TX slots, diagnostic instruction clocks, and explicit initial gear assumption.',
                             'No saved runtime snapshot or precomputed message is used.',
                             ('Live ARM startup transport and optional bounded commands; no input pictures, encoder completion or recording.'
                              if args.publish_results_dir else 'No ARM transport connection, input pictures, encoder completion or recording.')]}
    if boot['all_sections_match'] and h.reason['kind']=='wait_for_interrupt':
        cores = []
        if args.schedule_secondary_commands:
            from beaune_mbp_interrupt import MbpCommandProbe
            from beaune_esp_interrupt import EspCommandProbe
        for core,(bi,mi) in enumerate(((1,2),(3,4),(5,6))):
            boot_bytes = bytes(h.cpu.mem_read(SECTIONS[bi][0]&0x1fffffff,SECTIONS[bi][1]))
            main_bytes = bytes(h.cpu.mem_read(SECTIONS[mi][0]&0x1fffffff,SECTIONS[mi][1]))
            if core < 2:
                secondary_type = MbpCommandProbe if args.schedule_secondary_commands else MbpProbe
                secondary = secondary_type(boot_bytes,main_bytes,core,continue_main=True,
                                     shared_ram=h.shared,capture_mailbox=True)
            else:
                secondary_type = EspCommandProbe if args.schedule_secondary_commands else EspProbe
                secondary = secondary_type(boot_bytes,main_bytes,continue_main=True,
                                     diagnostic_clock=True,shared_ram=h.shared,capture_mailbox=True)
            cores.append(secondary)
            result = secondary.run()
            result['shared_memory'].update({'source':'live original IPL/SPU RAM',
                                             'snapshot_used':False})
            if 'assumptions' in result:
                result['assumptions'] = [s.replace('Shared SPU idle snapshot plus zero-filled remaining modeled DDR; SPU is not running.',
                    'Live original IPL/SPU RAM; SPU paused while the secondary runs.') for s in result['assumptions']]
            if 'limitations' in result:
                result['limitations'] = [s.replace('Partial SPU emulator snapshot plus zero-filled remaining DDR; no concurrent cores.',
                    'Live original IPL/SPU RAM; SPU paused while the secondary runs.') for s in result['limitations']]
            report['secondary_cores'].append(result)
            if result['reason']['kind'] not in ('mbp_message_emitted','esp_message_emitted'):
                break
            report['native_messages'][core] = result['mailbox']['messages'][0]
        if len(report['native_messages']) == 3:
            report['spu_result'] = h.receive_boot_messages(report['native_messages'],args.clock_gear_fixture)
            if args.transport_command_limit and h.reason['kind']=='host_result_emitted':
                from beaune_transport import NativeFileTransport
                scheduler = None
                if args.schedule_secondary_commands:
                    from beaune_cooperative import CooperativeScheduler
                    scheduler = CooperativeScheduler(h,cores)
                diagnostic = None
                if args.initialization_device_fixture is not None:
                    from beaune_gcs_fixture import InitializationDiagnostic
                    diagnostic = InitializationDiagnostic(h,cores,scheduler,args.initialization_device_fixture,
                        args.initialization_deferred_timers,args.recording_start_guard_fixtures,
                        args.time_query_boundaries,args.alternating_query_fields,args.timers_before_query_boundary)
                transport = NativeFileTransport(h,args.publish_results_dir,
                    command_limit=args.transport_command_limit,ready_irq_fixture=args.host_result_ready_fixture,
                    settle_native=diagnostic.settle if diagnostic else scheduler.settle if scheduler else None)
                report['native_transport'] = transport.run(args.transport_wait_seconds)
                if scheduler:
                    report['native_scheduler'] = scheduler.report
                if diagnostic:
                    report['initialization_device_fixture'] = diagnostic.report()
                report['native_cp0_status_accesses'] = h.cp0_status_accesses
                # Keep the existing launcher receipt useful for both protocols.
                if transport.report['commands']:
                    first = transport.report['commands'][0]
                    report['actual_arm_command'] = dict(bytes_hex=first['payload_hex'],sha256=first['sha256'])
                    report['host_command_execution'] = first['execution']
                report['limitations'].append('Bounded command/reply bridge uses explicit one-slot output-ready IRQ fixture; secondary command scheduling is '+('enabled with explicit initialization device fixtures.' if diagnostic else 'enabled without device-ready fixtures.' if scheduler else 'disabled.'))
            elif args.publish_results_dir and h.reason['kind']=='host_result_emitted':
                payload = bytes.fromhex(h.host_results[0]['raw_memory_hex'])
                if len(payload) != 64:
                    raise ValueError('native result has unexpected size')
                if 0x5c0040a4 not in h.written or not h.shared_register_writes:
                    raise ValueError('native SPU did not initialize the result interrupt control')
                config = h.registers[0x5c0040a4].to_bytes(4,'big')
                config_path = args.publish_results_dir/'native-result-enable.bin'
                with config_path.open('xb') as f:
                    f.write(config)
                report['published_native_result_enable'] = {'bytes_hex':config.hex(),
                                                            'source_writes':h.shared_register_writes}
                destination = args.publish_results_dir/'native-result-00000001.bin'
                temporary = args.publish_results_dir/'native-result-00000001.bin.tmp'
                if destination.exists():
                    raise ValueError('result already published in this boot directory')
                with temporary.open('xb') as f:
                    f.write(payload)
                os.replace(temporary,destination)
                report['published_native_result'] = {'path':str(destination),'sha256':sha256(payload),
                    'command_transport_available':False,'host_acknowledged':False}
                if args.capture_host_command:
                    def wait_file(path,size):
                        deadline = time.monotonic()+args.transport_wait_seconds
                        while not path.is_file():
                            if time.monotonic() >= deadline:
                                return None
                            time.sleep(0.02)
                        if path.stat().st_size != size:
                            raise ValueError('unexpected live transport payload size')
                        return path.read_bytes()
                    ack = wait_file(args.publish_results_dir/'native-result-00000001.ack',1)
                    report['published_native_result']['host_acknowledged'] = ack == b'\x01'
                    if ack == b'\x01':
                        h.host_result_acked_count = 1
                        next_pc = h.resume_pc if h.resume_pc is not None else h.cpu.reg_read(h.m.UC_MIPS_REG_PC)+4
                        h.reason = None
                        report['after_actual_arm_pop'] = h.replay(next_pc)
                        if h.reason['kind'] == 'wait_for_interrupt':
                            h.save_runtime_snapshot(args.output.parent/'postboot-spu',boot)
                            ready = args.publish_results_dir/'native-command-ready.bin'
                            with ready.open('xb') as f:
                                f.write(b'\x01')
                            command = wait_file(args.publish_results_dir/'native-command-00000001.bin',64)
                            if command is not None:
                                report['actual_arm_command'] = {'bytes_hex':command.hex(),'sha256':sha256(command)}
                                report['host_command_execution'] = h.receive_host_command(command)
                            else:
                                report['host_command_wait_timed_out'] = True
            if args.drain_boot_results:
                for _ in range(16):
                    if h.reason['kind'] != 'host_result_emitted':
                        break
                    h.host_result_acked_count = len(h.host_results)
                    next_pc = h.resume_pc if h.resume_pc is not None else h.cpu.reg_read(h.m.UC_MIPS_REG_PC)+4
                    h.reason = None
                    report['spu_result'] = h.replay(next_pc)
                report['modeled_host_consumes_startup_packets'] = True
            for stage in ('spu_result','after_actual_arm_pop','host_command_execution'):
                if report.get(stage):
                    report[stage]['limitations'] = [s.replace('Partial emulator snapshot; no live QEMU connection or video encoding.',
                        'Same cold-booted CPU and full shared RAM; optional ARM file transport; no video encoding.')
                        for s in report[stage]['limitations']]
    report['elapsed_seconds'] = time.monotonic()-started
    report['shared_qemu_ddr'] = h.shared_ddr_backing.report() if h.shared_ddr_backing else None
    report['live_ram_first8m_sha256'] = sha256(bytes(h.cpu.mem_read(0,0x800000)))
    if args.vdi_slot_trace:
        report['vdi_slot_trace'] = h.vdi_slot_trace
        report['vdi_slot_trace_read_only'] = True
    if args.transport_command_limit and boot['all_sections_match']:
        snapshot = args.output.parent/'final-spu'
        h.save_runtime_snapshot(snapshot,boot)
        report['partial_spu_snapshot'] = json.loads((snapshot/'manifest.json').read_bytes())
    with args.output.open('x') as f:
        json.dump(report,f,indent=2)
        f.write('\n')
    emitted = bool(h.host_results)
    print(json.dumps({'first_native_host_result':emitted,'reason':h.reason,
                      'elapsed_seconds':report['elapsed_seconds'],'output':str(args.output)}))
    return 0 if emitted and (not args.transport_command_limit or
                            report.get('native_transport',{}).get('completed',False)) else 2


if __name__ == '__main__':
    raise SystemExit(main())
