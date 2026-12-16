"""Explicitly authored MES results for control-flow diagnostics only.

This is deliberately separate from MesCommandPort: the normal transport cannot
produce results. No motion search, output-memory writes, or encoding occur here.
"""
from hashlib import sha256
import struct
from beaune_mes_port import MesCommandPort, MesPortError


class MesDiagnosticResultPort(MesCommandPort):
    RESULT_ADDRESSES = tuple(range(0x5C00E288, 0x5C00E2CC, 4))

    def __init__(self):
        super().__init__()
        self.authored_result = None
        self.result_reads = []
        self.consumed_results = []

    def supply_authored_result(self, payload, label):
        if not isinstance(payload, bytes) or len(payload) != 68:
            raise MesPortError('authored MES result requires exactly 68 explicit bytes')
        if not isinstance(label, str) or not label.strip():
            raise MesPortError('authored MES result requires a diagnostic label')
        if not self.pending or self.authored_result is not None:
            raise MesPortError('authored result requires an outstanding job and empty result slot')
        self.authored_result = {'label': label, 'payload_hex': payload.hex(),
                               'sha256': sha256(payload).hexdigest(),
                               'for_command_sha256': self.pending[0]['sha256'],
                               'for_command_ordinal': self.pending[0]['ordinal'],
                               'provenance': 'authored diagnostic; no image processing'}
        self.result_reads.clear()

    def read(self, address):
        if address == self.BASE + 4:
            return int(self.authored_result is not None)
        if address in self.RESULT_ADDRESSES or address == self.COMMIT:
            if self.authored_result is None:
                raise MesPortError('no authored diagnostic result is available')
            if address == self.COMMIT:
                if tuple(self.result_reads) != self.RESULT_ADDRESSES:
                    raise MesPortError('diagnostic pop requires the native 17-word read sequence')
                self.pending.pop(0)
                self.consumed_results.append(self.authored_result)
                self.authored_result = None
                self.result_reads.clear()
                # Native caller discards this read's value. Zero is an explicit
                # diagnostic value, not a recovered hardware status definition.
                return 0
            if address != self.RESULT_ADDRESSES[len(self.result_reads) % 17]:
                raise MesPortError('unsupported diagnostic MES result read order')
            if len(self.result_reads) >= 17:
                raise MesPortError('diagnostic MES result already read; pop required')
            value = struct.unpack_from('>I', bytes.fromhex(self.authored_result['payload_hex']),
                                       address - self.RESULT_ADDRESSES[0])[0]
            self.result_reads.append(address)
            return value
        return super().read(address)

    def report(self):
        result = super().report()
        result.update(kind='authored-mes-result-diagnostic',
                      results_available=int(self.authored_result is not None),
                      authored_result=self.authored_result,
                      consumed_results=list(self.consumed_results))
        result['limitations'] += [
            'Explicit arbitrary diagnostic payload; never a computed or captured MES result.',
            'One result slot, FIFO job association, and command-slot release at pop are diagnostic transport assumptions.',
            'No image reads, motion-field writes, image statistics or encoding; any downstream success is control-flow only.']
        return result
