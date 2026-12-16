"""Native SRC packet delivery and opt-in identity byte model in QEMU.

No guest CPU executes here. Captured programs define packet/stride fixtures;
byte preservation and completion timing are model contracts, not ASIC proof.
"""
import hashlib
import json
import os
from pathlib import Path
import struct
import unittest
from unittest import mock

import test_input
from test_aif_identity import AifIdentityTests

ROOT=Path(__file__).resolve().parents[2]
PIG,CORE,COMMAND,AIF,DMA=0xf30a0000,0xf30a2000,0xf30a9000,0xf30a1000,0xf0103000


@unittest.skipUnless(os.name=='posix' and test_input.QEMU,'requires FS5_QEMU in Linux/WSL')
@unittest.skipUnless((ROOT/'Analysis').is_dir(), 'requires local native SRC traces')
class SrcStreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        AifIdentityTests.setUpClass()
        cls.fixtures={}
        for key,trial,proof in [
            ('hd','sdf-qemu-hd-identity-20261205-v27','sdf-hd-native-stripe-layout-20261205-v27.json'),
            ('uhd','sdf-qemu-uhd-stripe-boundary-20261205-v28','sdf-uhd-native-stripe-layout-20261205-v28.json')]:
            p=ROOT/'Analysis'/trial
            receipt=json.loads((p/'result.json').read_bytes())
            verified=json.loads((ROOT/'Analysis'/proof).read_bytes())
            raw=(p/'osal-trace.jsonl').read_bytes()
            assert verified['passed'] and hashlib.sha256(raw).hexdigest()==verified['trace_sha256']==receipt['osal_trace']['sha256']
            rows=[json.loads(line) for line in raw.splitlines()]
            event=next(r for r in rows if r.get('site')=='sdf_direct_program' and r['kind']=='hit')
            stores=[(int(r['physical'],16),int(r['value'],16)) for r in rows
                    if r['kind']=='rc_cpu_store' and r['after_hit_sequence']>=event['sequence']]
            program=bytes.fromhex(event['program_hex'])
            assert hashlib.sha256(program).hexdigest()==verified['program_sha256']
            assert stores[-1]==(AIF+0x200,0x2001)
            cls.fixtures[key]=(receipt,program,int(event['program_address'],16),stores,verified)

    def setUp(self):
        self.aif=AifIdentityTests('runTest')
        self.addCleanup(self.aif.doCleanups)
        original=test_input.run.build_command
        def command(*args,**kwargs):
            return original(*args,**kwargs)+[
                '-global','cxd90014-mdma.linked-descriptors=on',
                '-global','cxd90014-mdma.paced-requests=on',
                '-global','fs5-src-stream.enabled=on',
                '-global','fs5-src-stream.identity-executor=on']
        with mock.patch.object(test_input.run,'build_command',side_effect=command):
            self.aif.setUp()
        self.q,self.write,self.read=self.aif.q,self.aif.write,self.aif.read
        self.path='/machine/src-stream'
        self.delay_ns=1000*self.aif.dev.execute('qom-get',dict(path=self.aif.path,property='delay-us'))

    def prop(self,name):
        return self.aif.dev.execute('qom-get',dict(path=self.path,property=name))

    def load(self,at,data):
        for n in range(0,len(data),65536):
            b=data[n:n+65536];self.q(f'write {at+n:#x} {len(b):#x} 0x{b.hex()}')

    def advance(self,ns=20_000_000):
        # Timer callbacks schedule their successor from the current clock.
        # Advance in bounded quanta so a single large jump cannot postpone
        # every newly scheduled AIF completion beyond the observation point.
        for offset in range(0,ns,100_000):self.q(f'clock_step {min(100_000,ns-offset)}')

    def prepare(self,key='hd',changes=None):
        self.receipt,program,self.program_at,self.stores,self.proof=self.fixtures[key]
        program=bytearray(program)
        for off,value in (changes or {}).items():struct.pack_into('<I',program,off,value)
        self.program=bytes(program);self.load(self.program_at,program)
        self.source,self.dest=[next(x for x in self.receipt['buffer_fixture'] if x['name']==n) for n in ('input','output')]
        self.src,self.dst=int(self.source['physical'],16),int(self.dest['physical'],16)
        self.payload=hashlib.shake_256(b'FS5 identity byte-coordinate fixture').digest(self.source['size'])
        self.load(self.src-64,b'\x3c'*64+self.payload+b'\xc3'*64)
        self.load(self.dst-64,b'\x5a'*64+b'\xa5'*self.dest['size']+b'\x96'*64)
        # Native first CPU strip skips its own two MDMA descriptors. Start
        # the remaining chain at descriptor2, exactly as program+87F8=2.
        self.assertEqual(struct.unpack_from('<I',program,0x87f8)[0],2)
        for off,val in zip((0x160,0x164,0x168,0x16c),struct.unpack_from('<4I',program,32)):
            self.write(DMA+off,val)
        self.write(DMA+0x170,0x0100c801)

    def start(self,changes=None):
        self.aif.enable()
        for at,value in self.stores:self.write(at,(changes or {}).get(at,value))

    def check_whole(self):
        footprint=self.proof['output_bytes']
        self.assertEqual(self.aif.memory(self.src-64,self.source['size']+128),b'\x3c'*64+self.payload+b'\xc3'*64)
        expected=b'\x5a'*64+self.payload[:footprint]+b'\xa5'*(self.dest['size']-footprint)+b'\x96'*64
        self.assertEqual(self.aif.memory(self.dst-64,self.dest['size']+128),expected)

    def test_native_hd_strips_complete_only_after_final_copy(self):
        self.prepare();self.start();self.q(f'clock_step {self.delay_ns}')
        self.assertEqual(self.aif.prop('jobs'),1)
        self.assertEqual(self.read(AIF),0)
        self.assertEqual(self.prop('consumed-count'),1)
        first=self.proof['strips'][0]['output']['line_bytes']
        self.assertEqual(self.aif.memory(self.dst,3840),self.payload[:first]+b'\xa5'*(3840-first))
        self.advance()
        self.assertEqual(self.aif.prop('jobs'),2)
        self.assertEqual(self.aif.prop('bytes'),4147200)
        self.assertEqual(self.read(AIF),0x11)
        self.assertEqual(self.prop('command-count'),1)
        self.assertEqual(self.prop('request-count'),9)
        self.assertEqual(self.prop('consumed-count'),2)
        self.assertEqual(self.prop('waiting-for-consumer'),0)
        self.assertEqual(self.prop('fault'),0);self.assertEqual(self.aif.prop('fault'),0)
        self.assertEqual(self.read(DMA+0x170)&1,0)
        self.check_whole()

    def test_native_uhd_four_strips_preserve_entire_surface_and_guards(self):
        self.prepare('uhd');self.start();self.advance()
        self.assertEqual(self.aif.prop('jobs'),4)
        self.assertEqual(self.aif.prop('bytes'),16588800)
        self.assertEqual(self.read(AIF),0x11)
        self.assertEqual(self.prop('command-count'),3)
        self.assertEqual(self.prop('request-count'),27)
        self.assertEqual(self.prop('consumed-count'),4)
        self.assertEqual(self.prop('fault'),0);self.assertEqual(self.aif.prop('fault'),0)
        self.assertEqual(self.read(DMA+0x170)&1,0);self.check_whole()

    def test_unsupported_second_packet_never_reports_frame_complete(self):
        self.prepare(changes={0x1a80+120+29*4:2});self.start();self.advance()
        self.assertEqual(self.prop('fault'),3)
        self.assertEqual(self.prop('command-count'),0)
        self.assertEqual(self.aif.prop('jobs'),1)
        self.assertEqual(self.read(AIF),0)
        self.assertEqual(self.aif.memory(self.dst+1920,1920),b'\xa5'*1920)

    def test_second_strip_transform_rejection_keeps_frame_pending(self):
        self.prepare(changes={0x1a80+120+15*4:1});self.start();self.advance()
        self.assertEqual(self.aif.prop('fault'),2)
        self.assertEqual(self.aif.prop('jobs'),1)
        self.assertEqual(self.prop('waiting-for-consumer'),1)
        self.assertEqual(self.read(AIF),0)
        self.assertEqual(self.aif.memory(self.dst+1920,1920),b'\xa5'*1920)

    def test_halt_defers_next_strip_without_frame_completion(self):
        self.prepare();self.write(DMA+0x170,0x0104c801);self.start()
        self.advance(self.delay_ns+1_000_000)
        self.assertEqual(self.aif.prop('jobs'),1);self.assertEqual(self.read(AIF),0)
        self.assertEqual(self.prop('request-count'),0)
        self.write(DMA+0x170,0x0100c801);self.advance()
        self.assertEqual(self.aif.prop('jobs'),2);self.assertEqual(self.read(AIF),0x11)
        self.check_whole()

    def test_abort_discards_pending_command_requests(self):
        self.prepare();self.write(DMA+0x170,0x0104c801);self.start();self.advance(self.delay_ns+1_000_000)
        self.write(DMA+0x170,0);self.write(PIG,0x303);self.q('clock_step 1000000')
        self.assertEqual(self.prop('remaining-requests'),0)
        self.assertEqual(self.prop('request-count'),0)
        self.assertEqual(self.aif.prop('jobs'),1);self.assertEqual(self.read(AIF),0)

    def test_reset_disables_identity_and_clears_transport(self):
        self.prepare();self.write(DMA+0x170,0x0104c801);self.start();self.advance(self.delay_ns+1_000_000)
        self.aif.dev.execute('system_reset');self.q('clock_step 1000000')
        for name in ('remaining-requests','request-count','command-count','consumed-count','fault'):
            self.assertEqual(self.prop(name),0)
        self.assertFalse(self.aif.prop('enabled'));self.assertEqual(self.read(AIF),0)

    def test_packet_without_consumed_strip_is_rejected(self):
        self.write(COMMAND,0);self.q('clock_step 1000000')
        self.assertEqual(self.prop('fault'),2);self.assertEqual(self.prop('command-count'),0)
        self.assertEqual(self.read(AIF),0)


if __name__=='__main__':unittest.main()
