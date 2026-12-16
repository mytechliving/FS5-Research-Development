# Simulated image source

## Virtual sensor

`-SensorInput` selects a deterministic linear-light test chart with a moving
marker. `-SensorImage PATH` selects a P6 RGB PPM with maxval 255 and dimensions
up to 4096 by 4096. Image samples are interpreted as linear intensities.
Linux accepts `--sensor-input [IMAGE.ppm]`.

The virtual sensor samples an RGGB mosaic and reconstructs 2×2 cells. Camera
firmware supplies the signed Q10 color matrix at `0xF321550C` and the 96-word
gamma table at `0xF3215300`. The model reads the nine programmable knot
resolution fields at `0xF3215494`. Curve interpolation, the Bayer reconstruction
and conversion of processed values into 8-bit luma are approximations.

CAM0 and CAM1 channel 4 frame completions publish the emulated image to IIB
slots 0 and 1 only when armed by the stock firmware. The resize groups at
`0xF3881000` and `0xF3981000` consume their corresponding slot when channels
0 and 1 start a frame. The model writes into channel 1's programmed DDR
destination and preserves the line gap. The firmware AIF descriptor table at
`0x43C22608` identifies CAM writers 4 and 10 and resize writers 25 and 33.
The DFE private DDR readout format and physical sensor link remain open.

The rebuilt emulator loaded a static 48×24 RGB fixture and delivered it through
both resize jobs. With the same input, the stock PP1 Gamma selector changed
STANDARD to S-LOG3, the CC2 gamma table changed, and all 129,600 sampled luma
pixels changed between the two guest DMA captures. The CC2 color matrix was
identical in the two captures. The run shut down cleanly and preserved the
seed NAND hash.
Evidence is in `logs/sensor-pixel-path-1795991702/`, including the original
fixture, both DMA images, the stock menu capture and `result.json`.

### LCD and viewfinder handoff

Native `VDF::set_vph_dcd_info` (`0x436B96A0`) sets the compressed flag in the
preview descriptor. Formatter `0x4399B8B4` configures the paired DCD banks at
`0xF3442000` and `0xF3448000` through `0x43954EE0`. An owned stock run in
`logs/native-vdf-producer-1795993631/` captured both banks enabled, two 1024-byte
read windows offset by 896 bytes in a 1920-byte row, and 540 rows.

The virtual sensor retains its processed RGB frame. Completion of the stock
VFX IIB 3-to-4 job on `0xF3800000` publishes it to the emulated DCD output.
VPH requires the active panel YUV plane, both DCD banks in compressed mode,
and matching AIF reader windows. It then composites the decoded frame below
the normal Sony OSD. A stopped producer expires after 150 ms of virtual time.
The stock panel-test output takes priority.

This implements the decoder output contract for virtual-source input. Physical
Sony compressed pixel bytes remain opaque. Stock descriptor programming and
frame timing control the handoff, and the emulated source leaves the guest's
compressed ring bytes untouched.

The rebuilt Windows launcher ran with `-SensorInput -CamUiPort 8788` in
`logs/camera-session-20261129T231428Z-1nnitqiv/`. The LCD and viewfinder
captures show the sensor chart and stock shooting overlay. Selecting PP1
S-LOG3 through normal browser buttons changed the displayed ramp by a mean
absolute difference of 52.6 code values in the sampled row. The shooting
overlay then showed both PP1 and S-LOG3. See `dcd-lcd.png` and
`dcd-slog3-with-overlay.png`. The 131-test FS5 suite passed, including a native
device test for incomplete VFX jobs, disabling a DCD bank, guest OSD blending,
panel-test priority, frame expiry, and reset.

## Display simulation

`-global cxd90014-vph.fs5-video-signal=on` enables an explicit host-generated
scene behind the FS5 firmware's own OSD on the primary LCD/EVF output. It is
off by default. The scene has colour/luma gradients, a checkerboard, and a
square whose position follows virtual frame time.

This path supplies the image at display composition. Guest registers and
frame buffers remain unchanged. Use the virtual sensor path above to test
picture-profile effects on incoming pixels.

The source follows these priorities:

1. The native VPH panel-test register takes priority over all composition.
2. A valid enabled guest YUV channel takes priority over the simulated image.
3. When stock primary-output enable bits are active but no valid YUV channel
   exists, the opt-in simulated scene supplies the background.
4. The existing stock OSD composition runs over that background normally.

An inactive stock output remains black. Stock power and enable bits retain
their normal behavior. The HDMI output is unchanged.

## Explicit simulated bars

For display testing, the running device also exposes a bounded manual source
selection through QMP:

