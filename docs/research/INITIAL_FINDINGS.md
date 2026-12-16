# PXW-FS5 v4.02/v4.03 initial findings

## v4.02 recording and output scan

The first USB scan found `Sony Camcorder USB Device` in standard mass-storage
mode (`054c:0a75`). Windows initially reported `No Media`. The subsequent scan
read the mounted SD card and verified the bit depth of the 11 Full HD clips
described below. Sanitized USB and clip-header results

| Target | Result |
| --- | --- |
| 1/48 s shutter | Available in the stock 24p recording modes. Turn full auto off, press **SHUTTER SPEED**, select **48** with the SEL/SET dial and press the dial. Set **DISPLAY SET → SHUTTER DISPLAY → SECOND** to display the denominator. [Sony manual, pp. 51–52 and 160](https://pro.sony/support/res/manuals/4581/45c09361d5346b078e5d8e7a34719757/45818491M.pdf) |
| True 24.000 fps | The menu's 24p records at 23.98, nominally 24000/1001. The firmware contains distinct media definitions for both rates. An FS5 capture or sensor timing path for 24.000 fps remains unverified. [Sony manual, recording formats](https://pro.sony/support/res/manuals/4581/45c09361d5346b078e5d8e7a34719757/45818491M.pdf) |
| Internal 4096×2160 | Stock XAVC QFHD is 3840×2160. Sony documents 4096×2160 through 12-bit SDI RAW with CBKZ-FS5RIF, including 23.98/25/29.97/50/59.94p. Static DCI geometry and MXF clip-type entries were found. An internal DCI capture profile remains unverified. [Sony FS5 workflow](https://pro.sony/ue_US/products/handheld-camcorders/broadcast-pxwfs5-pxwfsk-workflow), [Sony RAW license](https://pro.sony/ue_US/pdf/products/software-licences-and-updates/cbkz-fs5rif) |
| Above 100 Mbps internally | The stock UHD menu lists 60 and 100 Mbps. Picture-quality selector `0x30` returns a 150 Mbps target in the MP4 encoder lookup. The same selector in the stock 3840×2160 XAVC-L MXF sequence builder falls back to about 50 Mbps for the NAL rate and 47 Mbps for the encoder target in the offline test. [Sony FS5 workflow](https://pro.sony/ue_US/products/handheld-camcorders/broadcast-pxwfs5-pxwfsk-workflow), Firmware trace |
| 10-bit 4K internal | Stock UHD XAVC is 8-bit 4:2:0. The v4.02 emulator produced matched SPS and Long GOP MXF descriptors for 3840×2160 10-bit 4:2:0 and 4:2:2 at 100, 150 and 200 Mb/s. This verifies the metadata prototype. Encoding 10-bit samples and recording to SD remain unverified. [Sony v4.02 release](https://www.sony.com/electronics/support/software/mpengb00000075), UHD test results |
| 10-bit HDMI | A hands-on FS5 review reports Sony confirmed 8-bit HDMI in HD and UHD at launch. No 10-bit HDMI mode was identified in the inspected v4.02 code, and the live USB scan supplied no HDMI measurement. [Newsshooter FS5 review and Sony response](https://www.newsshooter.com/2015/12/02/sony-fs5-review-a-grab-and-shoot-camera-for-the-large-sensor-era/) |
| 1.33× anamorphic de-squeeze | No dedicated preview route or control was found in the English UI resources, application library, or inspected display and HDMI components. The stock `SQUEEZE` setting applies to SD down-conversion. A monitor with 1.33× de-squeeze can apply it to the preview. [Sony manual, p. 154](https://pro.sony/support/res/manuals/4581/45c09361d5346b078e5d8e7a34719757/45818491M.pdf), [Atomos monitor specifications](https://www.atomos.com/tech-specs/shinobi/) |

### Internal 10-bit UHD on v4.02

The SD card was accessible as an exFAT volume. The H.264 sequence parameter
sets of all 11 MXF clips reported 1920×1080, profile IDC 122 (High 4:2:2), and
10 bits each for luma and chroma. The clip sidecars identify the PXW-FS5 and
list 23.98p (one clip), 29.97p (one), and 59.94p (nine). The card held no UHD
sample. Sony specifies 8-bit 4:2:0 for stock UHD XAVC-L. The live pass read
the clip and sidecar headers over mass storage. Header reader, [Sony v4.02 release](https://www.sony.com/electronics/support/software/mpengb00000075)

| Layer | v4.02 evidence |
| --- | --- |
| Recording application | `libObj.so` `ProcRecStart` initializes the explicit chroma and bit-depth call flags to zero at `0xacec84` and `0xacec86`. At `0xacf3b0–0xacf3ec`, MPEG HD422 (`0x2000`) and HD420 (`0x4000`) set both flags. XAVC Long (`0x800`, named `MXF_AVC_LONG`) leaves both clear. The calls to `SetRecColorFormat` and `SetRecVideoBitDepth` at `0xacff68` and `0xacff7c` therefore do not run for that XAVC-L path. |
| Recorder interface | `libmpr.so` `FeaCore::SetRecVideoBitDepth` at `0x4d289c` accepts 0 and 1. `MprMonCtrl::CnvVideoBitDepth` at `0x7ff8f8` names those values `8bit` and `10bit`. `SetRecColorFormat` at `0x4d281c` stores a separate chroma field. |
| AVC codec firmware | The Beaune `SW_VER_03_41_01` / `HIF_VER_0541` image can be expanded offline using the word-based decoder at `ipl.bin` file offset `0x43a0`. The first of nine decoded sections loads at `0x80000000` and is `0x20911c` bytes. The AVC encoder's header writer handles profile IDC 110 (High 10) and 122 (High 4:2:2) in addition to IDC 100 (High). It serializes the SPS chroma field and two bit-depth fields at `0x8013e478–0x8013e4b4`. |
| Bit-depth selection inside the codec | The header setup at `0x80142f28` sets the SPS luma/chroma depth-minus-8 fields to either 0 or 2. The AVC sequence setup at `0x80140e24–0x80140fd0` supplies the profile and depth inputs to that path. These are loaded MIPS addresses in the decoded Beaune image. |
| Clip registration | `libdiablo.so` names both 3840×2160 and 4096×2160 High 4:2:2 Intra entries in its shared clip-registration data. They describe MXF media types. |

The v4.02 UHD recording trace
follows the frame descriptors through 4K VIO to Beaune and identifies the
stock XAVC-L UHD encoder presets. They select AVC High Profile, level 5.1.
The sample precision and layout of the UHD input buffers remain unverified.

#### Beaune AVC header emulation

The sequence setup routine at `0x80140dc0` reads picture geometry and sample
format from the same input record and passes them to separate routines. At
`0x80140eb4–0x80140ebc` it loads width and height parameters for `0x80142ee4`.
At `0x80140fc0–0x80140fd0` it passes chroma and depth fields to `0x80142f28`.
The SPS writer consumes both sets of fields at `0x8013e188`. These addresses
are in the decoded MIPS image.

The probe checks the hashes of Sony's v4.02 inputs, decodes the codec section
in memory, and runs the sequence parser through its geometry and sample-format
setup. It then runs the SPS writer in Unicorn and decodes the resulting AVC
sequence parameter set using the same parser used for the camera samples.
Reproduction script

| Synthetic input | Emitted dimensions | Profile, level | Chroma and sample depth |
| --- | --- | --- | --- |
| 8-bit UHD control | 3840×2160 | High (100), 5.1 | 4:2:0, 8-bit |
| UHD High 10 | 3840×2160 | High 10 (110), 5.1 | 4:2:0, 10-bit |
| UHD High 4:2:2 | 3840×2160 | High 4:2:2 (122), 5.1 | 4:2:2, 10-bit |

The same probe also produces headers for 4096×2160. Stock XAVC-L selects
Full HD presets when given that width at the three normal UHD timings, and
its VIO activation lookup rejects the size. The stock 3840×2160 path passes
both checks. Live UHD input surfaces, hardware encoding and the MXF writer
still need evidence. UHD and DCI test results

### Firmware evidence for higher bitrates and additional formats

- **150 Mbps encoder target.** In the v4.02 `av-cam.bin`, the Thumb literal
  load and add at file offsets `0xefc9a` and `0xefc9c` resolve to a five-word
  table at `0x6adb08`. Its entries in bits per second are 150,000,000,
  100,000,000, 97,000,000, 57,000,000, and 50,000,000. The caller at
  `0xefe86` loads its index from the encoder input, calls the lookup,
  and encodes the result into the target-rate field of the codec sequence
  parameters. `ExCodecEncMp4::SetSeqPrmMp4Core` reaches that caller from
  `0xf0e6e` and logs the target rate. The stock XAVC-L MXF builder uses
  a separate rate table with the fallback described above.
- **200 Mbps and higher.** `libmpr.so` contains named 200/240/300/600 Mbps
  media quality values. In `libdiablo.so`, relocations link the 4096×2160
  240/300 Mbps AVC frame-rate records at `0x5110b4` and `0x510fa8` to
  `g_TlistPdsVideoTypeRegClipTable` at `0x727404`. The 200 Mbps named
  records cover 2048×1080 and 1920×1080. These are media-registration
  descriptions. Sony documents comparable 4K XAVC Intra recording on the
  FS7. [Sony professional recording-format tables](https://pro.sony/s3/cms-static-content/uploadfile/47/1237494929047.pdf)
- **True 24.000 definition.** `libdiablo.so` has separate AVC frame-rate
  records `tblAvc_FrameRate_2400P` at `0x736e2b` with big-endian
  numerator/denominator 24/1 and `tblAvc_FrameRate_2398P` at `0x736ece`
  with 24000/1001. This confirms the library can represent both rates.
- **DCI image geometry.** `av-cam.bin` has 4096×2160 geometry records in
  the table at `0x6d397c` that code at `0x1c887e` and `0x1c8880`
  selects. The stock English resources put the explicit 4096×2160 labels
  under RAW output. The normal 2160 recording labels list 24p/25p/30p
  with 60/100 Mbps.
- **Other codecs.** `libmpr.so` contains a ProRes writer vocabulary, an
  XAVC Intra content type, and an HEVC label in MP4 media-handler code.
  These entries establish media handling properties. The inspected FS5
  capture settings expose XAVC Long GOP, AVCHD, and licensed MPEG HD.

Sony also documents the 4K/2K Super Slow feature traced in the earlier report
under the installed RAW option. The 4K path outputs a roughly four-second
100/120 fps burst and the 2K path supports up to 200/240 fps with a compatible
external recorder. For 10-bit DCI capture at higher bitrates, a compatible
recorder can encode the 12-bit SDI RAW feed as ProRes 422. The recorder
determines the resulting codec and data rate. [Sony RAW license](https://pro.sony/ue_US/pdf/products/software-licences-and-updates/cbkz-fs5rif),
[Sony FS5 RAW workflow](https://pro.sony/ue_US/insight/filmmaking-tips/broadcast-pxwfs5-raw-shooting-tips),
[Apple ProRes target data rates](https://www.apple.com/final-cut-pro/docs/Apple_ProRes.pdf)

## Bottom line

Both official FS5 releases are intact, authentic, decryptable, and rich enough
for serious static analysis. The connected camera confirms that it runs v4.02,
and the user reports all three FS5 licenses installed. The firmware contains
the complete UI and software plumbing for the FS5's documented RAW and
continuous-HFR upgrades, together with an explicit license table. Sony
documents the traced 4K/2K Super Slow implementation as an external RAW
feature. For internal 10-bit, the 3840×2160 image-transfer path and Beaune's
separate sample-format fields provide the clearest starting point.

The v4.02 → v4.03 comparison finds no property-value change and no normalized
instruction-shape change in any of the 1,082 named functions in `libObj.so`.
The newly traced Super Slow routes and local ORIL paths are also unchanged.
The clearest substantive change is a Wi-Fi key-reinstallation defense. See
`VERSION_COMPARISON.md` for the corrected evidence and
`ORIL_AND_HIDDEN_FEATURE_TRACE.md` for the implementation trace. The FS7
v4.31 package is also intact, but its useful payload remains behind Sony's
professional `type2` encryption wrapper.

The most valuable next comparison would be a read-only FS5M2 backup and
runtime/file inventory from a legitimately owned camera. Sony's combined
manual says RAW and HFR are preinstalled on FS5M2 while MPEG HD remains a paid
option on both bodies. Sony publishes no user firmware updater for FS5M2, so a
normal updater-to-updater diff is not available.

## Source integrity and provenance

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `PXW-FS5_V402_Win_E.zip` | 93,633,568 | `E837AB2544D9A7E18016585BC134FE48B25AA09DFD0E996BD629FE6D118420EF` |
| `PXW-FS5_V402_Mac_E.zip` | 89,876,389 | `15615B61D7AFE3F8A9FF098DA22E3572BA38F3B03E7B6805B0AD55CB4F61BFC7` |
| `FirmwareData_PXWFS5V402.dat` | 84,028,560 | `669E2A06ADF094750F4BC892B140B6292A439331A925A161081BF01F398BF2E0` |
| `PXW-FS5_V403_E.zip` | 172,498,870 | `9770924AE34558225FD0BE1F5806A3A469AC7E6AAD9B85E5524A092E04E0C671` |
| `Update_PXWFS5V403.exe` | 92,815,384 | `3F51FFA66872D445FBDA6AF611B1F3EC591451EC2086403E4D930AC4836F009C` |
| `Update_PXWFS5V403.dmg` | 85,367,504 | `FCE8242233CE113C4502FDE3458D61A601AA9D906D22E467626A4AAC3C21456B` |
| `FirmwareData_PXWFS5V403.dat` | 84,028,560 | `3A20419B2AD8BA9C6629716EAFFC19AD1A1B09D3245A4034F5A3DB7126BF192E` |

The v4.02 Windows EXE and v4.03 EXE have valid Authenticode signatures from
Sony Corporation. The source archives were only read and copied; they were not
altered.

## Package format and platform

`fwtool.py` decrypted the `FirmwareData` payload and unpacked its UFU/FDAT
container, `firmware.tar`, `nflasha15`, `nflasha3`, initrd, and updater image.
The generated configurations identify:

- versions `4.02` and `4.03`
- model word `0x51040012`
- fwtool update/crypto family `CXD90014`
- normal Sony USB IDs including `054c:047d`, `054c:0448`, and others
- updater USB ID `054c:03e2`

The `CXD90014` value is fwtool's updater/crypto-family label; it should not be
mistaken for a definitive physical-SoC part number. The OpenMemories hardware
map lists the FS5's imaging SoC as Sirius (`CXD90009`), plus a Beaune codec and
a Furud/Xilinx Spartan-6 HDMI processor. The unpacked update contains matching
`beaune/firmware.bin` and `1010_furud/frd_top.bin` components.

Each extracted tree contains 880 files. The v4.03 file-magic inventory finds
407 ELF objects, all little-endian 32-bit ARM:

- 62 executables (`ET_EXEC`)
- 276 shared objects (`ET_DYN`)
- 69 relocatable objects/kernel modules (`ET_REL`)

High-value targets include:

| Component | Role/evidence |
| --- | --- |
| `lib/libObj.so` | 22.5 MB main application/UI/object logic; symbols expose RAW, S&Q, HFR, Super Slow, option, and output-format views. |
| `lib/libmpr.so` | 11.8 MB media/recorder stack. |
| `lib/libdiablo.so` | 7.6 MB image/control/media layer with more than 10,000 symbols. |
| `nflasha3/.../av-cam.bin` | 12.0 MB secondary camera/image-processing binary; not an ELF. |
| `beaune/firmware.bin` | Codec coprocessor image. |
| `1010_furud/frd_top.bin` | FPGA bitstream. |
| `lib/libInfraOptionInstaller.so` | Stock option list, license verification, backup identifiers, and device/model binding. |
| `lib/libJiritsu.so`, `bin/bk.elf`, `bin/launch_shell.elf` | Service/backup/shell-related building blocks worth tracing for read-only access. |

This architecture is materially different from the ARM64 A7 IV/A7S III
firmware. Their addresses and helper binaries are not portable.

## Confirmed stock option table

`libInfraOptionInstaller.so` contains an eleven-slot table at file offset
`0xc514`; four slots are active. The accompanying stock code exposes functions
to obtain an option's status-property, install-key-property, license-model-
property, display name, and filename pattern. The six regional BK4 profiles
initialize all of these fields to ASCII zeroes.

| Option | Status property | Meaning |
| --- | --- | --- |
| `CBKZ-X70FX` | `0x01ae0000` | Shared option for a different Sony product; not an FS5 feature candidate. |
| `CBKZ-SLMP` | `0x01ae0002` | MPEG HD recording option. Sony documents it as paid on both FS5 and FS5M2. |
| `CBKZ-FS5RIF` | `0x01ae0001` | External RAW option. Sony documents it as paid on FS5 and preinstalled on FS5M2. |
| `CBKZ-FS5HFR` | `0x01ae0003` | Continuous 120/100 fps Full HD option. Sony documents it as paid on FS5 and preinstalled on FS5M2. |

The full read-only decode, including the associated metadata property IDs, is
in `analysis/software-option-table.json`. This research maps the boundary but
does not attempt license-key creation, forgery, or bypass.

### INSTALL OPTION in v4.03

Sony's stock workflow reads a device-bound Install File from the root of
an SD card or Memory Stick in slot A. A successful installation activates
an existing feature and restarts the camera. Sony supplies a dedicated
Install File for this purpose. Its text and PDF key exports serve as
references. [Sony FS5 RAW installation guide](https://pro.sony/s3/cms-static-content/uploadfile/11/1237494751311.pdf)

The menu entry in `libObj.so` targets `view/SOFTWARE_OPTION`, with
`ViewSoftwareOptionToInstance` at ELF VA `0x8E74E9` including the Thumb
bit. The view queries media and the `model/FUNCTION_LOCK` installer state,
including available-option discovery status and the execution result.

In `libInfraOptionInstaller.so`, the worker dispatches discovery to
`Command::get_installable_option_list` and commit to
`Command::install_option_list`. The shared media path calls
`LicenseFile::find_license_data` at `0x7F78`, opens and reads the
recognized license file, checks its install key against the camera and
option, and checks whether the license is already installed. The commit
path updates the option's Backup state. The USB option installer also
dispatches structured license operations to this library.

The inspected path handles license data and contains no supported
handoff to a shell interpreter or application loader. The catalogue
covers existing Sony options and has no custom QFHD 10-bit or internal
DCI record entry. Using this menu would therefore require a supported
Sony option license. It provides no delivery path for the RAM-only
recording-menu test.

An isolated emulator with a fresh blank FAT32 card showed all three FS5
options as Installed. INSTALL OPTION text was gray, although its row
could receive focus. Selecting it yielded no usable installation prompt
in that run. The test does not isolate the complete menu-enable
predicate, since it combines a blank card, an already licensed settings
image, and the emulator's display behavior.
Empty-card menu capture

## Feature evidence

### Confirmed implementation, documented gate

The FS5 image includes executable UI/application paths for:

- `ViewRawOutputFormatToInstance`
- `ViewSqRec_HFRToInstance`
- `ViewSoftwareOptionToInstance`
- `ViewSoftwareOptionUSBToInstance`
- `ViewSuperslowRecToInstance`
- `ACT_RAW_BI`, `ACT_RAWOutputFormat_BI`, and S&Q/HFR action classes

The English resource includes RAW output formats from 2048x1080 through
4096x2160 at 24/25/30/50/60p. These are consistent with the documented RAW
option and are not evidence that the unlicensed base camera can use every
listed combination.

### Implemented licensed SDI RAW pipeline for 4K/2K Super Slow

The English resource and the area-check catalogue contain:

```text
2K SUPER SLOW
4K SUPER SLOW
4K/2K SUPER SLOW
STRID_FUNC_2KSUPERSLOW_BI
STRID_FUNC_4KSUPERSLOW_BI
STRID_FUNC_2K4KSUPERSLOW_BI
```

The evidence now extends well beyond those labels:

- `libObj.so` contains executable routers and constructors for
  `view/2KSUPERSLOW_REC` and `view/4KSUPERSLOW_REC`;
- `Is2KrawSsmHFR` tests image-frame-rate and RAW-output state;
- `av-cam.bin` contains directly referenced 2K/4K Super Slow buffering,
  transfer, and sequence diagnostics; and
- the matched v4.02/v4.03 routes have identical normalized instruction
  sequences.

Sony documents these menu paths under 4K/2K RAW Super Slow. They deliver video
over SDI with the RAW option. Internal 4K/2K Super Slow capture remains
unverified. The addresses and predicate findings are in
[`ORIL_AND_HIDDEN_FEATURE_TRACE.md`](ORIL_AND_HIDDEN_FEATURE_TRACE.md).

### Present but not hidden

S-Log2/3, HLG, gamma-display assist, proxy recording, streaming, and FTP have
substantial UI/resources and application paths. They are documented FS5
features and therefore do not belong on a hidden-feature list.

### Negative/weak leads

No clear English resource or named-symbol hit was found for `open gate`,
`anamorphic`, `de-squeeze`, or `shutter angle`. This is not proof of absence,
but it makes direct ports of the recent A7 feature work poor first targets.
An open-gate analogy is also physically weaker on a video-oriented Super-35
sensor than on the 3:2 still-camera sensors used by the A7 projects.

The image contains monitor-LUT/gamma-display machinery, but the FS5 already
uses monitoring LUT behavior. No user-importable LUT route comparable to the
newer Cinema Line implementation has been established.

## Regional BK4 baseline

All six `0110_backup` profiles pass checksum verification and expose 19,068
properties each. Only 70 vary by region. A useful identity property is:

- `0x01070c11 = "PXW-FS5NT"` for the J/NTSC/UC group
- `0x01070c11 = "PXW-FS5PAL"` for the CEE/CN1/PAL group

Other differences cluster around PAL/NTSC timing, locale, language, date, and
regional defaults. The complete grouped diff is in
`analysis/regional-profile-diff.json`. A checksum-valid live backup would let
us distinguish the camera's runtime/product/option state from these factory
profiles without writing anything.

## Ranked next work

1. **Resolve the UHD sample layout.** Identify the buffer producer and the
   bit depth and packing at the 3840×2160 encoder transfer boundary. Map the
   ARM command fields to Beaune's sequence inputs.
2. **Resolve true 24.000 timing.** Trace the camera's recording-format
   selection into the sensor timebase and the writer's timecode and edit rate.
3. **Trace DCI image buffers.** Follow the 4096×2160 imaging geometry into
   the SDI RAW path and identify any shared buffer producer with UHD.
4. **Map the 70 regional properties to symbols.** The NT/PAL split gives known
   controls for validating ARM disassembly and property-reference searches.
5. **Keep live work at the read-only boundary.** Normal-mode identification is
   complete. Do not request a temporary updater shell until a command guard
   has been reviewed and hash-pinned; no backup writes or sync commands.
6. **Find a legitimate FS5M2 comparison source.** A private read-only backup
   and hashes of selected runtime files would be highly informative. Keep
   serial/license data private and do not redistribute Sony binaries.
7. **Defer permanent firmware repacking.** A recent CXD90014-family report
   describes a boot loop after an apparently valid modified filesystem moved
   compressed blocks while a warm-boot snapshot retained old offsets. The FS5
   also has multiple interdependent images, so static repacking is not an
   acceptable first experiment.

## Sources

- [Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE)
- [fwtool.py](https://github.com/ma1co/fwtool.py)
- [OpenMemories hardware map](https://openmemories.readthedocs.io/hardware.html)
- [Sony FS5/FS5M2 combined manual](https://pro.sony/s3/2018/06/15102616/45818491M.pdf)
- [Sony CBKZ-FS5HFR description](https://pro.sony/en_AL/pdf/products/software-licences-and-updates/cbkz-fs5hfr)
- [Sony FS5 v4.02 release page](https://www.sony-asia.com/electronics/support/professional-camcorders-handheld-camcorders/pxw-fs5/software/mpengb00000075)
- [Sony FS5 v4.03 release page](https://www.sony.jp/ls-camera/update/pxw-fs5.html)
- [Sony FS5M2 downloads page](https://www.sony.com/electronics/support/professional-camcorders-handheld-camcorders/pxw-fs5m2/downloads)
- [Sony-PMCA-RE issue list, including CXD90014-family boot-loop report #752](https://github.com/ma1co/Sony-PMCA-RE/issues/752)
