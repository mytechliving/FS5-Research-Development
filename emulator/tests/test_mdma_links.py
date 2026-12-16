"""Native QEMU tests of opt-in linked DMA delivery; no guest CPU executes."""
import os
import struct
import unittest
from unittest import mock
import test_input

BASE = 0xf0103000
SOURCE, DEST, LIST = 0x81000000, 0x81001000, 0x81002000
WORD = 0x0e489001


@unittest.skipUnless(os.name == 'posix' and test_input.QEMU, 'requires FS5_QEMU in Linux/WSL')
class MdmaLinkTests(unittest.TestCase):
    def setUp(self):
        self.dev = test_input.NativeInputTests('runTest')
        self.addCleanup(self.dev.doCleanups)
        original = test_input.run.build_command
        def command(*args, **kwargs):
            # Production sessions deliberately exit on reset. This isolated
            # model fixture needs a reset that leaves qtest connected.
            cmd = [v for v in original(*args, **kwargs) if v != '-no-reboot']
            return cmd + ['-global', 'cxd90014-mdma.linked-descriptors=on']
        with mock.patch.object(test_input.run, 'build_command', side_effect=command):
            self.dev.setUp()
        self.write(SOURCE, 0x11223344)
        self.write(SOURCE+4, 0x55667788)
        self.write(DEST, 0xdeadbeef)
        self.write(DEST+4, 0xcafebabe)

    def q(self, command):return self.dev.qtest_command(command)
    def write(self, at, value):self.q(f'writel {at:#x} {value:#x}')
    def read(self, at):return self.q(f'readl {at:#x}')
    def descriptor(self, at, source, dest, link=0, ctrl=WORD):
        raw=struct.pack('<4I', source, dest, link, ctrl)
        self.q(f'write {at:#x} 0x10 0x{raw.hex()}')
    def start(self, link=LIST, ctrl=WORD):
        for offset,value in zip((0x100,0x104,0x108,0x10c),(SOURCE,DEST,link,ctrl)):
            self.write(BASE+offset,value)
        self.write(BASE+0x110,1)
    def step(self):self.q('clock_step 10000')

    def test_finite_chain_defers_payload_and_honors_terminal_interrupt(self):
        self.descriptor(LIST,SOURCE+4,DEST+4,ctrl=WORD | 0x80000000)
        self.start()
        self.assertEqual(self.read(DEST),0x11223344)
        self.assertEqual(self.read(DEST+4),0xcafebabe)
        self.assertEqual(self.read(BASE),0)
        self.write(SOURCE+4,0xaabbccdd)
        self.step()
        self.assertEqual(self.read(DEST+4),0xaabbccdd)
        self.assertEqual(self.read(BASE+0x110)&1,0)
        self.assertEqual(self.read(BASE)&1,1)
        self.write(BASE+8,1)
        self.assertEqual(self.read(BASE)&1,0)

    def test_cyclic_chain_yields_and_can_be_stopped(self):
        self.descriptor(LIST,SOURCE+4,DEST+4,LIST)
        self.start();self.step()
        self.assertEqual(self.read(DEST+4),0x55667788)
        self.assertEqual(self.read(BASE+0x110)&1,1)
        self.write(BASE+0x110,0)
        self.write(SOURCE+4,0xabcdef01)
        self.step()
        self.assertEqual(self.read(DEST+4),0x55667788)
        self.assertEqual(self.read(BASE+0x110)&1,0)

    def test_halt_preserves_next_descriptor_until_resume(self):
        self.descriptor(LIST,SOURCE+4,DEST+4)
        self.start()
        self.write(BASE+0x110,0x40001)
        self.step()
        self.assertEqual(self.read(DEST+4),0xcafebabe)
        self.write(BASE+0x110,1)
        self.step()
        self.assertEqual(self.read(DEST+4),0x55667788)

    def test_unsupported_width_stops_and_reports_error(self):
        self.descriptor(LIST,SOURCE+4,DEST+4)
        self.start(ctrl=(WORD & ~(7<<18)) | (3<<18))
        self.step()
        self.assertEqual(self.read(DEST),0xdeadbeef)
        self.assertEqual(self.read(DEST+4),0xcafebabe)
        self.assertEqual(self.read(BASE+0xc)&1,1)
        self.assertEqual(self.read(BASE+0x110)&1,0)
        self.write(BASE+0x10,1)
        self.assertEqual(self.read(BASE+0xc)&1,0)

    def test_nonincrementing_source_repeats_word(self):
        self.descriptor(LIST,SOURCE+4,DEST+8)
        self.start(ctrl=((WORD & ~(1<<26)) & ~0xfff) | 2)
        self.step()
        self.assertEqual(self.read(DEST),0x11223344)
        self.assertEqual(self.read(DEST+4),0x11223344)
        self.assertEqual(self.read(DEST+8),0x55667788)

    def test_reset_cancels_pending_descriptor(self):
        self.descriptor(LIST,SOURCE+4,DEST+4)
        self.start()
        self.dev.execute('system_reset')
        self.step()
        self.assertEqual(self.read(BASE+0x110),0)
        self.assertEqual(self.read(DEST+4),0xcafebabe)


if __name__ == '__main__':unittest.main()
