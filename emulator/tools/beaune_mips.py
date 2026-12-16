#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Execute the original FS5 Beaune IPL in a bounded, isolated MIPS harness.

This is an IPL execution probe, not a codec or an ARM mailbox responder. Inputs
are exact stock bytes, including the ARM-written little-endian boot descriptor.
Unicorn 2.1.4 supplies MIPS32r2 execution. Narrow Allegrex MTIC/MFIC/WSBW
semantics supplement its instruction set without modifying the guest bytes.
"""

from __future__ import annotations

import argparse
from collections import Counter, deque
import hashlib
import json
from pathlib import Path
import struct
import time

IPL_SHA256 = "55515014b4128292fd22546061df8bedb9cd63ae041c3f18fb8b21943a147c3c"
FIRMWARE_SHA256 = "d7bd3e40fb8d5d0590497580ba44f5d65af353bfdd6f09cfedb3055f303c4f55"
SECTIONS = (
    (0x80000000, 2134300, "50805e46da3d0f6f1dba33b8e8460aba5be15d1ac87803440cf717dba6ce0824"),
    (0x802BA000, 2216, "405db83e53f784f6761b16c7a8fb8734a4b0b61ff688edfec96d43e23b4b4242"),
    (0x802BB000, 204852, "557fe750c1dedb3df39c87669d57f9aaa5a39db271967e4a1b7a0c32a4284298"),
    (0x80335000, 2216, "405db83e53f784f6761b16c7a8fb8734a4b0b61ff688edfec96d43e23b4b4242"),
    (0x80336000, 204848, "bcd768a99d39f1e3d61dcb4d9db6de844c196262b969cbd1a2d83e32b9cc6d23"),
    (0x803B0000, 2208, "f8ab97578c7b971971cfcc171db232db9e713579aac989158687a488b6c3cb47"),
    (0x803B2000, 400132, "fb67ac906aa5e7f35e2616ca52330eb502f3e87875d9b59fc3c95b93b13caf41"),
    (0x804FD000, 6208, "b5230178c25c9f24dd274be8e7843612cbf4226dc55abc58f5e76f3e3db7883e"),
    (0x804FF000, 416, "f90073bff69af511078841b98799e68056d16f36243a291ab7ce3c40c315708f"),
)
RESET = 0xBFC00000
ENTRY = 0x80000300
RAM_SIZE = 0x10000000
MMIO = 0x5C000000
MMIO_SIZE = 0x40000
LOCAL_IO = 0x11000000


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def engine_library():
    """Distinguish the local engine backport from unpatched wheels of same version."""
    from unicorn.unicorn_py3.unicorn import uclib
    path = Path(uclib._name)
    return {"path": str(path), "sha256": sha256(path.read_bytes()) if path.is_file() else None}


def physical(address: int) -> int:
    return address & 0x1FFFFFFF if 0x80000000 <= address < 0xC0000000 else address


def checked_inputs(ipl: bytes, firmware: bytes, descriptor: bytes) -> list[int]:
    if sha256(ipl) != IPL_SHA256 or sha256(firmware) != FIRMWARE_SHA256:
        raise ValueError("IPL/firmware must match the verified stock FS5 Beaune images")
    return descriptor_words(descriptor, len(firmware))


def descriptor_words(descriptor: bytes, firmware_bytes: int) -> list[int]:
    if len(descriptor) != 36:
        raise ValueError("descriptor must be exactly 36 raw bytes from 0x1FC05FD0")
    words = list(struct.unpack("<9I", descriptor))
    if words[1] or words[2] != 0x04000000 or words[4:7] != [0x80000000, 0, 0x20000000]:
        raise ValueError("descriptor is not the audited FS5 driver boot-window layout")
    if words[0] & 0x03FFFFFF or words[8] + firmware_bytes > words[2]:
        raise ValueError("firmware allocation alignment or offset exceeds its declared window")
    return words


class IplProbe:
    """No camera I/O, firmware patch, decompression shortcut, or host success reply."""

    def __init__(self, ipl: bytes, firmware: bytes, descriptor: bytes,
                 *, max_instructions: int = 50_000_000, timeout_seconds: float = 180,
                 continue_spu: bool = False):
        import unicorn as uc
        from unicorn import mips_const as m

        self.ucmod, self.m = uc, m
        self.words = checked_inputs(ipl, firmware, descriptor)
        self.ipl, self.firmware, self.descriptor = ipl, firmware, descriptor
        self.max_instructions = max_instructions
        self.timeout_seconds = timeout_seconds
        self.continue_spu = continue_spu
        self.entry_sections = None
        self.entry_instruction = None
        self.host_results = []
        self.observing_result = False
        self.cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32 | uc.UC_MODE_BIG_ENDIAN)
        self.cpu.ctl_set_cpu_model(m.UC_CPU_MIPS32_24KC)
        # Explicit linear mappings; not a model of the device's complete MMU.
        # The local engine fix for upstream issue 2272 is required for SPU
        # runtime delay-slot stores (see Tools/reproduce_spu_call.py).
        self.cpu.ctl_set_tlb_mode(uc.UC_TLB_VIRTUAL)
        self.registers = {}
        for base, size in ((0, RAM_SIZE), (0x1FC00000, 0x10000)):
            self.cpu.mem_map(base, size)
        for base, size in ((0x10000000, 0x1000), (LOCAL_IO, 0x1000), (MMIO, MMIO_SIZE)):
            self.cpu.mmio_map(base, size, self._io_read, base, self._io_write, base)
        self.cpu.mmio_map(0x60000000, 0x20000000, self._host_read, None, self._host_write, None)
        self.cpu.mem_write(0x1FC00000, ipl)
        self.cpu.mem_write(0x1FC05FD0, descriptor)
        self.instructions = 0
        self.trace = deque(maxlen=48)
        self.special_counts = Counter()
        self.read_counts = Counter()
        self.write_counts = Counter()
        self.written = set()
        self.events = []
        self.dma_transfers = []
        self.progress = []
        self.ic = 0
        self.reason = None
        self.last_pc = None
        self.resume_pc = None
        self.custom = {}
        self.mmio_delay_slots = {}
        self._index_instructions(ipl, 0x1FC00000)
        self.cpu.hook_add(uc.UC_HOOK_TLB_FILL, self._tlb)
        self.cpu.hook_add(uc.UC_HOOK_CODE, self._code)
        self.cpu.hook_add(uc.UC_HOOK_MEM_INVALID, self._invalid)

    @staticmethod
    def _physical(address):
        return physical(address)

    def _tlb(self, cpu, address, access, entry, data):
        entry.paddr = self._physical(address) & ~0xFFF
        entry.perms = self.ucmod.UC_PROT_ALL
        return True

    def _read32(self, address):
        address = self._physical(address)
        if self._is_mmio(address):
            return self.registers.get(address, 0)
        return struct.unpack(">I", self.cpu.mem_read(physical(address), 4))[0]

    def _write32(self, address, value):
        address = self._physical(address)
        if self._is_mmio(address):
            self.registers[address] = value & 0xFFFFFFFF
            return
        self.cpu.mem_write(physical(address), struct.pack(">I", value & 0xFFFFFFFF))

    @staticmethod
    def _is_mmio(address):
        return (MMIO <= address < MMIO + MMIO_SIZE
                or 0x10000000 <= address < 0x10001000
                or LOCAL_IO <= address < LOCAL_IO + 0x1000)

    def _io_read(self, cpu, offset, size, base):
        if base + offset == 0x10000050 and size == 4:
            # SPU journal writers read B0000050 as a timestamp. Use a
            # deterministic counter, with no claim about hardware tick rate.
            self._write32(0x10000050, self.instructions & 0xFFFFFFFF)
        if not self.observing_result:
            self._mmio(cpu, self.ucmod.UC_MEM_READ, base + offset, size, 0, None)
        return self._read32(base + offset)

    def _io_write(self, cpu, offset, size, value, base):
        self._write32(base + offset, value)
        self._mmio(cpu, self.ucmod.UC_MEM_WRITE, base + offset, size, value, None)

    def _host_payload(self, offset, length):
        bank, within = divmod(offset, 0x4000000)
        if bank >= 8 or within + length > 0x4000000:
            self._stop("host_window_boundary", offset=offset, bytes=length)
            return None
        host = (self._read32(0x5C008C00 + bank * 8) << 32) | self._read32(0x5C008C04 + bank * 8)
        start = host + within - self.words[0] - self.words[8]
        if not 0 <= start <= len(self.firmware) - length:
            self._stop("outside_supplied_host_memory", host_address=host + within, bytes=length)
            return None
        return self.firmware[start:start + length]

    def _host_read(self, cpu, offset, size, data):
        if size not in (1, 2, 4) or offset % size:
            self._stop("unsupported_host_read", offset=offset, bytes=size)
            return 0
        payload = self._host_payload(offset, size)
        return int.from_bytes(payload, "big") if payload is not None else 0

    def _host_write(self, cpu, offset, size, value, data):
        self._stop("unsupported_host_write", offset=offset, bytes=size, value=value)

    def _stop(self, kind, **details):
        if self.reason is None:
            self.reason = {"kind": kind, "pc": self.cpu.reg_read(self.m.UC_MIPS_REG_PC), **details}
        self.cpu.emu_stop()

    def _invalid(self, cpu, access, address, size, value, data):
        self._stop("unmapped_access", access=access, address=address, size=size, value=value)
        return False

    def _cpu_state(self):
        """Capture diagnostics without altering guest state or retrying a fault."""
        state = {"gpr": [self.cpu.reg_read(self.m.UC_MIPS_REG_0 + n) for n in range(32)],
                 "pc": self.cpu.reg_read(self.m.UC_MIPS_REG_PC)}
        state["cp0"] = {name: self.cpu.reg_read(getattr(self.m, name))
                        for name in dir(self.m) if name.startswith("UC_MIPS_REG_CP0_")}
        state["recent_code"] = []
        for pc in list(self.trace)[-8:]:
            try:
                raw = bytes(self.cpu.mem_read(self._physical(pc), 8)).hex()
            except self.ucmod.UcError:
                raw = None
            state["recent_code"].append({"pc": pc, "bytes": raw})
        return state

    def _index_instructions(self, image, base):
        for off in range(0, len(image) - 3, 4):
            word = struct.unpack_from(">I", image, off)[0]
            if (word == 0x70000000 or word & 0xFFE007FF in (0x70000024, 0x70000026, 0x7C0000E0)
                    or word & 0xfc00ffff in (0x1c,0x1d,0x2e,0x2f)
                    or word & 0xfc0007ff in (0x2c,0x2d)):
                self.custom[base + off] = word
            opcode = word >> 26
            branch = opcode in (1, 2, 3, 4, 5, 6, 7, 20, 21, 22, 23) or (opcode == 0 and word & 63 in (8, 9))
            if branch and off + 8 <= len(image):
                delay = struct.unpack_from(">I", image, off + 4)[0]
                if delay >> 26 in (0x20, 0x21, 0x23, 0x24, 0x25, 0x28, 0x29, 0x2B):
                    self.mmio_delay_slots[base + off] = (word, delay)

    def _jump(self, word, address):
        opcode, function = word >> 26, word & 63
        if opcode in (2, 3):
            target = ((address + 4) & 0xF0000000) | ((word & 0x03FFFFFF) << 2)
            if opcode == 3:
                self.cpu.reg_write(self.m.UC_MIPS_REG_RA, address + 8)
            return target
        if opcode == 0 and function in (8, 9):
            target = self.cpu.reg_read(self.m.UC_MIPS_REG_0 + ((word >> 21) & 31))
            if function == 9:
                self.cpu.reg_write(self.m.UC_MIPS_REG_0 + ((word >> 11) & 31), address + 8)
            return target
        return None

    def _branch(self, word, address):
        """Return (next PC, execute delay slot), using pre-slot register values."""
        target = self._jump(word, address)
        if target is not None:
            return target, True
        opcode = word >> 26
        rs = self.cpu.reg_read(self.m.UC_MIPS_REG_0 + ((word >> 21) & 31)) & 0xFFFFFFFF
        rt = self.cpu.reg_read(self.m.UC_MIPS_REG_0 + ((word >> 16) & 31)) & 0xFFFFFFFF
        signed_rs = rs if rs < 0x80000000 else rs - 0x100000000
        likely = opcode in (20, 21, 22, 23)
        if opcode in (4, 20):
            taken = rs == rt
        elif opcode in (5, 21):
            taken = rs != rt
        elif opcode in (6, 22) and (word >> 16) & 31 == 0:
            taken = signed_rs <= 0
        elif opcode in (7, 23) and (word >> 16) & 31 == 0:
            taken = signed_rs > 0
        elif opcode == 1 and (word >> 16) & 31 in (0, 1, 2, 3):
            condition = (word >> 16) & 31
            likely = condition in (2, 3)
            taken = signed_rs < 0 if condition in (0, 2) else signed_rs >= 0
        else:
            return None
        displacement = struct.unpack(">h", struct.pack(">H", word & 0xFFFF))[0] * 4
        target = address + 4 + displacement if taken else address + 8
        return target & 0xFFFFFFFF, taken or not likely

    def _mmio_delay(self, word, address):
        opcode, rt = word >> 26, (word >> 16) & 31
        size = {0x20: 1, 0x21: 2, 0x23: 4, 0x24: 1, 0x25: 2, 0x28: 1, 0x29: 2, 0x2B: 4}[opcode]
        if address % size:
            self._stop("misaligned_mmio_delay", address=address, size=size)
            return
        host = 0x60000000 <= address < 0x80000000
        if opcode >= 0x28:
            value = self.cpu.reg_read(self.m.UC_MIPS_REG_0 + rt) & ((1 << (8 * size)) - 1)
            if host:
                self._host_write(self.cpu, address - 0x60000000, size, value, None)
            else:
                self._io_write(self.cpu, 0, size, value, address)
        else:
            value = self._host_read(self.cpu, address - 0x60000000, size, None) if host else self._io_read(self.cpu, 0, size, address)
            if opcode in (0x20, 0x21) and value & (1 << (size * 8 - 1)):
                value |= 0xFFFFFFFF << (size * 8)
            self.cpu.reg_write(self.m.UC_MIPS_REG_0 + rt, value & 0xFFFFFFFF)

    def _code(self, cpu, address, size, data):
        self.instructions += 1
        self.trace.append(address)
        if address == ENTRY:
            if self.entry_sections is None:
                self.entry_sections = self._sections()
                self.entry_instruction = self.instructions
                if self.continue_spu and all(s["matches"] for s in self.entry_sections):
                    image = bytes(self.cpu.mem_read(0, SECTIONS[0][1]))
                    self._index_instructions(image, 0)
                else:
                    self._stop("firmware_entry")
                    return
        code_address = self._physical(address)
        slot = self.mmio_delay_slots.get(code_address)
        if slot is not None:
            branch, operation = slot
            base = cpu.reg_read(self.m.UC_MIPS_REG_0 + ((operation >> 21) & 31))
            offset = struct.unpack(">h", struct.pack(">H", operation & 0xFFFF))[0]
            target_address = self._physical((base + offset) & 0xFFFFFFFF)
            if self._is_mmio(target_address) or 0x60000000 <= target_address < 0x80000000:
                flow = self._branch(branch, address)
                if flow is None:
                    self._stop("unsupported_mmio_delay_slot", branch=branch, operation=operation, address=target_address)
                    return
                target, execute_delay = flow
                if execute_delay:
                    self._mmio_delay(operation, target_address)
                    self.instructions += 1
                    self.trace.append(address + 4)
                self.special_counts["mmio_jump_delay"] += 1
                self.resume_pc = target
                self.last_pc = address + 4
                cpu.emu_stop()
                return
        word = self.custom.get(code_address)
        delay_word = self.custom.get(self._physical(address + 4))
        if delay_word is not None:
            branch = self._read32(address)
            opcode, function = branch >> 26, branch & 63
            jump_register = opcode == 0 and function in (8, 9)
            if opcode in (1, 2, 3, 4, 5, 6, 7, 20, 21, 22, 23) or jump_register:
                # Resolve the branch before the extension changes any operand.
                # A not-taken branch-likely annuls its delay slot entirely.
                flow = self._branch(branch, address)
                if flow is None:
                    self._stop("unsupported_extension_delay_slot", branch=branch, extension=delay_word)
                    return
                target, execute_delay = flow
                if execute_delay:
                    # The extension is executed by this hook before Unicorn
                    # reaches its slot. Diagnostics must identify that slot,
                    # and an unsupported operation must not schedule the jump.
                    cpu.reg_write(self.m.UC_MIPS_REG_PC, address + 4)
                    self._custom_instruction(delay_word)
                    self.instructions += 1
                    self.trace.append(address + 4)
                    if self.reason is not None:
                        self.last_pc = address + 4
                        return
                self.resume_pc = target
                self.last_pc = address + 4
                cpu.emu_stop()
                return
        if word is not None:
            self._custom_instruction(word)
            if self.reason is not None:
                return
            # WSBW occurs in a JAL delay slot at IPL+1FFC. Preserve that jump.
            next_pc = address + 4
            if self.last_pc == address - 4:
                previous = self._read32(self.last_pc)
                if previous >> 26 in (2, 3):
                    next_pc = ((address & 0xF0000000) | ((previous & 0x03FFFFFF) << 2))
                elif previous >> 26 == 0 and previous & 63 in (8, 9):
                    next_pc = cpu.reg_read(self.m.UC_MIPS_REG_0 + ((previous >> 21) & 31))
            self.resume_pc = next_pc
            cpu.emu_stop()
        self.last_pc = address

    def _custom_instruction(self, word):
        if word & 0xfc0007ff in (0x2c,0x2d):
            # Allegrex signed MAX/MIN, not the overlapping MIPS64 DADD/DADDU.
            # GNU binutils opcodes/mips-opc.c: mask FC0007FF, values 2C/2D.
            # Native MBP 8FD2B758/8FD2B764 clamps a quantizer-related value;
            # the MIN is in a JAL delay slot.
            values = [self.cpu.reg_read(self.m.UC_MIPS_REG_0+((word>>shift)&31))&0xffffffff
                      for shift in (21,16)]
            signed = [v if v<0x80000000 else v-0x100000000 for v in values]
            value = min(signed) if word&1 else max(signed)
            destination = (word>>11)&31
            if destination:
                self.cpu.reg_write(self.m.UC_MIPS_REG_0+destination,value&0xffffffff)
            self.special_counts['min_allegrex' if word&1 else 'max_allegrex'] += 1
            return
        if word & 0xfc00ffff in (0x1c,0x1d,0x2e,0x2f):
            # Allegrex multiply-accumulate encodings, absent in generic MIPS32.
            # https://github.com/jdek/jim-psp/blob/master/binutils-psp/opcodes/mips-opc.c
            # Observed stock SPU 80172C4C indexes a clock table using MTLO/MADD/MFLO.
            operands = [self.cpu.reg_read(self.m.UC_MIPS_REG_0+((word>>shift)&31))&0xffffffff
                        for shift in (21,16)]
            function = word&63
            values = (operands if function&1 else
                      [v if v < 0x80000000 else v-0x100000000 for v in operands])
            accumulator = ((self.cpu.reg_read(self.m.UC_MIPS_REG_HI)&0xffffffff)<<32 |
                           (self.cpu.reg_read(self.m.UC_MIPS_REG_LO)&0xffffffff))
            product = values[0]*values[1]
            result = (accumulator-product if function&0x20 else accumulator+product)&0xffffffffffffffff
            self.cpu.reg_write(self.m.UC_MIPS_REG_HI,result>>32)
            self.cpu.reg_write(self.m.UC_MIPS_REG_LO,result&0xffffffff)
            name = {0x1c:'madd',0x1d:'maddu',0x2e:'msub',0x2f:'msubu'}[function]
            self.special_counts[name+'_allegrex'] += 1
            return
        if word == 0x70000000:
            # Allegrex HALT; generic MIPS32 decodes this as MADD zero,zero.
            # SPU's idle loop uses it after enabling interrupts. Do not spin
            # through it or fabricate the IRQ needed to resume execution.
            # Encoding: https://uofw.github.io/upspd/docs/hardware/psp_doc.pdf p45.
            self.special_counts["halt"] += 1
            self._stop("wait_for_interrupt", instruction=word, interrupt_control=self.ic)
            return
        rt, rd = (word >> 16) & 31, (word >> 11) & 31
        source = self.cpu.reg_read(self.m.UC_MIPS_REG_0 + rt)
        kind = word & 0xFFE007FF
        if kind in (0x70000024, 0x70000026) and rd != 0:
            self._stop("unsupported_interrupt_control_register", register=rd, instruction=word)
            return
        if kind == 0x70000026:
            self.ic, name = source, "mtic"
        elif kind == 0x70000024:
            self.cpu.reg_write(self.m.UC_MIPS_REG_0 + rt, self.ic)
            name = "mfic"
        else:
            value = int.from_bytes(source.to_bytes(4, "big"), "little")
            self.cpu.reg_write(self.m.UC_MIPS_REG_0 + rd, value)
            name = "wsbw"
        self.special_counts[name] += 1

    def _mmio(self, cpu, access, address, size, value, data):
        address = physical(address)
        if not self._is_mmio(address):
            return
        if size != 4:
            self._stop("unsupported_mmio_width", address=address, size=size)
            return
        write = access == self.ucmod.UC_MEM_WRITE
        if LOCAL_IO <= address < LOCAL_IO + 0x1000 and address != LOCAL_IO + 0x44:
            self._stop("unmodeled_local_io", address=address, write=write)
            return
        if write:
            self.write_counts[address] += 1
            self.written.add(address)
            if address == LOCAL_IO + 0x44:
                # Original SPU 0x800035b0 stores 3 here in a JAL delay slot.
                # Retain the programmed word only; no IRQ/completion is created.
                self.events.append({"kind": "local_io_control_write", "address": address,
                                    "value": value, "interrupt_delivery": False})
            if address == 0x10000004:
                self.progress.append(value & 0xFF)
            if address == 0x5C018038:
                self._write32(0x5C018030, self._read32(0x5C018030) & ~value)
            if address == 0x5C0182C4 and value == 1:
                self._dma()
            if address in (0x5C012080, 0x5C014080, 0x5C016080) and value == 0:
                self.events.append({"kind": "secondary_processor_release", "address": address,
                                    "vector": self._read32(address + 4), "image": self._read32(address + 8),
                                    "executed": False})
            if address == 0x5C004084 and value:
                words = [self._read32(0x5C005240 + i * 4) for i in range(16)]
                self.observing_result = True
                try:
                    raw = b"".join(bytes(cpu.mem_read(0x5C005240 + i * 4, 4)) for i in range(16))
                finally:
                    self.observing_result = False
                self.host_results.append({"pc": cpu.reg_read(self.m.UC_MIPS_REG_PC), "register_words": words,
                                          "raw_memory_hex": raw.hex(),
                                          "little_endian_hex": struct.pack("<16I", *words).hex(),
                                          "big_endian_hex": struct.pack(">16I", *words).hex()})
                self._stop("host_result_emitted", address=address)
            return
        self.read_counts[address] += 1
        # Firmware explicitly writes request bit0 and polls until it clears.
        if address == 0x5C00A408 and address in self.written:
            current = self._read32(address)
            if current & 1:
                self._write32(address, current & ~1)
                self.events.append({"kind": "initialization_request_completed", "address": address})
        # These reset/strap values are isolated model assumptions, not a capture.
        elif address in (0x10000020, 0x10000024, 0x10000050, 0x10000054, 0x5C006200, 0x5C00A408, 0x5C018030,
                         0x5C034000, 0x5C034004, 0x5C034010, 0x5C008048, 0x5C00800C,
                         0x5C004320, 0x5C02A008):
            pass
        elif address not in self.written:
            self._stop("unmodeled_mmio_read", address=address)
            return
        if self.read_counts[address] > 20000:
            self._stop("mmio_poll_budget", address=address, value=self._read32(address))

    def _dma(self):
        source = self._read32(0x5C018284)
        target = self._read32(0x5C018298)
        length = self._read32(0x5C0182B0)
        config = self._read32(0x5C01828C)
        event = {"source": source, "target": target, "bytes": length, "config": config}
        if config != 0x731 or not 0 < length <= 0x10000 or target + length > RAM_SIZE:
            self._stop("unsupported_dma", **event)
            return
        if 0x40000000 <= source < 0x60000000:
            offset = source - 0x40000000
            payload = self._host_payload(offset, length)
            if payload is None:
                return
        elif source + length <= RAM_SIZE:
            payload = bytes(self.cpu.mem_read(source, length))
        else:
            self._stop("unsupported_dma_source", **event)
            return
        self.cpu.mem_write(target, payload)
        self._write32(0x5C018030, self._read32(0x5C018030) | 1)
        self.dma_transfers.append(event)

    def _sections(self):
        sections = []
        for address, length, expected in SECTIONS:
            actual = sha256(bytes(self.cpu.mem_read(physical(address), length)))
            sections.append({"address": address, "bytes": length, "sha256": actual,
                             "expected_sha256": expected, "matches": actual == expected})
        return sections

    def save_runtime_snapshot(self, directory: Path, report: dict):
        """Save bounded diagnostic RAM, not a restorable or hardware RAM dump."""
        if not self.continue_spu or self.entry_sections is None or not all(s['matches'] for s in self.entry_sections):
            raise ValueError('runtime snapshot requires verified original-loader execution')
        directory.mkdir(parents=True, exist_ok=False)
        payload = bytes(self.cpu.mem_read(0, 0x800000))
        (directory / 'local-first8m.bin').write_bytes(payload)
        manifest = {'schema': 1, 'kind': 'partial-emulator-runtime-diagnostic',
                    'not_a_camera_dump': True, 'not_a_restore_checkpoint': True,
                    'range': {'physical_start': 0, 'virtual_start': 0x80000000, 'bytes': len(payload)},
                    'sha256': sha256(payload), 'engine': report['engine'],
                    'inputs': report['inputs'], 'reason': self.reason,
                    'instructions': self.instructions, 'cpu': self._cpu_state(),
                    'mmio_words': {hex(k): v for k, v in sorted(self.registers.items())},
                    'limitations': ['Only first 8 MiB of 256 MiB modeled RAM; no other processor state.',
                                    'Registers retain model assumptions; no hardware observations are implied.']}
        (directory / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')

    def run(self):
        started = time.monotonic()
        error = None
        try:
            next_pc = RESET
            while self.reason is None:
                remaining = self.timeout_seconds - (time.monotonic() - started)
                count = self.max_instructions - self.instructions
                if remaining <= 0 or count <= 0:
                    break
                self.resume_pc = None
                self.cpu.emu_start(next_pc, 0, count=count, timeout=max(1, int(remaining * 1_000_000)))
                if self.resume_pc is None:
                    break
                next_pc = self.resume_pc
        except self.ucmod.UcError as exc:
            error = str(exc)
            if self.reason is None:
                self.reason = {"kind": "cpu_exception", "pc": self.cpu.reg_read(self.m.UC_MIPS_REG_PC),
                               "last_instruction": self.trace[-1] if self.trace else None, "error": error,
                               "cpu_state": self._cpu_state()}
        if self.reason is None:
            self.reason = {"kind": "execution_budget", "pc": self.cpu.reg_read(self.m.UC_MIPS_REG_PC)}
        sections = self.entry_sections if self.entry_sections is not None else self._sections()
        verified = self.entry_sections is not None and all(s["matches"] for s in sections)
        status = "entry_verified" if verified else "blocked"
        if self.continue_spu and verified:
            status = "host_result_emitted" if self.host_results else "runtime_blocked"
        return {
            "schema": 1, "test": "authentic Beaune IPL execution", "status": status,
            "firmware_entry_reached": self.entry_sections is not None, "all_sections_match": all(s["matches"] for s in sections),
            "loader": {"status": "entry_verified" if verified else "blocked", "entry_instruction": self.entry_instruction},
            "runtime": {"enabled": self.continue_spu, "host_results": self.host_results},
            "codec_ready": False, "reason": self.reason, "elapsed_seconds": round(time.monotonic() - started, 6),
            "instructions": self.instructions, "reset_pc": RESET, "entry_pc": ENTRY,
            "inputs": {"ipl_sha256": sha256(self.ipl), "firmware_sha256": sha256(self.firmware),
                       "descriptor_sha256": sha256(self.descriptor), "descriptor_words_le": self.words},
            "engine": {"name": "Unicorn", "version": self.ucmod.__version__, "base_cpu": "24Kc MIPS32r2",
                       "library": engine_library(),
                       "supplemental_instructions": dict(self.special_counts)},
            "assumptions": ["B0000054 reset value 0; 5C006200 strap value 0",
                            "B0000020/24 configurable interrupt masks reset to 0; no interrupts delivered",
                            "5C034000/4/10 read-modify-write mask registers reset to 0",
                            "5C008048/800C reset to 0: IPL returns B7100000 from link check and ignores it",
                            "linear device mapping with KSEG0/KSEG1 physical aliases",
                            "MTIC/MFIC local interrupt-control storage; no external IRQ delivery",
                            "70000000 is treated as Allegrex HALT, consistent with SPU idle-loop use; no synthetic wakeup",
                            "B1000044 retains the SPU-programmed control word; peripheral effects and IRQ delivery are not modeled",
                            "5C004320 interrupt mask resets to zero; SPU 800038a4 performs byte-swapped read/modify/write; no interrupt asserted",
                            "B0000050 journal timestamp uses executed-instruction count modulo 2^32; frequency and timer interrupts are not modeled",
                            "5C02A008 timer configuration resets to zero for SPU 8000f70c RMW; timer expiration and IRQ are not modeled",
                            "5C00A408 requested initialization completes before next read",
                            "DMA channel0 copies supplied host firmware into local RAM before setting done"],
            "progress_bytes": self.progress, "events": self.events, "dma_transfers": self.dma_transfers,
            "last_pcs": list(self.trace), "mmio_reads": {f"0x{k:08x}": v for k, v in self.read_counts.items()},
            "mmio_writes": {f"0x{k:08x}": v for k, v in self.write_counts.items()}, "sections": sections,
        }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("ipl", "firmware", "descriptor", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--max-instructions", type=int, default=50_000_000)
    parser.add_argument("--timeout-seconds", type=float, default=180)
    parser.add_argument("--continue-spu", action="store_true", help="after verified loading, run main SPU until its first unknown access/result")
    parser.add_argument("--runtime-snapshot", type=Path, help="new directory for first 8 MiB and diagnostic registers after verified SPU execution")
    args = parser.parse_args(argv)
    if not 1 <= args.max_instructions <= 500_000_000 or not 0 < args.timeout_seconds <= 300:
        parser.error("bounded execution requires 1..500M instructions and 0..300 seconds")
    if args.output.exists():
        parser.error("output already exists; choose a new JSON path")
    if args.runtime_snapshot and (not args.continue_spu or args.runtime_snapshot.exists()):
        parser.error("runtime snapshot requires --continue-spu and a new directory")
    try:
        probe = IplProbe(args.ipl.read_bytes(), args.firmware.read_bytes(), args.descriptor.read_bytes(),
                         max_instructions=args.max_instructions, timeout_seconds=args.timeout_seconds,
                         continue_spu=args.continue_spu)
        result = probe.run()
        if args.runtime_snapshot:
            probe.save_runtime_snapshot(args.runtime_snapshot, result)
            result['runtime_snapshot'] = str(args.runtime_snapshot)
        with args.output.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(result, stream, indent=2)
            stream.write("\n")
    except (OSError, ValueError, ImportError) as exc:
        parser.exit(1, f"beaune_mips: {exc}\n")
    print(json.dumps({"status": result["status"], "reason": result["reason"], "output": str(args.output)}))
    return 0 if result["status"] in ("entry_verified", "host_result_emitted") else 2


if __name__ == "__main__":
    raise SystemExit(main())
