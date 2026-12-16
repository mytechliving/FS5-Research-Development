import sys
from pathlib import Path
import struct
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from beaune_mes_port import MesCommandPort,MesPortError


class MesTransportTests(unittest.TestCase):
    def submit_native_first_job(self,port):
        # Captured original 800F4890 argument, first 60 bytes. No pixels/results.
        raw=bytes.fromhex('000001880000441e010087f0431d0100007575c0007575c000000000'
            '00000000007793c0a05fa14f80000ff000000003000000000000000000000000')
        addresses=[0x5c00e280,0x5c00e284,0x5c00e288,0x5c00e28c,0x5c00e290,
            0x5c00e298,0x5c00e294,0x5c00e29c,0x5c00e2a0,0x5c00e2a4,
            0x5c00e2a8,0x5c00e2ac,0x5c00e2b0,0x5c00e2b4,0x5c00e2b8]
        for address,value in zip(addresses,struct.unpack('>15I',raw)):
            port.write(address,value)
        port.write(0x5c00e2fc,0)
        return raw

    def test_native_command_is_retained_without_a_result(self):
        port=MesCommandPort()
        raw=self.submit_native_first_job(port)
        self.assertEqual(port.pending[0]['structure_hex'],raw.hex())
        self.assertEqual(port.read(0x5c00e280),1) # written command was 0x188
        self.assertEqual(port.read(0x5c00e284),0) # written parameter was 0x441e
        with self.assertRaises(MesPortError):port.read(0x5c00e288)
        with self.assertRaises(MesPortError):port.read(0x5c00e2fc)

    def test_outstanding_commands_apply_backpressure(self):
        port=MesCommandPort()
        self.submit_native_first_job(port)
        self.submit_native_first_job(port)
        self.assertEqual(port.read(0x5c00e280),0)
        with self.assertRaises(MesPortError):port.write(0x5c00e280,0)
        self.assertEqual(len(port.pending),2)

    def test_commit_cannot_reuse_stale_command_words(self):
        port=MesCommandPort()
        self.submit_native_first_job(port)
        port.write(0x5c00e280,0x189)
        with self.assertRaises(MesPortError):port.write(0x5c00e2fc,0)
        self.assertEqual(len(port.pending),1)

    def test_unmodeled_writes_are_explicit(self):
        port=MesCommandPort()
        for address,value in ((0x5c00e2c0,0),(0x5c00e2fc,1),(0x5c00e280,1<<32)):
            with self.assertRaises(MesPortError):port.write(address,value)


if __name__=='__main__':unittest.main()
