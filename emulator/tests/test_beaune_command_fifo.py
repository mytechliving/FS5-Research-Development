"""Native QEMU FIFO capacity/ownership tests; qtest authors the packets."""
import os
import time
import unittest
import test_beaune


@unittest.skipUnless(os.name == 'posix' and test_beaune.QEMU, 'requires FS5_QEMU in Linux/WSL')
class BeauneCommandFifoTests(unittest.TestCase):
    def setUp(self):
        self.device = test_beaune.BeauneTransportTests('test_uploaded_bytes_release_and_idle_mailbox')
        self.device.command_fifo_slots = 10
        self.addCleanup(self.device.doCleanups)
        self.device.setUp()
        self.device.publish_test_boot()
        self.path = self.device.path
        (self.path/'native-command-00000001.ready').write_bytes(b'\x01')
        self.wait_free(10)

    def wait_free(self, count):
        deadline = time.monotonic() + 3
        while self.device.read(0x40004000) != count and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.device.read(0x40004000), count)

    def push(self, ordinal):
        data = bytes((ordinal + i) & 255 for i in range(64))
        for i in range(16):
            self.device.write(0x40005000 + i*4, int.from_bytes(data[i*4:i*4+4], 'little'))
        self.device.write(0x40004004, 1)
        return data

    def fill(self):
        data = []
        for n in range(1, 11):
            data.append(self.push(n))
            self.assertEqual(self.device.read(0x40004000), 10-n)
        return data

    def test_ten_packets_are_immutable_and_eleventh_cannot_overwrite(self):
        data = self.fill()
        self.device.write(0x40004000, 0xffffffff)
        self.push(11)
        time.sleep(0.03)
        self.assertEqual(self.device.read(0x40004000), 0)
        self.assertFalse((self.path/'native-command-00000011.bin').exists())
        for n, payload in enumerate(data, 1):
            self.assertEqual((self.path/f'native-command-{n:08d}.bin').read_bytes(), payload)

    def test_only_ordered_native_pop_receipts_free_slots(self):
        self.fill()
        (self.path/'native-command-00000001.ack').write_bytes(b'\x01')
        self.wait_free(1)
        data = self.push(11)
        self.assertEqual((self.path/'native-command-00000011.bin').read_bytes(), data)
        self.assertEqual(self.device.read(0x40004000), 0)
        (self.path/'native-command-00000003.ack').write_bytes(b'\x01')
        time.sleep(0.04)
        self.assertEqual(self.device.read(0x40004000), 0)
        (self.path/'native-command-00000002.ack').write_bytes(b'\x01')
        self.wait_free(2)
        time.sleep(0.04)
        self.assertEqual(self.device.read(0x40004000), 2)
        self.assertFalse((self.path/'native-command-00000002.ready').exists())

    def test_invalid_receipt_withdraws_admission(self):
        data = self.push(1)
        (self.path/'native-command-00000001.ack').write_bytes(b'\x02')
        self.wait_free(0)
        self.push(2)
        self.assertFalse((self.path/'native-command-00000002.bin').exists())
        self.assertEqual((self.path/'native-command-00000001.bin').read_bytes(), data)

    def test_reset_does_not_reuse_fifo_credits_or_consumption(self):
        self.fill()
        (self.path/'native-command-00000001.ack').write_bytes(b'\x01')
        self.wait_free(1)
        self.device.reset_machine()
        self.device.write(0x40002000, 0)
        self.wait_free(0)
        generation = self.path/'boot-00000002'
        (generation/'native-command-00000001.ready').write_bytes(b'\x01')
        self.wait_free(10)
        data = self.push(21)
        self.assertEqual((generation/'native-command-00000001.bin').read_bytes(), data)
        time.sleep(0.04)
        self.assertEqual(self.device.read(0x40004000), 9)


if __name__ == '__main__':
    unittest.main()
