"""Explicit request-input tests; no RC completion or guest instructions."""
import os
import re
import unittest
from unittest import mock
import test_input
from test_mdma_links import MdmaLinkTests, BASE, SOURCE, DEST, LIST, WORD


@unittest.skipUnless(os.name == 'posix' and test_input.QEMU, 'requires FS5_QEMU in Linux/WSL')
class MdmaPacingTests(unittest.TestCase):
    q = MdmaLinkTests.q
    write = MdmaLinkTests.write
    read = MdmaLinkTests.read
    descriptor = MdmaLinkTests.descriptor
    step = MdmaLinkTests.step

    def setUp(self):
        original = test_input.run.build_command
        def command(*args, **kwargs):
            return original(*args, **kwargs) + ['-global', 'cxd90014-mdma.paced-requests=on']
        with mock.patch.object(test_input.run, 'build_command', side_effect=command):
            MdmaLinkTests.setUp(self)
        entries = self.dev.execute('qom-list', {'path': '/machine/unattached'})
        names = [v['name'] for v in entries if v['type'] == 'child<cxd90014-mdma>']
        self.assertEqual(len(names), 2)
        # Board creates unit0/F0102000 followed by unit1/F0103000.
        names.sort(key=lambda s: int(re.search(r'\d+', s).group()))
        self.path = '/machine/unattached/' + names[1]

    def request(self, count=1, ch=0):
        for _ in range(count):
            self.q(f'set_irq_in {self.path} burst-request {ch} 0')
            self.q(f'set_irq_in {self.path} burst-request {ch} 1')

    def start(self, link=LIST, ctrl=WORD, config=0x0100c801):
        for offset, value in zip((0x100, 0x104, 0x108, 0x10c), (SOURCE, DEST, link, ctrl)):
            self.write(BASE+offset, value)
        self.write(BASE+0x110, config)

    def test_no_request_and_held_pin_do_not_run_ahead(self):
        self.descriptor(LIST, SOURCE+4, DEST+4, ctrl=WORD | 0x80000000)
        self.start(); self.step()
        self.assertEqual(self.read(DEST), 0xdeadbeef)
        self.assertEqual(self.read(BASE+0x1c), 1)
        self.request(); self.step()
        self.assertEqual(self.read(DEST), 0x11223344)
        self.assertEqual(self.read(DEST+4), 0xcafebabe)
        self.q(f'set_irq_in {self.path} burst-request 0 1')
        self.step()
        self.assertEqual(self.read(DEST+4), 0xcafebabe)
        self.request(); self.step()
        self.assertEqual(self.read(DEST+4), 0x55667788)
        self.assertEqual(self.read(BASE+0x1c), 0)
        self.assertEqual(self.read(BASE), 1)

    def test_four_word_burst_stops_inside_descriptor(self):
        for i in range(9): self.write(SOURCE+4*i, 0x11000000+i)
        self.start(link=0, ctrl=(WORD & ~0xfff) | 9 | 0x80000000)
        self.request(); self.step()
        self.assertEqual(self.read(BASE+0x10c) & 0xfff, 5)
        self.assertEqual(self.read(BASE+0x100), SOURCE+16)
        self.assertEqual(self.read(DEST+12), 0x11000003)
        self.assertEqual(self.read(DEST+16), 0)
        self.assertEqual(self.read(BASE), 0)
        self.request(2); self.step()
        self.assertEqual(self.read(DEST+32), 0x11000008)
        self.assertEqual(self.read(BASE+0x110) & 1, 0)
        self.assertEqual(self.read(BASE), 1)

    def test_halt_retains_request_and_stop_discards_it(self):
        self.descriptor(LIST, SOURCE+4, DEST+4)
        self.start(); self.write(BASE+0x110, 0x0104c801)
        self.request(2); self.step()
        self.assertEqual(self.read(DEST), 0xdeadbeef)
        self.write(BASE+0x110, 0x0100c801); self.step()
        self.assertEqual(self.read(DEST+4), 0x55667788)
        self.start(); self.request(2)
        self.write(BASE+0x110, 0)
        self.write(DEST, 0xdeadbeef)
        self.start(); self.step()
        self.assertEqual(self.read(DEST), 0xdeadbeef)

    def test_reset_discards_pending_requests(self):
        self.descriptor(LIST, SOURCE+4, DEST+4)
        self.start(); self.request(2)
        self.dev.execute('system_reset')
        self.start(); self.step()
        self.assertEqual(self.read(DEST), 0xdeadbeef)

    def test_disabled_stop_discards_prestart_requests(self):
        # Request edges may precede channel setup. An explicit stop while
        # disabled must cancel them before a later unrelated transaction.
        self.request(2)
        self.write(BASE+0x110, 0)
        self.start(link=0); self.step()
        self.assertEqual(self.read(DEST), 0xdeadbeef)
        self.request(); self.step()
        self.assertEqual(self.read(DEST), 0x11223344)

    def test_other_channel_request_does_not_release_this_channel(self):
        self.descriptor(LIST, SOURCE+4, DEST+4)
        self.start(); self.request(2, ch=1); self.step()
        self.assertEqual(self.read(DEST), 0xdeadbeef)
        self.request(); self.step()
        self.assertEqual(self.read(DEST), 0x11223344)
        self.assertEqual(self.read(DEST+4), 0xcafebabe)

    def test_memory_to_memory_flow_does_not_need_request(self):
        self.descriptor(LIST, SOURCE+4, DEST+4)
        self.start(config=1); self.step()
        self.assertEqual(self.read(DEST), 0x11223344)
        self.assertEqual(self.read(DEST+4), 0x55667788)


if __name__ == '__main__': unittest.main()
