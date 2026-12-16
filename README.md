# Sony FS5 recording pipeline research

Independent research on the Sony PXW-FS5. The primary goal is internal **3840 × 2160, 10-bit 4:2:2 XAVC recording to SD**. This repository contains the research archive, the QEMU emulator source, and offline analysis tools. A working UHD 10-bit recording patch, a camera-produced sample, and a validated installer are still outstanding.

## Current status

| Area | Observation | Open question |
| --- | --- | --- |
| Stock formats | Sony specifies 8-bit 4:2:0 QFHD and 10-bit 4:2:2 HD. | Preserve the HD precision through a UHD-sized path. |
| ARM control path | The application record entry, media check, and AV-CAM dispatch were observed in QEMU. The virtual Class 10 SD card allowed stock 60 Mb/s QFHD to reach AVSC command 0. | Follow setup through encoder start, encoded access units, and SD finalization. |
| Beaune and AVC | Isolated runs mapped sequence configuration and produced a synthetic UHD 10-bit 4:2:2 SPS. | Determine whether native UHD picture buffers preserve the advertised precision. |
| Camera testing | An experimental update was followed by a boot failure. External USB and Multi Terminal diagnostics yielded no boot console. | Establish the boot failure location and recover the test camera before further live recording trials. |

[Sony stock recording specifications](https://www.sony.com/electronics/support/professional-camcorders-handheld-camcorders/pxw-fs5/software/mpengb00000075).

See the [research archive](docs/research/README.md), [working-status chronology](docs/research/working-status.txt), [pipeline map](docs/recording-pipeline.md), and [test status](docs/status.md).

## Run the emulator

The QEMU overlay builds on Linux or WSL. The guide covers the pinned source checkout, stock shell boot, virtual NAND provisioning, and camera application startup with your own FS5 files. [Emulator build and run guide](emulator/README.md)

## Source tools

- `tools/media/fs5_mxf_headers.py` inventories AVC format fields across a folder of locally supplied MXF clips using Python's standard library.
- `tools/media/verify_fs5_clip_decode.py` performs a strict decode of a locally supplied clip and records stream and frame properties. Install the optional media dependencies with `python -m pip install -r tools/media/requirements.txt`.
- `tools/fs5_uno_capture/` contains the Arduino Uno receive-only edge recorder used in bench diagnostics. It records signal transitions and leaves serial protocol interpretation to the analyst.

```sh
python tools/media/fs5_mxf_headers.py /path/to/local/clips
python tools/media/verify_fs5_clip_decode.py /path/to/local/clip.mxf --origin emulator --output /path/to/local/report.json
python -m unittest discover -s tests
python scripts/check_public_tree.py
```

The clip origin is a caller label. An SPS or successful decode cannot establish camera provenance or sensor sample precision. Use the [verification criteria](docs/status.md) for those claims.

## Tools, AI agents, and skills

- **OpenAI Codex** was used for research assistance, analysis scripts, emulator instrumentation, verification, and repository preparation.
- **DeepSeek** is credited based on maintainer attribution. The public record does not identify a specific model release or assign particular findings to it.
- **Qwen3.5-9B** was identified by the maintainer as a local model available to the project. A verified contribution is undocumented.
- **Reverse Engineer Anything (REA)** and the **Firmware Reverse Engineering** skills supported native binary inspection, static analysis, extraction, Ghidra reverse engineering, and firmware emulation. Individual findings depend on the underlying instruction, replay, or hardware evidence.
- **QEMU**, **Unicorn**, **Ghidra**, **Capstone**, **Python**, **PowerShell**, **FFmpeg**, **PyAV**, **Arduino CLI**, and Windows Plug and Play diagnostics were used across emulator, recorded-media, and bench work.

Third-party tools are linked in the [project outline](docs/project-outline.md). Sony product names identify the hardware and formats under study. See [publication and rights notes](docs/publication.md) for the source-only boundary.
