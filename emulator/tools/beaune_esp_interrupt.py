"""Bounded ESP mailbox delivery through the original exception vector.

Native 800464AC reads B0000010 bit 3, receives +8/+C and pops with +10=4.
Vector 80000000 routes Cause.IP3 to 80000378; no video hardware is modeled.
"""
from beaune_esp import EspProbe


class EspCommandProbe(EspProbe):
    def __init__(self,*args,**kwargs):
        self.incoming=None
        self.incoming_consumed=False
        self.shadow_epc=0
        self.cp0_accesses=[]
        self.exception_returns=[]
        super().__init__(*args,**kwargs)

    def _index_instructions(self,image,base):
        super()._index_instructions(image,base)
        for off in range(0,len(image)-3,4):
            word=int.from_bytes(image[off:off+4],'big')
            if word&0xffe007ff in (0x40000000,0x40800000) and (word>>11)&31 in (13,14):
                self.custom[base+off]=word

    def _custom_instruction(self,word):
        kind=word&0xffe007ff
        register,rt=(word>>11)&31,(word>>16)&31
        if kind not in (0x40000000,0x40800000) or register not in (13,14):
            return super()._custom_instruction(word)
        if kind==0x40800000:
            value=self.cpu.reg_read(self.m.UC_MIPS_REG_0+rt)
            if register==14:
                self.shadow_epc=value
            elif value&~0x300:
                self._stop('unsupported_esp_cause_write',value=value)
                return
        else:
            value=(self.shadow_epc if register==14 else
                   (0x800 if self.incoming is not None and not self.incoming_consumed else 0))
            if rt:
                self.cpu.reg_write(self.m.UC_MIPS_REG_0+rt,value)
        self.cp0_accesses.append({'register':register,'write':kind==0x40800000,'value':hex(value)})

    def _io_read(self,cpu,offset,size,base):
        address=base+offset
        if self.incoming is not None and size==4:
            if address==0x10000010:
                return ((2 if len(self.outbound)==self.outbound_acked_count else 0) |
                        (0 if self.incoming_consumed else 8))
            if address in (0x10000008,0x1000000c):
                if self.incoming_consumed:
                    self._stop('empty_esp_mailbox_payload_read',address=hex(address))
                    return 0
                return self.incoming['word0' if address==0x10000008 else 'word1']
        return super()._io_read(cpu,offset,size,base)

    def _mmio(self,cpu,access,address,size,value,data):
        if (self.incoming is not None and access==self.ucmod.UC_MEM_WRITE and
                address==0x10000010 and size==4 and value==4):
            if self.incoming_consumed:
                self._stop('empty_esp_mailbox_pop')
                return
            self.incoming_consumed=True
            self.events.append({'kind':'native_incoming_mailbox_pop','pc':hex(cpu.reg_read(self.m.UC_MIPS_REG_PC))})
            return
        return super()._mmio(cpu,access,address,size,value,data)

    def _code(self,cpu,address,size,data):
        instruction=self._read32(address)
        if self.incoming is not None and instruction>>26 in (0x30,0x38):
            self._stop('unsupported_llsc_with_shadow_eret',instruction=hex(instruction))
            return
        if instruction==0x42000018:
            status=cpu.reg_read(self.m.UC_MIPS_REG_CP0_STATUS)
            if status&4 or not status&2:
                self._stop('unsupported_esp_eret_status',status=hex(status))
                return
            self.exception_returns.append(self.shadow_epc)
            cpu.reg_write(self.m.UC_MIPS_REG_CP0_STATUS,status&~2)
            self.resume_pc=self.shadow_epc
            cpu.emu_stop()
            return
        return super()._code(cpu,address,size,data)

    def receive_spu_command(self,message):
        if (self.reason['kind']!='wait_for_interrupt' or
                (self.incoming is not None and not self.incoming_consumed)):
            raise ValueError('command requires original ESP idle and previous RX consumed')
        status=self.cpu.reg_read(self.m.UC_MIPS_REG_CP0_STATUS)
        if status&7!=1 or not status&0x800:
            raise ValueError('native ESP host-mailbox IRQ masked')
        self.incoming=dict(message)
        self.incoming_consumed=False
        first_cp0=len(self.cp0_accesses)
        first_return=len(self.exception_returns)
        self.shadow_epc=self.cpu.reg_read(self.m.UC_MIPS_REG_PC)+4
        self.cpu.reg_write(self.m.UC_MIPS_REG_CP0_STATUS,status|2)
        self.reason=None
        result=self.run(start_pc=0x80000000)
        result.update(incoming_command=self.incoming,incoming_consumed=self.incoming_consumed,
                      modeled_cpu_cause='IP3/0x800',cp0_accesses=self.cp0_accesses[first_cp0:],
                      exception_returns=list(map(hex,self.exception_returns[first_return:])))
        result['limitations'].append('Explicit mailbox IRQ; original vector/handler execute; Cause/EPC/ERET shadowed; no automatic IRQ re-entry.')
        return result