```json
{"execute":"qom-set","arguments":{"path":"/machine/peripheral/vph","property":"fs5-color-bars","value":true}}
```

Set `value` to `false` to restore the simulated scene. Enabling bars requires
`fs5-video-signal=on`. These are equal-width approximate 75% RGB bars below
the stock OSD. The stock CAMERA/PAINT effect requires the native YC path
described below. Palette accuracy awaits comparison with Sony hardware.
Native YUV and the panel test retain priority. System reset clears this
manual selection.

The read-only QOM string `fs5-video-source` reports `disabled`,
`output-inactive`, `simulated-scene`, `simulated-bars`, `guest-yuv`,
`dcd-awaiting-frame`, `sensor-dcd`, or `panel-test`.

## Native COLOR BAR frontier

A private stock-firmware trace accepted effect 8, pattern 11, 1920 by 1080 at
`VEF::VefEffectCmdSetEffect::Activate` (`0x436E8AF4`). Its native colorbar
backend (`0x43B18320`) returned zero, but execution remains pending on event 5.
The normal frame callbacks do not satisfy this input-driven path.

The relevant input receiver is `VEF::SystemCmdPinSend`, CID `0x1000`,
MID `0x0102`. Its Execute method calls `0x43B16F5C` at `0x436EE838`.
Stock preparation requests a pin from OSAL queue `0x0055011F`, then calls
`DataflowInfraCh::infraConnectPin` and `infraConnectPin2` to connect it to
VEF queue `0x005A0048`. No input pin, effect execution, VFX programming, or
VPH channel 51 activation arrived in the bounded trace, including an isolated
sensor-calibration-completion comparison. The source's physical producer and
required interrupt remain unresolved. The simulated display source leaves
that pending native operation intact.

A subsequent trace verified that source queue `0x0055011F` is registered and
consumes PIN_GET through the userspace `InfraAvbbcMsgManager::OsalRcvMsg`
worker at `libObj+0x513FB0`, whose `DataflowInfraReceiver::ReceiveASync` call
is at `+0x513FEA`. Ignored evidence is in
`logs/colorbar-yc-producer-1795977946/result.json`. The pending frame requires
further investigation after that successful control exchange.

## Native clip ingest

Native clip ingest requires a sensor interface and pixel transport ahead of
stock gamma and color processing. The calibration experiment used a private
QEMU binary.

A production QEMU boot completed CLOCK SET with eight ordinary SET presses
and displayed the genuine XAVC 50 shooting indicators. At the 135-second
capture, the CAM, RC, VFX and DFE AIF data channels had no programmed image
destinations. CPU2 was at `0x43B2B846`, with LR `0x43714DE9`, in the stock
sensor-receiver calibration wait. Request register `0xFC0F0044` held `1` and
completion register `0xFC0F0048` held `0`. The existing generic MMIO storage
preserves the configuration writes but does not implement this receiver.
Evidence is in `logs/native-ingest-postclock-1795982704/`.

A second owned boot used the existing private calibration diagnostic. Its
eight-byte MMIO model mirrors only requested bits 0 and 1 from `0xFC0F0044`
into `0xFC0F0048`. Stock firmware requested `1`, then `3`, twice. It advanced
to P2S sensor programming and configured CAM, IDT and RC. This verifies progress
after the local completion hypothesis. Sensor calibration, link lock, and pixel
delivery require separate validation. The private binary predates the SD and
persistence changes.

The post-clock private capture contained these channel values. Register
values are hexadecimal except for the final line count.

| Native channel | Control | Bus address | Bytes per line | Line gap | Lines |
|---|---:|---:|---:|---:|---:|
| DFE R0, `FC0A9200` | `0` | `0` | `0` | `0` | 1 |
| DFE W0, `FC0A9280` | `3` | `00001100` | `0808` | `0078` | 2179 |
| DFE W1, `FC0A9380` | `0` | `0` | `0` | `0` | 1 |
| CAM0 ch4, `F3002400` | `0802` | `60000000` | `09A0` | `0` | 1242 |
| CAM1 ch4, `F3102400` | `10802` | `60000000` | `09A0` | `0` | 1242 |
| RC0 ch0, `F3881200` | `2802` | `60000000` | `09A0` | `0` | 1242 |
| RC0 ch1, `F3881280` | `0002` | `087C9000` | `0400` | `0480` | 1242 |

CAM output and RC input select the internal image bus through AIF control
bit `0x800` and bus address `0x60000000`. That stream has no pixel transport
in the current model. DFE W0's `0x1100` address also requires its own address
space interpretation before any DMA implementation. Stock firmware contains
separate DFE DDR and HDMAC routines. An input fixture needs a verified frame
address, sample precision, and pixel packing.

