# PXW-FS5 v4.02 UHD recording through Beaune

The stock XAVC-L encoder chooses **AVC High Profile, level 5.1** for its
three normal 3840×2160 presets. High Profile limits the stock 4:2:0 stream
to 8-bit samples. For Full HD, the same format selector chooses **High 4:2:2**,
matching the 10-bit Full HD clips previously read from the FS5 card. The
UHD output limit is explicit in the encoder configuration. The input sample
precision at the 4K video interface is still unknown.
[Sony v4.02 specifications](https://www.sony.com/electronics/support/software/mpengb00000075),
[ITU-T H.264 Annex A](https://www.itu.int/rec/dologin_pub.asp?id=T-REC-H.264-202408-I%21%21PDF-E&lang=e&type=items)

## Recorder mode and codec selection

ARM addresses below are file offsets in the named v4.02 image. The raw ORIL
image `av-cam.bin` uses a load base of `0x43541000`. Beaune addresses are
loaded MIPS addresses in the decoded codec image.

1. `libObj.so` `ProcRecStart` at `0xacec20` prepares the recording mode.
   The branch at `0xacf3e8` leaves the explicit `SetRecColorFormat` and
   `SetRecVideoBitDepth` call flags clear for `MXF_AVC_LONG (0x800)`.
   The MPEG HD cases use those calls. XAVC-L gets its encoding settings
   from the presets below.
2. `libmpr.so` converts content type `0x800` to recorder type `9` at
   `0x39e494–0x39e52e`. `MovieEncoderMgr` names this type `MXF_AVC_LONG`.
   `0x502458` maps recorder type `9` to codec-message ID `0x20` and file
   format `6`. The start-message path calls that mapper at `0x505604` and
   passes the pair to the envelope builder at `0x32d358`. The builder writes
   them to bytes `+0x10` and `+0x14` at `0x3295a6` and `0x3295aa`.
3. ORIL reads the same envelope format byte at `0xf5682` and takes the
   path that sets `IsUseExtCodec` for format `6` at `0xf56ce–0xf5702`.
   `McSyncSetMode` at `0xe2304` recognizes the 3840×2160 primary stream.
   The matching row is copied to the active codec slots at `0xe27e4`.
   The adjacent firmware log identifies codec `1` as Beaune, `0` as Zima,
   and `2` as no codec. Offline execution with a synthetic 3840×2160
   primary stream and format `6` selected Beaune for the primary stream.

## Frame handoff

```text
Imaging pipeline → YC buffer and descriptor → McPinMain
     → McVioCtrlEnc → 4K VIO output and AIF → Beaune encoder
     → AVC elementary stream → MXF writer → SD card
```

| Stage in `av-cam.bin` | What the code does |
| --- | --- |
| `McPinMain::SetYcData`, `0xdf090` | Consumes a luma/chroma (YC) buffer descriptor. The call at `0xdf50c` follows the address mapping at `0xdf4fe`. `SetYcData` copies image size, timing and contents information into the codec-side data flow. |
| VIO activation, `0xd40f8` | Chooses a 24-byte record by width, height and timing key. The first three records at `0x6acc6c`, `0x6acc84` and `0x6acc9c` match 3840×2160 and select VIO interface modes 2, 1 and 0 respectively. |
| `McVioCtrlEnc::ExecuteTrans`, `0xd453c` | Uses the current frame index to look up its descriptor at `0xd45ac`. The accessor at `0x5465f2` retrieves the address from descriptor offset `+0x3c`. The transfer code publishes the frame metadata at `0xd470e` and places the nonzero buffer address in the 12-byte `VIO_VOUT_EXECUTE` message at `0xd4778`. |
| 4K VIO driver, `0x43e670` and `0x43e4fc` | Activation selects a hardware AIF configuration from `0x6e98bc`. The ready and running VIO handlers at `0x441538` and `0x441714` extract the address from the message and hand it to the driver. The driver stores an address pair at `0x663a5c–0x663a60` and submits it through `0x664d86` for the transfer. |

The handoff is address-based. It carries image metadata separately from the
pixel data. The inspection resolves the immediate buffer consumer, interface
timing table and submission routine. The upstream block that fills this
particular UHD recording surface, its sample packing and stride, and any
precision drop before or inside the hardware interface remain unverified.

## Where the encoder limits UHD to 8-bit

The main sequence builder at `0xcd010` reads the encoder object's file format
at `+0x4a8`. `ExCodecEnc::ActivateEncode` copies the start parameters into
the object at `0x55ff70–0x55ff76`, placing their file format from `+0x80`
at `+0x4a8`.

For format `6`, `0xcd07e` calls the table-based builder at `0xcc2c4`.
That builder reads width, timing and format, selects the preset at `0xcbfb4`,
and copies its 64-byte sequence command from the table at `0x6a6950`.
The sequence command is submitted at `0xcd170–0xcd176` through `0x560baa`.

The command bytes at `+0x08–0x0b` contain macroblock height minus one,
macroblock width minus one, AVC level and AVC profile, in that order.
The offline probe ran the selectors from the v4.02 images with the following
results. The timing values here are internal selector IDs.

| Timing selector | UHD row and file offset | UHD bytes | Full HD row and file offset | Full HD bytes |
| --- | --- | --- | --- | --- |
| 2 | 39 at `0x6a7310` | `86 ef 33 64` | 30 at `0x6a70d0` | `43 77 29 7a` |
| 3 | 40 at `0x6a7350` | `86 ef 33 64` | 31 at `0x6a7110` | `43 77 29 7a` |
| 6 | 41 at `0x6a7390` | `86 ef 33 64` | 32 at `0x6a7150` | `43 77 29 7a` |

`0x64` is profile 100, and `0x7a` is profile 122. The Full HD coded height
of 1088 accommodates 16×16 macroblocks. The FS5 clips report a displayed
height of 1080. The UHD records also differ from their Full HD counterparts
at `+0x0e`, `+0x1a`, `+0x3a`, `+0x3c` and `+0x3d`. Those differences are
leads for decoding the host command, with no verified input packing or
sample-depth assignment for those bytes.

## Comparing UHD and DCI

| Offline test | 3840×2160 UHD | 4096×2160 DCI |
| --- | --- | --- |
| Stock XAVC-L sequence lookup at `0xcbfb4`, selectors 2, 3 and 6 | UHD rows 39–41, AVC High, level 5.1 | Full HD rows 30–32, coded 1920×1088 |
| Stock VIO lookup at `0xd40f8`, timing keys 0, 1 and 2 | Accepted all three and built activation messages with modes 2, 1 and 0 | Returned status 2 for all three at `0xd41fa`, before building an activation message |
| Beaune sequence parser and AVC header writer with synthetic input | Produced 8-bit 4:2:0, 10-bit 4:2:0 and 10-bit 4:2:2 headers at UHD dimensions | Produced the same three header formats at DCI dimensions |

`av-cam.bin` has a separate 4096×2160 imaging geometry at `0x6d397c`,
selected for mode `0x0b` by the function at `0x1c8728`. `libObj.so`'s size
formatter at `0xada550` also returns `4096x2160` for enum `4`. Sony documents
4096×2160 as a 12-bit RAW SDI output under CBKZ-FS5RIF. Internal XAVC can
record Full HD alongside it. An internal DCI recording mode would need an
encoder preset and a frame-transfer mode for that size.
[Sony RAW upgrade documentation](https://pro.sony/ue_US/pdf/products/software-licences-and-updates/cbkz-fs5rif)

### Beaune sequence fields

Beaune's parser at `0x80140dc0` reads a normalized sequence payload. The
first six bytes are profile IDC, level IDC, macroblock width minus one,
macroblock height minus one, chroma selector and depth selector. At
`0x80140fcc` it calls `0x80142f28`, which sets chroma and writes the AVC
luma and chroma depth-minus-8 fields. Chroma selector 0 gives 4:2:0 and 1
gives 4:2:2 in these cases. Depth selector 0 gives 8 bits and 1 gives 10.

| Synthetic sequence payload at 3840×2160 | Parsed header |
| --- | --- |
| `64 33 ef 86 00 00` | High (100), level 5.1, 8-bit 4:2:0 |
| `6e 33 ef 86 00 01` | High 10 (110), level 5.1, 10-bit 4:2:0 |
| `7a 33 ef 86 01 01` | High 4:2:2 (122), level 5.1, 10-bit 4:2:2 |

The emulator supplied those records to the sequence parser and then used
the firmware's serializer at `0x8013e188`. Changing
the width byte to `ff` produced the equivalent 4096×2160 headers. These bytes
describe the emulated Beaune payload. The mapping from the ARM sequence
command to its chroma and depth fields remains open, as do the precision of
the input samples and the hardware encoding result.

## UHD 10-bit XAVC-L recording tests

The v4.02 tests ran the stock rate selector, Beaune's sequence parser and
the MXF metadata writer in emulator memory. The two 10-bit formats used
synthetic sequence inputs. No video frames were encoded or written to SD.

### XAVC-L bitrate selection

The `av-cam.bin` sequence builder at `0xcc2c4` was run for all 45
quality-table rows at `0x6f0d22` on each populated UHD timing selector
(`2`, `3`, `6`). All 135 combinations emitted 3840×2160 at AVC High Profile
(IDC 100), level 5.1. The rate values were identical across timings.

| Picture-quality ID | Table label | Stream rate field (`+0x28`) | Encoder target (`+0x2c`) |
| --- | ---: | ---: | ---: |
| `0x32` | 100 Mb/s | 99,999,744 bits/s | 97,000,000 bits/s |
| `0x33` | 60 Mb/s | 59,998,208 bits/s | 57,000,000 bits/s |
| `0x30` | 150 Mb/s | 49,999,872 bits/s | 47,000,000 bits/s |
| `0x3d` | 200 Mb/s | 49,999,872 bits/s | 47,000,000 bits/s |

Every table label above 100 Mb/s selected the fallback rates set at `0xcc448`.
The 100 Mb/s row gave the highest native result. These are programmed values
from the sequence command. Measuring the recorded rate requires an MXF clip
with encoded picture essence.

### Beaune format and rate together

The full MIPS sequence parser at `0x80140dc0` accepted synthetic
3840×2160 timing and a NAL HRD entry at `+0x40` in the normalized sequence
payload. `0x801419fc` and `0x80141ad4` copy the rate scale and mantissa into
the AVC buffer-model state. The probe used `0x8013e188` to emit an SPS, then
read back its geometry, profile, bit depths, chroma and NAL HRD bitrate.

| Candidate at 3840×2160 | 100 Mb/s | 150 Mb/s | 200 Mb/s |
| --- | --- | --- | --- |
| 10-bit 4:2:0, AVC High 10 (110) | Header matched | Header matched | Header matched |
| 10-bit 4:2:2, AVC High 4:2:2 (122) | Header matched | Header matched | Header matched |

Each header signaled level 5.1 and the requested nominal HRD rate. The 8-bit
4:2:0 control also passed at all three rates. This verifies CPU-side sequence
setup and header generation. The ARM-to-Beaune sample-format translation and
the input buffer's sample precision remain open.

### Stock MXF descriptors

The UHD picture-descriptor routine in `libdiablo.so` at `0x446028` ran with
the width and height enums for 3840×2160 (`0x12` and `0x0b`). Its branch at
`0x4461e2` chooses the picture coding and sample format based on the recording
coding type. The probe parsed these local tags from the emitted MXF sets.

| UHD descriptor branch | Component depth `0x3301` | Subsampling `0x3302`/`0x3308` | Picture essence coding `0x3201` |
| --- | ---: | --- | --- |
| Long GOP | 8 | 2 / 2 (4:2:0) | `060e2b34.0401010d.04010202.01314001` (High) |
| Intra coding types `4` and `5` | 10 | 2 / 1 (4:2:2) | `060e2b34.0401010a.04010202.01323001` (High 4:2:2 Intra) |

The AVC subdescriptor routine at `0x446740` writes profile 100 for the UHD
Long GOP branch. Its bitrate enum `13` writes 99,999,744 in tag `0x8007`
(maximum bitrate). Enum `14` writes 155,992,064 at the same profile. The
sequence builder test found no corresponding rate selection for UHD capture.

### Matching Long GOP descriptor prototype

The prototype kept the writer on the UHD Long GOP branch and supplied the
candidate values at the writer's tag serializer calls. The Sony routines
emitted both the picture descriptor and AVC subdescriptor. The probe then
read back the values and checked them against the SPS for all six candidates.

| Field | 10-bit 4:2:0 | 10-bit 4:2:2 |
| --- | --- | --- |
| Picture essence coding | `060e2b34.0401010d.04010202.01315001` | `060e2b34.0401010d.04010202.01316001` |
| Component depth | 10 | 10 |
| Horizontal / vertical subsampling | 2 / 2 | 2 / 1 |
| AVC profile / level | 110 / 51 | 122 / 51 |
| Max bitrate for each candidate | 100, 150 or 200 Mb/s, from SPS HRD | 100, 150 or 200 Mb/s, from SPS HRD |

The validator also checked 3840×2160, the `30000/1001` sample rate, the SPS
profile constraints and maximum reference-frame count. The synthetic studio
range was 64–940 for luma with a chroma range of 897. The 4:2:2 case used the
siting value already used by Sony's 4:2:2 descriptor. Siting and levels would
need to be confirmed against the actual encoded samples.

This is an offline implementation of the descriptor change. For a real SD
test, the camera must produce 10-bit input samples and encode them as Long
GOP. Rate control, encoded picture precision, MXF indexing and playback
remain to be measured on a recorded clip.
[SMPTE ST 381-3, picture coding labels and AVC subdescriptor](https://pub.smpte.org/doc/st381-3/20130729-pub/st0381-3-2013.pdf)

## MXF and a genuine 10-bit recording path

In `libmpr.so`, `0x3a9f0a–0x3a9f14` copies independently stored depth and
chroma parameters from the recording mode to the writer record. The writer
logs those fields at `0x3a9d8c` and `0x3a9d96`. In `libdiablo.so`, the UHD
Long GOP registry lists High Profile at `0x54298d` and `0x5429a2`. The UHD
High 4:2:2 entries at `0x542889` and `0x5428a2` are Intra clip types. The
corresponding XAVC Intra content type has no start mapping in the normal
recorder path examined below.

1. **Input surface.** Locate the UHD encoder surface producer and establish
   the sample depth, chroma layout, stride and alignment at the VIO handoff.
   If precision has already been reduced, the producer or transfer must
   preserve the additional bits from an earlier stage. The stock SDI RAW
   path establishes a separate higher-precision output.
2. **Encoder.** Match the producer and Beaune's hardware input configuration
   to the same sample layout and frame cadence. Use High 10 for 10-bit 4:2:0
   or High 4:2:2 for 10-bit 4:2:2, with matching luma/chroma depth settings.
   Sustained encoding and buffer bandwidth at UHD are open hardware questions.
3. **Writer.** Match the MXF picture descriptor and AVC essence-coding label
   to the encoded stream. Check component depth, subsampling, edit-unit
   indexing, camera playback and external decoding. Validate image precision
   with a controlled ramp or known 10-bit input as well as parsing the SPS.
   [SMPTE ST 381-3 AVC mapping](https://pub.smpte.org/doc/st381-3/20130729-pub/st0381-3-2013.pdf)

## Other controls and format entries in v4.02

- **XAVC Intra.** `libmpr.so` at `0x39e494` maps content type `0x400` to
  recorder type `8` (`MXF_AVC_INTRA`). The normal start mapper at `0x502458`
  returns failure for type `8` and the caller at `0x505604` skips `Enc Start2`.
  This leaves the UHD and DCI High 4:2:2 Intra entries in `libdiablo.so`
  available as clip definitions.
- **150 Mbps and `force_bitrate`.** `libObj.so` recognizes `150MBPS` in its
  recorder configuration parser at `0xac65b6`. In `av-cam.bin`, the MP4
  encoder's rate lookup at `0xefc8c` resolves the picture-quality selector
  `0x30` to 150 Mbps. The MP4 lookup also reads a zero-initialized override
  identified as `force_bitrate` by the log at `0xefcc0`. Setting the value to
  200 in emulator memory returned a target of 200 Mbps from that lookup.
  The normal UHD XAVC-L MXF builder at `0xcc2c4` uses a separate table.
  On UHD timing selector 2, supplying `0x30` there reached the fallback at
  `0xcc448` and selected about 50 Mbps for the NAL rate and 47 Mbps for the
  encoder target. The stock 100 Mbps selector `0x32` selected about 100 Mbps
  and 97 Mbps respectively. The nominal 200/240/300/600 Mbps selectors
  reached the same fallback as `0x30` in this test.
- **Additional UHD cadence rows.** In `av-cam.bin`, XAVC-S/MP4 format `5`
  has populated 3840×2160 High Profile level 5.2 records at `0x6a6cd0` and
  `0x6a6d10` for selectors 4 and 5. The timing words in those records are
  consistent with 59.94p and 50p. The corresponding UHD XAVC-L MXF rows
  at `0x6a7290` and `0x6a72d0` are all zero. Sensor timing and live recording
  for those MP4 modes remain unverified on the FS5.

## FS7 and PMW-F5 comparison

The FS5 uses XAVC-L for internal UHD. At 23.98p, 25p and 29.97p, the FS7
also tops out at 100 Mbps in UHD XAVC-L, with 8-bit 4:2:0 High Profile.
The 150 Mbps FS7 Long GOP mode is for UHD 50p and 59.94p. FS7 XAVC-I
uses 10-bit 4:2:2 and starts at 240 Mbps for UHD 23.98p, reaching 600 Mbps
at 59.94p. That makes the Intra route the relevant reference for a
10-bit, high-bitrate workflow.
[Sony FS7 manual](https://pro.sony/support/res/manuals/4562/4f62b6d9ce1f1fcb6901a923a1390bfc/45620251M.pdf),
[Sony FS7 bitrate table](https://pro.sony/en_CA/pdf/pxw-fs7),
[Sony FS7 brochure](https://pro.sony/s3/2019/04/29105532/PXW-FS7_Brochure_V3_Apr2019.pdf)

The PMW-F5 offers Full HD XAVC-L and can record 4K/QFHD XAVC Intra to SxS
with the CBKZ-55FX option. The comparison here uses Sony's format tables.
The supplied FS7 v4.31 package is still opaque at the codec payload layer.
[Sony PMW-F5 manual](https://pro.sony/support/res/manuals/4588/560faddc12122579006e8d0a257e63e8/45883053M.pdf),
[Sony PMW-F5 option](https://pro.sony/ue_US/products/software-licences-and-updates/cbkz-55fx),
Local FS7 package findings

Sony later defined 100, 140 and 200 Mbps XAVC-L422 QFHD operating points,
all using 10-bit 4:2:2. Those define a comparison target for preserving
Long GOP. The inspected v4.02 UHD registry and preset table supplied no
matching 10-bit Long GOP entry.
[Sony XAVC-L422 QFHD white paper](https://pro.sony/s3/2019/04/30161723/A-new-XAVC-operating-point-for-advanced-media-architectures-EN.pdf)

## Reproduction

The ARM routing probe checks the
two v4.02 image hashes and runs the recorder mapping, UHD primary codec
selection, HD/UHD/DCI preset selection, and UHD/DCI VIO lookup in Unicorn.
It captures the activation message in place of sending it to a device. The
`--check-uhd-recording` option uses the full v4.02 extraction, including Beaune
and `libdiablo.so`, to run the rate sweep, stock MXF descriptor tests and
six comparisons between synthetic SPS data and the candidate MXF descriptors.

The Beaune SPS probe runs the MIPS
sequence parser and header writer and parses the resulting AVC header.
Use `--width 3840 --nal-mbps 100 150 200` to check the header formats and
rates separately. Both probes operate on
local firmware copies and emulator memory and accept `--unicorn-dir` for a
local Unicorn installation. This pass ran entirely offline.
