# Sony PXW-FS5 v4.03 recording routes, card throughput and firmware coverage

The strongest lead for internal 3840×2160 10-bit is the Beaune encoder initialization used by stock XAVC HD. Two offline trials reached an accepted 10-bit sequence using that initialization at QFHD. The camera also has a documented 4096-wide 12-bit source on its RAW output. Those findings apply to different paths. A real QFHD 10-bit MXF requires a correctly packed frame to reach Beaune and a completed encoded frame to reach the internal recorder. Native initialization trials · Physical frame handoff

## Which encoders the recorder can start

The tests used the original ARM instructions from v4.03 `libmpr.so` and `av-cam.bin`. The normal recorder builds a codec-start message for each supported media type. The native test exercised nine types, then replayed the hardware selector and template lookup where applicable, supplying a 3840×2160 primary-recorder context at the 23.976p cadence. Template dimensions below describe that replay. Recorder family results · Reproduction

| Avenue | Evidence and scope |
| --- | --- |
| XAVC-L MXF | Physical HD 10-bit 4:2:2 and QFHD 8-bit 4:2:0 controls produced playable files. In QFHD mode `0x24`, Beaune rejects a change to either 10-bit or 4:2:2 at sequence setup. The HD-derived mode `0x30` accepts initialization at 3840×2160 followed by profile 110 10-bit 4:2:0 or profile 122 10-bit 4:2:2 in offline replay. The 4096-wide version fails the tested initialization check. Setup trials |
| XAVC in MP4 | The start mapper succeeds, but the selected UHD template uses Beaune mode `0x22`. It enforces the same depth and chroma restrictions as `0x24`. Family lookup · Beaune checks |
| XAVC-I / AVC-Intra | The recorder recognizes `Movie(MXF_AVC_INTRA)` and maps it to type 8. The normal encoder-start mapper returns failure. The caller skips encoder start. Separately, the working AVC encoder has controls for IDR interval and closed GOP. An all-I AVC stream would require every coded picture to be intra, plus separate checks for XAVC-I format conformance. Family lookup |
| ProRes and DNxHD | The recorder recognizes both named MXF content types. Both fail the same normal-start mapping where XAVC-L succeeds. I found no working internal encoder for either. Compatible external recorders can encode ProRes or ProRes RAW using the FS5 output. Family lookup · [Atomos FS5 compatibility](https://www.atomos.com/compatible-cameras/fs5/) |
| MPEG-2 HD422 and SSTP | Beaune contains AVC and MPEG-2 encoder identifiers in its supervisor and media processor images. The two recorder families pass the ARM start mapper. Under the test conditions HD422 selects a 1920×1080 template and SSTP selects 1280×720. Neither produced a 4K initialization in this test. Family lookup |
| 12-bit FS RAW | `av-cam.bin` has separate RAW output requests at `0x43684860` and `0x4368a730`. Sony documents 4096×2160 12-bit output at 23.98p over SDI, with simultaneous internal XAVC HD supported. This establishes a 4096-wide RAW source. The tested internal recorder has no demonstrated Bayer input, RAW compressor or SD file writer for this source. [Sony RAW option](https://pro.sony/en_HR/products/software-licences-and-updates/cbkz-fs5rif) · [Sony RAW and internal HD recording table](https://pro.sony/s3/2018/06/15102616/45818491M.pdf#page=71) |

**All-I is a distinct experiment.** The stock ARM code sends command `0x1a` for IDR interval and `0x19` for a closed-GOP change. In the stock QFHD setup, the replayed Beaune dispatch check for `0x1a` returns success even for 0, 1 and 65535. That check does not inspect the interval. I decoded the archived controls with ffprobe. Clip0102 contained 14 I, 42 P and 112 B pictures. Clip0103 contained 16 I, 48 P and 128 B. Stock HD Clip0104 contained 12 I, 36 P and 96 B. The three had keyframes 12 pictures apart. A convincing all-I trial would show zero P and B pictures over the output clip, then verify bitrate, playback and the MXF descriptors. Physical control files

## AVCHD compression and the Zima encoder

AVCHD uses H.264/AVC video, 8-bit 4:2:0 and an MPEG-2 transport stream. The stock internal 10-bit HD reference on this camera is XAVC-L. The two ARM recorder families share AVC codec ID 32 while selecting different file formats, 1 for AVCHD and 6 for XAVC-L MXF. Sharing H.264 does not make their input and encoding configurations interchangeable. [AVCHD format specification](https://www.avchd-info.org/format/) · Native AVCHD comparison

* The AVCHD height and frame-rate table contains 17 entries, covering 360, 540, 720 and 1080 lines. The stock function at `0x43939058` returns `-19` at both 3840×2160 and 4096×2160 for all seven rate codes. This failure precedes the quality lookup.
* In the captured single-recorder configuration, the hardware selector chooses Zima for HD AVCHD. When supplied 3840×2160 directly it selects Beaune. At 4096×2160 it selects Zima again, whose separate geometry validator at `0x43931e40` rejects both 4K widths and accepts the 1920×1080 progressive control.
* Raising AVCHD bitrate, editing the mode table, or changing the file extension alone would leave the encoder and frame-delivery issues unresolved. For a 10-bit experiment the working XAVC HD source, Beaune initialization and MXF recorder provide stronger starting points. AVCHD test script · Frame-transfer and buffer tests

## Card write bandwidth

The physical QFHD and HD post-recording RAM dumps both showed the active card in **UHS-I SDR50**, with a four-bit data bus and a requested clock of **96,000 kHz**. The board's configured maximum speed index for that controller was 6, which the stock driver maps to SDR50. The gross ceiling at that clock is **48.0 MB/s** (384 Mb/s). Protocol overhead, card busy time and filesystem writes reduce available payload throughput. A sustained write benchmark on the FS5 was outside this offline review. Results apply to the captured controller configuration. A UHS-II label or the rating measured in a desktop reader cannot increase this link's clock or width. Offline controller readback script · [SD Association bus modes](https://www.sdcard.org/developers/sd-standard-overview/bus-speed-default-speed-high-speed-uhs-sd-express/)

Sony requires SDXC U3 for 100 Mb/s recording. U3 specifies a 30 MB/s minimum sequential write speed under the class test conditions. The nominal stock 100 Mb/s video requires 12.5 MB/s. As a file-level check, physical Clip0103 is 98,504,240 bytes over 8.008 seconds, averaging 12.30 MB/s including MXF and audio. Clip duration and size cannot reveal instantaneous card write speed. [Sony FS5 media table](https://pro.sony/s3/2019/01/17065625/4581849131.pdf#page=38) · [SD Association speed classes](https://www.sdcard.org/developers/sd-standard-overview/speed-class/) · Control clip validation

| Proposed payload | Rate before media overhead | Implication |
| --- | ---: | --- |
| Tight-packed 12-bit Bayer, QFHD at 24000/1001 fps | 298.30 MB/s | Would require over 6.2:1 compression even to meet the gross bus ceiling. |
| Tight-packed 12-bit Bayer, DCI 4K at 24000/1001 fps | 318.19 MB/s | Would require over 6.6:1 compression before allowing for protocol or file overhead. |
| QFHD ProRes 422 Proxy / LT / 422 / HQ, Apple's 24p targets | 18.1 / 41.0 / 58.9 / 88.4 MB/s | Proxy fits the gross budget and LT approaches it. Regular 422 and HQ exceed it. Codec availability is a separate constraint. |

The Bayer figures assume one 12-bit sample per pixel with no line padding. They describe a hypothetical uncompressed card file. Sony's SDI transport and any external recorder's compression have their own formats. [Apple ProRes target data rates, p. 20](https://www.apple.com/final-cut-pro/docs/Apple_ProRes.pdf#page=20)

## Firmware coverage

| Stock image | Disassembled instructions | Bytes covered by instructions / bytes audited | Identified functions with pseudocode | Functions with decompiler warnings |
| --- | ---: | ---: | ---: | ---: |
| ARM `av-cam.bin` | 2,172,423 | 5,644,642 / 12,014,616 (46.98%) | 52,123 / 52,123 | 246 |
| Beaune, including IPL | 485,548 | 1,942,192 / 2,975,204 (65.28%) | 7,395 / 7,395 | 2,427 |

All nine Beaune payload sections were unpacked. The audit counts its duplicated bootstrap once, includes the IPL and data, and matches the instruction bytes to the original images. The main SPU image has 69.48% instruction coverage and the two MBP images each have 41.23%. Both percentage columns use whole-image byte counts, including tables and data. There is no defensible percentage for how much behavior has been independently understood or tested. Per-image coverage and provenance

**The highest-value next test** is a QFHD profile 110, 10-bit 4:2:0 frame through HD-derived Beaune mode `0x30`, with a pattern whose two low sample bits vary independently. The test needs to establish both planes' pitches, buffer lifetime, encoder completion and a decodable output picture. Check the decoded samples against an 8-bit-expanded control, allowing for lossy AVC quantization. A valid 10-bit file header alone cannot establish source precision. Frame and buffer layout trials · ARM-to-Beaune handoff
