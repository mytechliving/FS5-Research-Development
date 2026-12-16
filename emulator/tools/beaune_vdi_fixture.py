"""Explicit native input-boundary and completion diagnostics; no hardware qualification.

Every completion/statistic fixture remains opt-in. No image processing is implemented.
"""
from beaune_gcs_fixture import GcsInitProbe
from beaune_mes_port import MesCommandPort, MesPortError
from beaune_mes_diagnostic import MesDiagnosticResultPort


class VdiBoundaryProbe(GcsInitProbe):
    def __init__(self,*args,**kwargs):
        self.vdi_pending=False
        self.input_completion_pending=False
        self.input_completion_status=0
        self.native_input_completion_acknowledgements=0
        self.input_completion_empty_stats_fixture=False
        self.mes_submit_ready_fixture=False
        self.mes_command_port=None
        self.mes_completion_pending=False
        self.native_mes_acknowledgements=0
        self.native_vdi_acknowledgements=0
        self.boundary_ordinal=0
        self.boundary_tag_fixture=False
        self.alternating_query_fields=False
        self.field_identity_reads=[]
        self.log_counter_fixture=False
        self.observe_local_time_writes=False
        self.imola_address_guard_fixture=False
        self.authored_reads=[]
        self.local_time_writes=[]
        super().__init__(*args,**kwargs)

    def _interrupt_cause(self):
        return super()._interrupt_cause() | (0x1000 if (getattr(self,'vdi_pending',False) or
            getattr(self,'input_completion_pending',False) or
            getattr(self,'mes_completion_pending',False)) else 0)

    def _io_read(self,cpu,offset,size,base):
        address=base+offset
        if size==4 and address==0x5c01e00c and cpu.reg_read(self.m.UC_MIPS_REG_PC)==0x800945ac:
            value=super()._io_read(cpu,offset,size,base)
            if self.vdi_pending:
                value|=0x20000000
            stored=value
            alternating=getattr(self,'alternating_query_fields',False)
            if alternating:
                if self.boundary_ordinal<1:
                    raise RuntimeError('field identity requires an authored boundary')
                value=(value&~1)|((self.boundary_ordinal-1)&1)
            # Historical snapshot probes restore objects without this class's
            # constructor. Keep their default field read unchanged.
            if not hasattr(self,'field_identity_reads'):
                self.field_identity_reads=[]
            if len(self.field_identity_reads)>=4096:
                raise RuntimeError('field identity observation limit exceeded')
            self.field_identity_reads.append({'pc':'0x800945ac','address':hex(address),
                'boundary_ordinal':self.boundary_ordinal,'value':hex(value),'stored':hex(stored),
                'authored_alternation':alternating})
            return value
        if size==4 and getattr(self,'mes_completion_pending',False):
            if address==0x10000030:
                return super()._io_read(cpu,offset,size,base)|0x10000
            if address==0x5c00e028:
                self.authored_reads.append({'pc':hex(cpu.reg_read(self.m.UC_MIPS_REG_PC)),
                    'address':hex(address),'value':1,
                    'meaning':'authored MES diagnostic IRQ; no motion processing'})
                return 1
        port=getattr(self,'mes_command_port',None)
        if port is not None and 0x5c00e280<=address<=0x5c00e2fc:
            try:
                if size!=4 or address%4:raise MesPortError('unsupported MES access width/alignment')
                value=port.read(address)
                self.read_counts[address]+=1
                return value
            except MesPortError as exc:
                self._stop('unsupported_mes_port_read',address=address,detail=str(exc))
                return 0
        if (getattr(self,'mes_submit_ready_fixture',False) and size==4 and address==0x5c00e280 and
                cpu.reg_read(self.m.UC_MIPS_REG_PC)==0x800f48b0):
            self.authored_reads.append({'pc':'0x800f48b0','address':hex(address),'value':1,
                'meaning':'authored MES submission-ready guard only; no processing or completion'})
            return 1
        if size==4 and getattr(self,'input_completion_empty_stats_fixture',False):
            pc=cpu.reg_read(self.m.UC_MIPS_REG_PC)
            value=None
            if {0x5c00c084:0x8008fb64,0x5c00c184:0x8008fb74,
                    0x5c00c104:0x8008fb84,0x5c00c204:0x8008fbc8}.get(address)==pc:
                value=1
            elif pc==0x8008fba0 and 0x5c00c108<=address<=0x5c00c174 and address%4==0:
                value=0
            elif pc in {0x5c00c23c:(0x8008fbd8,),0x5c00c17c:(0x8008fbe0,),
                    0x5c00c1bc:(0x8008fbe8,),0x5c00c08c:(0x8008fbf0,0x8008fbf4)}.get(address,()):
                value=0
            elif pc==0x80094570 and address in (0x5c01e004,0x5c01e084,0x5c01e104,0x5c01e184):
                value=1
            elif pc==0x8009457c and address in (0x5c01e008,0x5c01e088,0x5c01e108,0x5c01e188):
                value=0
            if value is not None:
                self.authored_reads.append({'pc':hex(pc),'address':hex(address),'value':value,
                    'meaning':'authored ready guards and empty completion statistics; no DMA/image validation'})
                return value
        if size==4 and getattr(self,'input_completion_pending',False):
            if address==0x10000030:
                return super()._io_read(cpu,offset,size,base)|0x100000
            if address==0x5c00c028:
                self.authored_reads.append({'pc':hex(cpu.reg_read(self.m.UC_MIPS_REG_PC)),
                    'address':hex(address),'value':self.input_completion_status,
                    'meaning':'authored input-completion IRQ status; no pixels or DMA'})
                return self.input_completion_status
        if (getattr(self,'imola_address_guard_fixture',False) and size==4 and
                {0x5c00c080:0x8008fa4c,0x5c00c180:0x8008fa60,
                 0x5c00c100:0x8008fa70,0x5c00c200:0x8008fb10}.get(address)==cpu.reg_read(self.m.UC_MIPS_REG_PC)
                and self.registers.get(address)==0):
            self.authored_reads.append({'pc':hex(cpu.reg_read(self.m.UC_MIPS_REG_PC)),
                'address':hex(address),'value':1,'stored_value':0,
                'meaning':'explicit Imola address-load guard experiment; ready/busy semantics unverified'})
            return 1
        if (getattr(self,'log_counter_fixture',False) and size==4 and address==0x5c00a460 and
                cpu.reg_read(self.m.UC_MIPS_REG_PC)==0x8009a360):
            self.authored_reads.append({'pc':'0x8009a360','address':hex(address),'value':0,
                'meaning':'diagnostic log-only counter read; physical semantics unverified'})
            return 0
        tag_sites={0x1100000c:(0x80095584,0x8018d3b8,0x8001e168),
                   0x11000000:(0x8018d2e8,0x8001e12c)}
        if (getattr(self,'boundary_tag_fixture',False) and size==4 and
                cpu.reg_read(self.m.UC_MIPS_REG_PC) in tag_sites.get(address,())):
            self.authored_reads.append({'pc':hex(cpu.reg_read(self.m.UC_MIPS_REG_PC)),'address':hex(address),
                'value':self.boundary_ordinal,'meaning':'diagnostic ordinal; physical tag semantics unverified'})
            return self.boundary_ordinal
        if size==4 and getattr(self,'vdi_pending',False):
            if address==0x10000030:
                return super()._io_read(cpu,offset,size,base)|0x400000
            if address==0x5c01e00c:
                return self.registers.get(address,0)|0x20000000
        return super()._io_read(cpu,offset,size,base)

    def _mmio(self,cpu,access,address,size,value,data):
        port=getattr(self,'mes_command_port',None)
        if port is not None and access==self.ucmod.UC_MEM_WRITE and 0x5c00e280<=address<=0x5c00e2fc:
            try:
                if size!=4 or address%4:raise MesPortError('unsupported MES access width/alignment')
                port.write(address,value)
            except MesPortError as exc:
                self._stop('unsupported_mes_port_write',address=address,value=value,detail=str(exc))
                return
        if (getattr(self,'observe_local_time_writes',False) and access==self.ucmod.UC_MEM_WRITE and size==4 and
                cpu.reg_read(self.m.UC_MIPS_REG_PC) in
                {0x11000020:(0x8001e19c,),0x11000028:(0x8001e1a0,0x8001e1a4)}.get(address,())):
            # Unicorn can report the JR PC for its native delay-slot store.
            self.written.add(address)
            self.write_counts[address]+=1
            self.local_time_writes.append({'pc':hex(cpu.reg_read(self.m.UC_MIPS_REG_PC)),
                'address':hex(address),'value':hex(value),'hardware_effect_modeled':False})
            return
        super()._mmio(cpu,access,address,size,value,data)
        if (access==self.ucmod.UC_MEM_WRITE and size==4 and address==0x5c00e02c and
                getattr(self,'mes_completion_pending',False)):
            if value!=1:
                self._stop('unexpected_mes_diagnostic_ack',value=value)
                return
            self.mes_completion_pending=False
            self.native_mes_acknowledgements+=1
        if (access==self.ucmod.UC_MEM_WRITE and size==4 and address==0x5c00c02c and
                getattr(self,'input_completion_pending',False)):
            if value!=self.input_completion_status:
                self._stop('unexpected_input_completion_ack',value=value)
                return
            self.input_completion_pending=False
            self.native_input_completion_acknowledgements+=1
        if access==self.ucmod.UC_MEM_WRITE and size==4 and address==0x5c01e078 and self.vdi_pending:
            if value!=0xfff:
                self._stop('unexpected_vdi_ack',value=value)
                return
            self.vdi_pending=False
            self.native_vdi_acknowledgements+=1

    def receive_boundary(self):
        if self.reason['kind']!='wait_for_interrupt' or self.vdi_pending:
            raise ValueError('boundary requires idle with no previous event pending')
        status=self.cpu.reg_read(self.m.UC_MIPS_REG_CP0_STATUS)
        if status&7!=1 or not status&0x1000 or not self.ic:
            raise ValueError('native CPU masks input IRQ')
        if not self.registers.get(0x10000020,0)&0x400000:
            raise ValueError('native interrupt router masks VDI')
        self.vdi_pending=True
        self.boundary_ordinal+=1
        self.shadow_epc=self.cpu.reg_read(self.m.UC_MIPS_REG_PC)+4
        self.cpu.reg_write(self.m.UC_MIPS_REG_CP0_STATUS,status|2)
        self.reason=None
        return self.replay(timeout_seconds=30)

    def receive_input_completion(self,status_value):
        """Exercise original IRQ/task code with an explicitly authored event only."""
        if (self.reason['kind']!='wait_for_interrupt' or self.vdi_pending or
                getattr(self,'input_completion_pending',False)):
            raise ValueError('input completion requires idle without pending input IRQ')
        if not 0<status_value<=0xffffffff:
            raise ValueError('explicit completion status must be a nonzero 32-bit value')
        status=self.cpu.reg_read(self.m.UC_MIPS_REG_CP0_STATUS)
        if status&7!=1 or not status&0x1000 or not self.ic:
            raise ValueError('native CPU masks input IRQ')
        if not self.registers.get(0x10000020,0)&0x100000:
            raise ValueError('native interrupt router masks input completion')
        self.input_completion_status=status_value
        self.input_completion_pending=True
        self.shadow_epc=self.cpu.reg_read(self.m.UC_MIPS_REG_PC)+4
        self.cpu.reg_write(self.m.UC_MIPS_REG_CP0_STATUS,status|2)
        self.reason=None
        return self.replay(timeout_seconds=30)

    def receive_authored_mes_result(self,payload,label):
        """Control-flow experiment with external bytes, never a hardware result."""
        if (self.reason['kind']!='wait_for_interrupt' or self.vdi_pending or
                getattr(self,'input_completion_pending',False) or
                getattr(self,'mes_completion_pending',False)):
            raise ValueError('MES diagnostic requires idle without pending input IRQ')
        if not isinstance(self.mes_command_port,MesDiagnosticResultPort):
            raise ValueError('MES authored result requires explicit diagnostic port')
        status=self.cpu.reg_read(self.m.UC_MIPS_REG_CP0_STATUS)
        if status&7!=1 or not status&0x1000 or not self.ic:
            raise ValueError('native CPU masks MES IRQ')
        if not self.registers.get(0x10000020,0)&0x10000:
            raise ValueError('native interrupt router masks MES result')
        self.mes_command_port.supply_authored_result(payload,label)
        self.mes_completion_pending=True
        self.shadow_epc=self.cpu.reg_read(self.m.UC_MIPS_REG_PC)+4
        self.cpu.reg_write(self.m.UC_MIPS_REG_CP0_STATUS,status|2)
        self.reason=None
        return self.replay(timeout_seconds=30)
