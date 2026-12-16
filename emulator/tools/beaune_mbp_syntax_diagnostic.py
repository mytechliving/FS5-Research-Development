"""Capture original software bit writes; no escaping, DMA or picture encoding.

3C0 packing is recovered from 8FD32B78 and 8FD32BC8. Readiness is explicitly
authored for this bounded observer, not a measured hardware state.
"""
from copy import deepcopy


class MbpSyntaxDiagnostic:
    def __init__(self, max_writes=4096):
        self.bank=0
        self.max_writes=max_writes
        self.events=[]
        self.bits=[[],[]]
        self.configurations=[None,None]
        self.boundaries=[]

    def access(self, register, write, value=None):
        if register not in (0x3c0,0x3c1):raise ValueError('unsupported syntax register')
        if len(self.events)>=self.max_writes:raise ValueError('bounded syntax observation exhausted')
        if not write:
            if register==0x3c0 and self.configurations[self.bank] is None:
                raise ValueError('bit-port read before configuration')
            return 1
        if register==0x3c1:
            self.configurations[self.bank]=value
        else:
            if self.configurations[self.bank] is None:raise ValueError('bit write before configuration')
            if value==0x80000000:
                self.boundaries.append({'bank':self.bank,'bit_offset':len(self.bits[self.bank]),
                    'raw_command':hex(value),'meaning':'native end marker; hardware effect unmodeled'})
            else:
                width=value>>24
                if width>24 or value&0xffffff >= 1<<width:
                    raise ValueError('unsupported syntax command or noncanonical packed payload')
                self.bits[self.bank].extend((value>>i)&1 for i in range(width-1,-1,-1))
        self.events.append({'bank':self.bank,'register':hex(register),'value':hex(value),
            'bit_offset_after':len(self.bits[self.bank])})
        return value

    def report(self):
        streams=[]
        for bank,bits in enumerate(self.bits):
            padded=bits+[0]*((-len(bits))%8)
            raw=bytes(sum(padded[i+j]<<(7-j) for j in range(8)) for i in range(0,len(padded),8))
            streams.append({'bank':bank,'bit_count':len(bits),'zero_padded_bytes_hex':raw.hex()})
        return {'kind':'authored-ready-native-software-bit-write-capture',
            'streams':streams,'events':deepcopy(self.events),'boundaries':deepcopy(self.boundaries),
            'processing_implemented':False,'limitations':[
                'Readiness is authored; 3C1 configuration and end-marker hardware effects are unmodeled.',
                'Captures only bits explicitly written by native software; no generated macroblocks or pixels.',
                'No emulation-prevention transformation, DMA, completion or encoded clip.']}
