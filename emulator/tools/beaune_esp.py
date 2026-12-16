"""Run verified ESP bootstrap/main bytes in an isolated, bounded CPU probe.

Private RAM is exploratory. Unknown MMIO stops; no SPU reply or codec event
is synthesized. This does not connect the ESP to the QEMU camera.
"""
import argparse
from collections import Counter, deque
import ctypes
import hashlib
import json
from pathlib import Path
import time

from beaune_mips import IplProbe, SECTIONS, RAM_SIZE, engine_library


class EspProbe(IplProbe):
    def __init__(self, boot, main, continue_main=False, diagnostic_clock=False, shared_ram=None,
                 capture_mailbox=False):
        import unicorn as uc
        from unicorn import mips_const as m
        for data, idx in ((boot, 5), (main, 6)):
            if len(data) != SECTIONS[idx][1] or hashlib.sha256(data).hexdigest() != SECTIONS[idx][2]:
                raise ValueError('ESP image differs from verified section')
        self.ucmod, self.m = uc, m
        self.continue_main, self.entry_reached = continue_main, False
        self.diagnostic_clock = diagnostic_clock
        self.shared_ram = shared_ram
        self.capture_mailbox, self.outbound = capture_mailbox, []
        self.outbound_acked_count = 0
        self.cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32 | uc.UC_MODE_BIG_ENDIAN)
        self.cpu.ctl_set_cpu_model(m.UC_CPU_MIPS32_24KC)
        self.cpu.ctl_set_tlb_mode(uc.UC_TLB_VIRTUAL)
        if shared_ram is None:
            self.cpu.mem_map(0, 0x400000)
        else:
            # Native 800011D0..800011FC subtracts 003B2000 from global
            # A47FFFC0/A7FFFFC0, matching the main image's SPU load address.
            self.cpu.mem_map_ptr(0, RAM_SIZE-0x3b2000, uc.UC_PROT_ALL,
                                 ctypes.addressof(shared_ram)+0x3b2000)
        self.cpu.mem_map(0x1fc00000, 0x10000)
        if shared_ram is None:
            self.cpu.mem_write(0, main)
        elif bytes(self.cpu.mem_read(0,len(main))) != main:
            raise ValueError('shared snapshot does not contain the verified ESP image')
        self.cpu.mem_write(0x1fc00000, boot)
        self.cpu.mmio_map(0x10000000, 0x1000, self._io_read, 0x10000000,
                          self._io_write, 0x10000000)
        self.registers, self.written = {}, set()
        self.instructions = self.ic = 0
        self.trace, self.special_counts = deque(maxlen=48), Counter()
        self.read_counts, self.write_counts = Counter(), Counter()
        self.reason = self.last_pc = self.resume_pc = None
        self.custom, self.mmio_delay_slots = {}, {}
        self.events, self.progress, self.host_results = [], [], []
        self.observing_result = False
        self._index_instructions(boot, 0x1fc00000)
        self._index_instructions(main, 0)
        self.cpu.hook_add(uc.UC_HOOK_TLB_FILL, self._tlb)
        self.cpu.hook_add(uc.UC_HOOK_CODE, self._code)
        self.cpu.hook_add(uc.UC_HOOK_MEM_INVALID, self._invalid)

    @staticmethod
    def _is_mmio(address):
        return 0x10000000 <= address < 0x10001000

    def _io_read(self, cpu, offset, size, base):
        if self.capture_mailbox and base+offset == 0x10000010 and size == 4:
            self.read_counts[base+offset] += 1
            return 2 if len(self.outbound) == self.outbound_acked_count else 0
        if self.diagnostic_clock and base+offset == 0x100000b0 and size == 4:
            # Native 80000834 puts this word before each 64-byte log record.
            # A deterministic diagnostic value, not the recovered clock rate.
            self.read_counts[base+offset] += 1
            return self.instructions & 0xffffffff
        return super()._io_read(cpu, offset, size, base)

    def _mmio(self, cpu, access, address, size, value, data):
        if size != 4:
            self._stop('unsupported_esp_mmio_width', address=address, size=size)
        elif access == self.ucmod.UC_MEM_WRITE:
            self.write_counts[address] += 1
            self.written.add(address)
            self.events.append({'kind':'core_local_write', 'address':hex(address), 'value':hex(value)})
            if address == 0x10000084:
                self.progress.append(value)
            if self.capture_mailbox and address == 0x10000010:
                if value != 1 or len(self.outbound) != self.outbound_acked_count:
                    self._stop('unsupported_esp_mailbox_commit', value=value)
                else:
                    message = {'word0':self.registers.get(0x10000000,0),
                               'word1':self.registers.get(0x10000004,0)}
                    self.outbound.append(message)
                    self._stop('esp_message_emitted', message=message, delivered_to_spu=False)
        else:
            self.read_counts[address] += 1
            self._stop('unmodeled_esp_mmio_read', address=address)

    def _code(self, cpu, address, size, data):
        if address == 0x80000500:
            self.entry_reached = True
            if not self.continue_main:
                self._stop('esp_main_entry')
                return
        if address == 0x80000300:
            self._stop('unexpected_exception_vector')
            return
        super()._code(cpu, address, size, data)

    def resume_after_tx_consumption(self):
        if self.reason['kind'] != 'esp_message_emitted':
            raise ValueError('ESP must be stopped at its native TX commit')
        self.outbound_acked_count = len(self.outbound)
        next_pc = self.resume_pc if self.resume_pc is not None else self.cpu.reg_read(self.m.UC_MIPS_REG_PC)+4
        self.reason = None
        return self.run(start_pc=next_pc)

    def run(self, *, start_pc=0xbfc00000):
        started = time.monotonic()
        initial_instructions = self.instructions
        next_pc = start_pc
        try:
            while self.reason is None and time.monotonic()-started < 20 and self.instructions-initial_instructions < 2000000:
                self.resume_pc = None
                self.cpu.emu_start(next_pc, 0, count=min(100000,2000000-(self.instructions-initial_instructions)), timeout=1000000)
                next_pc = self.resume_pc if self.resume_pc is not None else self.cpu.reg_read(self.m.UC_MIPS_REG_PC)
            if self.reason is None:
                self.reason = {'kind':'esp_execution_limit','pc':hex(next_pc)}
        except self.ucmod.UcError as exc:
            if self.reason is None:
                self.reason = {'kind':'cpu_exception', 'error':str(exc),
                               'pc':hex(self.cpu.reg_read(self.m.UC_MIPS_REG_PC))}
        return {'core':'ESP', 'main_entry_reached':self.entry_reached,
                'reason':self.reason, 'instructions':self.instructions,
                'elapsed_seconds':time.monotonic()-started,
                'progress':list(map(hex,self.progress)), 'events':self.events,
                'cpu_state':self._cpu_state(), 'engine':engine_library(),
                'diagnostic_clock_assumption':self.diagnostic_clock,
                'mailbox':{'capture_enabled':self.capture_mailbox,'messages':self.outbound,
                           'spu_irq_delivered':False},
                'shared_memory':{'enabled':self.shared_ram is not None, 'global_base':'0x3b2000',
                                 'spu_running':False},
                'source_sections':[{'bytes':SECTIONS[i][1], 'sha256':SECTIONS[i][2]} for i in (5,6)],
                'limitations':[('Private 4 MiB zero-initialized RAM.' if self.shared_ram is None else
                                'Partial SPU emulator snapshot plus zero-filled remaining DDR; no concurrent cores.'),
                               'Optional mailbox capture assumes one empty TX slot, then stops on native commit.',
                               'No SPU execution, mailbox delivery, DMA or encoder behavior.']}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('sections', type=Path)
    p.add_argument('--continue-main', action='store_true')
    p.add_argument('--diagnostic-clock', action='store_true', help='supply instruction count for the log-prefix register B00000B0; hardware clock semantics unverified')
    p.add_argument('--spu-snapshot', type=Path)
    p.add_argument('--capture-mailbox', action='store_true')
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    if args.output.exists():
        p.error('choose a new output file')
    shared = None
    if args.spu_snapshot:
        manifest = json.loads((args.spu_snapshot/'manifest.json').read_text())
        payload = (args.spu_snapshot/'local-first8m.bin').read_bytes()
        if (manifest['kind'] != 'partial-emulator-runtime-diagnostic' or
            len(payload) != 0x800000 or hashlib.sha256(payload).hexdigest() != manifest['sha256'] or
            manifest['reason']['kind'] != 'wait_for_interrupt'):
            p.error('snapshot identity, range or stopped state differs')
        shared = ctypes.create_string_buffer(RAM_SIZE)
        ctypes.memmove(shared, payload, len(payload))
    result = EspProbe((args.sections/'section-06-803b0000.bin').read_bytes(),
                      (args.sections/'section-07-803b2000.bin').read_bytes(), args.continue_main,
                      args.diagnostic_clock, shared, args.capture_mailbox).run()
    if shared is not None:
        result['shared_memory']['snapshot_sha256'] = manifest['sha256']
    with args.output.open('x', encoding='utf-8') as f:
        json.dump(result,f,indent=2)
        f.write('\n')
    print(json.dumps({k:result[k] for k in ('core','main_entry_reached','reason','instructions','progress')}))
