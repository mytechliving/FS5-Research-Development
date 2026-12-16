# FS5 4K frame input, burst memory and MXF packaging

Sony PXW-FS5 v4.03 · internal XAVC Long GOP · 24000/1001 fps

The physical QFHD failures have a common boundary. Beaune receives the sequence request and reports a format error before logging the new video-input sequence. An alternative initialization reaches the input registers in offline replay. Sony's MXF picture writer independently rejects the DCI Long GOP combination. The individual measurements are in the workbook's **4K integration** sheet. Open the workbook

## Where the camera trials stopped

We compared eight archived physical attempts by matching the new activation and sequence-request timestamps against the eight-entry Beaune video-input history. An old sequence entry can survive the next press of Record, so the match uses the same boot and a sequence event later than the request.

| Physical recording | Profile | Samples | New video-input event after the request |
|---|---:|---|---|
| UHD, stock | 100 | 8-bit 4:2:0 | 410 timer ticks |
| UHD, profile control | 122 | 8-bit 4:2:0 | 461 ticks |
| UHD, profile control | 110 | 8-bit 4:2:0 | 459 ticks |
| UHD, frozen | 110 | 10-bit 4:2:0 | Absent in the retained trace |
| UHD, frozen | 122 | 10-bit 4:2:0 | Absent |
| UHD, frozen | 122 | 8-bit 4:2:2 | Absent |
| UHD, frozen | 122 | 10-bit 4:2:2 | Absent |
| HD, stock | 122 | 10-bit 4:2:2 | 121 ticks |

On the profile-110 10-bit attempt, the older sequence event belonged to the preceding 8-bit clip. The successful 8-bit trials and the stock HD 10-bit trial give independent controls for interpreting this trace. Physical history, checks and original register replay · ARM and Beaune error response

### Alternate 8-bit QFHD mode on the physical FS5

Changing the stock encoder mode from `0x24` to `0x26` kept layout 6, profile 100, 8-bit 4:2:0 and the 3840×2160, 23.98p, 100 Mb/s recording selection. On one press of Record, Beaune acknowledged mode `0x26`, received the stock sequence and began encoding. The trace captured six primary video results and 19 changes to the ARM write position. Both processors reported byte position 110,324. The final position was 4,557,526. The encoder returned to idle about 1.64 seconds after activation. These are observations of encoder output. The sample cap prevented a complete picture count. Physical trace and readbacks

The application subsequently executed Sony's `DoSalvageReset` path after its MXF recovery check requested a reset. Slot A's recovery metadata identifies Clip0109 at the time of the first attempt, with duration zero. The MXF, RSV and KLV entries each have zero valid bytes and no first cluster. The media index ends at Clip0108. Console and firmware match · Clip recovery metadata · Read-only exFAT inspection

The media journal survived the reset. Sony's MXF filter logged start markers for video, audio and metadata. Roughly 6 ms later it received `MBP_SGEVENT_ERROR_MUX_STREAM_ERROR` (event `0x0801002f`). The filter dispatched local event `0x17`, logged status `0x5f000003`, and the recorder reported an internal stop and an emergency. The later “needs salvage” result identifies a downstream consequence. The low-level condition that caused the stream error remains open. Journal and native error path

After card recovery removed the empty trial files, a new factory-mode recording reused the name Clip0109.MXF. Its journal shows the same three input starts, followed by a clip-creation request and the first recording-unit callback. The first picture copied from the live encoder ring was 145,830 bytes. It decoded independently as 3840×2160 High@L5.1, 8-bit 4:2:0 at 24000/1001 fps. Every byte matched the first video essence packet on slot A. Independent picture decode · Card packet match

On the repeat with mode `0x26`, the operator saw the timer advance before the camera stopped and restarted. Slot A retained the stock Clip0109.MXF and had a new zero-length Clip0110.MXF. The repeat journal put the mux stream error 4.7 ms after the video start marker, followed by recorder emergency stop. The first recording-unit callback arrived at 78.2 ms, after the error. The same callback also arrived after the error on the first attempt. Slot A after the repeat · Two failures compared with stock

