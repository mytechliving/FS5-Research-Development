"""Bounded file transport between QEMU HCM ports and the original SPU.

This supplies no replies or task completions. The optional one-slot output
ready interrupt remains an explicit hardware fixture, not a silicon claim.
"""
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import time


def publish(path, payload):
    """Publish one immutable, complete message from the sole native peer."""
    path = Path(path)
    if path.exists():
        raise ValueError(f'transport file already exists: {path.name}')
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('xb') as stream:
        stream.write(payload)
    os.replace(temporary, path)


class NativeFileTransport:
    def __init__(self, probe, directory, *, command_limit, ready_irq_fixture,
                 execution_timeout=10, settle_native=None):
        self.probe, self.directory = probe, Path(directory)
        if not 1 <= command_limit <= 256:
            raise ValueError('command limit must be between 1 and 256')
        if not (self.directory / 'boot.json').is_file():
            raise ValueError('transport requires a published QEMU boot')
        if any(self.directory.glob('native-*')):
            raise ValueError('transport requires a fresh native peer directory')
        if probe.host_result_acked_count or len(probe.host_results) > 1:
            raise ValueError('transport requires an unused one-slot native result stream')
        self.command_limit = command_limit
        self.ready_irq_fixture = ready_irq_fixture
        self.execution_timeout = execution_timeout
        self.settle_native = settle_native
        self.commands = self.published = 0
        self.pending_command = None
        self.credit = False
        self.started = self.closed = False
        self.report = dict(kind='bounded-native-qemu-file-transport', completed=False,
            command_limit=command_limit, ready_irq_fixture=ready_irq_fixture,
            native_work_callback=settle_native is not None,
            commands=[], results=[], pops=[], continuations=[],
            limitations=[
                'One modeled hardware result slot; physical FIFO capacity and A4 threshold unverified.',
                'Only original firmware MMIO commits provide result bytes.',
                ('Native-work callback enabled; its scheduling and device assumptions are recorded by the caller.'
                 if settle_native is not None else 'No automatic secondary-core scheduling.'),
                'The transport itself supplies no image DMA or encoder computation.',
                'Completing this transport bound does not establish successful command semantics or recording.'])

    def _read(self, name, size, expected=None):
        path = self.directory / name
        if not path.is_file():
            return None
        if path.stat().st_size != size:
            raise ValueError(f'invalid transport size: {name}')
        data = path.read_bytes()
        if len(data) != size or (expected is not None and data != expected):
            raise ValueError(f'invalid transport payload: {name}')
        return data

    def _settle(self):
        h = self.probe
        if self.settle_native is not None:
            if not self.settle_native():
                self._acknowledge_command()
                self.close('native_execution_boundary')
                return False
        # The original commit observer pauses before its following instruction.
        # Continue without an invented host pop: the modeled slot remains full.
        if h.reason and h.reason['kind'] == 'host_result_emitted':
            pc = h.resume_pc if h.resume_pc is not None else h.cpu.reg_read(h.m.UC_MIPS_REG_PC) + 4
            h.reason = None
            execution = h.replay(pc, timeout_seconds=self.execution_timeout)
            self.report['continuations'].append(execution)
        if not h.reason or h.reason['kind'] != 'wait_for_interrupt':
            self._acknowledge_command()
            self.close('native_execution_boundary')
            return False
        if not 0 <= len(h.host_results) - h.host_result_acked_count <= 1:
            raise ValueError('native execution exceeded the one-slot transport model')
        return True

    def _publish_results(self):
        h = self.probe
        for index in range(self.published, len(h.host_results)):
            result = h.host_results[index]
            data = bytes.fromhex(result['raw_memory_hex'])
            if len(data) != 64 or index != h.host_result_acked_count:
                raise ValueError('native result is not the current single unconsumed packet')
            publish(self.directory / f'native-result-{index + 1:08d}.bin', data)
            self.published += 1
            self.report['results'].append(dict(sequence=index + 1,
                sha256=hashlib.sha256(data).hexdigest(), payload_hex=data.hex(),
                native_commit_pc=hex(result['pc'])))

    def _acknowledge_command(self):
        if self.pending_command is None or not self.probe.command_consumed:
            return False
        row = self.pending_command
        publish(self.directory / f"native-command-{row['sequence']:08d}.ack", b'\x01')
        row['native_consumed'] = True
        row['consumption_observed_at'] = deepcopy(self.probe.reason)
        self.pending_command = None
        return True

    def poll(self):
        """Handle available acknowledgements/commands; never wait for files here."""
        if self.closed:
            return False
        # Host supervisor control, separate from camera MMIO or protocol data.
        # Preserve pending packets and native CPU state for the final report.
        if self._read('native-stop-request.bin', 1, b'\x01') is not None:
            self.close('supervisor_stop_requested')
            return True
        h = self.probe
        changed = False
        if not self.started:
            config = h.registers.get(0x5c0040a4)
            if config != 0x04000000:
                raise ValueError('unsupported native HCM interrupt configuration')
            publish(self.directory / 'native-result-enable.bin', config.to_bytes(4, 'big'))
            self.started = changed = True
            if not self._settle():
                return True
            self._publish_results()
        ordinal = h.host_result_acked_count + 1
        ack = self._read(f'native-result-{ordinal:08d}.ack', 1, b'\x01')
        if ack is not None:
            if ordinal > self.published:
                raise ValueError('host acknowledged a result that was never published')
            self.report['pops'].append(h.receive_host_result_pop(
                ready_irq_fixture=self.ready_irq_fixture, timeout_seconds=self.execution_timeout))
            changed = True
            settled = self._settle()
            self._acknowledge_command()
            if not settled:
                return True
            self._publish_results()
        if self.pending_command is not None:
            before = getattr(h,'instructions',0)
            settled = self._settle()
            changed = self._acknowledge_command() or changed
            changed = getattr(h,'instructions',0) != before or changed
            if not settled:
                return True
            self._publish_results()
        if self.credit:
            ordinal = self.commands + 1
            payload = self._read(f'native-command-{ordinal:08d}.bin', 64)
            if payload is not None:
                self.credit = False
                execution = h.receive_host_command(payload, timeout_seconds=self.execution_timeout)
                self.commands += 1
                row = dict(sequence=ordinal,payload_hex=payload.hex(),
                    sha256=hashlib.sha256(payload).hexdigest(),execution=execution,native_consumed=False)
                self.report['commands'].append(row)
                self.pending_command = row
                changed = True
                self._acknowledge_command()
                settled = self._settle()
                self._acknowledge_command()
                if not settled:
                    return True
                self._publish_results()
        if (self.pending_command is None and self.commands == self.command_limit and
                h.host_result_acked_count == len(h.host_results)):
            self.report['completed'] = True
            self.close('command_bound_and_published_results_consumed')
            return True
        if self.pending_command is None and self.commands < self.command_limit and not self.credit:
            publish(self.directory / f'native-command-{self.commands + 1:08d}.ready', b'\x01')
            self.credit = True
            changed = True
        return changed

    def close(self, reason):
        if self.closed:
            return
        self.closed = True
        self.credit = False
        publish(self.directory / 'native-peer-stopped.bin', b'\x01')
        self.report.update(stop_reason=reason, native_reason=deepcopy(self.probe.reason),
            command_count=self.commands, published_result_count=self.published,
            acknowledged_result_count=self.probe.host_result_acked_count,
            consumed_command_count=sum(bool(c.get('native_consumed')) for c in self.report['commands']),
            pending_command_sequence=self.pending_command['sequence'] if self.pending_command else None)

    def run(self, inactivity_timeout):
        deadline = time.monotonic() + inactivity_timeout
        try:
            while not self.closed:
                if self.poll():
                    deadline = time.monotonic() + inactivity_timeout
                if not self.closed and time.monotonic() >= deadline:
                    self.close('transport_inactivity_timeout')
                if not self.closed:
                    time.sleep(0.01)
        except Exception as error:
            self.report['error'] = f'{type(error).__name__}: {error}'
            self.close('transport_error')
        return self.report
