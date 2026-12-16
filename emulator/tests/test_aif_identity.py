"""Experimental SRC identity model driven by original firmware register stores.

These test byte conservation and completion ordering, not ASIC calibration.
"""
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest import mock

import test_input

ROOT=Path(__file__).resolve().parents[2]
BASE=0xf30a1000
SOURCE,DEST,SIZE=0xa6c00000,0xa7000000,32768


@unittest.skipUnless(os.name=='posix' and test_input.QEMU,'requires FS5_QEMU in Linux/WSL')
@unittest.skipUnless((ROOT/'Analysis/sdf-qemu-uncompressed-20261205-v24').is_dir(), 'requires local native AIF trace')
class AifIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        trial=ROOT/'Analysis/sdf-qemu-uncompressed-20261205-v24'
        report=json.loads((trial/'result.json').read_bytes())
        raw=(trial/'osal-trace.jsonl').read_bytes()
        assert report['passed'] and hashlib.sha256(raw).hexdigest()==report['osal_trace']['sha256']
        rows=[json.loads(line) for line in raw.splitlines()]
        start=next(r['sequence'] for r in rows if r.get('site')=='sdf_debug_exec' and r['kind']=='hit')
        cls.stores=[]
        for r in rows:
            if r['kind']!='rc_cpu_store' or r['after_hit_sequence']<start:continue
            at=int(r['physical'],16);value=int(r['value'],16)
            cls.stores.append((at,value))
            if at==BASE+0x200 and value==0x2001:break
        assert cls.stores[-1]==(BASE+0x200,0x2001) and len(cls.stores)==66

    def setUp(self):
        self.dev=test_input.NativeInputTests('runTest')
        self.addCleanup(self.dev.doCleanups)
        original=test_input.run.build_command
        def command(*args,**kwargs):
            return [v for v in original(*args,**kwargs) if v!='-no-reboot']
        with mock.patch.object(test_input.run,'build_command',side_effect=command):
            self.dev.setUp()
        names=self.dev.execute('qom-list',dict(path='/machine/unattached'))
        paths=['/machine/unattached/'+v['name'] for v in names if v['type']=='child<cxd90014-aif>']
        self.path=next(p for p in paths if self.dev.execute('qom-get',dict(path=p,property='base'))==BASE)
        self.payload=hashlib.shake_256(b'FS5 identity byte-coordinate fixture').digest(SIZE)
        self.load(SOURCE-64,b'\x3c'*64+self.payload+b'\xc3'*64)
        self.load(DEST-64,b'\x5a'*64+b'\xa5'*SIZE+b'\x96'*64)

    def q(self,command):return self.dev.qtest_command(command)
    def write(self,at,value):self.q(f'writel {at:#x} {value:#x}')
    def read(self,at):return self.q(f'readl {at:#x}')
    def step(self):self.q('clock_step 10000000')
    def prop(self,name):return self.dev.execute('qom-get',dict(path=self.path,property='fs5-identity-'+name))
    def enable(self):self.dev.execute('qom-set',dict(path=self.path,property='fs5-identity-enabled',value=True))

    def load(self,at,data):
        for i in range(0,len(data),4096):
            b=data[i:i+4096];self.q(f'write {at+i:#x} {len(b):#x} 0x{b.hex()}')

    def memory(self,at,size):
        self.dev.qtest.write(f'read {at:#x} {size:#x}\n'.encode())
        def exact(length):
            chunks=[]
            while length:
                chunk=self.dev.qtest.read(min(length,131072))
                self.assertTrue(chunk,'QEMU closed during memory readback')
                chunks.append(chunk);length-=len(chunk)
            return b''.join(chunks)
        # SocketIO is unbuffered. readline() would perform one syscall for
        # each character of a full-HD/UHD hexadecimal response.
        self.assertEqual(exact(5),b'OK 0x')
        payload=exact(size*2)
        self.assertEqual(exact(1),b'\n')
        return bytes.fromhex(payload.decode())

    def program(self,changes=None,skip_input=False):
        changes=changes or {}
        for at,value in self.stores:
            if skip_input and at==BASE+0x200 and value&1:continue
            self.write(at,changes.get(at,value))
        for at,value in changes.items():
            if at not in dict(self.stores):self.write(at,value)

    def check_guards(self):
        self.assertEqual(self.memory(SOURCE-64,SIZE+128),b'\x3c'*64+self.payload+b'\xc3'*64)
        self.assertEqual(self.memory(DEST-64,64),b'\x5a'*64)
        self.assertEqual(self.memory(DEST+SIZE,64),b'\x96'*64)

    def assert_rejected(self,fault):
        self.assertEqual(self.prop('fault'),fault)
        self.assertEqual(self.prop('jobs'),0)
        self.assertEqual(self.prop('bytes'),0)
        self.assertEqual(self.read(BASE),0)
        self.assertEqual(self.memory(DEST,SIZE),b'\xa5'*SIZE)
        self.check_guards()

    def test_native_sequence_copies_before_single_completion(self):
        self.enable();self.program()
        self.assertEqual(self.read(BASE),0)
        self.assertEqual(self.memory(DEST,SIZE),b'\xa5'*SIZE)
        self.step()
        self.assertEqual(self.memory(DEST,SIZE),self.payload)
        self.assertEqual(self.read(BASE),0x11)
        self.assertEqual(self.read(BASE+0x200),0x2000)
        self.assertEqual(self.read(BASE+0x280),0)
        self.assertEqual(self.prop('jobs'),1);self.assertEqual(self.prop('bytes'),SIZE)
        self.assertEqual(self.prop('fault'),0);self.check_guards()
        self.step();self.assertEqual(self.prop('jobs'),1)

    def test_default_off_preserves_old_empty_completion(self):
        self.assertFalse(self.prop('enabled'));self.program();self.step()
        self.assertEqual(self.read(BASE),0x11)
        self.assertEqual(self.memory(DEST,SIZE),b'\xa5'*SIZE)
        self.assertEqual(self.prop('jobs'),0);self.check_guards()

    def test_output_waits_for_input_channel(self):
        self.enable();self.program(skip_input=True);self.step();self.assert_rejected(0)
        self.write(BASE+0x200,0x2001);self.step()
        self.assertEqual(self.memory(DEST,SIZE),self.payload)
        self.assertEqual(self.prop('jobs'),1);self.check_guards()

    def test_abort_discards_pending_copy(self):
        self.enable();self.program();self.write(BASE+0x200,0x2000);self.write(BASE+0x280,0)
        self.step();self.assert_rejected(0)

    def test_reset_disables_model_and_cancels_timer(self):
        self.enable();self.program();self.dev.execute('system_reset');self.step()
        self.assertFalse(self.prop('enabled'));self.assert_rejected(0)

    def test_unsupported_operations_and_ranges_never_complete(self):
        cases=[('formatter',0xf30ad024,0,2),('scale',0xf30a2018,0x800,2),
               ('phase',0xf30a2020,1,2),('engine-start',0xf30a2000,0,2),
               ('output-width',BASE+0x2a4,256,1),('row-gap',BASE+0x228,4,1),
               ('outer-loop',BASE+0x230,1,1),('source-range',BASE+0x220,0xfffffff0,3),
               ('destination-range',BASE+0x2a0,0x40000000,3),
               ('overlap',BASE+0x2a0,SOURCE-0x80000000+16,3)]
        for name,at,value,fault in cases:
            with self.subTest(name=name):
                self.dev.execute('system_reset');self.enable();self.program({at:value});self.step()
                self.assert_rejected(fault)


if __name__=='__main__':unittest.main()
