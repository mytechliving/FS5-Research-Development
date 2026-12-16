# Sony PXW-FS5 QEMU port

An experimental `sony-fs5` machine derived from the A6000 emulator at
[bionz-x-research e888e0ba](https://github.com/ivica00/bionz-x-research/tree/e888e0ba2c6518e03c553de5609eacd8c0721d2c/emulators/a6000).
It reuses the CXD90014 CPU and device models and supplies an FS5 boot profile.
The existing A6000 source directory is unchanged: setup applies the FS5 patch
only to the dedicated QEMU build checkout.

This is a port in progress. The stock FS5 kernel and ext2 initrd **boot to a
working diagnostic shell on four cores**, including PCIe host initialization
with no downstream device. The stock NAND drivers also provisioned the virtual
flash and verified all 483 MiB by fresh guest readback. Camera mode now
recreates the FS5 boot handoff and runs the original application's startup
entry points and menus. The simulated preview can display a scene under those
menus. Stock sensor capture and encoding remain under development. See
[BOOT_EVIDENCE.md](BOOT_EVIDENCE.md) for the checked firmware addresses,
memory reservations, geometry, hashes, and remaining assumptions, and
[VALIDATION.md](VALIDATION.md) for actual test results and startup failures.

## FS5 hardware split

The Sirius/DFE review identifies embedded FS5 DDR programming tables and
front-end class methods. All 284 isolated component cases pass, including
620 ordered register stores to private shadow memory. Those stores do not
establish physical DDR initialization or pixel movement. The original FS5
`DrvSgc` status methods return zero directly, which differs from the A6000
reference model's register-polling assumptions. The only local `dfe.bin`
belongs to A6000 reference firmware; compatibility with FS5 is unverified.
See the DFE review,
profile selection
and the growing pipeline catalog.

Six fresh armed-job snapshots resolve the active RC completion dispatch:
queue type 2 uses request mode 1 and finisher `0x4396D748`. The IRQ handler
`0x4396A598` releases the job before its callback, which only logs `RCVend`.
The message/wait route at `0x4396A210` belongs to queue type 1, so its absence
alone is not a completion test for type 2. The new guest also has zero IRQ41
and execution-IRQ entries, and transfers zero VFX fields. It closes cleanly.
Thirty-five bounded finisher cases pass: seven full returns and 28 stops at
the error-logging boundary. Their supplied status values establish control
policy, not completed image processing. The RC pixel executor remains missing.
See the completion investigation.

Fresh native traces identify the recurring CCNR resets as RCV overflow recovery.
The RCV allocator has two job slots: both reach state4, the next lookup returns
null, and error7 sets the recovery flag. All 32 complete allocation snapshots
replay the original firmware instructions and match the captured result and
queue state. A further guest verifies 366 state writes across 30 recoveries:
cleanup frees the jobs, while RC IRQ41 and normal completion never run in the
observed interval. The common release helper also runs during cleanup; those
calls are not normal completions. Increasing the queue alone would postpone
exhaustion. This is emulator evidence, not a diagnosis of the physical-camera
stall. Native RC processing, downstream pixels and encoding remain unresolved.
See the RCV queue investigation.

The HD CCNR component replay now completes all eight captured submits, matching
7,176 device accesses and the returned global state. Two delayed main-output
releases cross a runtime DMM binding absent from the raw AV-CAM file; the optional
`--recorded-dmm-replies` mode validates and uses those same calls' native replies.
This is an explicit external-service boundary, not DMM or pixel emulation.
All 16 return-flag combinations agree. Main-output history and compressed-output
history have different handles and release behavior. Separate native traces also
show repeated open/close intervals of three submits, with no close-timeout branch.
The closes come from Sony's unconditional recovery policy, as traced above.
These API successes do not establish continuous image streaming.
See the output-lifetime investigation.

VFX has an explicit `vfx-iib=on` data-transport experiment. It moves opaque
payloads from internal slots 3 to 4 and 6 to 7, preserves every byte and frame
sequence, and waits for input/output availability. It accepts the observed
1920×540 HD field and 1984×2160 UHD lane configurations. Thirteen VFX qtests
and four Spica regression tests pass, including captured native HD/UHD writes.
IRQ77/78 are wired but conditional on the native enable bits. Stock streaming
uses mode1 with a null callback and interrupt enable0, so no VFX ISR is expected
there. Sony pixel packing and byte identity on hardware remain unverified;
the fixture pattern is not a native 10-bit image or clip.
Use `virtual-imager` for receiver-only tests. With `sensor-input`, enabling
`vfx-iib` keeps the synthetic source attached to the upstream RC path and
leaves VFX to the IIB model.
There is currently no native producer for these IIB slots. See
the startup and streaming investigation
and actual test receipts.
The earlier unsupported formatter fault was the missing HD startup shape;
the corrected full guest has zero VFX faults. Without an input producer it
still transfers no frames. A separate native run preserves all 2,073,600 bytes
of one explicitly host-supplied HD field, with the stock streaming interrupt
policy. Both runs reach the UHD format label. The input and output consumer
in that experiment are host fixtures; native capture and encoding remain
incomplete. See the native streaming audit.

The stock CCNR producer also supplies a null completion callback. A fresh
native trial verifies this across 262 submissions, with zero callback-table
values in all 16 captured entry/return snapshots. Eighty original ISR replay
cases establish status acknowledgement and error propagation; a timer IRQ
alone would not establish a completed image. CCNR still has no pixel backend.
The earlier isolated HD replay stopped at an uncaptured OS buffer-retirement
service on its third call; the recorded DMM boundary described above resolves
that component-replay limitation. The full guest completed all submissions.
See the CCNR streaming investigation.

Stock UHD's middle path is now verified as RC -> Spica -> VFX -> CCNR,
using internal channels 2 -> 3 -> 4 and 5 -> 6 -> 7. The original Spica
driver's left callback queue filled because the default FS5 machine never
delivered its completion interrupt. The experimental machine option
`spica-control=on` enables the reference repository's command-only model
at `F3810000/F3910000`, using the FS5-verified IRQ81/82 descriptors.
In a matched UHD trial, both lanes resumed: 29 starts and 58 native ISR
entries each, with empty callback queues at the observed entries. Four
qtests cover routing, acknowledgement, masking, cancellation and reset.
The option is disabled by default and generates hypothetical timer events;
it implements no Spica pixel processing. The UHD screen remains black with
E:61:44. See the Spica/VFX investigation
and route/control audit.

Eight synchronous UHD CCNR submissions now replay through the original
`436FA004` routine, including native start writes and return. All 7,176 device
accesses, 12,288 bytes of CCNR state per call and returned status match the
same QEMU invocations. The two lanes consume internal selectors 4 and 7 and
program output addresses separated by 1,920 bytes. The expanded observer also
captures register-table copies made through shared memory helpers.
This verifies configuration; the CCNR fallback device still does not process
pixels. See the CCNR investigation
and independent audit.

Native menu automation now reaches stock XAVC 2160/30p at 60 Mb/s. Fresh
UHD captures reproduce eight original request compilers, eight program
constructors and eight complete hardware starts, including all 680 register
accesses. Paused RAM verifies both upstream source owners without overlaps.
This is configuration and submission evidence; the captured UHD LCD has
status text over black, and native pixels and encoding remain unimplemented.

The UHD upstream stride is 3,904 pixels for 2,160 rows. Private compression-off
replays require 16,865,280 bytes, exceeding both the stock 9,276,416-byte source
unit and the 16,588,800-byte downstream unit. Simply enlarging both sources
also exceeds their shared 48 MiB parent once its auxiliary allocations are
included. These measurements do not establish that disabling compression is
required for 10-bit recording or that this caused the earlier recording stall.
Fresh UHD downstream construction also matches eight actual dispatches on
both lanes: 31 strips and 9,132 generated program/coefficient bytes per call.
This removes the need to reconstruct inputs from separate UHD snapshots.
See `Analysis/yc-uhd-source-and-pool-investigation-20261205.txt` for receipts,
native pool arithmetic and reproduction commands.

A QEMU plugin repair now attributes shared code to the executing CPU in the
four-core icount guest. Setup applies `patches/plugin-runtime-vcpu-index.patch`;
eight before/after cases pass. Eight complete original upstream hardware-start
replays also pass, including Sony's `liro.ko` lock routine and all 680 observed
register accesses. One initial interrupt mask per call is explicitly captured
model configuration. Older trace CPU labels need fresh checks when used to
identify an executing CPU.

The preceding original mode0 constructor also passes eight replay cases.
Each generates 316 bytes from poisoned output, matching the guest capture.
All 192 program bytes consumed by start are freshly generated; supplying the
rebuilt programs reproduces the same native register transactions. A changed
line width is rejected at the DMA store. These are verified HD control/data
construction paths; pixel precision and encoding remain unimplemented.

A paused guest verifies ownership of both larger upstream source extents.
Their contents exactly reproduce the existing 384x216 byte-luma fixture;
they do not establish Sony pixel packing or 10-bit precision. The hardware
model still lacks native source pixels and encoding. See
`Analysis/yc-upstream-ownership-and-start-investigation-20261205.txt` for
passing audits, retained failures, build hashes and reproduction commands.

An HD follow-up now selects native input unit `0x2D9` with compression disabled
in a disposable guest. All 208 observed upstream requests fit their normally
allocated 8,294,400-byte extents, and the downstream reader receives the same
format and addresses. Sixteen original compiler replays match their native
request outputs. Output formatter and DMA register writes are also reproduced
privately. The hardware model still lacks native source pixels and encoding;
this is not a working 10-bit recording patch. See
`Analysis/yc-upstream-allocation-and-compiler-investigation-20261205.txt`.

The upstream YC path now has native QEMU evidence: two calls to `437DF288`
feed `43964AB4` with paired lanes targeting the same source buffer. Eight
captured construction prefixes reproduce all 212 generated bytes. Clearing
their output compression flag privately raises the calculated requirement to
4,928,256 bytes, above the retained 2,820,096-byte allocation. This identifies
an upstream capacity constraint; it does not provide uncompressed pixels or
prove the cause of earlier camera stalls. Three read-only guest trials close
cleanly, and the QEMU hardware model is unchanged. See
`Analysis/yc-upstream-submission-investigation-20261205.txt` for evidence,
reproduction and the distinct split/cyclic request layouts.

The default-off SRC transport now completes the original SDF diagnostic's
1920x1080, 3840x2160 and 4096x2160 uncompressed requests. Native AV-CAM constructs
two, four or five strips, the MDMA model delivers subsequent 30-word commands, and an
explicit identity byte executor copies each strip before final completion.
Full guest audits verify the complete source, output, unused tail, native
ACK/CMP replies, message release and DMM cleanup. This is an experimental
byte-transfer assumption; it does not decode compressed YC, establish pixel
precision or encode video.

Offline source-format follow-up is recorded in
`Analysis/yc-transpose-and-reference-investigation-20261205.txt`. A search of
13,408 distinct transposed bit-field mappings did not identify a pixel format.
The separately extracted public ILCE-6000 3.21 reference passes its partition
checksums but supplies no named EBC decoder. No reference firmware or guessed
pixel transform from that investigation is installed in the FS5 model.

Native source-routing work is recorded in
`Analysis/ccnr-source-routing-investigation-20261205.txt`. The initializer
restores the compression flag from a source-format table; its route override
changes the processing route independently. A 54-case replay audit passes,
and read-only QEMU tracing observes the native HD source-record selection.
These control-flow results do not provide pixel conversion or a recording
patch. The observer accepts an explicit site list and preserves original
instruction-window checks; the QEMU hardware model is unchanged.
An emulator-only diagnostic trial now switches the native producer from
route 4 (resize plus CCNR) to route 0 (resize only). Both retain compressed
input/output flags, and the route 0 display is black with E:61:44. The helper
and receipt describe a single verified guest-data edit, not a camera feature
installer or a successful pixel-processing model.

The route 0 capacity follow-up reproduces a native rejection when the HD
output compression flag is cleared while retaining unit `0x294`. Selecting
native unit `0x295` before initialization obtains the required 2,073,600-byte
field buffers and removes that rejection. A paused DDR audit validates three
current owners; subsequent tracing identifies request-slot exhaustion and
the F388 RC0 channel. Submission/start returns do not establish pixel or DMA
completion. The display remains uniform green with E:61:44. See
`Analysis/route0-resize-capacity-investigation-20261205.txt` for the paired
trials, ownership evidence, limitations and reproduction. No recording patch
or native 10-bit clip is supplied by this result.

The complete original RC program constructor now reproduces all 8,372 written
bytes for paired captured compressed/uncompressed HD requests. Twelve replay
cases verify that the output flag changes transfer byte geometry and the
output codec control while leaving input decoding unchanged. Commands and
descriptors start poisoned; only prior coefficient input is retained. See
`Analysis/route0-output-program-investigation-20261205.txt`. This provides a
native compiler harness for further format work, while compressed YC pixels,
sample precision and video encoding remain unresolved.

A retained UHD lane program also reproduces exactly across 8,648 native-written
bytes. The 27-case HD/UHD format audit identifies a distinct final-strip edge
rule and checks the source address spans. Clearing input compression exceeds
the declared HD and UHD source capacities despite a successful native compiler
return. See `Analysis/rc-uhd-input-format-investigation-20261205.txt`. These are
private construction tests; the UHD source is a sequential retained RAM dump,
and no pixel conversion, native 10-bit recording or camera patch is validated.

The request compiler and program constructor now run as a connected native
replay. A fresh QEMU trace supplies synchronous inputs; all 8,856 generated
program and coefficient bytes match four observed HD dispatches. The 18-case
chain passes independent checks, and the earlier 12-case builder regression
still passes. Saved UHD globals have three fields inconsistent with the saved
request slot. Adjusting them from the slot reproduces the program, but that
constructed input is not an observed UHD call. See
`Analysis/rc-request-construction-investigation-20261205.txt` for receipts,
failed assumptions and reproduction. Hardware pixel processing and encoding
remain unimplemented; none of these compiler results is a working RAM patch.

The source is `qemu-overlay/hw/arm/sony_fs5_src_stream.inc`, with the AIF
executor in `qemu-overlay/hw/dma/sony_fs5_aif_identity.inc`. Both are disabled
by default. From the workspace root in WSL, reproduce the bounded model tests:

```sh
python3 -m unittest discover -s 'FS5 Emulator/tests' -p test_src_stream.py -v
python3 -m unittest discover -s 'FS5 Emulator/tests' -p test_rc_stream.py -v
```

The current build and 31 passing tests are pinned in
`Analysis/qemu-src-stream-{build,test-results}-20261205.json`. Full guest
receipts are in `Analysis/sdf-qemu-hd-src-stream-20261205-v29` and
`Analysis/sdf-qemu-uhd-src-stream-20261205-v30`; each has separate stripe,
execution, sender and lifecycle audits. The harness
`Tools/trial_sdf_qemu_allocation.py --help` documents opt-in execution,
pool selection and buffer controls. These diagnostics are emulator-only.
The DCI trial `Analysis/sdf-qemu-dci-src-stream-20261205-v31` additionally
verifies a 256-pixel final strip, 17,694,720 transferred bytes and a preserved
7,471,104-byte output tail. It uses native input selector22 and output
selector51. The same four independent audits pass without changing QEMU.

The FS5 also has the separate **Beaune / CXD4236** codec chip identified by the
owner. Its shipped `beaune_drv.ko` confirms a PCIe device with Sony vendor ID
`104d` and device ID `9093`; its firmware runs MIPS code. It is not emulated by
the ARM Cortex-A5 CPU model. See [BEAUNE.md](BEAUNE.md) and the
[v4.03 recording and sensor map](RECORDING_PIPELINE.md).

```mermaid
flowchart LR
    ARM["CXD90014: ARM CPU, Linux, camera application"]
    B["CXD4236 Beaune: codec firmware and hardware"]
    SD["Virtual SD storage"]
    ARM <-->|"PCIe control, firmware upload, buffers"| B
    ARM -->|"4K VIO / AIF picture transfer"| B
    B -->|"Compressed output and metadata"| ARM
    ARM -->|"MXF writer"| SD
```

The stock recording path examined in this workspace is UHD **XAVC-L in MXF**.
A full FS5 emulator must model the Beaune interface and codec behavior as well
as the main SoC. A bootable main processor alone does not establish 4K encoding.
The known PCIe BAR windows are evidence for that work; the exact relationship
between PCIe and AIF picture transfer still needs implementation and validation.

The original on-demand loader has also been tested in a disposable full guest.
SA DECOMP selector `0x2C` maps to `/usr/sabin/sa_ebc_dec.bin`; the supplied
firmware has no such file, and the original loader returns `ENOENT` and load
error `0xFB00`. An invalid-selector control fails before opening any file.
Both replies reach the original receiver, and its queue is empty afterward.
This excludes that missing module as an immediately available decoder; it
does not identify the recording-source format or execute a decompressor.
The final trial is `Analysis/sa-odl-qemu-20261205-v4`, with 37 passing checks in
`Analysis/sa-odl-qemu-audit-20261205-v4.json`. Reproduce from the workspace root
in WSL, choosing new output directories:

```sh
bash Tools/run-arm-replay.sh Tools/build_odl_trace_plugin.py --output Analysis/odl-observer-new
bash Tools/run-arm-replay.sh Tools/trial_odl_qemu.py --observer Analysis/odl-observer-new --output Analysis/odl-trial-new
python3 Tools/audit_odl_qemu.py --trial Analysis/odl-trial-new --output Analysis/odl-audit-new.json
```

The observer checks original text and reads guest state without changing it.
The trial separates the full source tag `0x933E00` from receiver queue `0x3E00`
and verifies registration before submission. Neither the diagnostic request
nor its error response is a camera feature patch.

CamCore/RDC resource mapping and isolated native format replays now cover
both engine instances at HD, UHD and DCI sizes. The 360 invocations verify
1,036 original instruction windows and require no hardware status reads.
The observed register stores are recorded against inert backing memory;
they do not implement RDC image conversion. A separate full-guest observer
validated a known AV-CAM control point but saw no selected RDC entry calls
during startup and standby. See
`Analysis/yc-camcore-rdc-investigation-20261205.txt` for the resource map,
22-check independent audit, negative controls, and reproduction commands.
The current QEMU build is unchanged by that investigation.

A subsequent RDC check finds an exact five-segment companding relationship
between its native read/write tables, matching a public Sony RAW metadata
curve rule. This remains an inference about those tables, with rounding,
clipping and any connection to movie YC packets unresolved. Thirty native
display-metadata helper invocations also distinguish DCD, chroma phase and
range/color-space roles without establishing sample depth. See
`Analysis/yc-companding-and-metadata-investigation-20261205.txt` for the
checks and corrected JPEG/message-label leads. No pixel decoder or hardware
model behavior is added by these results.

## Local Windows workspace

The build runs in WSL Ubuntu. The Linux executable is
`[local path removed]`.
Validated copies of the existing v4.03 kernel, ext2 initrd, and kemco settings
are in `state/v403/`. These files and run logs are ignored by Git.

From this directory in PowerShell:

```powershell
# Boot the stock camera app and print the browser controls address.
.\run-fs5.ps1

# Prepare the NAND handoff, then start Sony's camera software with display windows.
.\run-fs5.ps1 -Display

# Open the camera LCD and controls in a browser instead.
.\run-fs5.ps1 -CamUi

# Test the camera handoff and save an LCD capture without opening windows.
.\run-fs5.ps1 -CameraSmoke

# Bounded boot test; writes logs/smoke-<UTC timestamp>/.
.\run-fs5.ps1 -Smoke

# Interactive diagnostic shell using the stock kernel and initrd.
.\run-fs5.ps1 -Shell

# Boot the kernel and original init directly.
.\run-fs5.ps1 -Stock

# Open display windows and keep the diagnostic shell in PowerShell.
.\run-fs5.ps1 -Shell -Display

# Attach the provisioned virtual NAND in read-only snapshot mode.
.\run-fs5.ps1 -Shell -Nand .\state\fs5-v403.nand
```

The diagnostic commands select `init=/bin/sh`, enable the serial console, and
increase the kernel log buffer to retain early boot messages. At the `#`
prompt, run `uname -a` to check the guest is responding. The shell runs in the
PowerShell terminal. Use Ctrl+C to stop QEMU.

The diagnostic shell leaves the video preview off. Older builds print
`[VPH] YUV layer still off` over the prompt as the display timer runs. Press
Enter to redraw the prompt. Current FS5 builds silence those idle messages by
default.

`-Display` opens the QEMU windows through WSLg and selects camera startup.
**QEMU (Sony PXW-FS5-0)** is the virtual LCD. Window `-1` is HDMI and shows
a no-signal surface. `-Shell -Display` opens the same windows with the
diagnostic shell, which leaves the LCD black.

Camera startup first reconstructs the MUMIN NAND map from `state/fs5-v403.nand`
using the stock FS5 NAND driver in a temporary emulator process. It then boots
a fresh process with Sony's `/sbin/init`, the reconstructed map, and the FS5
v4.03 application images at their verified load addresses. The virtual NAND
uses snapshot mode by default. The camera terminal uses UART2 (`ttyAM1`) so the camera
application can use UART0.

### Preview, diagnostics, and saved state

```powershell
.\run-fs5.ps1 -CamUi -VideoSignal -Persist -DebugLog
```

`-VideoSignal` draws a moving test scene behind Sony's display overlays when
the primary output is enabled and the firmware does not supply a YUV frame.
The scene exercises viewfinder and LCD composition. See [video signal](VIDEO_SIGNAL.md)
for the difference between the simulated scene, the `-PanelTest` generator,
and the stock CAMERA/PAINT effect.

Enable the virtual imager when starting a camera session to use Gamma and
Color Mode in the stock Picture Profile menu.

```powershell
.\run-fs5.ps1 -CamUi -VirtualImager
```

Open **CAMERA/PAINT → PICTURE PROFILE → PP1 → SETTING**. The virtual imager
simulates the sensor receiver's calibration phases and uses the FS5 frame
timing needed by the stock camera controls. The simulated preview is drawn
at the display output and gives priority to the firmware's YUV plane. With
the virtual imager, that plane can be active over an empty video buffer.
See [native settings](NATIVE_SETTINGS.md) for the control path and the
virtual sensor option below for processing an input image.

### Virtual sensor image input

Use the generated sensor chart or supply your own binary RGB PPM image.

```powershell
.\run-fs5.ps1 -SensorInput
.\run-fs5.ps1 -SensorImage .\input.ppm
```

Both options enable virtual receiver calibration. The source feeds the
camera image-bus and stock resize DMA jobs. The modeled Bayer and ISP stages
use the original firmware's gamma table and color matrix. The LCD and
viewfinder show the processed color image with the stock overlay when the
firmware enables the paired display decoders. See [sensor input verification](VIDEO_SIGNAL.md).

Camera launches print their session directory under `logs/camera-session-*`.
It contains the boot-handoff report and serial log, `serial.log` for QEMU and
the guest, `camui.log` for browser service messages, and `result.json` with
the exit status and cleanup result. `-DebugLog` adds `qemu.log` for guest errors
and unimplemented devices. It also timestamps dispatched buttons in `camui.log`.

`-Persist` copies the provisioned NAND to `state/persistent/fs5.nand` on the
first launch. Later launches reuse that copy for guest writes. `-StateDir PATH`
selects another profile. Each startup loads the saved `Backup.bin` after
checking its checksum and v4.03 boot-image layout. Start one writable session
per profile. The serial shell's `sync` command flushes guest filesystem writes
before a controlled stop.

### Virtual SD slot A

```powershell
.\run-fs5.ps1 -CamUi -VideoSignal -Sd64
```

`-Sd64` attaches the sparse 64 GiB FAT32 image at
`state/fs5-sdxc-fat32-64g.img` and reports Class 10. Sony's MEDIA INFO shows
65,511 MB free on the new image. The shooting display still shows zero
available recording minutes. To create the image in a fresh workspace, run
`python .\tools\fs5_sd.py create .\state\fs5-sdxc-fat32-64g.img --size-gib 64`.

For a small FAT32 storage test, create and select an explicit raw image:

```powershell
python .\tools\fs5_sd.py create .\state\fs5-sd.img
.\run-fs5.ps1 -CamUi -SdCard .\state\fs5-sd.img
```

The helper creates a sparse 4 GiB raw image with a FAT32 partition. QEMU
attaches it as a writable SDHC card in slot A. The image is a regular local
file that keeps any sectors the emulated device writes. The stock driver
detects the card and registers its partition. See [SD validation](sd-card.md)
for guest mount tests and recording limits.

For an explicitly selected image, `-SdClass10` (WSL: `--sd-class10`) advertises
the same Class 10 setting as `-Sd64`. This is a virtual card capability, not a
measurement of write throughput or proof that the selected recording format
works. A blank SDXC image for testing Sony's own format operation can be made
with `python tools/fs5_sd.py create-sdxc state/my-new-card.img`.

On Windows-backed WSL paths, use QCOW2 for camera formatting tests:
`qemu-img create -f qcow2 state/my-new-card.qcow2 64G`, then pass
`--sd-card state/my-new-card.qcow2 --sd-card-format qcow2 --sd-class10`.
The PowerShell equivalents are `-SdCard`, `-SdCardFormat qcow2`, and `-SdClass10`.
The launcher enables SD zero erase and block discard. The local
`patches/sd-bulk-zero-erase.patch` backports the optional zero-erase approach
from Christian Speich's QEMU SD performance work, with range validation and
host-error reporting. `setup-qemu.sh` stages this layer reproducibly.
Legacy card devices retain their default FF erase mode; SCR now advertises
the selected erased value accurately. This changes virtual media behavior.

The native SD command tests verify a complete 64 GiB erase, erased guest
reads, unchanged neighboring sectors, reversed/out-of-range rejection, and
legacy FF behavior. A QCOW2 overlay on this Windows workspace completed the
full erase in 0.958 seconds with 8,650,752 allocated bytes. The raw-image
variant on the Windows mount timed out and expanded its backing file; the
Linux filesystem raw-image control completed in milliseconds. These tests
do not by themselves establish successful camera formatting or recording.

The subsequent stock camera-app run completed Media Format and showed 153
minutes available in XAVC HD 1080/60i 50 standby. The saved QCOW2 card passed
`qemu-img check`; its exFAT partition and 33 directory-entry checksums verify.
The Record-button trial produced no native Beaune command and no MXF file.
See `../Analysis/emulator-native-format-record-control-20261204.json`.
The reusable formatted card is `state/native-cooperative-sdxc-zero-20261204.qcow2`.
From the outer workspace, `bash Tools/run-native-cooperative-camera.sh
--sd-card 'FS5 Emulator/state/native-cooperative-sdxc-zero-20261204.qcow2'
--sd-card-format qcow2` runs the bounded full application with cooperative
native command routing. Detailed QEMU tracing is optional via `--debug-log`.

`FS5_QEMU_OBSERVER=1` adds a private read-only observation socket when using
camui. `Tools/observe_fs5_emulator.py` saves bounded controller/register reads
and, with `--ram`, sequential 1 GiB DDR evidence with per-file hashes. These
reads are not an atomic checkpoint.

`FS5_QEMU_AVIF_IRQ99_PROBE=1` enables an explicit timing experiment. Original
FS5 AV-CAM routes IRQ99 through C20219 messages to the MC codec-poll tasks;
the inherited board had no IRQ99 wire. The probe adds one pulse per existing
model V after SYSV+4C and +50 are enabled. Pulse generation defaults off.
The FS5 boot code now sets IRQ98/99/101/102 to edges, matching two physical
camera reads of ICFGR6=D5557FF5. The earlier pulse-only application trial left
IRQ99 unserviced because the FS5 boot code had forced all four to level mode.
With IRQ99 edge delivery, stock AV-CAM consumes the native decoder version
and sends an encoder initialization command after the normal Record key.
Beaune then stops at an unmodeled read of 5C022004; no encoded frame exists.

Physical SYSV+44 frequency/phase still needs modeling: the measured current
mode (+10=2, +44=3) produces roughly five IRQ99 events per IRQ98 event. The
fixed-V probe remains an experiment. See
`../Analysis/emulator-avif-edge-trial-20261204/trial-summary.json`,
`../Analysis/fs5-physical-gic-triggers-20261204.json`, and
`../Analysis/fs5-physical-sysv-timing-20261204.json`.

### Browser camera controls

Run `-CamUi` and open `[local endpoint]` once the launcher prints the
address. Add `-Display` to keep the SDL windows alongside the browser panel.
`-CamUiPort` selects another port. Ctrl+C stops the camera and the local
browser server.

Select **LCD**, **Viewfinder**, or **HDMI** above the display. LCD and
Viewfinder use the shared primary scanout from the first QEMU window. HDMI
uses the separate line output. Sony's firmware controls panel routing.

To display color bars on the shared LCD and Viewfinder feed, launch a
panel-test session:

```powershell
.\run-fs5.ps1 -CamUi -PanelTest
```

The flag enables the emulated VPH panel pattern generator and keeps its
test control active during the firmware's startup. The color values are
approximate. Sony's CAMERA/PAINT color-bar setting uses a separate
upstream video-effect path.

The browser sends **MENU**, the arrows, **SEL/SET**, **Status**,
**Picture Profile**, **Display**, **Thumbnail**, and **Record** through the
FS5 input model. The firmware handles each button. Status and Picture
Profile use ASSIGN3 and ASSIGN2, so changing either assignment in the
camera menu changes that button's action. Record uses the body START/STOP
input and follows the firmware's media and recording checks.

`-CameraSmoke` makes a fresh `logs/camera-smoke-*/` with both boot stages'
serial logs, a `panel.ppm` capture, and `result.json`. The handoff result and
presence of visible pixels are reported separately.

Focus the QEMU display window to use the FS5 keyboard controls:

| Key | Camera input |
| --- | --- |
| **M** | MENU |
| **↑ ↓ ← →** | Move the selection using Sony's infrared remote commands |
| **Enter** | SEL/SET |
| **S** | ASSIGN3 (default Status Check) |
| **P** | ASSIGN2 (default Picture Profile) |
| **D** | DISPLAY |
| **T** | THUMBNAIL |
| **R** | START/STOP |

The diagnostic shell does not start the camera menu. The keys feed the
emulated camera inputs while the firmware display is still under development.

The FS5 front-controller model lets the stock firmware keep the LCD and
Viewfinder active through clock setup. A fresh camera session can show
Sony's **CLOCK SET** screen. Use **SEL/SET** to confirm each field.
[Front-controller evidence](FRONT_CONTROLLER.md)

The default PCIe host has an empty bus. The experimental Beaune boot
probe adds the FS5's Sony PCIe endpoint and runs the stock MIPS loader
using the images uploaded by the stock ARM driver.

Install Unicorn 2.1.4 in the WSL Python environment for the probe:

```sh
python3 -m venv ~/.venvs/sony-fs5-beaune
~/.venvs/sony-fs5-beaune/bin/python -m pip install unicorn==2.1.4
```

When the outer workspace's `Tools/beaune-python.sh` is present, the launcher
selects that patched engine by default. Set `FS5_BEAUNE_PYTHON` to override it
with another WSL Python. The loader-only probe works with stock Unicorn 2.1.4. Continuing the SPU
exposes [Unicorn issue 2272](https://github.com/unicorn-engine/unicorn/issues/2272):
a virtual-TLB fill in a branch delay slot can cause a spurious CPU exception.
This workspace has a separate engine build with the narrow backport from
[PR 2347](https://github.com/unicorn-engine/unicorn/pull/2347). Its source patch,
pinned base commit and hashes are in `../Tools/unicorn-delay-fix.patch` and
`../Analysis/tooling/unicorn-delay-fix.json`. It leaves the firmware unchanged.

From the outer workspace in WSL, use the local wrapper for MIPS runtime work:

```sh
bash Tools/beaune-python.sh -m unittest discover -s 'FS5 Emulator/tests' -p test_beaune_mips.py
export FS5_BEAUNE_PYTHON="$PWD/Tools/beaune-python.sh"
```

The wrapper selects the private engine under `~/fs5-analysis-tools/` without
replacing the installed Python package. `Tools/build-unicorn-delay-fix.sh`
rebuilds that pinned local checkout. It expects the downloaded CMake wheel
and pkgconf packages in `Tools/wheels`, plus the extracted CMake runtime.
Runtime reports include the engine library hash. This engine correction
does not supply mailbox, interrupts or encoder behavior.

Then launch with:

```powershell
.\run-fs5.ps1 -CamUi -Beaune
```

The probe saves the verified ARM upload details and the MIPS run result in
`logs/beaune-*/handoff.json` and `logs/beaune-*/mips.json`. The MIPS report
records the loader's progress and any hardware register or instruction
that stopped execution. This probe covers coprocessor boot. Video encoding
also requires the live mailbox, DMA, and encoder hardware paths.

`-CameraSmoke -Beaune` runs both boot checks and exits after the MIPS
result is recorded.

The opt-in native startup path additionally runs the original SPU, both MBPs
and ESP against shared modeled RAM, routes their startup interrupts, and
publishes the first native result to QEMU's ARM-facing FIFO. It uses an
explicit clock-gear-2 assumption and single-entry mailboxes. Original AV-CAM
replay verifies the result byte order. A full stock ARM boot consumed that
native packet. The original single-command diagnostic remains available;
automatic startup has not submitted a command. An additional bounded bridge
now admits successive commands and returns original SPU replies through QEMU.
Picture DMA and video encoding remain unfinished.

From the outer workspace in WSL, after rebuilding the endpoint:

```sh
bash Tools/build-fs5-peer.sh
export FS5_BEAUNE_PYTHON="$PWD/Tools/beaune-python.sh"
export FS5_BEAUNE_NATIVE_STARTUP=1
~/.venvs/sony-fs5-beaune/bin/python 'FS5 Emulator/tools/run.py' \
  --camera-smoke --beaune --timeout 300 --output 'FS5 Emulator/logs/my-native-startup'
```

Choose a new output directory each time. This smoke mode waits for the real
ARM guest to pop the published result; producing a packet in the external
runner alone cannot pass it. Detailed limitations, source hashes, cold-boot
evidence and current test outcomes are in the outer `WORKING STATUS.txt` and
`Analysis/beaune-cooperative-boot-handshake.json`. This is not a recording patch.

For a bounded command/reply experiment, `beaune_system.py` additionally accepts
`--capture-host-command --transport-command-limit N --host-result-ready-fixture`
with `--publish-results-dir` and the original upload paths. Through
`fs5_beaune_boot.py`, the corresponding opt-in environment settings are
`FS5_BEAUNE_NATIVE_COMMAND=1`, `FS5_BEAUNE_TRANSPORT_COMMAND_LIMIT=N`, and
`FS5_BEAUNE_HOST_RESULT_READY_FIXTURE=1`. The bound is 1..256 commands.
`--camera-smoke` still waits for its original startup/single-command condition;
it is not a driver for a multi-command experiment.

Add `--schedule-secondary-commands` (or
`FS5_BEAUNE_SCHEDULE_SECONDARY_COMMANDS=1` through the launcher) to route
native SPU/MBP/ESP mailbox traffic after startup. A receiver's original pop
frees each slot. The scheduler stops at unsupported native execution and
supplies no device-ready values or timer events. The paired QEMU initialization
controls preserve the earlier 38-message ready case and 37-message incomplete
case with their explicitly declared device fixtures. See
`Analysis/qemu-cooperative-init-validation-20261204.json`.

For the full-application branch diagnostic only, add
`FS5_BEAUNE_INITIALIZATION_DEVICE_FIXTURE=1` (or `0` for the incomplete-input
control). This requires the native command transport and secondary scheduler.
It explicitly supplies the earlier configuration-reset values, GCS status/IRQ,
VDI/Imola controls, initial MBP buffer ports and one timer period. AV-CAM still
generates the commands and the original coprocessor code generates the replies.
The `initialization_device_fixture` report records these assumptions; this is
neither a physical timing/PHY model nor encoding validation. Default execution
retains strict stops at unmodeled registers. `Tools/spu_gcs_init_fixture.py` is a
compatibility import of `tools/beaune_gcs_fixture.py` for the older probes.
`FS5_BEAUNE_INITIALIZATION_DEFERRED_TIMERS=N` optionally permits up to64
additional explicit timer periods while a native command remains unconsumed;
the default is0. This remains a diagnostic event budget, not elapsed time.
The host supervisor can atomically publish a one-byte `native-stop-request.bin`
containing01 in the current private transport directory to close the peer and
save its final report without consuming a pending command or generating a reply.
Bounded native runs also retain `final-spu/local-first8m.bin` with a manifest.
This partial snapshot preserves diagnostic state; it is not a full checkpoint
of the ARM CPU, coprocessors, image memory, or device clocks.

`FS5_BEAUNE_RECORDING_START_GUARD_FIXTURES=1` requires ready initialization
and enables the existing Imola nonzero/GCS no-error branch experiments. With
the exact packets from a full HD60i application run, one authored read of
`5C00C080` at `8008F64C` prevents the native `vcap_drv.cxx` line199 diagnostic.
The default generic write/readback model does not establish that port's
hardware semantics. The candidate PCI register reads were inconclusive and
have not been promoted into the model. See
`../Analysis/qemu-actual-hd-activation-comparison-20261204.json`.

The guarded full application still sends query03 without receiving reply04
and then sends stop commands. `FS5_BEAUNE_TIME_QUERY_BOUNDARIES=N` is an
additional diagnostic, default0 and bounded0..16, requiring the guards. It
supplies explicit VDI boundaries only after native consumption of query03,
stops on a native reply or unsupported execution, and uses ordinal tags and
a zero diagnostic log counter. It supplies no pixel DMA or image completion.
These events do not implement a synchronized video clock. The shared class
is `tools/beaune_vdi_fixture.py`; the older standalone VDI probe imports it.

The first full query-boundary run reaches native BeginEncode but its second
boundary repeats field identity0 and emits `time_base_bbi.cxx` line378. Direct
execution of the original time-base routine reproduces that diagnostic for
repeated fields; alternating identities return normally. The additional
`FS5_BEAUNE_ALTERNATING_QUERY_FIELDS=1` diagnostic requires query boundaries
and alternates bit0 only at the original field-reader PC800945AC. It preserves
the other status bits and records every field read. This is an explicit input
assumption, not a measured clock/phase or a recording-success fixture.

The full alternating-field trial enters REC and configures the VIO reader,
but its retained source field is zero and its fresh SD overlay has no data
writes. Extending the timer bound to64 reaches native `vdi_ctrl.cxx` line313:
the pending input record is still occupied. Subsequent original-code tracing
separates three timer paths: CP0/IP7 advances the kernel timeout queue;
peripheral timer0/IP6 drives the software timers; local alarm0/IP5 queues an
audio event. The VDI pending record is retired by software message0E03 to
queue8, not the local alarm. From the retained idle snapshot, seven peripheral
periods followed by a field reproduce line313, while eight periods execute
the original callback, clear the record and accept the next field. See
`../Analysis/native-scheduler-and-vdi-timer-audit-20261204.json`.

`FS5_BEAUNE_TIMERS_BEFORE_QUERY_BOUNDARY=N` (CLI
`--timers-before-query-boundary N`, default0, maximum64) explicitly adds
peripheral timer periods before each diagnostic query boundary. The ratio
remains an authored control; it is not measured physical timing. Separately,
`Tools/probe_spu_local_alarm.py --skip-alarm --scheduler-ticks-before-alarm 2`
exercises native CP0 expiries against a retained idle replay: both sleeping
audio workers resume, then stop at an unmodeled status read. No CP0 clock is
enabled by default. These remain timing and input-pipeline diagnostics; the
displayed REC indicator does not establish an encoded clip.

With eight periods between query fields, the full application passes the
line313 check and reaches `vdi_ctrl.cxx` line445: both native input credits
are exhausted. The saved-state completion IRQ control returns one credit,
then stops on an unmodeled Imola statistics read. An explicit empty-statistics
fixture returns to idle, but provides no image or encoding evidence. See
`../Analysis/native-vdi-input-credit-exhaustion-20261204.json` and
`../Analysis/spu-actual-hd60i-completion-strict-20261204.json`.

`../Tools/qemu-aif-trace.sh` enables AIF start/done logging plus the separate
VPH AIF start trace. The VPH patch adds logging only and is installed by
`setup-qemu.sh`. `../Tools/observe_fs5_aif.py` now covers all69 populated
channels in the stock table at43C22608. The inherited VIO model still declares
three channels where that table has four; channel3 use has not been observed
in the HD60i trial. The first generic-AIF trace saw729 VIO reads and no writer
to the candidate YC pool. Its4,149,248-byte retained pool was entirely zero;
VPH was not covered in that first trace. Results and capture limitations are
in `../Analysis/emulator-aif-source-trace-20261204/trial-summary.json`.

The second trace includes VPH: only read channels0/2/6 started, with no
channel5 writes. The candidate pool remained zero, and the native run
reproduced line445 after43 commands. All evidence hashes and clean closure
pass in `../Analysis/emulator-vph-source-trace-20261204/trial-summary.json`.
AV-CAM's separate CCNR submission route programs output address F38504A4
(lane1 F39504A4) and triggers at +500. Those blocks currently fall through
to register storage with the default no-still-capture machine configuration;
the inherited optional PPU model also implements no pixel processing.
Passive CCNR tracing is available through `../Tools/qemu-ccnr-trace.sh`.
The actual application emits1920x540-field requests from IIB4 into those
source buffers. Original submit436FA004 also programs the same output and
trigger in offline replay with an explicit emulator-register readback fixture;
this verifies control only. See `../Analysis/emulator-ccnr-native-submit-readback-20261204.json`.

The first CCNR trace hit the earlier ARM zero-divisor assertion during init,
despite identical initialization command/reply bytes. An opt-in scheduling
diagnostic, `FS5_BEAUNE_PAUSE_INITIALIZATION=1`, pauses ARM virtual time while
native command1 executes and resumes after both its actual result and the
next native ready marker. It requires startup coordination and CamUi. It does
not model measured Beaune latency or provide a completion reply. Its full
application trial passed the earlier ARM assertion and reached native line445
after43 commands/25 replies. Encoder field+56 became15. The retained1,646 CCNR
starts still left the candidate pool zero, and no new SD data was allocated.
The REC screen also shows E:61:44; it is not a functioning recording. Final
native RAM and185 transport files are verified in
`../Analysis/emulator-ccnr-coordinated-trial-20261204/trial-summary.json`.
This is one positive scheduling trial; default launch behavior is unchanged.

Two later emulator-only data trials selected direct-memory producer route0
at43F03228, retaining stock HD60i source size and compression. Native
ImageParam accepted the route, but the candidate recording pool remained
zero and Beaune stopped at the same line445. Both sessions were restored,
archived and closed cleanly. The second trial's hashed trace interval shows
820 VIO reads from that pool and no generic AIF writer starts targeting it.
See `../Analysis/emulator-direct-aif-trial-20261204/trial-summary.json`.
The separate VPH trace describes display scanout and cannot substitute for
generic AIF writer observations.

Original resize capacity-check instructions accept that saved compressed HD
request with512 bytes to spare.17 bounded controls verify exact and short
extents, including the16,588,800-byte requirement for3840x2160/code0. These
predicate replays do not establish live submission or pixel precision:
`../Analysis/direct-resize-native-extent-guard-20261204.json`.
`../Tools/fs5_resize_trace_plugin.c` supplies optional read-only TCG callbacks
at original compiler/submit boundaries. Its isolated accept/reject prefix
tests pass. Closed application traces now confirm capacity acceptance and
22 successful/10 resource-unavailable returns among the first32 submissions.
The latter match failed slot acquisitions in the original driver.

The recording resize path submits a linked MDMA program. The inherited model
executed only its first4-byte copy and ignored the remaining descriptors.
An opt-in repair is available with
`-global cxd90014-mdma.linked-descriptors=on`. It delivers a finite122-descriptor
prefix captured from the original application; every transfer matches the
expected order and byte extent. Six native model tests also pass. Default
behavior remains unchanged. This option alone does not implement peripheral
pacing or the resize command receiver. See
`../Analysis/resize-dma-dispatch-findings-20261204.txt` and
`../Analysis/mdma-linked-descriptor-repair-20261204/linked-traced/result.json`.
An additional opt-in property, `-global cxd90014-mdma.paced-requests=on`,
gates linked memory-to-peripheral flow1 on explicit per-channel rising edges
at the `burst-request` model input. Seven pacing tests and six linked-delivery
regression tests pass. `../Tools/probe_fs5_mdma_pacing.py` checks all30 captured
command windows:44 bursts initially,12 thereafter,392 total in exact order.
Each window also stalls with four words left when its last request is withheld.
That fixture injects the edges. The separate experimental RC receiver below
can generate them; neither option supplies recording completion.
See `../Analysis/mdma-request-pacing-repair-20261204/captured-program/result.json`.
The later stop-credit fix cancels queued pre-start edges when an explicit
stop is written to a disabled channel. Its failing-before and passing-after
tests, plus the repeated captured-program check, are retained in
`../Analysis/mdma-request-stop-repair-20261204/`.

Original-code replays map24 command words to direct register writes; four
remain outside that selected prefix. The ordered-write follow-up exposes
word68 -> F388001C, which later first-strip initialization overwrites.
The native AIF constructors reproduce all60 input/output strip controls and
pass18 mode/field variants. These checks establish software construction and
register delivery, not pixels or a working10-bit encoder.
The separate two-axis direct dispatcher maps word64 to PIG+18, bringing the
combined software map to25/28 words. Native continuation-bit construction
matches all30 captured commands plus24 mode/field/next-program controls.
The last captured command retains RC control bit19 because request+124 links
to the next program; the finite DMA test changes only LLI termination and
is not a complete RC execution fixture. See
`../Analysis/direct-resize-continuation-control-replay-20261204.json`.
The later native reconstruction fixes that fixture limitation. Original
AV-CAM constructors plus the stock kernel address converter rewrite 8,288
poisoned output bytes: the linked case matches the capture exactly, and the
terminal case clears the final link, budget and continuation bit. QEMU passes
all 30 windows and 392 bursts using that terminal program. From the workspace
root, `Tools/probe_fs5_mdma_pacing.py` accepts
`--native-program-report Analysis/direct-resize-native-program-rebuild-20261204-v4/result.json`.
Results:
`../Analysis/mdma-native-terminal-program-20261205/result.json`.
Request edges remain test inputs in this older transport probe.

The experimental `-global fs5-rc-stream.enabled=on` receiver requires both
MDMA options. It maps the PIG, control and 28-word command banks for both RC0
and RC1. The receivers generate the native burst budgets independently on
MDMA unit 1 channels 0 and 2. Each receiver holds a complete command
until an explicit `command-consumed` model input arrives. This is an inferred
transport handshake. The receiver is disabled by default.

The separate `-global fs5-rc-stream.dense-copy=on` option accepts the verified
uncompressed UHD packet shape and copies the 31 strips of each lane into an
opaque 3,968-byte × 2,160-row IIB frame. It publishes to the selector the
native program encodes, slot 2 on the left and slot 3 or 5 on the right. It waits
when the slot is occupied, and advances the cyclic command list once the
completed frame is accepted. PIG abort discards the unpublished assembly.
The model implements a byte copy with no Sony color transform or frame IRQ.
The research harness exposes this option as `--experimental-rc-dense-copy`
with the dense UHD geometry experiment. Live guest receipt

The full camera launcher can enable these three models together with
`--experimental-rc-stream` (WSL) or `-ExperimentalRcStream` (PowerShell). Use it
with CamUI, a virtual SD card and sensor input when tracing a Record attempt.
The switch enables captured command transport and paced MDMA; it does not
consume image jobs or establish frame completion, encoded output or recording.
Set `FS5_SESSION_LOG_DIR` to put camera session logs on another drive when
the workspace drive has limited space.

The opt-in Spica alternate AIF experiment uses the two 8,570,880-byte IIB
endpoints configured by the original driver when core mode `+0x34` is 1.
It moves an opaque lane buffer only when the input is present, the output
slot is free, and there is no pending completion. It then acknowledges the
transfer through the existing experimental Spica IRQ wiring. The model
leaves Sony's pixel arithmetic and physical IRQ timing unverified. The
research harness exposes the experiment as `--experimental-spica-alternate-copy`
with `--spica-alternate`.

Ten receiver tests pass, including 30 commands/392 requests, a linked
60-command/784-request fixture, halt/resume, reset, abort, malformed packets,
held acknowledgement and default-off behavior. Thirteen MDMA regressions and
thirteen camui tests pass. `/research/rc-stream` exposes fixed, read-only RC0
counters through the existing QMP owner. The QOM objects for direct QMP
inspection are `/machine/rc-stream` (RC0) and `/machine/rc-stream1` (RC1). Evidence:
`../Analysis/rc-command-stream-implementation-20261205/`.

A full application standby trial enabled all three options. The application
dispatched 304 programs and repeatedly aborted while their first commands
waited for pixels. A stable snapshot recorded 302 accepted commands, 13,288
requests, zero faults and zero consumption acknowledgements. There were no
resize interrupts; the output pool remained zero. Route4 was restored and
both emulator processes exited cleanly; no Record action or physical camera
access occurred. This closes command delivery, not pixel processing or native
encoding. The later snapshot differs from the first 32 retained dispatches;
it is not a coherent frame or ownership witness. See
`../Analysis/emulator-rc-stream-trial-20261205/trial-summary.json` and
`../Analysis/emulator-rc-stream-trial-20261205/pending-command-comparison.json`.

The subsequent offline geometry replay found and corrected Unicorn's ARM
IT-state memory-observer defect in an isolated library. The full QEMU camera
process is unaffected by that library change. Original numeric constructors
now reproduce all 60 saved strip control blocks and their codec dimensions;
30 phase controls explain the pending block's word40 difference. Codec controls
for this path are at `F388D024` and `F388E024`; the late snapshot's decoder and
encoder labels used other addresses and must not be treated as that state.
Use `../Tools/run-arm-replay.sh` for the fixed ARM replay library. Details,
upstream fix identity and validation are in
`../Analysis/resize-unicorn-it-fix-20261205.txt`.

The complete direct start paths also run in isolated original-code replay,
including their `liro.ko` lock implementation. Six cases verify interrupt
enable, output arm, RC start, then input arm. Three complemented-word controls
confirm that offsets54/60/6C are unused even after the old prefix boundary;
the direct RC-start write uses a constant1. These checks constrain the software
sequence but do not establish the hardware command receiver's interpretation.
See `../Analysis/direct-resize-complete-start-replay-20261205-v6.json`.

The closed mode-specific trace adds the actual IRQ41/handle9 execution and
request-finisher path. It observes132 abort API calls from437E032F and no
IRQ41 or request completion callback entries. A captured-command input span
contains nonzero8-bit synthetic luma, while the output pool stays zero.
Five original-code finisher controls show that both status nibble0 and1
return success in mode1; return codes alone therefore cannot prove transfer.
See `../Analysis/emulator-resize-mode-irq-trial-20261204/mode-irq-audit.json`
and `../Analysis/direct-resize-completion-status-replay-20261204.json`.

The saved HD60i source descriptors carry compressed unit0x294. All six saved
SSYC handles are stale according to original DMM getters, while four later
owners have valid1,037,312-byte field extents. The descriptor headers therefore
cannot identify the frames in those retained bytes. Source production,
picture DMA and codec processing remain unresolved.

Read-only physical UHD checks now bind the two CCNR lanes to original format
rows0/17: IIB6/7,1984x2160 configuration,1984x540 second geometry and a retained
1920-byte output-address difference. All sampled fixed words match native
configuration/pitch tables. These are sequential observations and do not
establish pixel packing or crop semantics. The verified native setter map has
224 cases across three valid lanes and an invalid-lane control. See
`../Analysis/fs5-physical-uhd-ccnr-configuration-20261204.json` and
`../Analysis/ccnr-native-register-map-20261204.json`.
The selected4386A65C producer path does not read ImageParam's compression flag
in the retained HD control replay; five private cases reach the buffer-handler
boundary with an output-address positive control. This does not cover the
higher-level path selection, allocations or actual pixels. Details are in
`../Analysis/ccnr-producer-format-controls-20261204.json`.

The physical FS5's ARM HCM free-command counter reported10 on three standby
reads (`Analysis/fs5-physical-hcm-command-capacity-20261204.json`). Use
`FS5_QEMU_BEAUNE_COMMAND_SLOTS=10` for the measured-capacity comparison. The
endpoint retains single-slot compatibility by default. FIFO mode admits up to
the configured number of immutable packets after initial native readiness;
only ordered native pop receipts free entries. A full queue rejects another
push, invalid consumption receipts withdraw admission, and reset starts a
fresh generation. This change does not enlarge the result FIFO or synchronize
ARM and coprocessor clocks. Capacity/ownership tests are in
`tests/test_beaune_command_fifo.py`.

`FS5_QEMU_BEAUNE_SHARED_DDR=1` maps the PCI DDR window and native cores to
the same new `shared-ddr.bin` in the private transport directory. The native
runner verifies the IPL and descriptor against the ARM upload before mapping
the file. This preserves the existing modeled 512MiB PCI aperture and 256MiB
local CPU span; these sizes do not establish physical camera RAM capacity.
The option fixes separate backing allocations, with native QEMU tests for
byte visibility in both directions and the IPL window. A second boot generation
is rejected because shared-memory ownership across resets is not implemented.
It does not implement AIF picture DMA, accelerator processing, executable-code
cache invalidation, or synchronized clocks. Default private RAM remains available.

Each numbered command credit admits one complete 64-byte BAR packet. The
native SPU consumes it through its original IRQ and dispatcher. Only a native
HCM commit supplies a reply; an actual QEMU pop acknowledges that reply and
may trigger the explicit output-ready IRQ fixture. Firmware performs its own
software queue drain. Timeouts or unsupported native execution stop further
admission. Result FIFO capacity and A4 threshold semantics remain unverified.

`Analysis/qemu-native-host-queue-20261204/result.json` passes four echoes with
two replies queued behind an unconsumed first reply. QEMU pops drive the
original ISR/task4 drain, preserving order with zero drops. This test uses
qtest on the ARM side and an audited partial initialized SPU snapshot; it
does not execute AV-CAM. The endpoint suite has 19 passing tests, including
legacy startup, numbered credits, reset isolation and stop behavior. The
transport guard suite now has nine passing cases, including deferred native
consumption and protection against completing while a command is still pending.
`Analysis/qemu-native-transport-cold-final-20261204/result.json` separately
passes original IPL/all-core startup plus four echoes, with three replies
queued behind the unconsumed startup packet. It uses qtest for ARM-side I/O,
not an ARM application. The retained packet/receipt audit is
`Analysis/qemu-native-transport-validation-20261204.json`. No automatic
secondary scheduling is enabled unless explicitly requested; image DMA remains
unfinished.

Pending commands now remain in their slot until the firmware consumes them;
native idle alone does not reject or complete a command. The matched AV-CAM
follow-up test reaches BeginEncode through QEMU. With the previously audited
GCS/Imola diagnostic guards and explicit timer periods, all eleven packets
(init plus ten follow-ups) are consumed and the native receive journal matches.
The strict control retains its VCAP diagnostic and unsupported GCS read. These
are control-path tests, with no input image or encoded frame. See
`Analysis/qemu-avcam-start-validation-20261204.json` and
`Analysis/qemu-cooperative-scheduler-findings-20261204.txt` for exact fixtures,
the saved boundaries, and reproduction entry points.

The original ImageParam source builder now runs fully in an isolated ARM replay.
Private runtime-table edits select unit `0x2DA` and flag `0`, and the original
allocator wrapper serializes that choice. The original kernel allocator accepts
stock unit `0x2D9` but rejects `0x2DA` with `0xFFFFFEFF` in the saved UHD state.
Freeing the three source owners alone still fails. Explicitly processing their
four native deferred-reference timeouts permits allocation; native getters then
verify a 16,588,800-byte extent at physical `0x90000000`. Those timeout events
are counterfactual inputs, not reproduced hardware completion. The owner audit
also detects a stale handle in the retained ImageParam object. See
`Analysis/dmm-yc-lifetime-validation-20261204.json` for the paired controls.
The follow-up native release probe forwards an original AV-CAM request body
under an explicit UIPC-envelope fixture to DMM. DMM creates the deferred
reference and timer request; execution stops before OSAL. A stale-generation
control leaves the current owner unchanged. The saved release ring and timer
list are internally inconsistent, so they cannot provide a coherent timer
replay. See `Analysis/dmm-deferred-release-findings-20261204.txt` and
`Analysis/arm-dmm-deferred-release-controls-20261204.json`.
No allocation success is supplied by a fixture. See
`Analysis/arm-sync-source-validation-20261204.json` and
`Analysis/arm-sync-source-allocation-findings-20261204.txt` for the checks,
captured task witness, and remaining ownership/layout work. These isolated
replays do not supply an image producer or encoded output to QEMU.

The original ARM resize and VIO builders now have a separate byte-footprint
comparison in `Analysis/arm-resize-vio-surface-contract-20261204.json`. Four
HD/UHD cases and eight crop/reverse controls pass. Compression code 1 uses
one byte per pixel of source storage; code 0 uses two. The corresponding VIO
rows consume exactly those extents. This does not identify sample precision
or implement pixel DMA. The original recording selector's sixteen rows all
request the compressed path, verified in
`Analysis/arm-vio-configuration-table-native-20261204.json`. Private table
edits select the doubled footprint and are restored after the experiment.
A reader-only change is therefore insufficient: the producer and allocation
must agree with it. Reproduction and fixture limits are recorded in
`Analysis/arm-resize-vio-source-findings-20261204.txt`.

`FS5_BEAUNE_BOOT_COUNT=2` keeps the upload receiver available for two independent
native boots. A new generation requires an explicit whole-machine reset or
the complete observed platform PERST control sequence described below.
Repeated BAR0+2000 reset-release writes retain the running peer. The physical
idle-resume trial uploaded diagnostic firmware into ARM RAM while the Beaune
source stayed original; the earlier automatic-restart assumption was therefore
removed. This conservative behavior does not define the actual silicon reset
sequence. See `Analysis/beaune-source-write-and-reset-boundary-20261204.txt`.
The subsequent physical PCI parent-bus reset restored configuration but left
the readable MBP prefix original despite an exact trace-image ARM upload.
The emulator therefore stops the native peer at a PCI bus reset and publishes
no new boot. It does not assume that the real chip's FIFO or cores retain their
state. The earlier stock and trace PCI-reset two-boot PASS reports exercise a
superseded model. `--pci-reset-first` no longer admits a two-boot success claim.
See `Analysis/physical-pci-reset-trace-activation-audit-20261204.json`.

The platform trial subsequently installed the exact diagnostic MBP source
prefix after bridge control3E bit6 and platform control408 bit0 were asserted,
then deasserted in that order, followed by the original driver reload. The
transport now permits a fresh upload generation after that complete sequence.
Held reset, incomplete/reversed sequences, repeated release, and generic PCI
reset cannot produce a new generation. The manifest identifies platform PERST;
old peer files remain isolated and no initialization response is synthesized.
This is a source-reload model: electrical timing, full Sony root-port identity,
and successful recording after reload are not established. The physical trial
stalled during initialization with task24/task26 completion bits missing,
before any recording-sequence packet. See
`Analysis/physical-platform-perst-source-installation-20261204.json` and
`Analysis/physical-post-perst-startup-barrier-20261204.json`.

A later physical startup hook confirmed execution of the copied MBP0 code:
the 4 KiB mailbox trace exactly matched the native emulator trace, including
the original `0x100/0` startup entry. See
`Analysis/physical-mbp0-startup-trace-20261204.json`. Stock code was restored
and verified afterward, but the next stock recording stalled at the same
header/audio initialization barrier. A clean stock recording before either
reload produced 144 decodable 4K 8-bit frames. Because the trace trial preceded
stock restoration on that boot, a fresh-boot stock-only reload remains needed
to exclude retained diagnostic effects. That control has now been completed:
fresh boot `c6e8987a` used only stock firmware, produced a strictly decoded
144-frame stock 4K clip before reload, and stalled after a stock-only platform
PERST reload. Audio completed (`expected=0x15c`, `received=0x14c`); video still
waited on header task23. The ARM recorder remained in state5, and its cached
init packet matched the sole Beaune RX00. Nine DDR samples were unchanged,
including two collected after the full ARM capture. See
`Analysis/physical-fresh-stock-only-init-stall-20261204.json`. This establishes
that the diagnostic image is not required to reproduce the reload failure.
The earlier same-boot restoration evidence remains in
`Analysis/physical-stock-restored-init-stall-20261204.json`. Startup trace
conformance does not validate codec initialization or a working recording patch.

The retained physical failure dumps are also unsuitable as complete CPU
checkpoints. Native copy-loop replay matches their saved header register tuples
only with chunk counter `0x16800`, while the visible DDR counter is zero.
Historical stack frames and cache visibility remain unresolved. See
`Analysis/physical-header-frame-consistency-20261204.json`. Do not import a
saved stack EPC as the current coprocessor PC or invent the missing completion.
The service reader's bounded `beaunewatch` command and the next stock-only
control are documented in `Analysis/stock-only-reload-followup-20261204.txt`.

A subsequent SPU diagnostic directly traced the header-copy and final-flush
boundaries. All four physical copy calls returned, and execution reached
`0x8013bc50`, after the finalizer's flush and sync. Its 10-record log remained
identical after the 129.37-second ARM capture, although recording still waited
for task24/header completion. The saved EPC still pointed into the copy loop;
it cannot be used as the live execution boundary. See
`Analysis/physical-spu-header-trace-audit-20261204.json`. This is diagnostic
execution and header construction, not image-buffer or encoded-video proof.
The subsequent SHD2 physical trial closes the finalizer-return boundary:
21 records show a true virtual-method return, event `0x480` selection and
return from the send wrapper. Initialization still stalls. Sony's wrapper
normalizes its return to zero; this does not prove kernel send success or
receiver execution. Both RAM captures, fresh process maps and a matching late
trace passed `Analysis/physical-spu-completion-trace-audit-20261204.json`.
The preceding stock Clip0120 decodes 156 UHD 8-bit 4:2:0 frames with audio.
The subsequent SHD3 physical trace proves four successful kernel sends and
mailbox24 receipt/dispatch of seven `0x480` and three `0x484` events. Recording
still stalls; the allocated message source, pending-mask update and upstream
reply are the next physical boundaries. See
`Analysis/physical-spu-delivery-trace-audit-20261204.json`.

SHD4 observes these boundaries in native offline initialization. Its 40
trampoline cases and original-IPL/all-core startup pass. Under identical
explicit reset1/GCS fixtures, it preserves the stock sequence of 38 messages,
header bytes and host result, reaching state2 with expected/received `0x15c`.
The 22 records show source23 clearing bit `0x1000`, eventual pending0 and a
successful upstream kernel return. S0 at that return belongs to the caller;
it is not a captured destination. See
`Analysis/spu-manager-cooperative-audit-20261204.json`.
These diagnostics do not establish pixel precision or encoded output.

The physical SHD4 trial then recorded all seven source completions. Header
source23 cleared the in-core mask from `0x1000` to zero; the upstream kernel
send returned zero. External DDR nevertheless retained `0x1000`, so that
snapshot cannot establish an outstanding header completion. ARM remained in
recorder state5. Both full captures and an identical late log passed
`Analysis/physical-spu-manager-trace-audit-20261204.json`. Global completion
processing and the host/ARM reply boundary remain unobserved. The discrepancy
is consistent with stale cache visibility; its cause is not established.

SHD5 (`--packed-global-trace`) observes global source accumulation, mask
updates, state requests and the direct host-result commit. Its original-IPL
startup, 28 preservation cases, eight decoder cases and stock initialization
comparison pass. The successful offline replay preserves all 38 messages,
header bytes and result bytes, and records 17 global events plus two direct
host commits. See `Analysis/spu-global-cooperative-audit-20261204.json`.
Other transmit paths, including `0x8001b090` and queue drain inside
`0x800213a0`, are not hooked; an absent direct-commit entry cannot exclude them. No physical SHD5
recording or image output has been validated.

SHD6 (`--packed-complete-host-trace`) supersedes that prepared diagnostic for
the next physical trial. It retains the three global hooks and observes all
three audited commit sites: direct `0x8001b3d8`, queued `0x8002146c`, and polled
`0x8001b090`. The polled path uses a separate 2 KiB log. The packed image fits
the original upload length with 44 bytes unused and passes 36 preservation
cases, 29 decoder cases, original-IPL startup, matched ready/unready stock
initialization, native backpressure/polled-send comparisons and six mocked
cleanup cases. See `Analysis/spu-complete-host-validation-summary-20261204.json`
and `Analysis/spu-complete-host-trace-research-scope-20261204.txt`. No physical
SHD6 recording or encoded output is established; the all-zero-boot bundle is
only an offline guard/cleanup fixture.

Native backpressure replay now demonstrates the alternate queued commit at
`0x8002146c`: withholding a host pop queues the next reply, and a later free
slot lets the original sender drain it in FIFO order. The diagnostic backend's
`receive_host_result_pop(ready_irq_fixture=True)` can explicitly supply an
output-ready interrupt. The original ISR masks it, sends task4/B01 and drains
the queue. Four authored echoes finish with no pending reply or drop; empty
and non-idle pops are rejected, and a masked-ready pop needs no interrupt.
See `Analysis/spu-host-backpressure-ready-irq-final-20261204.json` and
`Analysis/spu-host-backpressure-findings-20261204.txt`. This remains a one-slot
fixture: physical FIFO capacity, the native A4=4 setting and automatic QEMU
transport notification are unverified. SHD5 does not observe that queued commit.

The runtime-command investigation also checks nine native cases plus one
prerequisite command. Valid60 followed by61 reaches the original handlers,
but both have zero destinations in the observed initialized routing table.
Command80 is an echo. These commands provide no memory-write/cache operation
in that tested configuration; other configurations remain unexcluded. See
`Analysis/spu-runtime-command-routing-audit-20261204.json`.

The complementary unready replay preserves stock's VCAP error, missing
source8 and state1 with expected `0x15c`/received `0x154`; see
`Analysis/spu-global-unready-audit-20261204.json`. Bundle preparation requires
both the ready and unready comparison audits.

Original AV-CAM activation/completion replay also runs against the latest
SHD4 ARM capture. Replaying original ActivateEncode with captured parameter
blocks before the successful reply produces nine follow-up commands and the
original ready write; explicit BeginEncode supplies the tenth command through
the original converter and HCM sender. Original AV-CAM still rejects mode96.
The raw saved object alone produces four commands, so it is not interchangeable
with the replayed activation state. Neither result proves live callback delivery
or the cause of the saved-state difference. See
`Analysis/manager-captured-avcam-reply-replay-v2-20261204.json`.
That report calls the observed R3 value a send selector: the inherited helper's
`queue` label does not establish an OS queue identity.

The private Ghidra language now includes Allegrex WSBW. Five pcode vectors
pass, and the original host-send function at `0x8001b0d4` decompiles without
the previous bad-instruction truncation. The earlier selected `0x8001b16c`
was an interior instruction and is superseded by
`Analysis/spu-host-boundary-corrected-20261204.json`.

The native header verifier also isolated an observer problem: a generic
Unicorn memory-write hook causes an exception on the original memcpy byte
store in a jump delay slot. Instruction observation preserves the native
return and data. `Analysis/spu-store-observer-tests-20261204.json` records six
cases; this is a verifier workaround, not a general engine repair. The header
diagnostic passes 16 trampoline cases and a five-function stock comparison,
plus original-IPL startup of all nine sections and three secondary cores.

The first upload remains in the original directory; releases after reset use
`boot-00000002`, etc. Old peer files cannot supply results to the new generation.
The default remains one boot. To validate two original native startups with an
explicit whole-machine QMP reset between them, from the outer workspace in WSL:

```sh
FS5_QEMU="$HOME/sony-fs5-qemu-11.1.3/build/qemu-system-arm" \
  Tools/beaune-python.sh Tools/probe_qemu_beaune_reload.py \
  --output-directory Analysis/my-native-reset-boots
```

This probe supplies ARM-side uploads and acknowledgements through qtest. It
executes the original coprocessor firmware but does not execute an ARM driver
reload or prove physical capture reinitialization. Earlier two-resume PASS
reports used the superseded automatic-restart model. A driver callback return
of zero alone cannot establish code activation. Full encoding remains unverified.

The physical camera rejected that reload while encoder unit `0x2FB` owned the
96 MiB region containing the old firmware staging window. Reproduce this
condition with the original serialized DMM allocator in a disposable VM:

```sh
python3 Tools/probe_fs5_kernel_module.py --camera-resume --occupy-encoder-unit \
  --output Analysis/my-native-driver-reload-occupancy
```

This negative control executes one native startup, allocates and opens unit
`0x2FB` at `0x93000000` with size `0x06000000`, and requires the original driver's
allocation rejection at `bdrv_dmm.c:54` with no second upload. The reservation
lasts until VM exit. The fixture module is for the emulator only. It neither
stops the physical encoder nor supplies a camera reload procedure. Releasing
that reservation resolves allocation only; physical reset remains a separate
requirement.

For the bounded command-receive diagnostic, set `FS5_BEAUNE_NATIVE_COMMAND=1`.
It waits for actual ARM acknowledgement, resumes the same SPU to idle, offers
one command slot, and reports any original firmware stop. This mode currently
times out waiting for an ARM command, including with `--sensor-input`.
`FS5_BEAUNE_PAUSE_STARTUP=1` additionally freezes ARM virtual time during the
host's slow MIPS cold boot and resumes on the native packet. That scheduling
test is explicit and does not establish the coprocessor's physical boot time.
The pause option also works with `--camui`. From the outer workspace,
`bash Tools/run-native-beaune-controls.sh` starts that interactive diagnostic
at `[local endpoint]`, with a 300-second transport wait. Complete the
stock clock setup while watching the screen; fixed wall-clock key intervals
can run faster than guest virtual time. The peer still accepts only one
command and has no completed frame-transfer or recording implementation.

For the v4.03 mode `0x96` activation experiment, start a camera session with
`-CamUi -SensorInput -Beaune -Mode96` (WSL: `--camui --sensor-input --beaune --mode96`).
Select XAVC QFHD 2160/24p 100 Mb/s. The launcher verifies the stock files
and loads a temporary av-cam image into guest RAM. That preset uses layout 7,
AVC profile 110 and 8-bit 4:2:0. Relaunch without `-Mode96` for the stock callback
and preset.

Linux/WSL equivalents:

```sh
bash run.sh --smoke --output logs/my-boot-test
bash run.sh --shell
bash run.sh --shell --display
bash run.sh --camera --display
bash run.sh --camui
bash run.sh --camui --video-signal --persist --debug-log
bash run.sh --camui --sd-card state/fs5-sd.img
bash run.sh --camui --beaune
bash run.sh --camera-smoke --output logs/my-camera-test
bash run.sh --stock
bash run.sh --shell --nand state/fs5-v403.nand
```

`--nand` (PowerShell `-Nand`) accepts an existing 537,935,872-byte QEMU backing
file produced by the provisioning workflow. A saved
483 MiB logical camera dump is rejected because it has a different layout.
The runner enables `nand-bootstrap=on` and uses snapshot mode by default.
Add `--persist` to keep guest NAND writes in a separate profile. Attaching NAND to the diagnostic shell
does not load its drivers automatically. The
storage instructions describe
the verified read-only mounts of `/setting`, `/system`, and `/usr`.

Use `--no-pcie` (PowerShell `-NoPcie`) to disable PCIe explicitly for diagnostic
comparison. Virtual NAND provisioning uses this mode because its temporary ROM
occupies the address range reserved for a future Beaune endpoint.

`--stock` starts `/sbin/init` without the handoff for comparison. Use
`--camera` for the complete handoff and application startup. The default configuration
does not attach a host USB device, storage drive, or network backend.
The NAND controller registers remain present because the FS5 kernel configures
them before the serial console starts. Without an explicit backing file its
emulated storage is anonymous and erased.

## Rebuild

The upstream toolchain is pinned to QEMU 11.1.3, commit
`005c61c0ef6f6ae615283440b4bb7be51b2c6ddd`. The FS5 setup also verifies the
reviewed A6000 board source hash before patching.

On a Linux system with working package management, install the ordinary build
dependencies: compiler and make, Python with venv/pip, Meson, Ninja, pkg-config,
GLib development files, pixman development files, zlib development files,
libslirp development files, and bzip2. Then:

```sh
bash build.sh
```

Install the SDL2 development files (`libsdl2-dev` on Ubuntu) before building
to enable `--display`. QEMU detects SDL2 at build time.

`FS5_QEMU_DIR` changes the build checkout and `FS5_BUILD_JOBS` changes compile
parallelism. `FS5_QEMU` selects the executable when running. This machine's WSL
installation needed private build dependencies under
`[local path removed]`; the local build scripts are in `.local/`.
The unrelated broken system package was not removed.

## Prepare another local input set

Use files from the same FS5 firmware release:

```sh
python3 tools/prepare.py prepare \
  --kernel /path/to/vmlinux.bin \
  --initrd /path/to/initrd.img \
  --kemco /path/to/setting/kemco.txt \
  --output state/my-fs5
python3 tools/prepare.py check state/my-fs5
python3 tools/run.py --inputs state/my-fs5 --shell
```

Preparation rejects malformed images, unsupported boot layouts, and existing
output directories. Each run verifies the copied inputs against their SHA-256
manifest. This checks integrity and structure, not firmware authenticity.
No Sony firmware or camera-specific data is bundled with the source code.

## Tests

```sh
python3 -m unittest discover -s tests -v

# Include native QEMU memory, CPU, option-rejection and PCIe MMIO tests.
FS5_QEMU="$HOME/sony-fs5-qemu-11.1.3/build/qemu-system-arm" \
  python3 -m unittest discover -s tests -v
```

Run process tests under Linux/WSL; Windows skips the pipe-polling process tests.
The native tests require the prepared `state/v403/` inputs and `FS5_QEMU`.
The smoke test saves `serial.log` and `result.json`, requires both a Linux boot
banner and an independently printed guest marker, and stops QEMU on completion
or timeout. An echoed command alone cannot pass.

## Scope

FS5 CPU identification, kernel/initrd placement, machine ID, memory reservations,
and parts of the NAND bootstrap have local binary evidence. The inherited SoC
device models are still approximations. Four Cortex-A5 cores are enabled, with
the timer IRQ routing recovered from the FS5 kernel's per-CPU timer table.
The A6000 sub-micro replay, button map,
simulated capture, lens, Wi-Fi, NFC, USB cable, and warm-resume behavior are
disabled for the FS5 profile. MENU and SEL/SET use the FS5 ADC table, and the
four directions use the FS5 infrared receiver. The detachable grip transport
and Beaune recording path still need separate models.

The port and upstream modifications use GPL-2.0-or-later, retaining upstream
attribution. Keep firmware, NAND images, saved RAM and personal camera data local.