The encoder ring survived the restart. Its first 374,784 bytes matched the pre-restart copy, and the first 1.5 MiB matched the checksum captured while recording. The contiguous stream contained 24 complete pictures in 6,749,405 bytes. Stock QFHD used Annex B start codes and began its first picture with an access-unit delimiter. Mode `0x26` used four-byte, big-endian NAL lengths and placed its first delimiter after the sequence and picture parameter sets. Sony's MXF header check accepted the alternate first picture in offline replay once both the prefixes and delimiter order matched stock. Its AVC recovery parser also accepted that input. The live journal does not identify the call site that raised the mux error. Transfer receipt and boundaries · Factory ARM routine replay

The recovered video-only MXF was built on the PC by changing framing and copying the camera's encoded pictures. All 24 decoded frame hashes matched across the original NAL order, the normalized stream and the MXF. The file has 24 consecutive presentation timestamps and runs 1.001 seconds at 24000/1001 fps. The bitstream identifies 3840×2160, High profile, Level 5.1, 8-bit 4:2:0. Recovered footage · Frame hashes and timing

Both Sony checks rejected all 24 pictures in the captured framing and accepted all 24 after normalization in replay. Five pictures required moving the delimiter as well as replacing length prefixes. The Beaune adapter chose a sequence value of 0 for mode `0x24` and 2 for `0x26`. In 448 single-bit trials across the 56-byte RX11 sequence field, the adapter still produced 2 for `0x26`. The remaining question is where the encoder chooses its output framing and whether the recorder can select the stock framing while keeping the alternate mode. All-picture factory checks · Beaune mode and sequence replay

## Where a 10-bit UHD input could enter

Replaying 6,656 activation combinations covered all 256 mode values, 13 layout indices and both observed address flags for the captured QFHD request. The stock receiver grouped modes `0x24` and `0x26` under the same 8-bit depth check. Among the combinations with the stock QFHD-sized luma and chroma slots, only `0x96`, layout 7, address flag 0 accepted the captured 10-bit sequences. That combination reached the four-core input setup in replay. In the physical `0x96` trial the stock ARM callback stopped activation earlier. Receiver matrix and replay limits

On the factory 1080/24p 50 Mb/s control, slot A held a new 54,150,192-byte Clip0110.MXF. Its sidecar and MXF index both reported 204 frames. Its first picture decoded as High 4:2:2, Level 4.1, 10-bit at 24000/1001 fps. The first live observer timed out. A separate post-Stop read on the same boot verified the HD allocation and recovered stable windows from all six luma and chroma slots. The retained encoder journal contained the final 15 primary picture indices, 189 through 203. All 12 checked end positions for pictures 192 through 203 matched the corresponding accumulated picture bytes from the card, ending at 47,713,596 bytes. Ten pictures from the final GOP also decoded independently. Card and first-picture verification · Post-Stop window receipt · Clip-to-encoder match · Final GOP decode

In retained HD slots 0 through 4, each 16-byte group consisted of eight A bytes followed by eight B bytes. For all 20,480 sampled pairs per plane, A used only its upper two bits and B's lower two bits were zero. Reconstructing the candidate sample as `(A << 2) | B` gives values in steps of four. Their luma and chroma levels agree with the independently decoded clip at the sampled regions. Slot 5 had a different byte pattern. These were sparse, post-Stop observations. Whether the two low bits carry scene information in actively changing surfaces requires a live per-slot count. HD packing measurements

If UHD used this same two-bytes-per-luma-sample representation, one unpadded plane would need 16,588,800 bytes. The factory QFHD luma slot has 8,355,840. With the factory slot's existing padding ratio, the requirement doubles to two slots per plane. Five existing luma slots could fit two such pictures by byte count alone. All five slots changed during a stock QFHD recording, and the number required simultaneously by the hardware remains unknown. Factory allocations · Live QFHD slot measurements

In replay, stock UHD uses mode `0x24`, layout 6 and four video-input cores. Stock HD uses mode `0x30`, layout 0 and one core. The HD-derived initialization with UHD geometry passes both native setup checks and configures four cores for 240 × 135 macroblocks. Both formats below were tested. Hexadecimal values are the final replayed register words.

