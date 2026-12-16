# Project outline

## Objectives

1. Record an internally encoded 3840 × 2160, 10-bit 4:2:2 XAVC clip to SD on the PXW-FS5.
2. Investigate DCI 4K (4096 × 2160), higher internal data rates, true 24.000 fps, and additional picture profiles. The historical rate goal was written as “over 100 MB/s”. Preserve that unit as a goal while reporting observed Sony rates in Mb/s.
3. Trace the end-to-end recording path, reproduce useful stock controls in an emulator, and document each claim with its evidence and limitations.
4. Validate a reversible RAM-only modification on known firmware and verify the resulting camera-made recording before providing an installer.

## Research areas

| Area | Investigation |
| --- | --- |
| Sensor and front end | Track geometry, cropping, frame timing, and precision through source DMA, DFE, and downstream surfaces. |
| Frame transport | Match YC plane addresses, line pitches, packing, ownership and completion through the VIO/AIF path. |
| Recorder | Follow mode selection, media admission, AV-CAM open/start, and the ARM-to-Beaune command exchange. |
| Encoder | Relate requested preset, sequence fields, encoder input precision and access-unit completion. |
| MXF and SD | Observe writer finalization, read back the file and verify the actual picture essence. |
| Emulator | Compare stock HD and UHD, distinguish original firmware execution from modeled peripherals, and log the first missing boundary. |
| Hardware recovery | Establish the boot stopping point with read-only evidence before selecting a recovery procedure. |

## Repository layout

- `docs/` holds the pipeline map, historical and current research, test status, and public artifact policy.
- `emulator/` holds QEMU and optional Beaune peer source, build scripts, provisioning, and tests.
- `tools/media/` holds analysis tools for user-supplied MXF files.
- `tools/fs5_uno_capture/` holds the receive-only Arduino sketch.
- `scripts/` holds a public-tree check for the Git index.
- `tests/` holds synthetic format-parser coverage.

External dependencies are obtained from their publishers. [QEMU](https://www.qemu.org/) · [Unicorn](https://www.unicorn-engine.org/) · [Ghidra](https://github.com/NationalSecurityAgency/ghidra) · [Capstone](https://github.com/capstone-engine/capstone) · [REA](https://github.com/morluto/rea) · [FFmpeg](https://ffmpeg.org/) · [PyAV](https://github.com/PyAV-Org/PyAV) · [Arduino CLI](https://github.com/arduino/arduino-cli)
