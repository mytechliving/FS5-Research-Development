"""Opaque full-size UHD VFX fixture transport, not Sony pixel validation.

No guest instructions execute. Inputs exercise all 1024 values of a 10-bit
test pattern in 16-bit words; this does not identify native Sony packing.
"""
import hashlib, json, os, struct, unittest
from pathlib import Path
from unittest import mock
import test_input
import test_avif_irq99_probe as irq_test

LINE, ROWS, FORMAT = 3968, 2160, 0x01110111
SIZE = LINE * ROWS
PATTERN = b''.join(struct.pack('<H', i) for i in range(1024))
PAYLOAD = (PATTERN * ((SIZE + len(PATTERN)-1)//len(PATTERN)))[:SIZE]

@unittest.skipUnless(os.name=='posix' and test_input.QEMU, 'requires FS5_QEMU in Linux/WSL')
class VfxIibTests(unittest.TestCase):
    q=irq_test.AvifIrqProbeTests.q
    write=irq_test.AvifIrqProbeTests.write
    read=irq_test.AvifIrqProbeTests.read

    def setUp(self):
        self.start_machine(False)

    def start_machine(self, enabled, alternate=False):
        self.device=test_input.NativeInputTests('runTest')
        self.addCleanup(self.device.doCleanups)
        original=test_input.run.build_command
        def command(*args,**kwargs):
            result=[v for v in original(*args,**kwargs) if v!='-no-reboot']
            if enabled:result[result.index('-M')+1]+=',vfx-iib=on'
            if alternate:result.extend(('-global', 'cxd90014-aif.fs5-spica-alternate=on'))
            return result
        with mock.patch.object(test_input.run,'build_command',side_effect=command):
            self.device.setUp()
        self.levels={};self.rises={};self.count=0
        self.tmp=Path(self.device.directory.name)
        self.aifs={}
        for child in self.device.execute('qom-list',{'path':'/machine/unattached'}):
            if child['type']=='child<cxd90014-aif>':
                path='/machine/unattached/'+child['name']
                self.aifs[self.get(path,'base')]=path

    def get(self,path,prop):
        return self.device.execute('qom-get',dict(path=path,property=prop))

    def set(self,path,prop,value):
        return self.device.execute('qom-set',dict(path=path,property=prop,value=value))

    def slots(self):return json.loads(self.get('/machine/iib','slots'))

    def fixture(self,slot,sequence=1,payload=PAYLOAD,**kwargs):
        self.count+=1;path=self.tmp/f'fixture-{self.count}.bin'
        header=struct.pack('<8sIIIIQQ',b'FS5IIB1\0',slot,
            kwargs.get('line',LINE),kwargs.get('rows',ROWS),kwargs.get('format',FORMAT),sequence,len(payload))
        path.write_bytes(header+payload)
        self.set('/machine/iib','fixture-load',str(path))

    def drain(self,slot):
        self.count+=1;path=self.tmp/f'out-{self.count}.bin'
        self.set('/machine/iib','selected-slot',slot)
        self.set('/machine/iib','fixture-drain',str(path))
        data=path.read_bytes()
        return struct.unpack('<8sIIIIQQ',data[:40]),data[40:]

    def configure(self,lane=0,enabled=True,width=1984,rows=ROWS,slots=None):
        base=0xf3800000+lane*0x100000;src=3+3*lane
        if enabled:self.set(self.aifs[base],'fs5-vfx-iib-enabled',True)
        for off,value in {0x1080:FORMAT,0x1100:0x10000009,0x1118:0,
                          0x2008:0,0x2018:0,0x2024:1,0x2028:width,
                          0x202c:rows,0x2030:0,0x2034:0}.items():
            self.write(base+off,value)
        for ch,selector in zip((0,3), slots or (src,src+1)):
            at=base+0x200+ch*0x80
            self.write(at,selector<<16|0x802)
            self.write(at+0x20,0x60000000);self.write(at+0x24,width*2)
            self.write(at+0x2c,rows-1)
        self.write(base+8,0xf000)
        return base

    def start(self,base,channels=(0,3)):
        for ch in channels:
            at=base+0x200+ch*0x80;self.write(at,self.read(at)|1)

    def step(self):self.q('clock_step 10000000')

    def test_default_does_not_move_fixture(self):
        b=self.configure(enabled=False);self.fixture(3);self.start(b);self.step()
        self.assertEqual(self.slots()[3]['bytes'],SIZE)
        self.assertEqual(self.slots()[4]['bytes'],0)
        self.assertEqual(self.get('/machine/iib','transfers'),0)

    def test_both_lanes_preserve_every_byte_and_frame_identity(self):
        for lane in range(2):
            b=self.configure(lane);src=3+lane*3;self.fixture(src,sequence=100+lane)
            self.start(b);self.step()
            self.assertEqual(self.read(b)&0xffff,0x1001)
            self.assertEqual(self.slots()[src]['bytes'],0)
            header,data=self.drain(src+1)
            self.assertEqual(header,(b'FS5IIB1\0',src+1,LINE,ROWS,FORMAT,100+lane,SIZE))
            self.assertEqual(data,PAYLOAD)
            self.assertEqual(self.get(self.aifs[b],'fs5-vfx-iib-jobs'),1)
            self.write(b,0xffff);self.assertEqual(self.read(b),0)
        self.assertEqual(self.get('/machine/iib','resident-bytes'),0)

    def test_alternate_spica_routes_preserve_opaque_payload_and_sequence(self):
        self.start_machine(True, alternate=True)
        for lane, (source, destination) in enumerate(((4, 6), (5, 7))):
            base = self.configure(lane, enabled=False, slots=(source, destination))
            self.start(base)
            self.step()
            self.assertEqual(self.slots()[destination]['bytes'], 0)
            self.fixture(source, sequence=21 + lane, format=0)
            self.step()
            header, data = self.drain(destination)
            self.assertEqual(header, (b'FS5IIB1\0', destination, LINE, ROWS, 0, 21 + lane, SIZE))
            self.assertTrue(data == PAYLOAD)

    def test_missing_input_waits_then_arrival_completes_without_restart(self):
        b=self.configure();self.start(b);self.step()
        self.assertEqual(self.read(b),0);self.assertEqual(self.read(b+0x204)>>31,1)
        self.fixture(3);self.step()
        self.assertEqual(self.read(b),0x1001);self.assertEqual(self.drain(4)[1],PAYLOAD)

    def test_observed_hd_field_then_uhd_frame_preserve_payload_and_sequence(self):
        b=self.configure(width=1920,rows=540);payload=PAYLOAD[:3840*540]
        self.fixture(3,sequence=51,payload=payload,line=3840,rows=540)
        self.start(b);self.step()
        self.assertEqual(self.get(self.aifs[b],'fs5-vfx-iib-fault'),0)
        header,data=self.drain(4);self.assertEqual(data,payload)
        self.assertEqual(header[2:6],(3840,540,FORMAT,51))
        self.write(b,0xffff);self.configure()
        self.fixture(3,sequence=52);self.start(b);self.step()
        header,data=self.drain(4);self.assertEqual(data,PAYLOAD)
        self.assertEqual(header[2:6],(LINE,ROWS,FORMAT,52))
        self.assertEqual(self.get(self.aifs[b],'fs5-vfx-iib-jobs'),2)

    def test_native_hd_register_sequence_transports_the_observed_field(self):
        from Tools.audit_vfx_first_fault import load_contract
        contract=load_contract();b=0xf3800000
        self.set(self.aifs[b],'fs5-vfx-iib-enabled',True)
        payload=PAYLOAD[:contract['frame_bytes']]
        self.fixture(3,sequence=contract['scope_sequence'],payload=payload,line=3840,rows=540)
        for e in contract['writes']:self.write(int(e['address'],0),int(e['value'],0))
        self.step();self.assertEqual(self.read(b),0x1001)
        header,data=self.drain(4);self.assertEqual(data,payload)
        self.assertEqual(header[2:6],(3840,540,FORMAT,contract['scope_sequence']))
        output=os.environ.get('FS5_VFX_NATIVE_RECEIPT')
        if output:
            with Path(output).with_name('native-hd-register-transfer.json').open('x') as file:
                json.dump(dict(kind='native-hd-vfx-register-sequence-fixture-transport',passed=True,
                    trace_sha256=contract['trace_sha256'],original_stores=contract['original_stores'],
                    bytes=len(data),payload_sha256=hashlib.sha256(data).hexdigest(),
                    host_fixture=True,native_pixels_verified=False),file,indent=2)

    def test_occupied_destination_applies_backpressure_without_overwrite(self):
        b=self.configure();self.fixture(3,sequence=11);self.fixture(4,sequence=22)
        self.start(b);self.step();self.assertEqual(self.read(b),0)
        self.assertEqual(self.slots()[3]['sequence'],11)
        self.assertEqual(self.drain(4)[0][5],22)
        self.step();self.assertEqual(self.read(b),0x1001)
        self.assertEqual(self.drain(4)[0][5],11)

    def test_partial_start_and_stop_do_not_consume_input(self):
        b=self.configure();self.fixture(3);self.start(b,(0,));self.step()
        self.assertEqual(self.read(b),0);self.assertEqual(self.slots()[3]['bytes'],SIZE)
        self.write(b+0x200,self.read(b+0x200)&~1);self.step()
        self.assertEqual(self.read(b+0x204)>>31,0)
        self.assertEqual(self.slots()[3]['bytes'],SIZE)
        self.start(b);self.step();self.assertEqual(self.read(b),0x1001)

    def test_bad_format_or_geometry_never_publishes_success(self):
        for off,bad in ((0x1080,0),(0x224,LINE-2),(0x228,8),(0x2028,1920),(0x380,0x50803)):
            with self.subTest(offset=hex(off)):
                self.device.execute('system_reset');b=self.configure();self.fixture(3)
                self.write(b+off,bad);self.start(b);self.step()
                self.assertEqual(self.read(b),0)
                self.assertEqual(self.slots()[3]['bytes'],SIZE)
                self.assertEqual(self.slots()[4]['bytes'],0)
                self.assertGreater(self.get(self.aifs[b],'fs5-vfx-iib-fault'),0)

    def test_fixture_format_mismatch_retains_input_and_reset_flushes(self):
        b=self.configure();self.fixture(3,format=7);self.start(b);self.step()
        self.assertEqual(self.read(b),0)
        self.assertEqual(self.get(self.aifs[b],'fs5-vfx-iib-fault'),4)
        self.device.execute('system_reset');self.step()
        self.assertFalse(self.get(self.aifs[b],'fs5-vfx-iib-enabled'))
        self.assertEqual(self.get('/machine/iib','resident-bytes'),0)
        self.assertTrue(all(s['bytes']==0 for s in self.slots()))
        self.assertEqual(self.read(b),0)

    def test_first_fault_keeps_register_evidence_until_reset(self):
        b=self.configure();self.write(b+0x202c,540);self.start(b);self.step()
        detail=json.loads(self.get(self.aifs[b],'fs5-vfx-iib-fault-detail'))
        self.assertEqual((detail['category'],detail['offset'],detail['actual'],detail['expected']),
                         (2,0x202c,540,2160))
        self.assertEqual(detail['core']['0x202c']['value'],540)
        self.assertEqual(detail['aif']['0x224'],LINE)
        self.write(b+0x202c,2160);self.step()
        self.assertEqual(json.loads(self.get(self.aifs[b],'fs5-vfx-iib-fault-detail')),detail)
        self.device.execute('system_reset')
        self.assertEqual(self.get(self.aifs[b],'fs5-vfx-iib-fault-detail'),'{}')

    def test_host_fixture_io_rejects_overwrite_and_invalid_length(self):
        self.fixture(3)
        with self.assertRaises(AssertionError):self.fixture(3,sequence=2)
        self.assertEqual(self.slots()[3]['sequence'],1)
        with self.assertRaises(AssertionError):self.fixture(6,payload=b'bad')
        self.assertEqual(self.slots()[6]['bytes'],0)
        path=self.tmp/'existing.bin';path.write_bytes(b'keep')
        self.set('/machine/iib','selected-slot',3)
        with self.assertRaises(AssertionError):self.set('/machine/iib','fixture-drain',str(path))
        self.assertEqual(path.read_bytes(),b'keep');self.assertEqual(self.slots()[3]['bytes'],SIZE)

    def test_machine_option_wires_both_native_irqs_only_after_data_arrives(self):
        self.device.doCleanups();self.start_machine(True)
        children=self.device.execute('qom-list',{'path':'/machine/unattached'})
        mpcore=next(c['name'] for c in children if c['type']=='child<a9mpcore_priv>')
        self.q('irq_intercept_in /machine/unattached/'+mpcore)
        for lane in range(2):
            b=self.configure(lane,enabled=False);pin=77+lane-32
            self.assertTrue(self.get(self.aifs[b],'fs5-vfx-iib-enabled'))
            self.start(b);self.step()
            self.assertFalse(self.levels.get(pin,False));self.assertEqual(self.read(b),0)
            self.write(b+8,0);self.fixture(3+3*lane);self.step()
            self.assertEqual(self.read(b),0x1001);self.assertFalse(self.levels.get(pin,False))
            self.write(b+8,0xf000);self.assertTrue(self.levels[pin])
            self.write(b,0x1000);self.assertFalse(self.levels[pin])
            self.assertEqual(self.rises[pin],1)
        self.device.execute('system_reset');self.step()
        for b in (0xf3800000,0xf3900000):
            self.assertTrue(self.get(self.aifs[b],'fs5-vfx-iib-enabled'))
            self.assertEqual(self.read(b),0)
        self.assertEqual(self.get('/machine/iib','resident-bytes'),0)

    @unittest.skipUnless((Path(__file__).resolve().parents[2]/'Analysis/spica-vfx-control-qemu-20261205').is_dir(), 'requires local native VFX trace')
    def test_eight_original_native_register_sequences_transport_full_frames(self):
        root=Path(__file__).resolve().parents[2]
        trace=root/'Analysis/spica-vfx-control-qemu-20261205/camcore-trace.jsonl'
        raw=trace.read_bytes();digest=hashlib.sha256(raw).hexdigest()
        self.assertEqual(digest,'fd044827b1337b4a6d173427f210b4f0dbc3a0e6a984553966d90b367d10c050')
        image=(root/'Camera Firmware Dumps/unpacked-local/nflasha3_unpacked_unpacked/av-cam.bin').read_bytes()
        self.assertEqual(hashlib.sha256(image).hexdigest(),'50b9fe88e23f0622517e94f27b1a5bfb1aa83f470f47ba16f85ee97f2ac33b5f')
        events=[json.loads(l) for l in raw.splitlines()]
        scopes=sorted({e['start_sequence'] for e in events if e['kind']=='middle_mmio'})
        self.assertEqual(len(scopes),8);receipts=[]
        for sequence in scopes:
            self.device.execute('system_reset')
            writes=[e for e in events if e['kind']=='middle_mmio' and e['store'] and e['start_sequence']==sequence
                    and any(b<=int(e['address'],0)<b+0x3000 for b in (0xf3800000,0xf3900000))]
            bases={int(e['address'],0)&0xfff00000 for e in writes}
            self.assertEqual(len(bases),1);base=bases.pop();lane=(base-0xf3800000)//0x100000
            self.set(self.aifs[base],'fs5-vfx-iib-enabled',True)
            self.fixture(3+3*lane,sequence=sequence)
            for e in writes:
                at=int(e['pc'],0)-0x43541000;code=bytes.fromhex(e['instruction_hex'])
                self.assertEqual(image[at:at+len(code)],code)
                self.write(int(e['address'],0),int(e['value'],0))
            self.step();self.assertEqual(self.read(base),0x1001)
            header,data=self.drain(4+3*lane);self.assertEqual(data,PAYLOAD)
            self.assertEqual(header[5],sequence)
            receipts.append(dict(sequence=sequence,lane=lane,original_stores=len(writes),
                bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),frame_sequence=header[5]))
        output=os.environ.get('FS5_VFX_NATIVE_RECEIPT')
        if output:
            with open(output,'x') as file:
                json.dump(dict(kind='native-vfx-register-sequence-fixture-transport',passed=True,
                    trace_sha256=digest,cases=receipts,host_fixture=True,
                    native_pixels_verified=False,native_encoder_output=False),file,indent=2)

if __name__=='__main__':unittest.main()