| UHD request | Register 0x5c00c080 | Register 0x5c00c180 |
|---|---:|---:|
| Stock 8-bit 4:2:0 | 0 | 4 |
| Candidate 10-bit 4:2:0 | 1 | c |
| Candidate 10-bit 4:2:2 | 1 | 8 |

Initialization byte 41 controls the units used for two primary addresses submitted to the Imola input block. With the same fixture descriptors, value 0 submits `0x7f800 / 0xab0700`. Value 1 submits `0x3fc00 / 0x558380`. These are register words. Which convention addresses the intended UHD picture still needs a DMA or first-picture observation. Changing the codec profile alone leaves this decision untouched. Original MIPS replay and physical event reader

On the ARM side, eight retained YC descriptors passed through the original image-size reader and overcrank configuration code. The type-0 SSYC field at offset `0x2f` was 1 on both stock HD and stock QFHD surfaces. That value passed through the 26-byte recorder geometry cache into byte `0x20` of the 60-byte overcrank configuration. Changing only that input in private replay gave outputs 0, 1 and 0 for inputs 0, 1 and 2. The field identifies a compressed surface. It cannot establish the chroma format or recover the sample precision. These are post-Stop descriptors used as replay inputs. Eight descriptor readbacks and mutation controls

For an uncompressed UHD fixture, packed 10-bit 4:2:0 needs 15,552,000 bytes per picture and packed 4:2:2 needs 20,736,000 before padding. Storing samples in 16-bit words raises those requirements to 24,883,200 and 33,177,600 bytes. The captured main QFHD YC extent is 8,294,400 bytes and carries a compressed-surface header. An extent with enough capacity still needs a matching producer, pitch, plane offsets and ownership until Beaune completes the picture. Plane and stride tests · Stock physical extents

## What the 2 GiB HFR ring can supply

The native 4K RAW burst path takes a 2,147,483,648-byte capacity argument and computes **452 picture slots**. In the nominal 120 fps full-window configuration, 442 are available for capture, about 3.68 seconds. Mode `0x21` captures two pictures per 9,491,712-byte group. Mode `0x28` with DFE transfer mode `0x14` advances by one 4,745,856-byte picture and retains the final queued picture. HD/120 readout advances by 1,130,040 bytes and programs different geometry. Capture and capacity arithmetic

At wrap, readout indices 451, 0 and 1 produced DFE offsets `0x7f939f80 → 0 → 0x486a80`. A separate DMA operation uses destination words `0xff939f80 → 0x80000000 → 0x80486a80` and copies a **12-byte header**. The image transfer has a separate register path. The last DMA destination is beyond the 1 GiB physical interval in the archived ARM dumps. Treating the whole ring as an ARM allocation would therefore require a demonstrated address translation. Ring wrap and register trace

A 4,745,856-byte slot is smaller than a tightly packed 3840 × 2160 10-bit Bayer plane (10,368,000 bytes). Its internal packing, any parallel sources, and the stage that converts readout to a recorder-owned surface remain open. At 23.976 fps the slot representation alone implies about 113.8 MB/s before encoding. The observed card-controller configuration has a 48 MB/s gross bus ceiling. This makes **buffered capture followed by a paced encode** a more credible use of the HFR memory than continuously copying those slots to the SD card. The 100 Mb/s compressed target averages 12.5 MB/s before container overhead. DFE output and storage bounds · Card-controller measurements

## Correcting the DCI Long GOP package

The **physical FS5 passed the packing test** using its original v4.03 library and the read-only FAT32 staging card in slot B. The camera assembled `/FS5DCI-TEST-1063/DCI4K.MXF` in RAM. Its shell reported 105,529 bytes and SHA-1 `3df40fc3cd247f5a7df90ccd756b4b5012f08d25`, matching the full-system emulator file. All 16 frames of that reference decoded at 4096×2160, 10-bit 4:2:2, 24000/1001 fps. The test began with supplied AVC pictures. Internal DCI recording still requires a camera-generated 4096-wide picture to reach Beaune and produce encoded output. Physical and emulator packing results

