# Executing the stock Beaune IPL

`tools/beaune_mips.py` runs the original, hash-checked `ipl.bin` at MIPS reset
VA `0xBFC00000`. The IPL itself reads and decompresses `firmware.bin` through
modeled DMA using the original firmware bytes.

The initial milestone is entry at `0x80000300` with all nine loaded-section
SHA-256 values matching the independently extracted files. An end-to-end run
reached that milestone using the stock ARM driver's upload. Live mailbox
communication, the video engines, and frame encoding remain incomplete.
Validation results

## Running

The Beaune runner uses Python with Unicorn **2.1.4**. It accepts the ARM driver's
upload snapshot (`ipl.bin`, `firmware.bin`, and `descriptor.bin`). The descriptor
is 36 bytes at endpoint offset `0x1FC05FD0` in the original ARM byte order.

```sh
python tools/beaune_mips.py \
  --ipl /private/upload/ipl.bin \
  --firmware /private/upload/firmware.bin \
  --descriptor /private/upload/descriptor.bin \
  --output /private/new-ipl-report.json
```

The output must be a new file. The default limits are 50 million instructions
and 180 seconds. Exit 0 indicates verified loader entry. Exit 2 preserves the
execution report and the point where the probe stopped. Exit 1 indicates
invalid inputs or a missing dependency.

`--continue-spu` optionally continues executing the same loaded main SPU. Its
report preserves `loader.status` and the hashes observed at entry, even if the
SPU subsequently modifies its data. Execution stops at the next unmodeled
access/instruction, budget, or an actual write to HCM result-push register
`0x5C004084`. The report records a captured result as register words and in
both byte orders. The MBP and ESP execution blocks remain unimplemented.
Their release writes appear in the report with `executed: false`.

## Instruction and device scope

Unicorn supplies MIPS32r2 execution using its 24Kc CPU model. The stock code
also uses `MTIC`, `MFIC`, and `WSBW` encodings from the Allegrex instruction family.
Their narrow semantics are handled explicitly, including supported jump delay
slots, without changing the instruction bytes. Unknown extension register banks
and conditional-branch extension delay slots stop rather than silently execute
incorrectly. GNU's [binutils opcode table](https://sourceware.org/pipermail/binutils/2024-July/135839.html)
identifies the encodings; the [GCC instruction definition](https://gcc.gnu.org/pipermail/gcc-patches/2025-September/695777.html)
identifies WSBW as a 32-bit byte swap.

The bounded loader model provides:

- Local RAM and IPL SRAM with cached and uncached MIPS aliases. The probe uses
  explicit device mappings for this boot sequence.
- Interrupt-control register-zero storage, without external interrupt delivery.
- Initialization request bit 0 at `0x5C00A408` clearing before its next read,
  matching the IPL's write/poll sequence at `0x9FC03040..50`.
- Eight 64 MiB host translation entries at `0x5C008C00`, programmed by the IPL.
  The direct aperture and DMA read only bytes within the supplied firmware.
- The observed DMA channel-zero configuration `0x731` uses source `0x5C018284`,
  destination `0x5C018298`, byte count `0x5C0182B0`, request `0x5C0182C4`,
  completion/acknowledgment `0x5C018030/38`. Completion follows the actual copy.
  Other configurations stop.

Explicit reset assumptions are zero at `0xB0000054`, strap `0x5C006200`, and
the read-modify-write mask registers `0x5C034000/4/10`. The probe also starts
`0x5C008048/800C` at zero. With those values, the original link-check routine
returns `0xB7100000` and its caller continues. The report lists these reset
assumptions.

Unicorn's general MIPS memory-access hooks caused an independently reproduced
spurious reserved-instruction exception at an ordinary JAL. The harness uses
dedicated MMIO callbacks instead. Focused tests exercise actual instruction
execution, byte ordering, delay slots, and rejected input layouts. Stock images
remain private inputs and are not included in the tests or repository.
