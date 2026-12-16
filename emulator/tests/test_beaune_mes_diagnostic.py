import struct
import unittest
import test_beaune_mes_port as control
from beaune_mes_diagnostic import MesDiagnosticResultPort
from beaune_mes_port import MesPortError


class MesDiagnosticTests(unittest.TestCase):
    def queued(self):
        port = MesDiagnosticResultPort()
        control.MesTransportTests().submit_native_first_job(port)
        return port

    def test_no_implicit_result_and_no_orphan_result(self):
        port = MesDiagnosticResultPort()
        self.assertEqual(port.read(0x5C00E284), 0)
        with self.assertRaises(MesPortError):
            port.supply_authored_result(bytes(68), 'negative orphan test')
        port = self.queued()
        with self.assertRaises(MesPortError):
            port.supply_authored_result(bytes(64), 'wrong length')
        self.assertEqual(port.read(0x5C00E284), 0)

    def test_native_order_preserves_all_words_and_releases_only_at_pop(self):
        port = self.queued()
        control.MesTransportTests().submit_native_first_job(port)
        words = tuple(0xA5000000 + i for i in range(17))
        payload = struct.pack('>17I', *words)
        port.supply_authored_result(payload, 'tagged-word diagnostic')
        self.assertEqual(port.read(0x5C00E280), 0)
        self.assertEqual(port.read(0x5C00E284), 1)
        self.assertEqual(tuple(port.read(a) for a in port.RESULT_ADDRESSES), words)
        self.assertEqual(len(port.pending), 2)
        self.assertEqual(port.read(0x5C00E2FC), 0)
        self.assertEqual(port.read(0x5C00E280), 1)
        self.assertEqual(port.read(0x5C00E284), 0)
        self.assertEqual(port.consumed_results[0]['payload_hex'], payload.hex())
        self.assertFalse(port.report()['processing_implemented'])

    def test_bad_read_or_early_pop_does_not_consume(self):
        port = self.queued()
        port.supply_authored_result(bytes(68), 'read-order negative control')
        for address in (0x5C00E28C, 0x5C00E2FC):
            with self.assertRaises(MesPortError):
                port.read(address)
        self.assertEqual(len(port.pending), 1)
        self.assertEqual(port.result_reads, [])

    def test_second_result_cannot_overwrite_unread_first(self):
        port = self.queued()
        port.supply_authored_result(bytes(68), 'first')
        with self.assertRaises(MesPortError):
            port.supply_authored_result(b'\xFF' * 68, 'second')
        self.assertEqual(port.authored_result['label'], 'first')


if __name__ == '__main__':
    unittest.main()
