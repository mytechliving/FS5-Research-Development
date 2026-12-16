"""Native QEMU routing checks for the explicitly enabled AVIF timing experiment.

No guest code executes in these tests. Full application behavior is a separate
trial; fixed model V pulses do not establish physical SYSV phase semantics.
"""
import os
import unittest
from unittest import mock
import test_input


SYSV = 0xf3402000
IRQ99_INPUT = 99 - 32


@unittest.skipUnless(os.name == 'posix' and test_input.QEMU, 'requires FS5_QEMU in Linux/WSL')
class AvifIrqProbeTests(unittest.TestCase):
    def start(self, enabled):
        self.device = test_input.NativeInputTests('runTest')
        self.addCleanup(self.device.doCleanups)
        original = test_input.run.build_command
        def command(*args, **kwargs):
            result = original(*args, **kwargs)
            if enabled:
                result += ['-global', 'cxd90014-vph.fs5-avif-irq99-probe=on']
            return result
        with mock.patch.object(test_input.run, 'build_command', side_effect=command):
            self.device.setUp()
        self.levels = {}
        self.rises = {}
        # qtest accesses are nonsecure, so Group0 pending registers are RAZ.
        # Observe the actual board wire entering MPCore instead. This tests
        # routing without changing the guest's interrupt/security setup.
        children = self.device.execute('qom-list', {'path': '/machine/unattached'})
        mpcore = next(child['name'] for child in children
                      if child['type'] == 'child<a9mpcore_priv>')
        self.q('irq_intercept_in /machine/unattached/' + mpcore)
        # No guest executes under qtest: verify the emitted boot-stub literal
        # separately, then check its application in the full firmware trial.
        # Physical FS5 ICFGR6 d5557ff5 establishes these four trigger bits.
        self.assertEqual(self.read(0x8002505c), 0x28a0)

    def q(self, command):
        self.device.qtest.write(command.encode() + b'\n')
        while True:
            response = self.device.qtest.readline().decode().strip()
            words = response.split()
            self.assertTrue(words, 'QEMU closed the private qtest connection')
            if words[0] == 'IRQ':
                self.assertEqual(len(words), 3, response)
                self.assertIn(words[1], ('raise', 'lower'), response)
                pin = int(words[2], 0)
                level = words[1] == 'raise'
                if level and not self.levels.get(pin, False):
                    self.rises[pin] = self.rises.get(pin, 0) + 1
                self.levels[pin] = level
                continue
            self.assertEqual(words[0], 'OK', response)
            self.assertLessEqual(len(words), 2, response)
            return int(words[1], 0) if len(words) == 2 else None

    def write(self, at, value):
        self.q(f'writel {at:#x} {value:#x}')

    def read(self, at):
        return self.q(f'readl {at:#x}')

    def step_v(self):
        self.q('clock_step 33367000')

    def test_default_does_not_create_irq99(self):
        self.start(False)
        self.write(SYSV+0x4c, 1)
        self.write(SYSV+0x50, 1)
        self.step_v()
        self.assertGreater(self.read(SYSV+0x98), 0)
        self.assertEqual(self.rises.get(IRQ99_INPUT, 0), 0)

    def test_explicit_probe_waits_for_both_native_initialization_writes(self):
        self.start(True)
        self.step_v()
        self.assertEqual(self.rises.get(IRQ99_INPUT, 0), 0)
        self.write(SYSV+0x4c, 1)
        self.step_v()
        self.assertEqual(self.rises.get(IRQ99_INPUT, 0), 0)
        self.write(SYSV+0x50, 1)
        self.step_v()
        self.assertEqual(self.rises.get(IRQ99_INPUT, 0), 1)

    def test_clearing_probe_gate_prevents_further_irq99_edges(self):
        self.start(True)
        self.write(SYSV+0x4c, 1)
        self.write(SYSV+0x50, 1)
        self.step_v()
        self.assertEqual(self.rises.get(IRQ99_INPUT, 0), 1)
        self.write(SYSV+0x50, 0)
        self.assertFalse(self.levels[IRQ99_INPUT])
        self.step_v()
        self.assertEqual(self.rises.get(IRQ99_INPUT, 0), 1)
        self.assertFalse(self.levels[IRQ99_INPUT])


if __name__ == '__main__':
    unittest.main()