The SD packing kit now executes the corrected Sony writer in a standalone ARM process. It reads the original v4.03 library, selects the 4096×2160 Long GOP case at 23.976p and 100 Mb/s, and serializes both descriptor sets. In the full-system FS5 emulator the stock kernel and BusyBox ran the packaged shell script on both writable and read-only FAT32. Both runs produced the same 105,529-byte MXF. The two native sets occupied 485 bytes and supplied 19 shared properties. All 16 pictures decoded identically to the reference, including the four stripes at the DCI right edge. The input has one reference frame and a signaled peak of 99,998,976 bits/s, within the native writer's 99,999,744-bit/s ceiling. SD kit and instructions · MXF assembled in ARM/Linux QEMU

The internal recorder definition in `libmpr.so` accepted 4096 × 2160 in replay and retained a 16:9 aspect setting. The actual MXF writer is in `libdiablo.so`. At file offset `0x4491fc` it calls the picture-descriptor builder (`0x446028`), then at `0x449200` it calls the AVC subdescriptor builder (`0x446740`). The first asserts at source line 6111 for DCI Long GOP. The second already handles this combination and selects profile 122, level 5.1 for 23.976p. A valid AVC sequence header alone therefore cannot finish the file. Recorder definition · Native writer offsets and controls

The offline correction uses the writer's existing 4096 × 2160 geometry and 256:135 aspect and supplies Long GOP properties consistent with the encoded stream. The replay runs both Sony descriptor builders consecutively against one output buffer. It also checks the existing HD Long GOP, QFHD Long GOP and DCI Intra cases, with all 48 sampled local properties preserved in each. Complete test MXFs use host AVC pictures and an FFmpeg container. A separate correction to the host fixture's B-picture index restored presentation order. The stock camera clip already uses its own reordered-picture index. Writer and index test

| Host DCI sample | Signalled profile | Level | Decoded result |
|---|---:|---:|---|
| 8-bit 4:2:0 | 100 | 5.1 | 16/16 |
| 8-bit 4:2:2 | 122 | 5.1 | 16/16 |
| 10-bit 4:2:0 | 110 | 5.1 | 16/16 |
| 10-bit 4:2:2 | 122 | 5.1 | 16/16 |

All 64 decoded pictures matched the pre-correction picture hashes, with consecutive presentation timestamps. The retained 10-bit 4:2:2 sample has square pixels, 24000/1001 fps and a duration of 0.667 seconds. A complete Sony mux finalization on the FS5 and a camera-generated DCI picture are still outstanding. Play the host-generated DCI sample · Full results

## Decisive next observation

### First DCI frame test on the internal recorder

In the physical standby snapshot after the packing test, the encoder, video-input and transfer objects matched v4.03. Both the encoder and video input reported 0×0, the cached recorder route reported 1920×1080, and the first 28 bytes of the AIF transfer configuration were all zero. No internal DCI recording was armed in that session. Camera-shell readback

Replaying the original Beaune command handlers with captured recording requests located two independent width checks. The activation command (RX00) accepts input widths through 3840 pixels. With activation held at 3840, the sequence command (RX11) accepted 240 macroblock columns and rejected 241 and 256 columns (3856 and 4096 pixels). Reducing the 4096-wide test to 1088 lines produced the same width error. Both the stock 8-bit 4:2:0 route and the HD-derived 10-bit 4:2:2 route stopped before the first DCI picture. Their matched UHD controls reached the four-core input configuration in replay. Beaune command results

The original ARM image-header reader recognized 36 image headers in six 1 GiB camera RAM captures. Twelve specified 1920×1080 and 24 specified 3840×2160. Two retained QFHD descriptors matched the cached transfer address in one capture. For each descriptor, changing the video-input width to 4096 in replay produced the same frame submission and selected the same buffer. The captures establish which surfaces were present in those snapshots. The sensor's maximum width and the live ownership of those surfaces remain open. Producer and frame submission results

Calling the downstream input-geometry routines separately showed how DCI width is represented. The normalized configuration retained all 256 macroblock columns and assigned 1024 coded pixels to each of four cores. Four Imola register fields held `0xf0` at 240 columns, `0xff` at 255 and `0x00` at 256. Both routines returned success with simulated ready signals. Whether the hardware treats zero as 256 columns requires an observation of actual frame consumption. Isolated input-geometry controls

