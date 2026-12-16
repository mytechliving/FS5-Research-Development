# FS5 v4.02 Super Slow image-processing code

This is a human-readable view of the two `av-cam.bin` ranges used in the
current 2K/4K Super Slow finding. Addresses are canonical file offsets in the
raw ORIL image. Add runtime base `0x43541000` to obtain a runtime address.

This file is **annotated disassembly**, not recovered Sony source code. The
portable Rizin build used here does not include a C decompiler, and the raw
ORIL image has no normal symbol or function-boundary table. The pseudocode
below is an analyst reconstruction with deliberately unknown names.

## Mode-selection range: `0x3174d0..0x317530`

This code reads a mode at structure offset `0x21c` and dispatches four cases
on the second path. The first path logs the 4K Super Slow diagnostics.
The same 96 bytes occur in v4.03 at
`0x31762c..0x31768c`.

```armasm
003174d0  ldr    r3, [r5]
003174d2  ldr    r1, [r3, 0x44]
003174d4  cmp    r1, 1
003174d6  bne    0x3174e6
003174d8  ldr.w  r1, [r0, 0x21c]
003174dc  cmp    r1, 1
003174de  beq    0x3174ee
003174e0  ldr    r0, [0x317654]
003174e2  add    r0, pc                    ; 4K SSM image frame rate
003174e4  b      0x3174ea
003174e6  ldr    r0, [0x317658]
003174e8  add    r0, pc                    ; 4K SSM RAW output size
003174ea  bl     0x3e6df4
003174ee  movs   r3, 0x21
003174f0  b      0x31751a
003174f2  ldr.w  r1, [r0, 0x21c]
003174f6  subs   r3, r1, 1
003174f8  cmp    r3, 3
003174fa  bhi    0x317510
003174fc  tbb    [pc, r3]
00317500  .byte  0x0c, 0x02, 0x04, 0x06   ; four-entry branch table
00317504  movs   r3, 0x25                 ; mode value 2
00317506  b      0x31751a
00317508  movs   r3, 0x2b                 ; mode value 3
0031750a  b      0x31751a
0031750c  movs   r3, 0x2c                 ; mode value 4
0031750e  b      0x31751a
00317510  ldr    r0, [0x31765c]
00317512  add    r0, pc                    ; SSM image frame rate, shared suffix
00317514  bl     0x3e6df4                 ; diagnostic/log helper
00317518  movs   r3, 0x26                 ; mode value 1 / invalid fallback
0031751a  str    r3, [r4]
0031751c  ldr    r3, [r5, 0x50]
0031751e  ldr    r0, [r4]
00317520  ldrb.w r1, [r3, 0x5d]
00317524  bl     0x3163f4
00317528  mov    r8, r0
0031752a  cbnz   r0, 0x31753e
0031752c  ldr    r3, [0x317660]
0031752e  add    r7, sp, 0x15c
```

### Analyst pseudocode

```c
/* First path at 0x3174d0. */
if (object_state->field_44 != 1)
    log_diagnostic(/* 4K SSM RAW output size */);
else if (mode_owner->field_21c != 1)
    log_diagnostic(/* 4K SSM image frame rate */);
selected_mode = 0x21;
goto apply_mode;

/* Separate path at 0x3174f2. */
switch (mode_owner->field_21c) {
case 1: selected_mode = 0x26; break;
case 2: selected_mode = 0x25; break;
case 3: selected_mode = 0x2b; break;
case 4: selected_mode = 0x2c; break;
default:
    log_diagnostic(/* SSM image frame rate */);
    selected_mode = 0x26;
    break;
}

apply_mode:
*output_mode = selected_mode;
result = sub_3163f4(selected_mode, context->field_5d);
```

The branch-table bytes at `0x317500` are data. A linear disassembler renders
them as two meaningless instructions; they are shown explicitly above to avoid
that common misreading.

## Sequence range: `0x325ce0..0x325d68`

Why it matters: the code at `0x325d04/0x325d08` directly materializes the
address of `Sequence_SuperSlowMotion.cpp`. v4.03 has the same normalized
instruction sequence at `0x325e3c..0x325ec4`.

```armasm
00325ce0  cmp    r0, 0
00325ce2  bne.w  0x326db0
00325ce6  ldr    r1, [0x325d6c]
00325ce8  stm.w  sp, {r0, r8}
00325cec  add.w  r0, r4, 0xbc
00325cf0  mov    r2, r10
00325cf2  mov    r3, r11
00325cf4  bl     0x3e7b34
00325cf8  cbz    r0, 0x325d0e
00325cfa  b.w    0x326db0
00325cfe  ldr    r0, [0x325db8]
00325d00  movw   r2, 0x35b
00325d04  ldr    r1, [0x325dbc]
00325d06  add    r0, pc
00325d08  add    r1, pc                    ; Sequence_SuperSlowMotion.cpp
00325d0a  bl     0x3e6df4                 ; diagnostic/log helper
00325d0e  ldrb.w r3, [r4, 0xc48]
00325d12  cbz    r3, 0x325d2c
00325d14  ldr    r3, [0x325dc0]
00325d16  add    r3, pc
00325d18  ldrb.w r10, [r3]
00325d1c  cmp.w  r10, 0x3b
00325d20  ite    ls
00325d22  movls  r10, 0x11
00325d26  movhi  r10, 1
00325d2a  b      0x325d30
00325d2c  mov.w  r10, 1
00325d30  adds   r0, r5, 1
00325d32  add.w  r3, r4, 0x1c
00325d36  str    r3, [sp, 0x30]
00325d38  bl     0x5fbb08
00325d3c  mov.w  r8, 5
00325d40  movs   r3, 0
00325d42  stm.w  sp, {r3, r8}
00325d46  mov    r3, r10
00325d48  ldr.w  r1, [r4, 0x18c]
00325d4c  mov    r11, r0
00325d4e  ldr    r0, [sp, 0x30]
00325d50  lsl.w  r2, r11, 8
00325d54  bl     0x3e7b34
00325d58  cbz    r0, 0x325dc8
00325d5a  ldr    r3, [0x325dc4]
00325d5c  add    r3, pc
00325d5e  ldrb   r2, [r3]
00325d60  adds   r2, 1
00325d62  strb   r2, [r3]
00325d64  b.w    0x326db0
```

This second range is only a local control-flow excerpt. Its object layout,
callee names, and complete enclosing function have not been recovered, so a
C-like rewrite would imply more certainty than the evidence supports.

## Full analysis locations

- Raw v4.02 image:
  `firmware/unpacked-v402/firmware.tar_unpacked/0700_part_image/dev/nflasha3_unpacked_unpacked/av-cam.bin`
- Rizin project:
  `[local path removed]`
- Function/call/string exports:
  `analysis/retool/exports/fs5_avcam_v402/`
- Evidence and comparison:
  `docs/ORIL_AND_HIDDEN_FEATURE_TRACE.md`

The analyzed v4.03 equivalents are in the adjacent `fs5_avcam_v403` project
and export directory.
