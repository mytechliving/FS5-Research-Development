"""One authored admission for each recovered AVC configuration port.

The original firmware's 8FD2A9B0 poll/configure/commit sequence is observed;
admitted configurations never execute and never produce completion flags.
"""
from copy import deepcopy


class MbpConfigurationDiagnostic:
    # Read status -> (first writable field, last writable field, commit).
    # 401 is a field in the 400 transaction when written, but the separate
    # 420 transaction's ready status when read (native 8FD2B6C0).
    PORTS={0x700:(0x700,0x711,0x71f),0x800:(0x800,0x81e,0x81f),
           0x900:(0x900,0x93e,0x93f),0x350:(0x351,0x351,0x351),
           0x300:(0x300,0x30e,0x30f),0x400:(0x400,0x41e,0x41f),
           0x401:(0x420,0x43e,0x43f),0x405:(0x478,0x478,0x478)}

    def __init__(self):
        self.pending={}
        self.committed={}
        self.events=[]

    def handles(self, register):
        return register in self.PORTS or any(start<=register<=end or register==commit
                   for start,end,commit in self.PORTS.values())

    def access(self, register, write, value=None):
        port=(next((status for status,(start,end,commit) in self.PORTS.items()
                   if start<=register<=end or register==commit),None)
              if write else register if register in self.PORTS else None)
        if port is None:raise ValueError('unsupported configuration register')
        if not write:
            if register!=port:raise ValueError('configuration result/data reads are unmodeled')
            value=int(port not in self.committed)
        else:
            if port in self.committed:raise ValueError('configuration write after single authored admission')
            fields=self.pending.setdefault(port,{})
            if register==self.PORTS[port][2]:
                if port in (0x350,0x405):fields[register]=value
                elif value!=1 or not fields:raise ValueError('unsupported or empty configuration commit')
                self.committed[port]=dict(fields)
            else:
                fields[register]=value
        self.events.append({'port':hex(port),'register':hex(register),'write':write,'value':hex(value)})
        return value

    def report(self):
        return {'kind':'authored-single-avc-configuration-admission',
            'committed':{hex(k):{hex(r):hex(v) for r,v in fields.items()} for k,fields in self.committed.items()},
            'events':deepcopy(self.events),'processing_implemented':False,
            'limitations':['Single admission is authored for native configuration observation.',
                '351 is treated as the end of its setup transaction, inferred from 8FD2A9B0.',
                '478 consumes one explicitly authored parameter admission, based on 8001AE2C/8001D660.',
                'No hardware computation, result values, output writes or completion interrupts.']}