To identify fresh encoder output, compare the write pointer with the coded AVC bytes in the matching clip. In three camera recordings, six active or stopped snapshots matched the last byte of the corresponding access unit exactly. The first picture of each clip decoded on its own. Six snapshots of the failed 10-bit QFHD trial retained the preceding clip's final byte position throughout. Physical access-unit controls

### Physical stock QFHD first-frame control

The FS5 recorded Clip0106 normally at 3840×2160, 24000/1001 fps, 8-bit 4:2:0. The first positive write position after reset was 664,183, the last byte of the 664,184-byte first IDR. That picture decoded independently and the complete MXF decoded all 288 pictures. The ten-second trace captured the beginning of the clip. A separate read after Stop matched its final coded byte. This run also established the 96 MiB wrap in the ARM-side video write pointer: (cumulative AVC bytes − 1) modulo 100,663,296. Physical run and file digests · Trace-to-clip match

When the first output position appeared, slot 2 held a stable, linked 3840×2160 descriptor with timing key 266937. Its surface address matched the enabled AIF pair's first address. The two channels pointed to `0x8d000000` and `0x8d000780`, 1920 bytes apart. The same buffers were in rotation before that output arrived. Eighteen descriptor and frame-key observations met the address and timing criteria before or at the first output. The saved IDR lacked a directly matching key in the checked AVC and MXF metadata, so attribution to a unique producer picture remains open. Raw trace

The missing link is a **single known input picture** from producer to completed Beaune access unit. For UHD, compare the two address conventions using a patterned source whose two low bits vary while the upper eight stay fixed, alongside an eight-bit-expanded control. Track producer completion, both planes or compressed blocks, per-core read addresses, first output pointer advance and the decoded picture. For HFR, match one DFE readout slot to the downstream image descriptor before assigning it to the encoder. For internal DCI, require the rightmost 256 columns to survive producer, transfer and decode. Those observations distinguish a real 4096-wide, 10-bit picture from padded or relabelled UHD. Internal DCI transfer controls

### Measuring the two low bits at Beaune's input

The physical FS5 started and stopped normally in stock XAVC HD 1080/24p at 50 Mb/s. Slot A gained `Clip0111.MXF`, 192 pictures over 8.008 seconds. Its AVC sequence header reports 1920×1080, 10-bit 4:2:2, profile 122, level 4.1. Five consecutive coded pictures in the saved excerpt matched five successive encoder output increments by exact byte count. Starting at the intra picture in this open GOP, FFmpeg decoded three pictures and reproduced their hashes. Shot and sample counts · Excerpt and decoded pictures

During 32 advancing encoder output positions, five input slots yielded changing, stable picture data at all four measured offsets. **All 16,256 luma and 14,848 chroma samples had their two low bits clear.** This uses the grouped sample layout previously matched spatially to the preceding HD clip. In two matched P pictures from that earlier clip, 8,854 of 12,288 decoded component values had one or both low bits set even though every corresponding input sample was divisible by four. Lossy reconstruction explains how an output file can contain intermediate values. The stage at which the live input acquired this precision remains open. Live observations · Prior spatial matches and firmware replay

### Following a stock UHD picture through Beaune

The FS5 wrote `Clip0112.MXF` to slot A at the factory QFHD 2160/24p 100 Mb/s setting. All 420 pictures decoded at 3840×2160, 8-bit 4:2:0, over 17.5175 seconds. During the first ten seconds of encoder output, the ARM trace matched 226 individual write positions to coded picture boundaries. After Stop, Beaune's journal still held the final 16 positions. Every one matched the card file, including the final picture after two wraps of the 96 MiB output ring. Decoded-frame verification · ARM trace matched to the clip · Beaune's final output positions and input samples

Two checks in the observers prevented a live sample measurement on this run. The Beaune observer expected a fixed activation parameter of `0x23a4`. This stock shot used `0x2396`. The factory log builder copies the parameter from the matching activation request, so the revised check compares that request to the corresponding VDI entry. The ARM observer saw valid linked 3840×2160 image descriptors and enabled transfers, but the allocation records had moved since the earlier camera captures. All 445 attempts to verify a source allocation missed the old records. The camera's own allocator subsequently identified three type `0x2d9` image units, each with an 8,294,400-byte extent, at addresses seen during the shot. The compressed source's sample precision remains open. Source capture status · Physical allocation table · Stock camera capture script

