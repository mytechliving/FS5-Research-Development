"""Bounded MBP bootstrap execution with explicit, firmware-derived regions.

This isolated probe is not connected to SPU scheduling or QEMU. Core-local
progress writes are observed; unknown register reads stop execution.
"""
import argparse
from collections import Counter, deque
import ctypes
import hashlib
import json
from pathlib import Path
import time

from beaune_mips import IplProbe, SECTIONS, RAM_SIZE

# Observed fixed encodings around accelerator transactions. Their semantics
# are not implemented; keep native PC/state instead of a generic CPU fault.
OPAQUE_ACCELERATOR_WORDS=frozenset((0x68006404,0x68006901,0x68006360,
                                  0x68006407,0x680063d0,0x68006361))

class MbpProbe(IplProbe):
    def _validate_images(self, boot, main, boot_index, main_index):
        for data, idx in ((boot, boot_index), (main, main_index)):
            if hashlib.sha256(data).hexdigest() != SECTIONS[idx][2]:
                raise ValueError("MBP image identity differs from verified section")

    def __init__(self, boot, main, core, continue_main=False, local_ram_bytes=0x100000,
                 shared_ram=None, capture_mailbox=False):
        import unicorn as uc
        from unicorn import mips_const as m
        indexes = {0: (1, 2, 0x0FD25000), 1: (3, 4, 0x0FCAA000)}
        boot_index, main_index, self.exception_alias = indexes[core]
        self._validate_images(boot, main, boot_index, main_index)
        self.ucmod, self.m = uc, m
        self.core, self.continue_main = core, continue_main
        if local_ram_bytes not in (0x100000, 0x400000):
            raise ValueError('bounded local mapping must be 1 or 4 MiB')
        self.local_ram_bytes = local_ram_bytes
        self.shared_ram = shared_ram
        self.capture_mailbox = capture_mailbox
        self.outbound = []
        self.outbound_acked_count = 0
        self.shared_base = SECTIONS[main_index][0] - 0x80000000
        self.original_prefix_sha256 = hashlib.sha256(main[:0x18000]).hexdigest()
        self.entry_reached = False
        self.cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32 | uc.UC_MODE_BIG_ENDIAN)
        self.cpu.ctl_set_cpu_model(m.UC_CPU_MIPS32_24KC)
        self.cpu.ctl_set_tlb_mode(uc.UC_TLB_VIRTUAL)
        if shared_ram is None:
            self.cpu.mem_map(0, local_ram_bytes)
        else:
            # Original routine 80018904 subtracts the main image load base
            # from global DDR addresses. Keep the copied execution area private.
            pointer = ctypes.addressof(shared_ram) + self.shared_base
            span = RAM_SIZE - self.shared_base
            assert self.exception_alias + 0x20000 == span
            self.cpu.mem_map_ptr(0, self.exception_alias, uc.UC_PROT_ALL, pointer)
            after = self.exception_alias + 0x18000
            self.cpu.mem_map_ptr(after, span-after, uc.UC_PROT_ALL, pointer+after)
        # Startup 80018238 copies the first 96 KiB here. This is separate
        # storage, not an alias back onto the image's load region.
        # Physical service reads at the naively translated DDR address
        # 6FFE0000 repeat preceding-read data; 67FE0000 lacks the code too.
        # This private region is an execution model, not a camera patch map.
        # See physical-mbp-execution-window-and-lower-alias-verified.json.
        self.cpu.mem_map(self.exception_alias, 0x18000)
        self.cpu.mem_map(0x1FC00000, 0x10000)
        if shared_ram is None:
            self.cpu.mem_write(0, main)
        elif bytes(self.cpu.mem_read(0, len(main))) != main:
            raise ValueError('shared SPU memory does not contain the verified MBP image')
        self.cpu.mem_write(0x1FC00000, boot)
        self.cpu.mmio_map(0x18000000, 0x1000, self._io_read, 0x18000000,
                          self._io_write, 0x18000000)
        self.registers, self.written = {}, set()
        self.instructions = self.ic = 0
        self.trace, self.special_counts = deque(maxlen=48), Counter()
        self.read_counts, self.write_counts = Counter(), Counter()
        self.reason = self.last_pc = self.resume_pc = None
        self.custom, self.mmio_delay_slots = {}, {}
        self.events, self.progress, self.host_results = [], [], []
        self.core_control = {0x10: 0, 0x11: 0}
        self.observing_result = False
        self._index_instructions(boot, 0x1FC00000)
        self._index_instructions(main, 0)
        self._index_instructions(main[:0x18000], self.exception_alias)
        self.cpu.hook_add(uc.UC_HOOK_TLB_FILL, self._tlb)
        self.cpu.hook_add(uc.UC_HOOK_CODE, self._code)
        self.cpu.hook_add(uc.UC_HOOK_MEM_INVALID, self._invalid)

    def _io_read(self, cpu, offset, size, base):
        address = base + offset
        if getattr(self,'empty_aux_mailbox',False) and size == 4:
            # Native 8FD36D1C consumes +48/+4C when +50 bit 3 is set,
            # acknowledging with write 4. This diagnostic has no producer.
            if address == 0x18000050:
                self.read_counts[address] += 1
                return 0
            if address in (0x18000048,0x1800004c):
                self._stop('empty_aux_mailbox_data_read',address=address)
                return 0
        if self.capture_mailbox and size == 4 and address in (0x1800008c,0x18000010):
            # The send routine discards the 8C read result. Its device side
            # effects are not recovered. The one-entry channel starts empty;
            # native code polls bit1 before publishing two words and bit0.
            self.read_counts[address] += 1
            return (2 if len(self.outbound)==getattr(self,'outbound_acked_count',0) else 0) if address == 0x18000010 else 0
        return super()._io_read(cpu, offset, size, base)

    def _index_instructions(self, image, base):
        super()._index_instructions(image, base)
        for off in range(0, len(image)-3, 4):
            word = int.from_bytes(image[off:off+4], 'big')
            if word & 0xffe00000 in (0xb0e00000, 0x68e00000) or word in OPAQUE_ACCELERATOR_WORDS:
                self.custom[base+off] = word

    def _custom_instruction(self, word):
        if word in OPAQUE_ACCELERATOR_WORDS:
            initial_work = getattr(self,'initial_work_diagnostic',None)
            if initial_work is not None and word == 0x68006404:
                pc = self.cpu.reg_read(self.m.UC_MIPS_REG_PC)
                try:
                    initial_work.admit(word,pc)
                except ValueError as exc:
                    self._stop('unsupported_mbp_initial_work_diagnostic',error=str(exc))
                    return
                self.events.append({'kind':'authored_mbp_initial_work_admission',
                                    'pc':hex(pc),'instruction':hex(word)})
                return
            self._stop('unmodeled_mbp_accelerator_instruction',instruction=hex(word),
                immediate=hex(word&0xffff),hardware_effect='unknown; no operation performed')
            return
        kind = word & 0xffe00000
        if kind not in (0xb0e00000, 0x68e00000):
            return super()._custom_instruction(word)
        register, rt = word & 0xffff, (word >> 16) & 31
        write = kind == 0xb0e00000
        initial_work = getattr(self,'initial_work_diagnostic',None)
        if initial_work is not None and initial_work.handles(register):
            pc = self.cpu.reg_read(self.m.UC_MIPS_REG_PC)
            value = self.cpu.reg_read(self.m.UC_MIPS_REG_0+rt)&0xffffffff if write else None
            try:
                initial_work.access(register,write,value,pc)
            except ValueError as exc:
                self._stop('unsupported_mbp_initial_work_diagnostic',register=register,
                           write=write,error=str(exc))
                return
            self.events.append({'kind':'authored_mbp_initial_work_write',
                                'pc':hex(pc),'register':hex(register),'value':hex(value)})
            return
        configuration = getattr(self,'avc_configuration_diagnostic',None)
        if configuration is not None and configuration.handles(register):
            value = self.cpu.reg_read(self.m.UC_MIPS_REG_0+rt)&0xffffffff if write else None
            try:
                value=configuration.access(register,write,value)
            except ValueError as exc:
                self._stop('unsupported_mbp_configuration_diagnostic',register=register,
                           write=write,value=value,error=str(exc))
                return
            if not write and rt:self.cpu.reg_write(self.m.UC_MIPS_REG_0+rt,value)
            self.events.append({'kind':'authored_mbp_configuration_access',
                'pc':hex(self.cpu.reg_read(self.m.UC_MIPS_REG_PC)),
                'register':hex(register),'write':write,'value':hex(value)})
            return
        syntax = getattr(self,'syntax_capture_diagnostic',None)
        if syntax is not None:
            value = self.cpu.reg_read(self.m.UC_MIPS_REG_0+rt)&0xffffffff if write else None
            if register==0 and write and value in (0,1):syntax.bank=value
            if register in (0x3c0,0x3c1):
                try:
                    value=syntax.access(register,write,value)
                except ValueError as exc:
                    self._stop('unsupported_mbp_syntax_diagnostic',register=register,
                               write=write,value=value,error=str(exc))
                    return
                if not write and rt:self.cpu.reg_write(self.m.UC_MIPS_REG_0+rt,value)
                self.events.append({'kind':'authored_mbp_syntax_access',
                    'pc':hex(self.cpu.reg_read(self.m.UC_MIPS_REG_PC)),
                    'register':hex(register),'write':write,'value':hex(value)})
                return
        descriptor = getattr(self,'descriptor_admission_diagnostic',None)
        if descriptor is not None and register in (0,0x600,0x601,0x602,0x603,0x605):
            value = self.cpu.reg_read(self.m.UC_MIPS_REG_0+rt)&0xffffffff if write else None
            try:
                value = descriptor.access(register,write,value)
            except ValueError as exc:
                self._stop('unsupported_mbp_descriptor_diagnostic',register=register,
                           write=write,error=str(exc))
                return
            if not write and rt:self.cpu.reg_write(self.m.UC_MIPS_REG_0+rt,value)
            self.events.append({'kind':'authored_mbp_descriptor_access',
                'pc':hex(self.cpu.reg_read(self.m.UC_MIPS_REG_PC)),
                'register':hex(register),'write':write,'value':hex(value)})
            # Preserve the shared bank selector for the separate startup port.
            if register == 0 and getattr(self,'buffer_configuration_fixture',None) is not None:
                self.buffer_configuration_fixture['bank'] = value
            return
        fixture = getattr(self,'buffer_configuration_fixture',None)
        if fixture is not None and register in (0,0x500,0x501,0x508,0x509,0x50f):
            value = self.cpu.reg_read(self.m.UC_MIPS_REG_0+rt)&0xffffffff if write else None
            bank = fixture['bank']
            if register == 0 and write and value in (0,1):
                fixture['bank'] = value
            elif register == 0x500 and not write and bank not in fixture['committed']:
                # Explicit idle configuration-port fixture. This readiness is
                # inferred from the native poll, not measured on hardware.
                value = 1
                if rt: self.cpu.reg_write(self.m.UC_MIPS_REG_0+rt,value)
            elif (write and register in (0x500,0x501,0x508,0x509)
                  and bank not in fixture['committed']):
                fixture['pending'].setdefault(bank,{})[register] = value
            elif write and register == 0x50f and value == 1 and bank not in fixture['committed']:
                pending = fixture['pending'].get(bank,{})
                if set(pending) != {0x500,0x501,0x508,0x509}:
                    self._stop('incomplete_buffer_configuration_fixture',bank=bank)
                    return
                fixture['committed'][bank] = dict(pending)
            else:
                self._stop('unsupported_buffer_configuration_fixture',bank=bank,
                           register=register,write=write,value=value)
                return
            self.events.append({'kind':'buffer_configuration_fixture_access',
                'pc':hex(self.cpu.reg_read(self.m.UC_MIPS_REG_PC)),
                'bank_before':bank,'register':hex(register),'write':write,'value':hex(value),
                'no_dma_or_completion_irq':True})
            return
        if register not in (0x10, 0x11):
            if write and getattr(self,'observe_control_writes',False):
                # Explicit structural diagnostic: record the write but supply
                # no readable value, side effect, interrupt, or completion.
                value = self.cpu.reg_read(self.m.UC_MIPS_REG_0+rt)&0xffffffff
                self.events.append({'kind':'unmodeled_mbp_control_write_observed',
                    'pc':hex(self.cpu.reg_read(self.m.UC_MIPS_REG_PC)),
                    'register':hex(register),'value':hex(value)})
                return
            self._stop('unmodeled_mbp_control_register', instruction=word,
                       register=register, write=write)
            return
        # Inferred from original enable/disable/test/ack routines at section
        # offsets f70..fe8: register 10 holds a mask; 11 clears selected flags.
        # Initialization writes -1 to 11; the callback loop acknowledges one
        # bit after calling each handler. No pending event is synthesized.
        if write:
            value = self.cpu.reg_read(self.m.UC_MIPS_REG_0+rt) & 0xffffffff
            self.core_control[register] = (value if register == 0x10
                                          else self.core_control[register] & ~value)
        else:
            value = self.core_control[register]
            self.cpu.reg_write(self.m.UC_MIPS_REG_0+rt, value)
        self.special_counts['mbp_control_write' if write else 'mbp_control_read'] += 1
        self.events.append({'kind':'mbp_control_access', 'register':hex(register),
                            'write':write, 'value':hex(value)})

    @staticmethod
    def _is_mmio(address):
        return 0x18000000 <= address < 0x18001000

    def _mmio(self, cpu, access, address, size, value, data):
        if size != 4:
            self._stop("unsupported_mbp_mmio_width", address=address, size=size)
        elif access == self.ucmod.UC_MEM_WRITE:
            self.write_counts[address] += 1
            self.written.add(address)
            self.events.append({"kind": "core_local_write", "address": hex(address), "value": hex(value)})
            if address == 0x18000084:
                self.progress.append(value)
            if self.capture_mailbox and address == 0x18000010:
                if value != 1 or len(self.outbound)!=getattr(self,'outbound_acked_count',0):
                    self._stop('unsupported_mbp_mailbox_commit', value=value)
                else:
                    message = {'word0':self.registers.get(0x18000000,0),
                               'word1':self.registers.get(0x18000004,0)}
                    self.outbound.append(message)
                    self._stop('mbp_message_emitted', message=message,
                               delivered_to_spu=False)
        else:
            self.read_counts[address] += 1
            # Written values are not automatically hardware readiness values.
            self._stop("unmodeled_mbp_mmio_read", address=address)

    def _code(self, cpu, address, size, data):
        if address == 0x80018000:
            self.entry_reached = True
            if not self.continue_main:
                self._stop("mbp_main_entry")
                return
        if address == 0x80000300:
            self._stop("unexpected_exception_vector")
            return
        super()._code(cpu, address, size, data)

    def resume_after_tx_consumption(self):
        if self.reason['kind'] != 'mbp_message_emitted':
            raise ValueError('MBP must be stopped at its native TX commit')
        self.outbound_acked_count = len(self.outbound)
        next_pc = self.resume_pc if self.resume_pc is not None else self.cpu.reg_read(self.m.UC_MIPS_REG_PC)+4
        self.reason = None
        return self.run(start_pc=next_pc)

    def run(self,*,start_pc=0xBFC00000):
        started = time.monotonic()
        initial_instructions = self.instructions
        next_pc = start_pc
        try:
            while self.reason is None and time.monotonic() - started < 10 and self.instructions-initial_instructions < 1000000:
                self.resume_pc = None
                self.cpu.emu_start(next_pc, 0, count=min(100000,1000000-(self.instructions-initial_instructions)), timeout=1000000)
                next_pc = self.resume_pc if self.resume_pc is not None else self.cpu.reg_read(self.m.UC_MIPS_REG_PC)
            if self.reason is None:
                self.reason = {'kind':'mbp_execution_limit','pc':hex(next_pc)}
        except self.ucmod.UcError as exc:
            if self.reason is None:
                self.reason = {"kind": "cpu_exception", "error": str(exc),
                               "pc": hex(self.cpu.reg_read(self.m.UC_MIPS_REG_PC)),
                               "cpu_state": self._cpu_state()}
        return {"core": self.core, "main_entry_reached": self.entry_reached,
                "status": "entry_verified" if self.reason and self.reason["kind"] == "mbp_main_entry" else "runtime_blocked",
                "reason": self.reason, "instructions": self.instructions,
                "elapsed_seconds": time.monotonic() - started, "progress": list(map(hex, self.progress)),
                "events": self.events, "last_pcs": list(map(hex, self.trace)),
                "cpu_state":self._cpu_state(),
                "control_registers": {hex(k):hex(v) for k,v in self.core_control.items()},
                "copied_region": {"physical_address":hex(self.exception_alias), "bytes":0x18000,
                    "sha256":hashlib.sha256(bytes(self.cpu.mem_read(self.exception_alias,0x18000))).hexdigest(),
                    "matches_original_prefix": hashlib.sha256(bytes(self.cpu.mem_read(self.exception_alias,0x18000))).hexdigest()
                                               == self.original_prefix_sha256},
                "shared_memory": {"enabled":self.shared_ram is not None,
                    "global_base":hex(self.shared_base), "spu_running_during_this_slice":False},
                "mailbox": {"capture_enabled":self.capture_mailbox, "messages":self.outbound,
                            "spu_irq_delivered":False},
                "assumptions": ["Bootstrap mapped at reset BFC00000 with cached alias 9FC00000.",
                    "Main image at 80000000; startup copies 96 KiB to a separate region selected by its CP0 write.",
                    (f"Private zero-initialized {self.local_ram_bytes // 0x100000} MiB local memory."
                     if self.shared_ram is None else "Caller-provided shared DDR backing; its provenance is recorded by the calling harness. SPU does not execute during this MBP slice."),
                    "No video-engine behavior. Mailbox capture and IRQ delivery require their explicit optional models.",
                    "Optional mailbox capture assumes a one-entry empty TX channel; 8C read returns discarded zero; captures native commit without SPU delivery.",
                    "The optional 4 MiB mapping is an exploratory capacity assumption, not a recovered hardware map.",
                    "B0E/68E accesses to registers 10/11 model inferred mask and write-one-clear flags, initially zero; no IRQ generated.",
                    "Isolated core execution does not demonstrate concurrent SPU/MBP operation."]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sections", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--continue-main", action="store_true")
    parser.add_argument("--explore-4m", action="store_true", help="exploratory private RAM extension; does not establish real shared-memory mapping")
    parser.add_argument("--spu-snapshot", type=Path, help="verified partial emulator snapshot to back both MBPs with shared DDR")
    parser.add_argument("--capture-mailbox", action="store_true", help="model one empty TX slot and stop on the first native two-word message")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("choose a new output file")
    if args.spu_snapshot and args.explore_4m:
        parser.error('choose shared snapshot or private exploratory RAM, not both')
    shared = None
    if args.spu_snapshot:
        manifest = json.loads((args.spu_snapshot/'manifest.json').read_text())
        payload = (args.spu_snapshot/'local-first8m.bin').read_bytes()
        if (manifest['kind'] != 'partial-emulator-runtime-diagnostic' or
            len(payload) != 0x800000 or hashlib.sha256(payload).hexdigest() != manifest['sha256'] or
            manifest['reason']['kind'] != 'wait_for_interrupt'):
            parser.error('snapshot identity, range or stopped state differs')
        shared = ctypes.create_string_buffer(RAM_SIZE)
        ctypes.memmove(shared, payload, len(payload))
    names = [("section-02-802ba000.bin", "section-03-802bb000.bin"),
             ("section-04-80335000.bin", "section-05-80336000.bin")]
    report = [MbpProbe((args.sections / boot).read_bytes(), (args.sections / main).read_bytes(),
                       core, args.continue_main, 0x400000 if args.explore_4m else 0x100000,
                       shared, args.capture_mailbox).run()
              for core, (boot, main) in enumerate(names)]
    if shared is not None:
        for row in report:
            row['shared_memory'].update({'snapshot_sha256':manifest['sha256'],
                'snapshot_directory':str(args.spu_snapshot),
                'execution_order':'core0 then core1, common backing memory; not concurrent'})
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
        f.write("\n")
    print(json.dumps([{k: row[k] for k in ("core", "status", "reason", "progress")} for row in report]))
