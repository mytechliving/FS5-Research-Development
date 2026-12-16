"""Native QEMU/shared-mmap byte coherence; synthetic data, no encoding claim."""
import ctypes
import os
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import test_beaune
from beaune_shared_ddr import SharedBeauneDdr


@unittest.skipUnless(os.name=='posix' and os.environ.get('FS5_QEMU'), 'requires native QEMU')
class SharedDdrTests(unittest.TestCase):
    def setUp(self):
        self.t=test_beaune.BeauneTransportTests('test_uploaded_bytes_release_and_idle_mailbox')
        self.t.shared_ddr=True
        self.addCleanup(self.t.doCleanups)
        self.t.setUp()
        self.t.map_bars()

    def seed(self):
        ipl=bytes.fromhex('01020304')
        descriptor=struct.pack('<9I',0x94000000,0,0x04000000,0,0x80000000,0,0x20000000,0,0)
        self.t.write(0x7fc00000,int.from_bytes(ipl,'little'))
        for i in range(9):self.t.write(0x7fc05fd0+4*i,int.from_bytes(descriptor[4*i:4*i+4],'little'))
        return ipl,descriptor

    def test_bidirectional_shared_bytes_and_ipl_window(self):
        ipl,descriptor=self.seed()
        backing=SharedBeauneDdr(self.t.path/'shared-ddr.bin',ipl,descriptor)
        try:
            for offset,value in ((0x100,0x12345678),(0x7fffffc,0x89abcdef),(0xffffffc,0x31f084a5)):
                self.t.write(0x60000000+offset,value)
                self.assertEqual(bytes(backing.local[offset:offset+4]),struct.pack('<I',value))
                swapped=value^0xffffffff
                ctypes.memmove(ctypes.addressof(backing.local)+offset,struct.pack('<I',swapped),4)
                self.assertEqual(self.t.read(0x60000000+offset),swapped)
            ctypes.memmove(ctypes.addressof(backing.ipl)+0x100,b'IPLT',4)
            self.assertEqual(self.t.read(0x7fc00100),int.from_bytes(b'IPLT','little'))
        finally:
            del backing.local,backing.ipl
            backing.mapping.close();backing.file.close()

    def test_mismatched_upload_is_rejected_without_changing_shared_bytes(self):
        ipl,descriptor=self.seed()
        with self.assertRaisesRegex(ValueError,'differ'):
            SharedBeauneDdr(self.t.path/'shared-ddr.bin',b'bad!',descriptor)
        self.assertEqual(self.t.read(0x7fc00000),int.from_bytes(ipl,'little'))

    def test_reset_cannot_launch_a_second_owner_of_shared_ddr(self):
        self.seed();self.t.write(0x40002000,0)
        self.assertTrue((self.t.path/'boot.json').is_file())
        self.t.reset_machine()
        self.t.write(0x40002000,0)
        self.assertFalse((self.t.path/'boot-00000002'/'boot.json').exists())


if __name__=='__main__':unittest.main()