The recovered downstream samples also identify their pictures by content. Five input slots independently matched coded pictures 416, 415, 417, 419 and 418 in both luma and chroma. The inferred 8-bit tile ordering predicted a third sample location held out during fitting. Across four locations the mean absolute difference from the corresponding decoded luma was 0.60–0.67 on the 8-bit scale, and 0.35–0.48 for chroma. This identifies where the stock UHD path already carries an 8-bit picture. Capturing the owned compressed source before this transfer is the next measurement for 10-bit recording. Window-to-picture comparisons

During the next stock QFHD recording, Clip0113, the recorder received video, audio and metadata and reached its first recording-unit callback. The console then captured a Linux kernel NULL-pointer fault while acquiring a mutex, followed by a restart. The truncated stack leaves the caller unidentified. Camera recovery failed and removed three empty Clip0113 entries. All 36 earlier numbered MXF directory entries were unchanged. This trial yielded no matched upstream picture, so 4K 10-bit input precision remains unresolved. Clip0113 trial and card comparison · Recorder journal and kernel fault

The next stock recording reused **Clip0113.MXF** and stopped normally. Slot A held 171,473,968 valid bytes, and the first picture header identifies 3840×2160, 8-bit 4:2:0. The MXF index contains 312 pictures. Its final 16 coded indices (296–311) match the retained Beaune output, and all 15 successive byte-position differences equal the corresponding MXF picture sizes. Beaune and the closed recorder both reported final byte position 61,524,097. Card header and first picture · Indexed picture sizes

The allocator identified a 48 MiB compressed-image pool at `0x9c000000`. Three `0x2d9` units matched `0x3f1` extents of 8,294,400 bytes by address, size and allocation relation. The first post-Stop probe returned no source bytes. On the same boot, the relocated reader matched handle `0x2512` in the allocator and image metadata for surface `0x9cfd2000`. Repeated reads agreed on a 7,936-byte region and four 64-byte windows. The third window overlapped the region’s first 64 bytes, giving 8,128 distinct compressed bytes. Extracting active pixel values, measuring their precision, and identifying their coded picture remain open. Allocation and metadata checks · Compressed-source capture · Trial result

A subsequent stock shot used a neutral vertical step chart as the intended optical reference. The initial ownership check missed. A second read after the same Stop verified the full resize handle `0xcd12` at surface `0x9cfd2000`. Repeated reads agreed on a new 7,936-byte compressed region and four 64-byte windows. Beaune retained coded indices 140–155 and ended at byte 71,842,171, matching the closed recorder. The source metadata supplied no frame key. A simple horizontal placement of the published chart gave errors of 51–154 luma codes at held-out sites, so the captured windows do not establish the chart’s projection. Verifying the optical reference in the saved MXF and extracting active source values remain pending. Chart trial result · Compressed-source comparison · Held-out luma sites

## Repeat the checks

REA 7.0 and Ghidra examined byte-identical instruction windows at their mapped addresses. The archive includes the ELF analysis views, their original file offsets and hashes, and the REA evidence records. The MIPS view declares a synthetic integer calling convention. All 293 instructions in its three windows decode identically in big-endian MIPS32 and MIPS64 modes. The out-of-line body of ARM routine `0x4370d940` extends beyond its view. Its register results come from the full-image native replay. REA evidence and source mappings

From the Sony FS5 workspace root, run the following in PowerShell. The scripts use the saved captures, firmware, and media tools. The last command creates a new local directory containing the original and corrected host clips.

```powershell
$python = ".\fs5-research\.venv-review\Scripts\python.exe"
& $python -B .\fs5-research\scripts\fs5_beaune_vdi_format.py
& $python -B .\fs5-research\scripts\fs5_yc_compression_handoff.py
& $python -B .\fs5-research\scripts\fs5_hfr_rio_egress.py
& $python -B .\fs5-research\scripts\fs5_dci_mxf_controls.py --keep-media .\dci-mxf-replay
```
