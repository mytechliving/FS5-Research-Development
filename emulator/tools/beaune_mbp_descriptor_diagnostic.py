"""Authored, finite admission credits for the MBP 600 descriptor diagnostic.

This captures native register submissions. It implements neither the referenced
memory transfer nor a hardware queue, completion, interrupt or codec operation.
"""
from copy import deepcopy


class MbpDescriptorDiagnostic:
    def __init__(self, credits_per_bank):
        if type(credits_per_bank) is not int or credits_per_bank not in (1, 2):
            raise ValueError('choose one or two explicitly authored admissions per bank')
        self.initial_credits = credits_per_bank
        self.bank = 0
        self.credits = [credits_per_bank, credits_per_bank]
        self.fields = [{}, {}]
        self.dirty = [set(), set()]
        self.submissions = []
        self.events = []

    def access(self, register, write, value=None):
        if register == 0:
            if not write or value not in (0, 1):
                raise ValueError('only bank-select writes 0/1 are recovered')
            self.bank = value
        elif register == 0x600 and not write:
            value = int(self.credits[self.bank] != 0)
        elif write and register in (0x600, 0x601, 0x602, 0x603):
            if not self.credits[self.bank]:
                raise ValueError('descriptor write without authored admission')
            self.fields[self.bank][register] = value
            self.dirty[self.bank].add(register)
        elif write and register == 0x605 and value == 1:
            fields = self.fields[self.bank]
            # Native optional second submission reuses 600/603 but rewrites
            # both 601/602. No descriptor can be committed twice unchanged.
            if (not self.credits[self.bank] or set(fields) != {0x600,0x601,0x602,0x603}
                    or not {0x601,0x602} <= self.dirty[self.bank]):
                raise ValueError('incomplete or repeated descriptor commit')
            self.submissions.append({'bank':self.bank,
                'fields':{hex(k):hex(v) for k,v in fields.items()}})
            self.credits[self.bank] -= 1
            self.dirty[self.bank].clear()
        else:
            raise ValueError('unsupported descriptor diagnostic access')
        self.events.append({'bank':self.bank,'register':hex(register),'write':write,'value':value})
        return value

    def report(self):
        return {'kind':'authored-mbp-descriptor-admission-diagnostic',
            'initial_authored_credits_per_bank':self.initial_credits,
            'remaining_credits':list(self.credits),'submissions':deepcopy(self.submissions),
            'events':deepcopy(self.events),'processing_implemented':False,
            'limitations':['Admission count is an experiment parameter, not measured hardware depth.',
                '600/603 retention is inferred from the optional second native submission.',
                'No referenced memory is read or written; no completion or interrupt is generated.']}
