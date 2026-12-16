"""Opt-in CP0 Count/Compare expiry diagnostic for the stock SPU scheduler.

No wall-clock or instruction-rate conversion is assumed. Each requested event
advances Count exactly to Compare and enters the original IP7 exception path.
The original firmware acknowledges Compare and handles its own timeout queue.
"""


class SchedulerClockMixin:
    STOCK_PERIOD = 0x325aa0

    def enable_scheduler_clock(self):
        if getattr(self, 'scheduler_clock_enabled', False):
            raise ValueError('scheduler clock already enabled')
        # Audit both the startup programming and the native IP7 handler.
        expected = {0x600: 0x40804800, 0x604: 0x3c040032, 0x608: 0x34845aa0,
                    0x610: 0x40845800, 0xc40: 0x40094800,
                    0xc44: 0x3c080032, 0xc48: 0x35085aa0,
                    0xc6c: 0x40885800, 0xc78: 0x40894800}
        if any(int.from_bytes(self.cpu.mem_read(a, 4), 'big') != w for a, w in expected.items()):
            raise ValueError('stock CP0 timer instructions differ')
        self.scheduler_clock_enabled = True
        self.scheduler_count = 0
        self.scheduler_compare = self.STOCK_PERIOD
        self.scheduler_pending = False
        self.scheduler_expirations = 0
        self.scheduler_accesses = []
        # The partial snapshot does not expose CP0 Count/Compare. Explicitly
        # seed the audited startup period; do not claim restoration of phase.
        for a, w in expected.items():
            if w & 0xffe007ff in (0x40000000, 0x40800000):
                self.custom[a] = w

    def _index_instructions(self, image, base):
        super()._index_instructions(image, base)
        if getattr(self, 'scheduler_clock_enabled', False):
            for off in range(0, len(image) - 3, 4):
                word = int.from_bytes(image[off:off + 4], 'big')
                if word & 0xffe007ff in (0x40000000, 0x40800000) and (word >> 11) & 31 in (9, 11):
                    self.custom[base + off] = word

    def _interrupt_cause(self):
        return super()._interrupt_cause() | (0x8000 if getattr(self, 'scheduler_pending', False) else 0)

    def _custom_instruction(self, word):
        kind, rd, rt = word & 0xffe007ff, (word >> 11) & 31, (word >> 16) & 31
        if (not getattr(self, 'scheduler_clock_enabled', False) or
                kind not in (0x40000000, 0x40800000) or rd not in (9, 11)):
            return super()._custom_instruction(word)
        name = 'scheduler_count' if rd == 9 else 'scheduler_compare'
        write = kind == 0x40800000
        if write:
            value = self.cpu.reg_read(self.m.UC_MIPS_REG_0 + rt) & 0xffffffff
            setattr(self, name, value)
            if rd == 11:
                self.scheduler_pending = False
        else:
            value = getattr(self, name)
            self.cpu.reg_write(self.m.UC_MIPS_REG_0 + rt, value)
        if len(self.scheduler_accesses) >= 16384:
            raise RuntimeError('scheduler clock observation limit exceeded')
        self.scheduler_accesses.append(dict(register=rd, write=write, value=value,
                                           pc=hex(self.cpu.reg_read(self.m.UC_MIPS_REG_PC))))

    def receive_scheduler_tick(self, *, timeout_seconds=30):
        if not getattr(self, 'scheduler_clock_enabled', False):
            raise ValueError('scheduler clock requires explicit enable')
        if self.reason['kind'] != 'wait_for_interrupt' or self.scheduler_pending:
            raise ValueError('scheduler expiry requires idle with no previous expiry pending')
        status = self.cpu.reg_read(self.m.UC_MIPS_REG_CP0_STATUS)
        if status & 7 != 1 or not status & 0x8000 or not self.ic:
            raise ValueError('native CPU masks scheduler IP7')
        if self.scheduler_compare != self.STOCK_PERIOD:
            raise ValueError('unsupported scheduler Compare period')
        self.scheduler_count = self.scheduler_compare
        self.scheduler_pending = True
        self.scheduler_expirations += 1
        self.shadow_epc = self.cpu.reg_read(self.m.UC_MIPS_REG_PC) + 4
        self.cpu.reg_write(self.m.UC_MIPS_REG_CP0_STATUS, status | 2)
        self.reason = None
        result = self.replay(timeout_seconds=timeout_seconds)
        result['scheduler_event'] = dict(ordinal=self.scheduler_expirations,
            compare=self.scheduler_compare, count_after=self.scheduler_count,
            pending_after=self.scheduler_pending,
            limitation='Explicit Count-to-Compare advance; no synchronized time or image completion.')
        return result
