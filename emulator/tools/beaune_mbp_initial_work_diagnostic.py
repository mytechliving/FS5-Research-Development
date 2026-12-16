"""One authored initial AVC parameter admission, without processing/results."""


class MbpInitialWorkDiagnostic:
    REGISTERS = (0x460, 0x461, 0x42e, 0x42f, 0x430, 0x433, 0x465, 0x466, 0x477)

    SITES = {'mode96': 0x8001dc80, 'hd': 0x8fd3043c}

    def __init__(self, site='mode96'):
        if site not in self.SITES:
            raise ValueError('unsupported initial work diagnostic site')
        self.site = site
        self.entry = self.SITES[site]
        self.admitted = False
        self.writes = []

    def admit(self, word, pc):
        if self.admitted or (word, pc) != (0x68006404, self.entry):
            raise ValueError('only one admission at the verified initial parameter wait site')
        self.admitted = True

    def handles(self, register):
        return self.admitted and register in self.REGISTERS

    def access(self, register, write, value, pc):
        if not self.admitted or not write or len(self.writes) == len(self.REGISTERS):
            raise ValueError('no result reads or repeated initial parameter transaction')
        if register != self.REGISTERS[len(self.writes)]:
            raise ValueError('unexpected initial AVC parameter order')
        self.writes.append({'pc': hex(pc), 'register': hex(register), 'value': hex(value)})

    def report(self):
        return {'admitted': self.admitted, 'site': self.site, 'entry': hex(self.entry), 'writes': self.writes,
                'complete': len(self.writes) == len(self.REGISTERS),
                'assumptions': [
                    f'One authored initial parameter credit at native PC {self.entry:08X}.',
                    'Opaque 68006404 is treated as a readiness wait; equivalence to a register-404 bit-0 poll is inferred from separate original polling routines.',
                    'Parameter writes are observed only; no image processing, result values, output DMA or completion IRQ.']}
