"""RC command transport in native QEMU; no pixels or guest instructions.

The command-consumed input is driven explicitly here. It is not a camera
interrupt or a substitute for the missing pixel executor.
"""
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock

import test_input
from test_mdma_pacing import MdmaPacingTests

PIG, RC, COMMAND, DMA = 0xf3880000, 0xf3886000, 0xf388b000, 0xf0103000
ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(os.name == 'posix' and test_input.QEMU, 'requires FS5_QEMU in Linux/WSL')
@unittest.skipUnless((ROOT/'Analysis/direct-resize-native-program-rebuild-20261204-v4').is_dir(), 'requires local native RC traces')
class RcStreamTests(unittest.TestCase):
    def setUp(self, dense_copy=False):
        self.dma = MdmaPacingTests('runTest')
        self.addCleanup(self.dma.doCleanups)
        original = test_input.run.build_command
        def command(*args, **kwargs):
            options = ['-global', 'fs5-rc-stream.enabled=on']
            if dense_copy:
                options += ['-global', 'fs5-rc-stream.dense-copy=on']
            return original(*args, **kwargs) + options
        with mock.patch.object(test_input.run, 'build_command', side_effect=command):
            self.dma.setUp()
        self.dev = self.dma.dev
        self.q, self.write, self.read = self.dma.q, self.dma.write, self.dma.read
        self.path = '/machine/rc-stream'

    def prop(self, name):
        return self.dev.execute('qom-get', dict(path=self.path, property=name))

    def load(self, at, data):
        for start in range(0, len(data), 4096):
            part = data[start:start+4096]
            self.q(f'write {at+start:#x} {len(part):#x} 0x{part.hex()}')

    def read_command(self, lane=0):
        command = COMMAND + lane * 0x100000
        return b''.join(struct.pack('<I', self.read(command + offset))
                        for offset in range(0, 112, 4))

    def step(self):
        self.q('clock_step 1000000')

    def consume(self):
        self.q(f'set_irq_in {self.path} command-consumed 0 0')
        self.q(f'set_irq_in {self.path} command-consumed 0 1')

    def seed(self, budget=44):
        self.write(PIG+0x40, 2)
        self.write(PIG+0x44, budget)
        self.write(RC+4, 1 << 19)

    def prepare(self, terminal=True):
        report = json.loads((ROOT/'Analysis/direct-resize-native-program-rebuild-20261204-v4/result.json').read_bytes())
        self.assertTrue(report['passed'])
        name = 'terminal' if terminal else 'linked'
        self.program = (ROOT/f'Analysis/direct-resize-native-program-rebuild-20261204-v4/{name}.bin').read_bytes()
        self.assertEqual(hashlib.sha256(self.program).hexdigest(), next(r['sha256'] for r in report['cases'] if r['label']==name))
        self.base = 0x8a1c8980
        self.load(self.base, self.program)
        self.load(0x84033c80,(ROOT/'Analysis/emulator-resize-dispatch-trial-20261204/dma-snapshot/descriptor_constant.bin').read_bytes())
        for offset,value in zip((0x100,0x104,0x108,0x10c),struct.unpack_from('<4I',self.program)):
            self.write(DMA+offset,value)

    def enable_dma(self):
        self.write(DMA+0x110,0x0100c801)

    def assert_no_image_completion(self):
        self.assertEqual(self.read(0xf3881000),0)
        self.assertEqual(self.read(0xf3881008),0)
        self.assertEqual(self.read(0xa6c00000),0)
        self.assertEqual(self.read(RC+8),0)

    def test_native_thirty_windows_wait_for_consumer(self):
        self.prepare();self.seed();self.enable_dma()
        total = 0
        for index in range(30):
            self.step();total += 44 if index==0 else 12
            self.assertEqual(self.prop('fault'),0)
            self.assertEqual(self.prop('command-count'),index+1)
            self.assertEqual(self.prop('waiting-for-consumer'),1)
            self.assertEqual(self.prop('request-count'),total)
            self.assertEqual(self.read_command(),self.program[0x1a80+index*112:0x1a80+(index+1)*112])
            before = self.read_command()
            self.step()
            self.assertEqual(self.read_command(),before)
            self.assertEqual(self.prop('request-count'),total)
            self.assert_no_image_completion()
            self.consume()
        self.step()
        self.assertEqual(self.prop('command-count'),30)
        self.assertEqual(self.prop('consumed-count'),30)
        self.assertEqual(self.prop('request-count'),392)
        self.assertEqual(self.prop('waiting-for-consumer'),0)
        self.assertEqual(self.prop('fault'),0)
        self.assertEqual(self.read(DMA+0x110)&1,0)
        self.assertEqual(self.read(PIG+0x44),0)
        self.assert_no_image_completion()

    def test_seed_before_dma_enable_grants_no_credits(self):
        self.prepare();self.seed();self.step()
        self.assertEqual(self.prop('request-count'),0)
        self.assertEqual(self.prop('command-count'),0)
        self.enable_dma();self.step()
        self.assertEqual(self.prop('request-count'),44)
        self.assertEqual(self.prop('command-count'),1)

    def test_both_uhd_lanes_receive_native_packets_independently(self):
        trial = ROOT / 'Analysis/yc-uhd-downstream-construction-chain-20261205'
        receipt = json.loads((trial / 'result.json').read_bytes())
        cases = [row for row in receipt['cases'] if row['label'] == 'native'][:4]
        self.assertEqual([row['index'] for row in cases], [0, 1, 2, 3])
        programs = []
        for case in cases:
            program = (trial / case['output_file']).read_bytes()
            self.assertEqual(hashlib.sha256(program).hexdigest(), case['program_sha256'])
            programs.append(program)
        self.assert_both_uhd_lanes_cycle(programs)

    def test_both_dense_uhd_lanes_cycle_live_programs(self):
        self.assert_both_uhd_lanes_cycle(self.live_dense_programs())

    def live_dense_programs(self):
        trial = ROOT / 'Analysis/yc-dense-rc-qfhd-boot-20261207'
        audit = json.loads((trial.parent / 'yc-dense-rc-qfhd-boot-packet-audit-20261207.json').read_bytes())
        trace = (trial / 'camcore-trace.jsonl').read_bytes()
        self.assertEqual(hashlib.sha256(trace).hexdigest(), audit['trace_sha256'])
        programs = []
        for line in trace.splitlines():
            event = json.loads(line)
            if event.get('site') != 'rc_cyclic_dispatch' or not event.get('rc_program_hex'):
                continue
            program = bytes.fromhex(event['rc_program_hex'])
            self.assertEqual(struct.unpack_from('<I', program, 0x1A80 + 0x08)[0], 136)
            self.assertEqual(struct.unpack_from('<I', program, 0x1A80 + 0x0C)[0], 7544)
            programs.append(program)
            if len(programs) == 4:
                break
        self.assertEqual(len(programs), 4)
        return programs

    def start_both_uhd_lanes(self, programs):
        constant = ROOT / 'Analysis/emulator-resize-dispatch-trial-20261204/dma-snapshot/descriptor_constant.bin'
        self.load(0x84033c80, constant.read_bytes())
        for program in programs:
            descriptor = struct.unpack_from('<4I', program)
            base = descriptor[2] - 16
            self.load(base, program)

        for lane, program in enumerate(programs[:2]):
            descriptor = struct.unpack_from('<4I', program)
            dma_bank = DMA + 0x100 + lane * 0x40
            pig = PIG + lane * 0x100000
            for index, word in enumerate(descriptor):
                self.write(dma_bank + index * 4, word)
            self.write(pig + 0x40, 2)
            self.write(pig + 0x44, struct.unpack_from('<I', program, 0x87F4)[0])
            self.write(pig + 0x6004, 1 << 19)
            self.write(dma_bank + 0x10, 0x0100c801)

    def assert_both_uhd_lanes_cycle(self, programs):
        self.start_both_uhd_lanes(programs)
        self.step()
        for lane, program in enumerate(programs[:2]):
            self.path = '/machine/rc-stream1' if lane else '/machine/rc-stream'
            self.assertEqual(self.read_command(lane), program[0x1A80:0x1AF0])
            self.assertEqual(self.prop('fault'), 0)
            self.assertEqual(self.prop('waiting-for-consumer'), 1)
            self.assertEqual(self.prop('request-count'), 44)
        self.consume()
        self.step()
        self.assertEqual(self.prop('command-count'), 2)
        self.assertEqual(self.prop('consumed-count'), 1)
        self.path = '/machine/rc-stream'
        self.assertEqual(self.prop('command-count'), 1)
        self.assertEqual(self.prop('consumed-count'), 0)
        self.consume()
        self.step()

        # The original UHD lists are linked in pairs on each lane. Follow each
        # pair back to its initial packet using the unmodified links.
        for index in range(1, 62):
            half, slot = divmod(index, 31)
            packet_offset = 0x1A80 + 112 * slot
            for lane in range(2):
                self.path = '/machine/rc-stream1' if lane else '/machine/rc-stream'
                program = programs[half * 2 + lane]
                self.assertEqual(self.read_command(lane), program[packet_offset:packet_offset + 112],
                                 f'RC{lane}, packet {index}')
                self.assertEqual(self.prop('fault'), 0)
                self.assertEqual(self.prop('command-count'), index + 1)
                self.assertEqual(self.prop('waiting-for-consumer'), 1)
                self.consume()
            self.step()

        for lane in range(2):
            self.path = '/machine/rc-stream1' if lane else '/machine/rc-stream'
            self.assertEqual(self.prop('fault'), 0)
            self.assertEqual(self.prop('consumed-count'), 62)
            self.assertEqual(self.prop('command-count'), 63)
            self.assertEqual(self.prop('waiting-for-consumer'), 1)
            self.assertEqual(self.read_command(lane), programs[lane][0x1A80:0x1AF0])

    def test_halt_pauses_requests_without_losing_window(self):
        self.prepare();self.seed();self.enable_dma()
        self.q('clock_step 8000')
        self.write(DMA+0x110,0x0104c801)
        before=self.prop('request-count');self.step()
        self.assertGreater(before,0);self.assertLess(before,44)
        self.assertEqual(self.prop('request-count'),before)
        self.enable_dma();self.step()
        self.assertEqual(self.prop('command-count'),1)
        self.assertEqual(self.prop('request-count'),44)
        self.assertEqual(self.prop('fault'),0)

    def test_native_abort_discards_partial_window(self):
        self.prepare();self.seed();self.enable_dma()
        self.q('clock_step 8000')
        self.write(DMA+0x110,0)
        # Native FUN_43B9EACC's r1=0 path writes the captured abort mask to
        # the register at base+4. Offset zero is a different register.
        self.write(PIG,0x202)
        self.assertGreater(self.prop('remaining-requests'),0)
        self.write(PIG+4,0x202)
        before=self.prop('request-count');self.step()
        self.assertEqual(self.prop('request-count'),before)
        self.assertEqual(self.prop('waiting-for-consumer'),0)
        self.assertEqual(self.prop('remaining-requests'),0)
        self.prepare();self.seed();self.enable_dma();self.step()
        self.assertEqual(self.prop('request-count'),before+44)
        self.assertEqual(self.prop('command-count'),1)
        self.assertEqual(self.prop('fault'),0)

    def test_reset_cancels_pending_receiver_and_requests(self):
        self.prepare();self.seed();self.enable_dma();self.step()
        self.assertEqual(self.prop('waiting-for-consumer'),1)
        self.dev.execute('system_reset');self.step();self.consume();self.step()
        for name in ('request-count','command-count','consumed-count','waiting-for-consumer','fault'):
            self.assertEqual(self.prop(name),0)

    def test_out_of_order_packet_stops_without_completion(self):
        self.seed();self.write(COMMAND+4,123);self.step()
        self.assertEqual(self.prop('fault'),2)
        self.assertEqual(self.prop('command-count'),0)
        self.assert_no_image_completion()

    def test_unknown_command_word_stops_without_completion(self):
        self.prepare()
        self.write(self.base+0x1a80+0x54,1)
        self.seed();self.enable_dma();self.step()
        self.assertEqual(self.prop('fault'),3)
        self.assertEqual(self.prop('command-count'),0)
        self.assert_no_image_completion()

    def test_held_consumer_input_does_not_drain_next_command(self):
        self.prepare();self.seed();self.enable_dma();self.step()
        self.consume();self.step()
        self.assertEqual(self.prop('command-count'),2)
        self.q(f'set_irq_in {self.path} command-consumed 0 1')
        self.step()
        self.assertEqual(self.prop('command-count'),2)
        self.assertEqual(self.prop('waiting-for-consumer'),1)

    def test_linked_program_renews_preamble_budget_at_buffer_boundary(self):
        self.prepare(terminal=False)
        terminal=bytearray((ROOT/'Analysis/direct-resize-native-program-rebuild-20261204-v4/terminal.bin').read_bytes())
        next_base=0x8a1d2180;delta=next_base-self.base
        # Explicit fixture relocation of the already verified terminal list.
        # Pixel addresses and payloads are unchanged; this tests transport
        # across the native linked-buffer boundary, not compiler allocation.
        at=0
        for _ in range(122):
            source,destination,link,control=struct.unpack_from('<4I',terminal,at)
            following=(link&~3)-self.base if link else None
            if self.base<=source<self.base+len(terminal):source+=delta
            if self.base<=link<self.base+len(terminal):link+=delta
            struct.pack_into('<4I',terminal,at,source,destination,link,control)
            if following is None:break
            at=following
        self.load(next_base,terminal)
        self.seed();self.enable_dma()
        total=0
        for index in range(60):
            self.step();total+=44 if index%30==0 else 12
            program=self.program if index<30 else terminal
            start=0x1a80+(index%30)*112
            self.assertEqual(self.read_command(),program[start:start+112])
            self.assertEqual(self.prop('command-count'),index+1)
            self.assertEqual(self.prop('request-count'),total)
            self.assertEqual(self.prop('fault'),0)
            self.consume()
        self.step()
        self.assertEqual(self.prop('request-count'),784)
        self.assertEqual(self.prop('consumed-count'),60)
        self.assertEqual(self.prop('waiting-for-consumer'),0)
        self.assertEqual(self.read(DMA+0x110)&1,0)
        self.assert_no_image_completion()


