# Test status and validation

| Observation | What it establishes |
| --- | --- |
| Stock HD clips decoded as 1920 × 1080, 10-bit 4:2:2. | A reference for stock AVC packaging and output. |
| Stock QFHD advanced through AVSC setup after the Class 10 virtual-card change. | Original control-path progress. This trial did not produce SD write extents or a clip. |
| Isolated sequence generation signaled profile 122, UHD dimensions, 4:2:2 and 10-bit depth. | The tested setup can write those fields to an SPS. |
| A physical experimental firmware update was followed by a boot failure. The tested package departed from stock container constraints. | A failed physical trial and a plausible cause. A physical boot log or storage readback is needed to establish the failing boot stage. |
| Passive USB and Multi Terminal checks failed to yield a boot log. | The tested external paths did not expose a verified FS5 console. |

## Public emulator reproduction

The public overlay was applied to a clean QEMU source checkout at the pinned revision and built for ARM system emulation. A separately supplied v4.03 logical backup extracted with the pinned fwtool revision produced the expected stock boot hashes and six validated application load entries. The fresh QEMU binary passed the stock shell smoke test, provisioned a new virtual NAND with a full 506,462,208-byte readback, and reached the stock application handoff with a nonblank 640 × 480 panel image. This smoke run did not verify the interactive UI or generate recorded video. [Reproduction commands](../emulator/README.md)

## Acceptance criteria for a recording claim

1. Capture a clip from the tested firmware through the documented recording path and independently verify its origin.
2. Read the actual file back from the emulated or physical SD card after normal recording finalization.
3. Verify the AVC SPS, MXF descriptors, decoded dimensions, chroma and bit depth. Check timestamps and playback across the complete clip.
4. Use a controlled source pattern that varies the low two sample bits and verify that the variation survives to the encoder input and decoded output. Measure picture-essence bitrate from the recorded file.
5. Repeat a stock control and record version, tool revisions, experimental inputs, output hashes, and any modeled components. Before packaging a camera RAM modification, verify application, removal, and a repeatable physical recording.

The published tests exercise a synthetic metadata fixture. They serve as parser tests, and the fixture has no encoded pictures.