The FS5 channel directions are independently proven by its forced-stop
function `0x4370DD40`. Its first wait polls `0xFC0A9204` through
`0x4370F20C` and uses diagnostic string `0x43CEFD5C`, which names **R0**.
The second wait polls `0xFC0A9284` through `0x4370F464` and names **W0**
at `0x43CEFDA4`. The third polls `0xFC0A9384` through `0x4370F598` and
names **W1** at `0x43CEFDEC`.

FS5 configurator `0x43B28D08` sets destination `+0x20`, line bytes `+0x24`,
line gap `+0x28`, and line count minus one `+0x2C`. The first three low-level
setters accept units of eight bytes and store byte-aligned register values.
Start helper `0x43B28E9A` sets transfer-mode bits 1..2 and arm bit 0.
Per-mode tables at `0x44071EE0`, `0x44071DC8` and `0x44071FF8` give different
line sizes. The sensor packing and conversion from a decoded RGB clip remain
unverified.

The inherited AIF devices provide status and completion interrupts. IDT/FOPD
explicitly moves no image data, and SA DSP commands use null completion.
The optional AIF `lv-source` injects final resized 8-bit luma. Native clip
ingestion requires the DFE address and format, the sensor and IIB data
transport, the CAM/IDT color-processing behavior, and a verified
frame-completion sequence.

Private comparison evidence is in
`logs/native-ingest-calibration-1795982943/native-ingest-comparison.json`,
its register dumps and `panel.png`. Both post-clock runs exited with status
0 and preserved the NAND SHA-256.

### Native frame-event comparison

The FS5 registers event source 29 at `0x437D83A8`, source 30 at
`0x437D81E4`, source 23 at `0x437D5868`, and source 28 at `0x437DBBE4`.
A bounded trace of the private calibration diagnostic captured 35 calls to
`VD_Sequence` at `0x437D7E34`. Every call carried the current frame number.
The native VD sequence executes at the observed startup boundary.

In the default event schedule, all 35 sampled CAMOUT source-23 callbacks
arrived while the old and next frame numbers differed. A second private run
used the existing EVSEL properties `late-src=30`, `late-us=500`,
`late-src2=23`, and `late-us2=250`. All 35 CAMOUT samples then had matching
frame numbers. The camera-control request remained `0x0307` with completed
state `0x0326`. Both work and consumer objects retained readiness bytes
`+0x0B = 0` and `+0x5BB = 0`. The comparison establishes an event-order
difference but does not establish a settings fix. Production timing defaults
are unchanged.

At that boundary, both CAM units had `+0x00 = 1`, `+0x10 = 4`,
`+0x14 = 8`, and pending status `+0x48 = 0x0C000000`. Their interrupt masks
at `+0x50` and `+0x54` were zero. The FS5 interrupt table at `0x440579A0`
confirms input IRQ 35, CAM0 IRQ 36, and CAM1 IRQ 37. Native CAM status
accessors and callback-registration code use the inherited register layout.
Path-start code can arm a path with a null callback and leave its interrupt
disabled. Pending status alone therefore does not justify an interrupt.

A subsequent runtime trace shows that the zero masks were an interval
between active transfers. Stock firmware repeatedly registers callbacks
`0x43B1DE27` and `0x43B1E1B7`, enables CAM status bits 27 and 26, receives
IRQs 36 and 37, then unregisters the callbacks and clears the masks. The
trace captured 120 entries into each native CAM interrupt handler. The
inherited model delivers these path completions.

The firmware also enables bit 11 at `+0x54`. The inherited CAM model never
sets the corresponding `+0x4C` bit. Its registered callbacks are
`0x43B1F894` and `0x43B1F8C2`. A separate binding trace found that their
work-target pointers at the adjusted object's `+0x40` were null in every
captured registration. These callbacks would perform no work in that
observed state. Their registration alone does not establish a missing
statistics-completion event.

The statistics collector `0x43A5B4D8` has a separate OPD data source.
Setter `0x43A5B2CC` publishes its raw-buffer pointer through
`0x43B278D2` and `0x4370B238` into `0xF303109C`, with address bit 31 removed.
The configuration-bank pointer uses `0xF3031098`. The live raw-buffer
pointer was `0x8A570000`, encoded as `0x0A570000` for the image bus.
Getter `0x43BC474E` specifies a raw-block size of `0xF4C` bytes.
The collector copies the first `0x4A4` bytes and a `0x90`-byte region at
`+0x4A8`. Additional processing reads 99 16-byte records at `+0x78C` and
99 pairs of 16-bit values at `+0xDBC`. These are structural observations.
The required pixel-derived statistics and completion event remain
unverified. The inherited OPD model supplies no live statistics DMA.