@unittest.skipUnless(os.name == 'posix' and test_input.QEMU, 'requires FS5_QEMU in Linux/WSL')
class RcStreamDisabledTests(unittest.TestCase):
    def test_default_preserves_register_bank_and_generates_no_requests(self):
        fixture=MdmaPacingTests('runTest');self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.write(PIG+0x40,2);fixture.write(PIG+0x44,44)
        fixture.write(RC+4,1<<19);fixture.write(COMMAND,0x12345678)
        fixture.step()
        self.assertEqual(fixture.read(COMMAND),0x12345678)
        for name,value in [('enabled',False),('request-count',0),('command-count',0)]:
            self.assertEqual(fixture.dev.execute('qom-get',dict(path='/machine/rc-stream',property=name)),value)


@unittest.skipUnless(os.name == 'posix' and test_input.QEMU, 'requires FS5_QEMU in Linux/WSL')
@unittest.skipUnless((ROOT/'Analysis/yc-dense-rc-qfhd-boot-packet-audit-20261207.json').is_file(), 'requires local dense RC captures')
class DenseRcCopyTests(unittest.TestCase):
    def setUp(self):
        self.rc = RcStreamTests('runTest')
        self.addCleanup(self.rc.doCleanups)
        self.rc.setUp(dense_copy=True)
        self.programs = self.rc.live_dense_programs()

    def drain(self, slot, output):
        for prop, value in [('selected-slot', slot), ('fixture-drain', str(output))]:
            self.rc.dev.execute('qom-set', dict(path='/machine/iib', property=prop, value=value))
        data = output.read_bytes()
        self.assertEqual(data[:8], b'FS5IIB1\0')
        return struct.unpack_from('<4I2Q', data, 8), data[40:]

    def test_copies_full_lanes_and_waits_for_iib_capacity(self):
        marked_rows = (0, 17, 1024, 2159)
        source_rows = []
        for frame in range(2):
            source = 0x80000000 + struct.unpack_from('<I', self.programs[2 * frame], 0x1A84)[0]
            rows = {}
            for row in marked_rows:
                rows[row] = bytes((x * 13 + (x >> 4) + row + 37 * frame) & 255 for x in range(7680))
                self.rc.load(source + row * 7680, rows[row])
            source_rows.append(rows)
        self.rc.start_both_uhd_lanes(self.programs)
        self.rc.q('clock_step 10000000')
        for path in ('/machine/rc-stream', '/machine/rc-stream1'):
            self.rc.path = path
            self.assertEqual(self.rc.prop('fault'), 0)
            self.assertEqual(self.rc.prop('copied-frames'), 1)
            self.assertEqual(self.rc.prop('command-count'), 62)
            self.assertEqual(self.rc.prop('consumed-count'), 61)
        with tempfile.TemporaryDirectory() as directory:
            for frame, rows in enumerate(source_rows):
                for lane, slot in enumerate((2, 3)):
                    header, payload = self.drain(slot, Path(directory) / f'frame{frame}-lane{lane}')
                    self.assertEqual(header, (slot, 3968, 2160, 0, frame + 1, 8570880))
                    expected = bytearray(8570880)
                    for row in marked_rows:
                        start = lane * 3712
                        expected[row * 3968:(row + 1) * 3968] = rows[row][start:start + 3968]
                    self.assertEqual(hashlib.sha256(payload).digest(), hashlib.sha256(expected).digest())
                self.rc.q('clock_step 10000000')
        for lane in range(2):
            self.rc.write(PIG + lane * 0x100000 + 4, 0x202)
        self.rc.q('clock_step 10000000')
        for path in ('/machine/rc-stream', '/machine/rc-stream1'):
            self.rc.path = path
            self.assertEqual(self.rc.prop('waiting-for-consumer'), 0)
            self.assertEqual(self.rc.prop('fault'), 0)

    def test_rejects_unverified_packet_without_publishing(self):
        broken = bytearray(self.programs[0])
        struct.pack_into('<I', broken, 0x1A80 + 112 + 0x34, 0x1001)
        self.rc.start_both_uhd_lanes([broken, *self.programs[1:]])
        self.rc.step()
        self.assertEqual(self.rc.prop('fault'), 6)
        self.assertEqual(self.rc.prop('consumed-count'), 1)
        self.assertEqual(self.rc.prop('copied-frames'), 0)

    def test_rejects_output_selector_change_mid_frame(self):
        broken = bytearray(self.programs[1])
        control = 0x1A80 + 112 + 0x14
        before, = struct.unpack_from('<I', broken, control)
        struct.pack_into('<I', broken, control, (before & ~0xF0000) | 0x50000)
        self.rc.start_both_uhd_lanes([self.programs[0], broken, *self.programs[2:]])
        self.rc.step()
        self.rc.path = '/machine/rc-stream1'
        self.assertEqual(self.rc.prop('fault'), 6)
        self.assertEqual(self.rc.prop('consumed-count'), 1)
        self.assertEqual(self.rc.prop('copied-frames'), 0)

    def test_linked_preamble_waits_for_next_descriptor(self):
        # Match the first-dispatch capture: the successor's preamble is
        # resident while the descriptor it links to is still zero.
        seeds = [p[:16] + bytes(len(p) - 16) for p in self.programs[2:]]
        self.rc.start_both_uhd_lanes([*self.programs[:2], *seeds])
        self.rc.q('clock_step 10000000')
        for lane in range(2):
            self.rc.path = '/machine/rc-stream1' if lane else '/machine/rc-stream'
            self.assertEqual(self.rc.prop('fault'), 0)
            self.assertEqual(self.rc.prop('copied-frames'), 1)
            self.assertEqual(self.rc.prop('request-count'), 404)
            self.assertEqual(self.rc.prop('waiting-for-link'), 1)
        for program in self.programs[2:]:
            base = struct.unpack_from('<I', program, 8)[0] - 16
            self.rc.load(base + 16, program[16:])
        self.rc.q('clock_step 10000000')
        for lane in range(2):
            self.rc.path = '/machine/rc-stream1' if lane else '/machine/rc-stream'
            self.assertEqual(self.rc.prop('fault'), 0)
            self.assertEqual(self.rc.prop('waiting-for-link'), 0)
            self.assertEqual(self.rc.prop('command-count'), 62)
            self.assertEqual(self.rc.prop('consumed-count'), 61)


if __name__=='__main__':unittest.main()
