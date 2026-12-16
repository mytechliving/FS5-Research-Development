"""Observation rejects incomplete data and never sends a command for invalid ranges."""
import importlib.util
import io
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('fs5_observer',
    Path(__file__).resolve().parents[1] / 'tools/observe_fs5_emulator.py')
observer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(observer)


class Channel:
    def __init__(self, reply):
        self.reply = io.BytesIO(reply)
        self.sent = []

    def write(self, data):
        self.sent.append(data)

    def readline(self, size):
        return self.reply.readline(size)

    def flush(self):
        pass


class ObservationTests(unittest.TestCase):
    def client(self, reply):
        obj = object.__new__(observer.Observer)
        obj.stream = Channel(reply)
        return obj

    def test_raw_byte_order_is_preserved(self):
        client = self.client(b'OK 0x12345678\n')
        self.assertEqual(client.read(0x83e18a88, 4), bytes.fromhex('12345678'))
        self.assertEqual(client.stream.sent, [b'read 0x83e18a88 0x4\n'])

    def test_invalid_range_sends_nothing(self):
        for address, size in [(0x7fffffff, 4), (0xbfffffff, 2),
                              (0x80000000, 0), (0x80000000, 65537),
                              (0xf2910050, 4), (0x60000000, 4),
                              (0xf3402104, 4), (0xf3c3015f, 2)]:
            with self.subTest(address=address, size=size):
                client = self.client(b'OK 0x00000000\n')
                with self.assertRaises(ValueError):
                    client.read(address, size)
                self.assertEqual(client.stream.sent, [])

    def test_truncation_is_not_a_valid_snapshot(self):
        client = self.client(b'OK 0x1234\n')
        with self.assertRaisesRegex(RuntimeError, 'short'):
            client.read(0x80000000, 4)

    def test_error_or_disconnect_is_not_zero_memory(self):
        for reply in (b'', b'FAIL Unknown command\n', b'OK\n'):
            with self.subTest(reply=reply):
                with self.assertRaises(RuntimeError):
                    self.client(reply).read(0x80000000, 4)


if __name__ == '__main__':
    unittest.main()
