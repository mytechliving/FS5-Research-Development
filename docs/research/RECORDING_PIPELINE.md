# FS5 v4.03 recording pipeline

The latest 4K investigation traces the physical UHD sequence failure, the HFR ring through wraparound and the DCI Long GOP MXF writer. It includes a playable host-generated DCI 10-bit 4:2:2 comparison clip. [4K frame input, burst memory and MXF packaging](4K_FRAME_INPUT_AND_MXF.md)

The function workbook indexes `av-cam.bin` by address, purpose, evidence and subsystem. Its high-speed capture sheet covers the sensor-side burst buffer. The companion archive contains the instructions, pseudocode and cross-references for tracing individual functions. Open the workbook · Download the detail tables · OpenGate and FS5 high-speed buffer findings

This map follows the internal 3840×2160 XAVC Long GOP path. The reference
for 10-bit 4:2:2 is stock XAVC HD. AVCHD specifies 8-bit 4:2:0 video
and provides a separate HD control. [Sony FS5 recording specifications](https://pro.sony/ue_US/products/handheld-camcorders/broadcast-pxwfs5-pxwfsk-workflow), [AVCHD format specification](https://www.avchd-info.org/format/index.html)

The inspected `av-cam.bin` has SHA-256
`50b9fe88e23f0622517e94f27b1a5bfb1aa83f470f47ba16f85ee97f2ac33b5f`.
Its image base is ARM VA `0x43541000`. The addresses in the recording
table are ARM VAs with the Thumb bit cleared. Offsets in shared libraries
and the preset table are file offsets.

## Sensor driver and simulated image source

The firmware RTTI at file offset `0x7B05C1` identifies
`Camera::Imager::IMX110::C_ImagerCtrl_IMX110`. Vtable `0x44051C48` links
through RTTI `0x44075308`. Its initialization slot at `+0x18` points
to Thumb routine `0x43714824` (file offset `0x1D3824`). This identifies
the stock driver family. The sensor package marking and physical ADC
precision remain unverified. Sony describes the physical sensor as
Super 35 Exmor CMOS. [Sony PXW-FS5 specifications](https://www.sony.com.hk/press/pdf/2015100702_e.pdf)

The emulator's sensor pipeline
and image loader
implement the current preview source. They process a 384×216 RGGB grid,
apply the stock firmware's color matrix and gamma, and publish 8-bit
resize/preview samples. The 11-bit arithmetic scale is an intermediate
in the simulation. P6 imports accept maxval 255. The physical sensor
link and DFE private RAW packing remain open. The verified preview DMA
path is described in [Simulated image source](VIDEO_SIGNAL.md).

## Maximum stock sensor window and DCI 4K

Sony lists approximately 11.6 million total photosites and 8.3 million
effective pixels for internal 3840×2160 recording. Its optional SDI RAW
output supports 4096×2160 at 12 bits. DCI adds 256 columns at the same
height, increasing the picture area from 8,294,400 to 8,847,360 pixels
(6.7%). The total photosite count alone does not specify the dimensions
of the physical array or how much of it can produce image data.
[Sony launch specifications](https://www.sony.com/ja/SonyInfo/News/Press/201509/15-075/),
[Sony RAW shooting documentation](https://pro.sony/en_CA/insight/filmmaking-tips/broadcast-fs5-advanced-shooting-tips)

The v4.03 IMX110 constructor at `0x43713840` registers 25 mode IDs from
`0x44074AC4`. The geometry table is at `0x43C18908` (file `0x6D7908`),
with 72-byte rows and width and height at `+0x1C` and `+0x3C`. Its largest
active window is mode `0x0B`, **4096×2160**. The other distinct active
windows are 3840×2160, 1920×1080, 1920×432, and 960×216. Native routine
`0x43B2B250` copies these fields to `+0x2C` and `+0x4C` of the 100-byte
runtime rows at `0x43EEFC88`. All 25 dimension pairs match in
`fs5-ram.bin`, `fs5HD24pram.bin`, and `fs5-4k24p-ram.bin`.

The DCI imaging descriptor selected by `0x43709728` is at `0x43C14AFC`
(file `0x6D3AFC`). It contains 4128×2174 at `+0x00`, 4104×2172 at `+0x08`,
and 4096×2160 at `+0x10` and several later crop fields. These larger
geometry fields describe intermediate extents. The stock tables only
establish active readout through 4096×2160. The full physical array and
any usable photosites outside that window remain unverified.
v4.03 geometry probe,
Probe results

### Internal DCI recording

The offline probe executed the original ARM routines with the stock
XAVC-L format and the following dimensions.

| Internal stage | 3840×2160 | 4096×2160 |
| --- | --- | --- |
| AVC preset selector `0x4360CFB4`, timing IDs 2, 3, 6 | UHD rows 39–41 | HD rows 30–32 |
| VIO activation `0x436150F8`, timing keys 0, 1, 2 | Success, VIO modes 2, 1, 0 | Returns 2 before sending activation |

The VIO lookup checks exact dimensions and timing against 16 rows at
`0x43BEDDEC` (file `0x6ACDEC`). SDI RAW uses a separate resource command.
Internal DCI needs a VIO mode that delivers 4096-wide frames, a matching
AVC preset, and consistent MXF metadata. The AVC command's one-byte
macroblock width field fits 4096 exactly (`+0x09` = `0xFF`).

The original Beaune SPS writer emitted a synthetic 4096×2160 High 4:2:2
10-bit header. That probe verified header generation only. The fixture
signals Level 5.1 at 29.97p, which exceeds that level's macroblock-rate
limit at 4096×2160. The 23.976p and 25p rates fit that limit. At 29.97p,
the stream needs at least Level 5.2 based on macroblock rate alone.
The first internal DCI experiment can use 23.976p to stay within the stock
UHD preset's level while testing frame delivery and encoding separately.
Beaune DCI SPS results,
[ITU-T H.264 Annex A](https://www.itu.int/rec/dologin_pub.asp?id=T-REC-H.264-202408-I%21%21PDF-E&lang=e&type=items)

## 23.976p RAM-only recording candidates

| Mode name | Picture | AVC profile and sample format |
| --- | --- | --- |
| XAVC 10-Bit QFHD | 3840×2160 | High 4:2:2 (122), 10-bit 4:2:2 |
| XAVC DCI 4K | 4096×2160 | High (100), 8-bit 4:2:0 |

Both candidates use 24000/1001 fps and Level 5.1. High profile 100
requires 8-bit samples. High 4:2:2 (122) follows the stock XAVC HD
reference for the 10-bit mode. The synthetic headers used a nominal
100 Mb/s NAL HRD rate. [ITU-T H.264 Annex A](https://www.itu.int/rec/dologin_pub.asp?id=T-REC-H.264-202408-I%21%21PDF-E&lang=e&type=items),
23.976p Beaune headers

Stock **2160/24p 100Mbps** already selects the needed cadence. In
`av-cam.bin`, timing ID 6 selects sequence row 41, file `0x6A7510`.
The command carries 5005 ticks at `+0x18` and a time scale of 240000
at `+0x1C`. The stock Long GOP picture descriptor at `libdiablo.so`
file `0x446028` also produced `24000/1001` at frame-rate enum 2.
That descriptor still signaled 8-bit QFHD.

The original v4.03 command builder at `0x4360D2C4` propagated the QFHD
profile byte (`+0x0B = 0x7A`) and DCI macroblock width byte
(`+0x09 = 0xFF`). The updated probe also executes the ARM sequence
wrapper to the `0x43AA1D02` handoff, checks the command bytes, and
verifies exact restoration of the stock QFHD and DCI fallback commands.
ARM command probe results

The outstanding frame and recorder dependencies are specific to each mode.

- **QFHD** needs a verified 10-bit encoder input surface and matching Long
  GOP MXF descriptors. The stock 8-bit preview samples cannot validate
  source precision.
- **DCI** needs the 4096×2160 imaging mode connected to the internal
  frame-transfer path. Stock VIO rejects that size. The stock codec
  selector `0x43623304` also routes a synthetic 4096×2160 XAVC-L request
  to Zima, while 3840×2160 selects Beaune as the primary codec. DCI
  needs a working encoder route and matching MXF geometry.
  Codec route probe results

The OpenGate pattern calls for a one-shot helper that applies its changes
to the running image and retains original bytes for an explicit restore.
The supplied FS5 captures place the `av-cam.bin` image at physical
`0x83541000` and virtual `0x43541000`. The physical FS5 verified the RAM
patch, restoration, and helper launch from a read-only SD card. The
patched recording attempt stalled and required a power pull.
Physical test result

### DCI 10-bit through Beaune

The High 4:2:2 experiment keeps the request at **4096×2160, 24000/1001 fps**.
The original ARM hardware matcher selects Beaune (`1`) when the XAVC-L
rule at `0x43EB29C4` is retargeted from 3840 to 4096 in isolated RAM.
The timing-6 AVC comparison at `0x4360D098` similarly selects row 41
after its immediate operand is changed to 4096. Both changes temporarily
retarget existing UHD rules during the test. The probe restores the
original rules and verifies both stock routes again.
Codec route results

| ARM sequence field | DCI 10-bit value | Meaning |
| --- | --- | --- |
| `+0x09` | `0xFF` | 256 macroblocks per line |
| `+0x0B` | `0x7A` | High 4:2:2 profile 122 |
| `+0x3C` | `1` | 10-bit selector |
| `+0x3D` | `1` | 4:2:2 selector |

The ARM handoff emits a 64-byte sequence command with command ID `0x11`.
The probe models the receiver's per-word byte reversal, then runs
Beaune's original ID lookup `0x800295C8`, adapter dispatcher `0x800407B8`,
and SPS parser/writer. The adapter yields `7A 33 FF 86 01 01`, and the
resulting header reports **4096×2160, 23.976p, High 4:2:2 (122), 10-bit,
Level 5.1**, at a signaled 99,999,744 bits/s. Toggling the last two
selectors independently at profile 122 changed chroma and depth as
expected. The PCIe mailbox and DMA transport are outside this test.
ARM-to-Beaune results

The separate VIO probe temporarily admitted 4096×2160 in the native
activation lookup. Each resulting activation packet was byte-for-byte
identical to the corresponding UHD packet. The downstream AIF table
at `0x43C2AA3C` still supplied the original transfer-register values.
For the mode-0 row keyed by `+0x1C = 1` and `+0x28 = 0`, the native
address builder placed the second buffer address 3840 bytes after the
first. The MMIO writer accepted a 4096 register value in emulator memory.
The physical register width and sample packing remain unverified.
Per-frame submission at `0x4361553C` sent the buffer address without
width or pitch in its 12-byte packet. A usable DCI 10-bit recording
therefore still depends on programming and verifying the actual DCI
surface geometry and sample packing. VIO and AIF probe results

## Record request and frame transfer

The body START/STOP switch is GPIO0.10. The input row emits physical key
`0x01F0`, which maps to `libObj.so` logical event `0x15020030`.
In the stock QFHD emulator control, the input worker sent the key to
user-space queue `0x7A804C` at `0xA38F08`. The repeat worker received it
at `0xA39096`, then sent event `0x15020030` to `0x7AE021` at `0xA3959E`.
All four test edges reached the queue worker at `0xA3734C` and the
callback at `0x453D18` through `BLX r3` at `0xA3721C`. The callback
constructed press event `0x15020032` and release event `0x15020031` at
`0x453C84`, then passed both to the application event queue at
`0x453CAE`. The control recorded zero entries into `ProcRecStart`,
`MprIf::RecStart` and AVSC dispatch. The recorded addresses here are
relative to the original `libObj.so` image. Working status

View 7 mapped the press to local action 7 at `0x7566A6`, and the view
dispatcher combined them into `0x13007007`. The movie-record view called
`View::requestApplicationExecute` at `0xA1622C` from the media-model route
at `0x75C49E`. The application handler for `0x11004003` is `0xA2057C`.
It resolved model `0xC7` and dispatched `0x120C701F` through `0xA1D662`.
Both requests returned zero to the dispatcher, with no recorder-entry
trace or virtual SD writes. This narrows the unresolved input boundary
to the movie-record model and the routines it calls.

The active model was `model/MOVIE_REC_MULTI_CTRL`. Its handler
`0x47302C` admitted `0x120C701F` through the model event table and
called `0x60A680`. The controller decoded command `0x1F` in state
`0x0C`, then called `GuardRecStartMultiInh` through `0x60C4CC`.
The first press was inhibited because middleware readiness byte
`controller+0x2EC` was zero at `0x6026D2`. A later press passed
middleware readiness and was still inhibited in the subsequent
feature check. Guard and completion evidence

The userspace recorder prepares the media/codec request through
`libmpr.so`. Its content-to-recorder lookup is at `0x39E494`, and its
recorder-to-message lookup is at `0x502458`. Both lookups were executed
against the v4.03 library in the preset probe.

| Stage | v4.03 ARM VA | Data to inspect |
| --- | --- | --- |
| AVSC dispatcher | `0x43636880` | Message at `r1`; command u16 at `+0x02` and parameter pointer at `+0x04` are instruction-confirmed. Command 0 passes bytes `+0x10/+0x14` to `0x43618390`; derived codes 5/6 map to manager mode 1, codes 10/11 to mode 3, followed by state selection and `0x43AAF3D2`. Mode meanings and link to AVC profile remain unresolved. Command 1 also uses `+0x10` in a notification record and passes `+0x14` as notification type. |
| Encoder open | `0x43636744` | Command 0 target. Configures elementary-stream rings and codec selection, then publishes internal API `0x30`. |
| Encoder start | `0x4363652C` | Command 1 target. Copies ring start addresses and indexes, then publishes API `0x80` through `NtfyEncStart` at `0x4361B394`. |
| Hardware route | `0x43623304` | `McSyncSetMode::SetHardWareInfo` chooses the codec slots using stream geometry and format. The logged IDs are 0 for Zima, 1 for Beaune, and 2 for none. A synthetic v4.03 UHD XAVC-L descriptor selects primary Beaune (1) and secondary Zima (0). |
| Encoder activation | `0x4360F4AC`, `0x4360E498`, `0x43611550` | External activation, external Record request, and internal activation command respectively. The external start structure carries file format at `+0x80`. |
| AVC sequence setup | `0x4360CFB4` → `0x4360D2C4` → `0x4360E010` | Selects and copies the 64-byte AVC preset, applies rate fields, and builds the sequence request. The request goes through `0x43AA1D02`. |
| Incoming YC frame | `0x43620374` → `0x43620090` | Message `0x0102` delivers a frame to `McPinMain::SetYcData`. Inspect the descriptor before it enters the codec path. |
| VIO/AIF submission | `0x4361553C` | `McVioCtrlEnc::ExecuteTrans` gets the address at descriptor `+0x3C` via accessor `0x43A8774A`. The 12-byte VIO send helper is `0x436154AC`. |
| Encoded output | `0x4360FE24` | `ExCodec::NotifyEncWritePointer` reads AU index, subtype and pointer. The video and audio events are `0x67` and `0x68` via `0x4362CCDC`. |
| Status and completion | `0x43AA8BE8`, `0x43AB915A` | AVSC status response and encoder-unit completion. Encoded output progress requires the AU path above. |

The AVSC dispatcher and its branch table were checked against raw Thumb
instructions; the focused command map is in
`avsc-encoder-command-dispatch-20261206.txt`.
The message producers and semantic mapping of envelope fields remain open.
The selected activation, hardware-route, YC and VIO
functions were independently cross-checked previously. The table maps
interfaces. The ordering of an entire successful recording remains to be
captured. The earlier v4.02 recording analysis
tracks the MXF writer in `libdiablo.so` and provides the matching-header
prototype. Verify its shared-library coordinates against the corresponding
v4.03 image before adding them to a live trace.

## Internal file formats

Nine calls to the stock v4.03 AVC selector used timing IDs 2, 3 and 6
with the corresponding widths and file format. These are internal
selector IDs. The AVC table is at file offset `0x6A6AD0` and VA
`0x43BE7AD0`. Each row has 64 bytes. Bytes `+0x08` through `+0x0B`
encode macroblock height minus one, macroblock width minus one, level
IDC and profile IDC.

| Format | Content → recorder → file format | Rows | Coded dimensions and AVC preset |
| --- | --- | --- | --- |
| AVCHD, 1920-wide | `0x8` → 1 → 1 | 5, 7, 9 | 1920×1088, High (100), level 4.0, `43 77 28 64` |
| XAVC HD | `0x800` → 9 → 6 | 30, 31, 32 | 1920×1088, High 4:2:2 (122), level 4.1, `43 77 29 7A` |
| XAVC QFHD | `0x800` → 9 → 6 | 39, 40, 41 | 3840×2160, High (100), level 5.1, `86 EF 33 64` |

Those three recorder paths use message ID `0x20`. The 1088-line coded
height includes macroblock padding. Stock Full HD displays at 1080 lines.
Stock QFHD uses 8-bit 4:2:0. Stock XAVC HD uses 10-bit 4:2:2. [Sony FS5 recording specifications](https://www.sony.jp/products/catalog/SPC_PXW-FS5.pdf)

The lookup also accepts MXF_SSTP (`0x1000` → 10 → 7) and MXF_HD422
(`0x2000` → 11 → 8). Formats 7 and 8 use the separate table at
`0x43BE54D8` and builder `0x4360D568`. The tested start mapper rejects
MXF_AVC_INTRA (recorder 8) and MXF_HD420 (recorder 12). Mapper acceptance
alone gives no evidence of menu availability or a recordable mode.

## Running emulator

The regular Windows launcher was running with SensorInput and Sd64,
which presents the 64 GiB Class 10 FAT32 image. In the live shooting
view, pressing Record through the browser produced Sony's unsupported
media dialog in XAVC HD. The panel was already reporting 0 minutes.
This observation used the normal emulator session with no debugger.
Live Record result

A separate stock guest with a fresh 64 GiB Class 10 FAT32 image reached
the shooting view. A 25-second bounded debugger trace captured physical
key `0x01F0` at the input driver's send site `0x3F088B94` with OSAL
queue `0x007A0020`. None of the armed AVSC encoder request, activation,
YC/VIO transfer or AU output points fired in that window. The live
unsupported-media dialog and the private trace place the next useful
test at the media gate and the AVSC boundary. The private guest used
normal Record input and exited cleanly. Runtime probe, Runtime trace

The current SD limitation blocks the baseline XAVC recording test.
Sony specifies exFAT for XAVC, and the emulator's separate exFAT
and UHS results are recorded in [Virtual SD card](sd-card.md).
The optional Beaune device currently validates the firmware upload
and boot transport. Frame encoding and result DMA are further stages.
Beaune emulator scope

## Physical after-Record RAM evidence

Three user-supplied captures requested `0x40000000` bytes starting at
`0x80000000`. The manifests and SHA-256 digests match. Acquisition read
the camera sequentially over 142–193 seconds, so the retained objects
and frame buffers need independent corroboration. The plain
`fs5-ram.bin` capture has zero encoder and VIO geometry in the same
objects. The table uses the captures acquired after Record.

| Capture | Retained ARM command preset | AVC SPS and decoded native I-frame | Retained AIF configuration |
| --- | --- | --- | --- |
| XAVC HD at 50 Mb/s | Row 32, quality key `0x34` | 1920×1080, High 4:2:2 (122), 10-bit 4:2:2 | Row 47, mode `0x12`, same base for both address fields |
| XAVC QFHD at 100 Mb/s | Row 41, quality key `0x32` | 3840×2160, High (100), 8-bit 4:2:0 | Row 10, mode 2, second address = first + 1920 bytes |
| XAVC QFHD with SD card | Row 41, quality key `0x32` | 3840×2160, High (100), 8-bit 4:2:0 | Row 10, mode 2, second address = first + 1920 bytes |

Both the SPS and resident MXF header report 24000/1001 fps. Native I-frames
decoded as `yuv422p10le` for HD and `yuv420p` for QFHD. The HD dump
also contains eight byte-identical QFHD picture packets from the earlier
QFHD SD-card capture. The old packets survived the mode change in RAM.
The report includes the current-mode matches and residual-packet comparison.
Encoded-output review,
Full SPS and MXF results

The recording state is retained in the encoder at `0x43E18A88`, with its
sequence row at `+0x17B4`. The VIO object at `0x43E3C998` independently
retains the same dimensions at `+0x2B0`. The codec route cache at
`0x43EB2568` records Beaune as primary in all three dumps and matches
the captured mode's geometry. This includes the HD capture. The earlier
HD-to-Zima result used a synthetic request. The physical captures establish
retained routing and output, with per-frame hardware activity outside their
scope. Pipeline state review

The AIF object at `0x43FA97CC` retains the original 84-byte driver row
and a source address pair. The first address matches one of the YC
descriptors retained at the ring pointed to by VIO `+0x268`. Both
QFHD dumps use the same mode 2 transfer geometry and 1920-byte address
displacement. QFHD buffer addresses differ by multiples of 8,294,400
bytes. Each inspected buffer has the `FC FF` marker at bytes 6–7 of
all first 64 aligned 64-byte blocks. The HD buffers have the same
marker. Those markers match the observed DCD block pattern, so buffer
spacing alone cannot identify unpacked sample depth. The linked SSYC
metadata retains the appropriate HD or QFHD dimensions. The sampled
type-0 payload's format bytes at `+0x2E–0x37` match across HD and QFHD.
Their sample-packing meaning remains unresolved. The ring was empty at
its captured head, and these addresses came from retained slots.

QFHD with High 4:2:2 remains a credible candidate. The samples establish
stock QFHD frame transfer and genuine 10-bit HD output, and the earlier
Beaune experiment establishes 10-bit QFHD command and header handling.
The remaining test is to determine the component precision in the QFHD
YC blocks feeding the mode 2 AIF driver, then encode and read back a
controlled low-bit pattern. The saved ARM DDR does not include the live
Beaune mailbox or its private DDR.

### Physical Beaune sequence commands

Both supplied 4 KiB reads at host PA `0x60502000` passed their size and SHA-256
checks. Beaune's handler at MIPS `0x8002DDD4` copies the incoming sequence
command into a two-slot log before forwarding event `0x8303`. Each slot
starts with a 4-byte counter followed by the command. In both captures,
the command at page offset `0x1B4` has route word `0x80000000` and matches
the named recording mode. The `0x80000001` QFHD entry at page offset `0xB0`
is byte-for-byte identical in both files, including its counter, and is
retained history in the HD capture.
HD manifest,
QFHD manifest

| Command field | XAVC HD | XAVC QFHD |
| --- | --- | --- |
| Geometry in macroblocks | 120 × 68 (1920 × 1088 coded, cropped to 1080 in the SPS) | 240 × 135 (3840 × 2160) |
| AVC profile and level | High 4:2:2 (122), 4.1 | High (100), 5.1 |
| Chroma and depth selectors | `1/1` (10-bit 4:2:2) | `0/0` (8-bit 4:2:0) |
| Timing ticks and time scale | `5005/240000` (24000/1001 fps) | `5005/240000` (24000/1001 fps) |
| Signaled NAL HRD rate | 49,999,872 bits/s | 99,999,744 bits/s |

For the offline SPS checks, use the 64 bytes at `0x1B4` from the QFHD page,
restore the command ID at `+0x01` from receive index `0x0A` to `0x11`,
and reverse the bytes of each 32-bit word for the `arm_submission` input
to `fs5_beaune_sps_probe.probe`. The stock bytes produced the expected QFHD
8-bit SPS. A copy with `+0x08 = 0x7A` and `+0x3E/+0x3F = 1/1` in receive
byte order produced a QFHD 10-bit 4:2:2 SPS. Also setting the macroblock
width at `+0x0A` to `0xFF` produced a DCI 10-bit 4:2:2 SPS. Both retained
the stock timing and HRD rate. The replay preserves the received command's
other fields, including ARM-order byte `+0x15` (`0x01` in the hardware
log and `0x0B` in the earlier fixture). The replay's encoder context has
one reference frame, while the decoded stock SPS signals two. Encoder
input precision, physical encoding, and the DCI frame transfer remain open.

## What the A6000 runtime mods establish for the FS5

The A6000 look kit has separate discovery and application tools. The two
Python scanners open a host-side firmware file in binary read mode. Running
them on the extracted FS5 v4.03 image yielded 38 distinct strings matching
the gamma/log filter and 45 candidate ramps with the default LUT threshold.
The source SHA-256 matched before and after. Some string hits are ordinary
log messages. A ramp's shape alone does not identify the active ISP curve.
Gamma scanner · LUT scanner

| Tool or experiment | What it changes | Evidence |
| --- | --- | --- |
| A6000 `check_map.sh` | Reads the on-camera firmware file and compares samples with RAM. | The on-camera file is a reference input. Mapping check |
| A6000 `look.sh` and `gammamod.c` | Writes a 96-word gamma table to ISP SRAM and makes a four-byte write to the running gamma writer so the camera stops replacing the curve. The revert action restores the writer. | The authors report a stable curve in live view, stills and video on ILCE-6000 firmware 3.21. Changing the candidate DDR tables alone had no observed image effect. A6000 hardware results |
| A6000 `ispctl.py`, presets and menu relabel | The preset controller groups gamma, matrix and other ISP settings. Menu relabel changes a UI label in the loaded view library. | The look kit documents gamma, matrix and relabel hardware results and labels the separate 3D LUT experiment unverified. Look kit |
| A6400 Arrivederci and Open Gate | Arrivederci changes gamma and matrix data. Open Gate trials also changed selected recorder-related code and tables. | Arrivederci has on-camera results. Sony can save its matrix at power-off. Two physical Open Gate code trials produced a black sensor image and were restored. Arrivederci · Physical Open Gate trials |

The A6000 result establishes a precedent for a narrow change to running
av-cam instructions. The A6000 writer signature at the position checked by
`look.sh` does not match either expected state in the FS5 v4.03 file. On
the FS5, all 11 bytes that differ between stock and the mode-0x96 candidate
matched their factory values at those positions in the archived stock QFHD
post-recording dump. Eight of the differences belong to the activation
handler and three belong to presets. The FS5's physical preset-only run
reached Beaune and then failed in this handler. The A6000 test does not
establish that executing FS5 tasks can observe the complete new handler
consistently during an in-place change. A successful first encoded frame and
a playable MXF under the corrected physical recorder are still outstanding.
Physical activation trace · FS5 file and RAM comparison

## Record start and Beaune frame completion

The physical FS5 recorded stock after exiting PMCA and disconnecting USB.
On the same boot, it verified QFHD10, exited PMCA again, and stalled on
Record. The tally stayed lit, slot A blinked, and recovery took a power
pull. There is no failure-time codec log or encoded picture from that run.

### ARM control and results

A physical QFHD test of mode `0x96`, layout 7, traced the activation-complete packet through the ARM recorder. Beaune completed startup and returned `0x96`; the host logged the chip-mode error and skipped sequence submission. The same boot’s HD control returned `0x30` and encoded normally. Mode 0x96 activation test

The optional `-Mode96` emulator image adds that reply to the existing normal activation path in `ExCodec::ActiveComplete`. The trial preset uses 3840×2160, 23.98p, 100 Mb/s, layout 7 and AVC profile 110 with 8-bit 4:2:0 surfaces. The image differs from stock by eight code bytes and three preset bytes. The generator verifies the complete v4.03 source and result against their SHA-256 digests. Image generator

On the physical FS5 a private ARM process ran both copies of the selector against the captured HD and QFHD replies. Only `0x96` changed destination in an exhaustive byte sweep. Replaying the complete corrected callback against the frozen QFHD encoder state set the ready flag, submitted the same 64-byte sequence as the successful profile-110 QFHD control, and passed both Beaune initialization and sequence validation. The replay supplies queue capacity and OS services. A separate system-emulator cold boot verified every changed byte in guest RAM after LIRO returned from `entry_main`. Physical probe · Callback and transport replay · Guest RAM verification

Continuing the same isolated replay by calling the stock `BeginEncode` entry produced a 40-byte `0x10` command. Its payload matched the working QFHD control. One byte in the common header differed, and Beaune’s original length and parameter checks accepted both versions. This step invoked the host entry directly. Automatic scheduling, live frame transfer and an encoded access unit remain to be demonstrated on this route. BeginEncode replay

A subsequent private-process test ran the complete stock and corrected
activation callback on the physical FS5 ARM CPU. With a captured `0x96`
reply, the stock callback reported an error and submitted zero sequences.
The corrected callback set the ready flag and submitted one sequence.
The 64-byte packet matched the successful QFHD profile-110, 8-bit 4:2:0
control. The test provided a private encoder object, packet envelope and
transport. A separate private process ran the Beaune firmware's length
and parameter checks on the captured activation request, the newly built
sequence and the earlier offline `BeginEncode` packet. All three passed.
The factory firmware and four sampled recorder RAM pages matched before
and after. The live recorder received no commands from this test.
Physical run

A preset-only comparison exercised 78 initialization combinations across
three chip modes, 13 layouts and two address-flag values. In stock QFHD
mode `0x24`, the receiver rejected the 10-bit sequence. Mode `0x30`
accepted it in layouts with smaller per-picture input segments and rejected
the stock-QFHD-sized layouts. The tested combinations yielded no stock-host
10-bit QFHD mode with verified frame-buffer capacity. Native receiver matrix

The live physical recorder remained on its factory image. In this boot LIRO started the preloaded image at 4.68 seconds with file loading disabled. Its filename and load parameters are read-only after startup. Module teardown calls the application's suspend entry. A coordinated stop and restart of the recorder and its outstanding DMA has yet to be established. A physical recording using the corrected callback and a resulting playable clip are still outstanding. Factory loader status

In separate full-system boots, the stock and corrected images both displayed XAVC 2160/24p 100 Mb/s and zero minutes available on the test 64 GiB FAT32 card. Each guest received one body Record press and displayed the unsupported-media message. Neither guest reached the host encoder request in the following 15 seconds. This media rejection precedes codec activation on both images. Stock Record trace · Corrected Record trace · On-screen error

| Boundary | v4.03 ARM VA and behavior |
| --- | --- |
| Start request | AVSC command `0x01` at `0x43636880` dispatches through `0x4363652C` to `0x4361B394`. The notification accepts manager states 1 and 2 and moves to 4 or 5. |
| Activation | `0x4360F4AC` checks encoder byte `+0x424` and queues command `0x00` through `0x43AA26B2`. Result `0x01` invokes `0x43610C0C`, which calls the sequence routine through the encoder vtable. |
| Sequence | `0x4360E010` builds command `0x11` through `0x4360D2C4` and hands its 64 bytes through `0x43AA1D02` and `0x4360929C` to `0x43A9D370`. The unchanged-mode branch of `ExCodecEnc::Rec` also calls the sequence routine. |
| PCIe submission | `0x43616C40` checks available HCM slots, copies `4 × command[3]` bytes, and writes the push doorbell. For command `0x11` the size byte is `0x10`, giving 64 bytes. |
| BeginEncode | `0x4360ECDC` prepares command `0x10`, sends it at `0x4360F300`, and schedules VIO. It takes a semaphore through `0x436224D4` before scheduling. |
| Start callback | Controller `0x43A9E422` operation 1 enters state 9 or 10, phase 2. `0x43A9EB5A` polls deadlines and errors and can emit operation `0xC9` success before any encoded picture arrives. |
| Encoded output | The table at `0x43BECD30` dispatches result `0x31` to `0x4360FE24`, which consumes AU index at `+0x08`, subtype at `+0x0B`, and write pointer at `+0x0C`. Result `0x22` reaches stream-end handler `0x4360FC84`. |
| Explicit failure | Results `0x05`, `0x40`, and `0x41` reach `0x4360FA70`. The error table at `0x44063CD4` maps payload code `0x2C` to NOT_SUPPORT/E016, `0x2D` to ILLEGAL_VSYNC/E017, and `0x2E` to MBPCPU_TIMEOUT/E018. |

The ordinary empty-result return `−50` becomes zero in `0x43A9D440`
and ends one polling pass in `0x43610074`. A successful Start callback
establishes progress through the control path. A result `0x31` with an
advancing video pointer establishes progress in encoded output.

### SPU format selection and MBP submission

The native receive path maps sequence command `0x11` to index `0x0A`.
`0x801405C4 → 0x80140B70 → 0x80140DC0` parses it. AVC method
`0x8012633C` calls initialization at `0x8010C800`, where depth changes
internal scaling and the value at state `+0x2A4`. Packer `0x80142F28`
places chroma and depth in frame-packet word `+0x0C`.

Common encoder routine `0x800FCB74` sends event `0x8414` with a frame
packet pointer. The matching MBP receiver at `0x800EE40C` dispatches to
the selected worker. The worker requires a 64-byte-aligned, `0xF00`-byte
packet. Core writers poll status bit 1 before posting command `0x20`
and the adjusted pointer.

| Core | Writer | Command register | Pointer register and adjustment | Doorbell |
| --- | --- | --- | --- | --- |
| MBP0 | `0x800E8D14 → 0x800E8DDC` | `0x5C012000` | `0x5C012004`, packet minus `0x2BB000` | `0x5C012010 = 1` |
| MBP1 | `0x800E9094 → 0x800E915C` | `0x5C014000` | `0x5C014004`, packet minus `0x336000` | `0x5C014010 = 1` |

The writers bound ready polling to 256 retries. When the ready bit stays
clear, each native writer calls its timeout diagnostic and still writes
the command, pointer, and doorbell. The isolated replay verified both
paths. A doorbell write alone therefore establishes submission, while
the completion callbacks establish processor progress. Each core can have
four outstanding requests, with up to sixteen queued pointers. The MBP proxy
at `0x800EEF40` dispatches events `0x116–0x119`. Worker notifications
include `0x408–0x40A`. AVC method `0x801269F4` constructs the later
encoded-result event `0x8800`.

### Local emulator and isolated instruction results

The local QEMU guest verified the stock ARM boot upload. Its live HCM
reported zero command slots and zero results. After dismissing the
virtual FAT32 card warning, the stock shooting view still reported 0
minutes. Record key `0x01F0` reached the native input module during a
25-second trace. No AVSC start, HCM send, frame submission, or AU
tracepoint was reached. QEMU standby trace

The separate SPU execution used the descriptor from that QEMU boot test,
loaded all nine verified sections, and reached native firmware entry at
`0x80000300`. Runtime stopped at `0x800035B0`, on the delay-slot store
of value 3 to unmodeled address `0x11000044`. It emitted zero HCM
results. SPU runtime trace

The instruction replay
ran the original sequence builder, cache helper, ARM queue wrapper, HCM
sender, and MIPS adapter and format packer in isolated memory. The saved
post-Record timing selector at encoder `+0x114` was zero and selected
row 33 when replayed as captured. Restoring the known 24p selector 6
in the fixture selects row 41. All 56 stock command body bytes matched
the physical Beaune sequence log after per-word byte reversal. The leading
eight bytes contain the receive index and route envelope.

| Replay | Normalized sequence prefix | Packed format word with unrelated bits zero |
| --- | --- | --- |
| Stock 2160/24p | `64 33 EF 86 00 00` | `0x40010000` |
| QFHD10 2160/24p | `7A 33 EF 86 01 01` | `0x84810000` |

The native HCM sender returned 1 without ringing the doorbell with zero
slots. With one fixture slot, it copied all 64 bytes and rang the doorbell
for either preset. The replay uses controlled queue and mailbox state and
invokes the MIPS packer and doorbell helpers directly. The doorbell fixture
substitutes the scheduler yield and diagnostic calls. It includes no MBP
execution or result interrupt.
Replay results

QFHD10 changes the MBP frame-format flags. The ARM YC/VIO/AIF setup, stock
QFHD AIF row 10/mode 2, and XAVC Long GOP MXF descriptor retain their original
configuration. This mismatch could account for the physical stall. The
exact stopping point among sequence activation, first MBP frame, and
MXF/media handling remains open.

To distinguish these stages in the emulator, trace live HCM command and
result delivery, MBP submission and completion, and the ARM result
`0x31` write pointer. A delivered picture with no finalized clip moves
the investigation downstream to the MXF writer and media.

## Starting point for UHD 10-bit 4:2:2

The matching timing-2 rows (HD 30 and QFHD 39) differ at command
bytes `+0x08`–`+0x0B`, `+0x0E`, `+0x1A`, `+0x3A`,
`+0x3C`, and `+0x3D`. Geometry, level and profile are decoded.
The meanings of the other differing bytes need a command-payload trace
before they can be used as packing or precision controls.

For a first 3840×2160 candidate, preserve the stock UHD geometry and
timing, and use the HD High 4:2:2 profile as the coding reference.
An offline test of the original Beaune parser and SPS writer verified
that a synthetic normalized request with profile 122, chroma selector 1
and depth selector 1 emits a UHD 10-bit 4:2:2 SPS. It signaled level 5.1
and a nominal 100 Mb/s NAL HRD rate. The 8-bit 4:2:0 and 10-bit 4:2:0
controls also passed. This verifies the sequence header path.
Beaune SPS results

1. Establish one stock XAVC recording through media readiness,
   AVSC open/start, at least one encoded AU, MXF finalization and SD
   readback. Use XAVC HD for the initial 10-bit reference.
2. Capture the 64-byte ARM command, its outbound Beaune payload, and
   the YC and VIO frame descriptors for matched HD and QFHD timings.
   Decode width, height, stride, plane layout and packing from the
   descriptors and actual frame bytes.
3. Trace a controlled input whose low two sample bits vary while its
   upper eight bits stay constant across flat patches. Check that
   the differences survive to the encoder input. The current 8-bit
   preview output cannot serve as that precision test.
4. Couple the UHD High 4:2:2 SPS and encoder configuration to
   the MXF Long GOP picture and AVC subdescriptors. Verify the
   resulting clip's sample values, dimensions, profile, depth,
   subsampling, actual essence rate and playback.

The preset experiment executed 6 media lookups, 9 AVC selections and
the QFHD hardware-route function with the hash-checked stock binaries in
Unicorn. The hardware-route call used synthetic stream fields and
skipped diagnostic logging and teardown registration. The result
includes each raw 64-byte row. Preset probe, Preset results