Evidence is in `logs/frame-order-native-1795986182/` and
`logs/frame-order-phased-1795986556/`. Both owned emulators exited with status
0 and preserved the source NAND hash. These tests used software breakpoints
for observation and ordinary SET key events to complete CLOCK SET.
The callback and binding traces are in
`logs/campig-native-mask-1795986859/` and
`logs/campig-stats-binding-1795987159/`. They also exited with status 0 and
preserved the NAND hash. No production event or statistics behavior changed.

### Native metadata and recovery boundary

The native statistics routine at `0x43A17F08` can publish frame metadata
without calling the raw OPD collector. A raw-buffer tag of `0x1000` selects
`0x43A5B4D8`. Other tags take a path that copies the frame descriptor into
output offsets `+0x84C`, `+0x850`, and `+0x854`, then publishes status at
`+0x858`. This path still requires a valid descriptor. Synthetic pixel
statistics are not necessary to test that control boundary.

A private diagnostic isolated why that metadata path was not advancing.
The stock `S-Ele Refresh!` recovery repeatedly closed operation 22 and reset
its two-frame load-delay counter. The live configuration came from Backup
property `0x000300AF`. A copied preload changed its byte `+0x1F` from 1 to 0
at file offset `0x349DF` and recomputed the checksum. The original Backup and
NAND remained unchanged. Physical camera RAM captures also contain value 1,
so this diagnostic does not establish that changing the setting is correct
hardware behavior.

With that diagnostic and the private receiver-calibration handshake,
operation 22 initialized once, native statistics cycles continued, frame
metadata changed, and status `+0x858` became zero. No raw OPD collector call
was observed. The camera-control requested and completed state tables then
matched, including slot 2 state `0x0307`. Evidence is in
`logs/ee-refresh-config-diagnostic-1795988926/`. The owned process exited
with status 0 and preserved the original Backup and NAND hashes.

An independent run using normal controls applied Gamma `ITU709`, reopened
the picker with that selection, then applied `S-LOG3`. Color Mode changed
from `STANDARD` to `CINEMA`, appeared in the parent settings row, and
remained selected after reopening. Evidence is in
`logs/native-settings-refresh-diagnostic-1795989126/`. These are native
settings and acknowledgements. They do not demonstrate pixel processing
with those settings. Both values were restored to `STANDARD` through normal
controls before the owned process exited with status 0. The final camera
control tables still matched and the source NAND hash remained unchanged.

The remaining recovery trigger was traced to native CamCore start error
`0x8208`. Its nested input-interface check reads bit 0 at `0xF3121410`.
The firmware writes 1 there when starting that interface. The inherited
input model covers `0xF3120000..0xF31204FF` and completes the first interface
at `0xF3120410`, while the second interface falls into generic register
storage. The missing second-interface completion was then tested privately
with the original Backup. The candidate stores the second interface's run
register and clears its run bit on the existing input-frame completion.
A native trace recorded eight successful CamCore starts, recurring
metadata, one initial operation-22 setup, and matching requested/completed
state tables. That trace is in
`logs/ee-second-iif-candidate-1795989481/`.

An independent run used that candidate with no debugger, the original
Backup, the private calibration handshake, and the previously tested
source-23/source-30 timing. Ordinary 100 ms key presses changed Gamma from
`STANDARD` to `STILL` and Color Mode from `STANDARD` to `CINEMA`. SET,
parent-row readback, and reopening both pickers confirmed the changes.
The final 13 camera-control dependency states matched. Evidence is in
`logs/native-settings-second-iif-1795989698/`. The remaining `E:61:44`
diagnostic was still visible during this test. These results verify native
settings acknowledgements and do not establish full sensor or color-pixel
processing.

## Validation

With a built FS5 QEMU executable:

```sh
FS5_QEMU=/path/to/qemu-system-arm python3 -m unittest discover -s tests -p test_video.py -v
```

The native tests cover default-off behavior, runtime source switching,
virtual-frame movement, genuine RGBA4444 OSD composition, unchanged guest
registers/memory, guest-YUV priority, panel-test priority, and reset behavior.

On 2026-11-29, all three native tests passed using a private VPH build. An
independent stock boot then completed CLOCK SET with ordinary SET presses,
displayed the shooting indicators, and opened/closed CAMERA/PAINT with MENU.
Captures verified the actual firmware OSD over both source modes and restoration
to the moving scene. The owned VM exited with status 0 and the source NAND
SHA-256 remained unchanged. Ignored evidence is in
`logs/video-signal-stock-1795977536/result.json` and its PNG captures. This
validation used the explicit QOM source toggle. Native COLOR BAR menu
validation remains outstanding.
