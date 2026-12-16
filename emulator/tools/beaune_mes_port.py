"""Inferred MES command transport only; no image processing or result generation.

Original SPU 800F4890 writes 15 words and commits with E2FC=0.
800F49B0 reads a separate result view at overlapping addresses. 800F4384
initializes two software submission credits; using two transport slots is a
bounded model assumption, not a measurement of the physical FIFO depth.
"""
from hashlib import sha256
import struct


class MesPortError(ValueError):
    pass


class MesCommandPort:
    BASE = 0x5c00e280
    COMMIT = 0x5c00e2fc
    # Structure order; the original driver swaps the two middle register writes.
    WORD_ADDRESSES = tuple(0x5c00e280 + i for i in
        (0,4,8,12,16,24,20,28,32,36,40,44,48,52,56))

    def __init__(self):
        self.staged = {}
        self.pending = []
        self.commits = 0

    def read(self,address):
        if address == self.BASE:
            return int(len(self.pending)<2)
        if address == self.BASE+4:
            return 0  # No processing implementation: no result can be available.
        raise MesPortError('MES result data/pop requires an implemented processing result')

    def write(self,address,value):
        if not 0<=value<=0xffffffff:
            raise MesPortError('MES value outside 32-bit range')
        if address in self.WORD_ADDRESSES:
            if len(self.pending)>=2:
                raise MesPortError('MES command slots occupied; no processing completion')
            self.staged[address]=value
            return
        if address != self.COMMIT or value != 0:
            raise MesPortError('unsupported MES write or commit value')
        if len(self.pending)>=2:
            raise MesPortError('MES command slots occupied; no processing completion')
        if set(self.staged)!=set(self.WORD_ADDRESSES):
            raise MesPortError('incomplete MES command; stale words cannot be reused')
        words=[self.staged[a] for a in self.WORD_ADDRESSES]
        raw=struct.pack('>15I',*words)
        self.pending.append({'ordinal':self.commits,'structure_words':[hex(w) for w in words],
            'structure_hex':raw.hex(),'sha256':sha256(raw).hexdigest()})
        self.commits+=1
        self.staged.clear()

    def report(self):
        return {'kind':'inferred-mes-command-transport-only','pending':list(self.pending),
            'commits':self.commits,'results_available':0,'processing_implemented':False,
            'limitations':['Two modeled slots from native software credits; physical FIFO depth unmeasured.',
                'Command acceptance does not process pixels, produce statistics, assert IRQ, or encode video.',
                'Only complete native 15-word submission is supported; partial-update hardware semantics unknown.']}
