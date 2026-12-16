# Native FS5 setting completion

The original emulator accepted Gamma and Color Mode input but left the
requests pending. The traces below follow the stock v4.03 application through
the camera model, native parameter handler, and input-frame completion.

## Inputs and scope

The traces use an owned QEMU process, snapshot NAND, the original Sony programs,
and normal QMP key presses. Debugger breakpoints record execution as the stock
application invokes each setter and sends its messages.

| Input | SHA-256 |
| --- | --- |
| `libObj.so` | `eb174c22ece457613046a21f9a5842f0b997ff69ea141a070f71b43271cab617` |
| `av-cam.bin` | `50b9fe88e23f0622517e94f27b1a5bfb1aa83f470f47ba16f85ee97f2ac33b5f` |

Addresses below are offsets from the loaded `libObj.so` base unless an address
begins with `0x43` or `0x44`, which denotes an original native `av-cam` virtual
address. Library relocation must be discovered for each run.

## What the stock Gamma control does

1. Normal Down reaches `ViewSetupSelect` at `+0x8DFE1C`. A short press produces
   `0x150200E2`; repeats produce `0x150200E4`. Both select the increment action.
   The native FG dial's `0x1507003A/3B` events also reach this selector.
2. The Gamma option policy `0xAF`, operation 13, sends `model/CAMERA` command
   `0x40`, property `0x214`. Its return value 1 tells the local view to wait
   for the asynchronous operation.
3. `ModelCamera` dispatches at `+0x4CB0CE` to `+0x4B9910`, constructs
   CID `0x3100` / MID `0x75AE`, and submits the native picture-profile parameters.
4. When an earlier `0x75AE` request remains pending, `FinalStateSetCommon`
   (`+0xBC5F48`) merges the new parameters into its deferred message and returns
   `0xFFFF` at `+0xBC6104` to signal deferral.

The per-message pending object has a busy word at `+4` and a reference count at
`+8`. `+0xCBC7A4` increments the count from `+0xCA490A` before the original
request is sent. Completion handling at `+0xCA5198` decrements it. For the
observed `0x75AE` entry, busy and count remained 1. Other startup messages,
including `0x7502`, `0x6518`, and `0x767C`, received their corresponding real
completions and cleared their pending entries.

## Native delivery and completion

The startup trace in `logs/pp-startup-native-1795978285/result.json` observes:

| Time after launch | Observation |
| --- | --- |
| 61.622 s | Original `0x75AE` request sets its pending entry. |
| 61.659 s | `ObjCamera` submits it through `MWF::EventSender::SendEvent`. |
| 61.663 s | The transport returns 0. |
| 61.788 s | Native `0x4066` parameter handler at `0x437CB974` receives the actual 54-byte packet. |
| 61.831 s | The native handler returns 1 after copying its fields. |

The signal `0x75AF` remained absent during the bounded trace. The bulk settings
handler `0x437CDC58` delivered the native request. Profile selection uses
command `0xA026` and its own `SequenceSetPictureProfile` callback at
`+0xBC6374`, which sends native command `0x40AD`.

The bulk `libObj` sequence `+0xC15198` builds a batch containing the `0x4066`
parameters and sends it at `+0xC162E2`. It then calls `MWF::ObjPin::Send` with
operation `0x1003` on interfaces 1, optionally 3, and 8 twice, before sending
completion `0x7673` and notification `0x85E3`.

| Interface | First call / return | Second call / return |
| --- | --- | --- |
| 1 | `+0xC163B2` / `+0xC163B6` | `+0xC1665C` / `+0xC16660` |
| 3 (conditional) | `+0xC164CC` / `+0xC164D0` | `+0xC166BC` / `+0xC166C0` |
| 8 | `+0xC16538` / `+0xC1653C` | `+0xC16728` / `+0xC1672C` |

The follow-up trace `logs/pp-startup-native-1795978663/result.json` observes
both interface-1 calls returning 0 and both interface-8 calls returning
`0x7001` immediately. The startup path uses interfaces 1 and 8.
`libMWF.so +0x2BCF8` defines `ObjPin::Send`. The live interface-8 pin has a null
peer pointer at `+0x10`, which produces the `0x7001` result.

The completion helper `+0xC168B6` at 62.366 s and notification helper
`+0xC16B54` at 62.381 s both return 0. At `+0xCA952A`, the firmware skips the
send and returns 0 if request property `0xA004` is absent or false. The later
trace `logs/pp-postmanager-1795982457/result.json` proves that this property is
true for the bulk `0x7673` completion and that the real completion reaches its
recipient. The missing-reply condition is inside that recipient:

- `+0xD074C8` wraps notification `0x85E3` in CID `0x3130` / MID `0xA017`,
  property `0xA003`, and queues it through the owning `ObjCamera`'s
  `PostManager` at object `+0x44`.
- For an enabled completion request, `+0xD07934` wraps the completion under
  property `0xA002` and queues it to the same `PostManager`.
- The stock `CamUser::ObjCamera::PostManager` handler is `+0xCA64DC`.
  Its byte at `+0x48` controls delivery. Zero queues ordinary messages at
  `+0xCA6706`. One dispatches them through `+0xCA4B1C` at `+0xCA6700`.
  Internal command `0xA03B` clears the byte, while `0xA03C` drains the saved
  messages and sets it.

In that 155-second trace, `0xA03B` arrives at 62.110 s and clears the initially
enabled delivery flag at 62.145 s. Completion `0x7673` arrives at 62.596 s
with the flag zero. Notification `0xA017` also arrives with the flag zero.
Both enter the stock defer path at `+0xCA6728`. No `0xA03C` or enable branch
occurs before the trace ends. Two ordinary Down presses in PP1 Gamma reach
the deferred-user-reply path, and the final Sony screen still shows STANDARD.

## EE startup holds the replies

The next trace, `logs/ee-neutral-order-1795982719/result.json`, resolves the
specific hold and release messages:

| Message | Stock behavior |
| --- | --- |
| `0x3100/0x7502` (`EE_NEUTRAL_CMD`) | The observer at `+0xD1AC70` changes the message to `0x3130/0xA03B` and posts it to PostManager at `+0xD1ACCA`, pausing ordinary replies. |
| `0x3100/0x7503` (`EE_NEUTRAL_CMP`) | `+0xD07934` delivers the completion directly through `+0xD079D2`. It deliberately does **not** release PostManager. |
| `0x3100/0x7501` (`EE_START_CMP`) | `+0xD07934` delivers the completion and then posts `0x3130/0xA03C` at `+0xD079C6`, draining and enabling PostManager. |
| `0x3100/0x7505` or `0x3100/0x761D` | EE_STOP or EXCLUSION_EE_TYPE completion takes the same release branch. |

The live run sends EE_NEUTRAL at 60.873 s and receives its completion at
60.950 s. The observer posts the hold at 62.156 s. EE_START (`0x7500`) was
submitted at 61.671 s and reaches the observer at 64.631 s, but neither its
`0x7501` completion nor `0xA03C` appears through the 112-second observation.
This establishes EE_START completion as the missing service event. The
subsequent native-controller trace below identifies the imager initialization
dependency holding that event; it does not establish a missing Beaune reply.

## Native EE_START dispatch

`logs/ee-start-frontier-1795983046/result.json` follows the real
`CamUser::SequenceEEStart` through its three stages. The sequence constructor
is `+0xB985B4`, initial setup is `+0xB98368`, start is `+0xB978C4`, and the
native completion-event handler is `+0xB96B58`.

| Time | Observed native startup action |
| --- | --- |
| 67.059 s | Setup sends CID `0x2001` / MID `0x1023` through connected pin 0. |
| 67.062 s | Setup pin send returns 0. |
| 67.077 s | The next stage sends CID `0x2001` / MID `0x1017` through the same connected pin. |
| 67.085 s | The second pin send returns 0. |
| 67.096 s | EE_TYPE 3 selects native command `0x3000` at `+0xB96972`. |
| 67.099 s | Native command submission returns 0. |

The actual 24-byte native packet is
`000000300a00008000000000000000000000000000000000`.
No native completion-event handler, `0x7501`, or PostManager release executes
before the 112-second bound. A valid completion handler expects event type 1,
the native EID at packet `+2`, and success value `0xF000` at `+8` before it
constructs the stock EE_START completion. Those values describe Sony's
receiver; they have not been injected into the guest.

`logs/ee-native-dispatch-1795983234/result.json` verifies delivery beyond the
transport: the native sender's OSAL destination is `0x00030001`, with response
endpoint `0x00020002`. At 68.295 s, native dispatcher `0x43B5271E` matches
state 0 / command `0x3000` in row `0x44097488` and calls `0x43852474`.
That selector returns the original operation list at `0x43C5E198`, beginning
with the one-step transition to state 8. The command controller lives at
`0x43F556DC`; its subsystem-dependency controller is at `0x43F556F8`.
Successful OSAL delivery therefore does not establish completion of the
native camera state transition.

## Imager dependency and calibration handshake

The read-only snapshots in
`logs/ee-native-wait-1795983420/native-controller-0.json` and
`native-controller-1.json` show the same native state at 78.027 and 90.001
seconds. The command controller still owns command `0x3000`, operation list
`0x43C5E198`, operation index 1, targeting camera state 8. Its dependency
controller owns program `0x43C5BAFA` and is stopped at index 3:

```text
0x0A10, 0x8200, 0x0A11, 0x8200, ...
```

`0x8200` is a dependency-wait instruction selecting bit 9. Slot index 9
(the tenth slot) has requested state `0x0A11` and completed state `0x0A10`.
It is the only mismatching slot selected by this wait. Another slot's
different requested/completed values do not participate in this instruction.

The original firmware maps this slot to its imager service:

| Native location | Meaning |
| --- | --- |
| `0x437D7430`–`0x437D7436` | Copies the imager output status into completed slot 9 through `0x43851770`. |
| `0x438175EC`, table `0x43C5A684` | Converts the `0x0Axx` dependency states to imager states, including `0x10` and `0x11`. |
| `0x43A3CCC0` | Runs the imager state machine. State `0x10` starts an initialization job; state `0x11` waits while its busy byte is nonzero. |
| `0x43A3CC70` | Sets the busy byte at `0x440A89EF` and queues worker `0x43A3C63C`. |
| `0x43A3C63C` | Calls the original imager initialization methods. Only after those calls return does `0x43A3C698` clear the busy byte. |

The wrapper's initialization call uses virtual method `+0x18`. The firmware
vtable at `0x44051C48` maps that method to `0x43714824`; its RTTI name is
`Camera::Imager::IMX110::C_ImagerCtrl_IMX110`. This is the firmware class
identifier. The physical FS5 sensor part remains unverified.

The static call chain from that initializer is
`0x43714824` → `0x43714800` → `0x43B2B8BC` → `0x43714DD0`.
At the last function, the unmodified firmware performs two hardware
handshakes using its raw register mapping:

1. Set control bit 0 at `0xFC0F0044`, then wait for status bit 0 at
   `0xFC0F0048`. The delay loop is `0x43B2B838`; a sampled CPU2 PC of
   `0x43B2B846` with LR `0x43714DE9` identifies this exact first wait.
2. After that wait, call `0x43714D68` to program calibration values, set
   control bit 1, then wait for status bit 1 at the same status register.

This connects the sensor-side wait to native dependency `0x0A11`, EE_START
completion, and delivery of deferred settings replies. Sensor calibration,
the subsequent P2S sequence, and pixel delivery require further validation.

The earlier native batch also increments sequence `0x43F026FC` and sets dirty
byte `0x4402D1BA`. The camera-control routine around `0x43771Dxx`–`0x43772466`
uses getter `0x43827DF8` and clearer `0x43827E1C`; those observations alone do
not establish a frame-sync or Beaune completion requirement.

### Private calibration comparison

`logs/ee-native-calibration-wait-1795983927/result.json` repeats the same
95-second startup observation with the existing private binary
`[local path removed]` and
`FS5_TEST_SENSOR_CALIBRATION=1`. Its complete QEMU argument list is recorded
in that result. The diagnostic mirrors the two requested control bits into
calibration status. The private binary predates the SD and persistence changes.

The imager busy byte clears and its dependency advances past `0x0A11`.
Native command `0x3000` waits for subsequent camera-control states.

| Snapshot | Dependency index / wait | Only selected mismatch |
| --- | --- | --- |
| 78.029 s | `0x1B` / `0x800E` | Slot 2 requests `0x0326`, completed `0x0324`. Imager slot 9 has requested/completed `0x0A83`. |
| 90.000 s | `0x28` / `0x817F` | Slot 2 requests `0x0307`, completed `0x0326`. All other slots match. |

The sequence completes `0x0326` between the two snapshots. The native EE
completion handler, `0x7501`, and PostManager's `0xA03C` release remain
pending at the observation deadline.

Slot 2 takes its completed status from the core-camera object's `+0x0C`
pointer at `0x437D73E8`. This is the native camera-control status path:
`0x437ED3B8` calls input builder `0x43B4047C`, state checker `0x43804BBC`,
and output copier `0x43B406B2`. State `0x0326` requires input byte `+7` to
equal 1. State `0x0307` requires input byte `+0x0F` to equal 1.
The input builder sources those from camera-state object `0x43F2674C`
offsets `+0x49` and `+0x5BB`, respectively. The related command API carries
the original source filename `api/capcon_api_cam.cpp`.

The final capture contains genuine shooting indicators over a black preview.
The owned emulator exits with status 0 and the source NAND hash is unchanged.
The experiment clears the initial imager wait. Full EE startup and native
Gamma and Color Mode updates remain unresolved.

### Original camera-readiness producer

`logs/ee-camera-ready-writer-1795986111/result.json` resolves the next
software boundary with a data watchpoint. The consumer's `+0x5BB` byte is
written by `memcpy` at `0x439F4B48`, called from `0x437EF512`. That stock
call copies `0x988` bytes from work object `0x43F2922C` to consumer object
`0x43F2674C`.

The work object's byte is computed at `0x437F8B6A` from the return value of
`0x437F6064`. Object word `+0x2C0 = 1` selects this helper through
`0x43B3FA6C`. At both 104 and 130 seconds, it processes requested/previous
state `0x0307`, completed state `0x0326`, and returns zero. The readiness
calculation runs and its result reaches the consumer.

Sampled inputs are byte `+0x0A = 1`, byte `+0x0B = 0`, word `+0x520 = 2`,
word `+0x2B8 = 4`, word `+0x334 = 0`, byte `+0x3F9 = 0`, byte `+0x5BA = 1`,
and ready byte `+0x5BB = 0`. In this mode the helper uses latched readiness,
iteration counts, and statistics conditions. The upstream source of the
false `+0x0B` input is the next investigation target.

Native dependency snapshots at 106 and 134 seconds retain the slot-2
`0x0307`/`0x0326` mismatch. EE_START completion and PostManager release remain
absent through 155 seconds. The owned emulator exits with status 0 and the
original NAND hash is unchanged. The same log directory contains read-only
EVSEL register dumps for the independent frame-event audit.

### Statistics completion and IDT loading counter

The data watch in `logs/ee-status-b-writer-1795986733/result.json` resolves
the false readiness input. Original function `0x43899164` compares camera
cache byte `+0x67C` with status byte `0x43F22AD4 + 0xBDD`. A changed value
sets camera `+0x0B`; an equal value clears it. Additional status gates can
clear it again. At 104 seconds, status `+0xBB8` and `+0xBD0` are both 1,
which unconditionally clears this readiness input. These are observed
firmware conditions, not flags the emulator should set directly.

The actual status writer is `0x4380271A`, copying three words from the
statistics buffer's `+0x84C` into status `+0xBDC`. Live buffers are
`0x43F2BCA8` and `0x43F2C50C`, separated by `0x864` bytes. Therefore status
`+0xBDD` comes from buffer `+0x84D`; status `+0xBDE` comes from `+0x84E`.
The copied words remain zero in this capture.

The original buffer-completion routine `0x43A17F08` copies those words from
descriptor `+0x28` at `0x43A18104`, then publishes completion/status at buffer
`+0x858`. Descriptors start at `0x43FC47CC`, have stride `0x38`, and use index
`0x43FC47C8`. Descriptor headers originate in `0x43A177A4`, receiving the
stock header at `0x43FC5750` from `0x43A24E78`. A same-offset writer in the
larger debug structure handled by `0x437EA8EC` is not this buffer producer.

`logs/ee-stats-completion-1795987050/result.json` finds that collection runs
once, then stops at
`0x43A23960`: pipeline byte `0x440325A8` is 1, but loading counter
`0x440325A2` is 0 and target `0x440AC686` is 2. The counter's enable byte
`0x440325A3` is already 1. Sony's own diagnostic calls the target a
`load_delay`. Counter advancement belongs to `0x43A2255C`; its only caller
is the native per-frame routine `0x437D8918`, at call site `0x437D8D02`.
The caller checks the current frame and registered operation slot `0x0E`
before invoking it. That slot resolves to native operation index `0x16`.

The scheduling route is `0x437D83A8` → EVSEL comparator timer 0 through
`0x43709928`/`0x43B274C8` → callback `0x437D7CC8` → queued `0x437D8918`.
The timer backend writes the real EVSEL comparator deadline and control
registers.

The subsequent focused trace in
`logs/ee-load-delay-gate-1795987363/result.json` disproves a missing timer
callback: the caller guards pass, `0x43A2255C` runs, and the loading counter
advances. It returns to zero between callbacks. The explicit pipeline reset
`0x43A22B5C` is called by native operation setup `0x437E082C`, case `0x16`.
That setup also ensures operation `0x18` is active.

`logs/ee-load-delay-reset-1795987635/result.json` confirms the actual reset
at `0x43A22B9A`, returning to `0x437E0ED9`. The operation is repeatedly
opened after its active flag has cleared. Its row at `0x43F0F2EC` retains
start/end values at `+0x10`/`+0x14` one frame apart; successive observed
opens occur four frames apart. For example, current frame `0x13F` follows
the previous operation window `0x13B`–`0x13C`, then the next open is at
`0x143`. Only one statistics dispatch occurs within the bounded capture.
The remaining question is why this native operation lifecycle fails to
produce a completed statistics buffer. A missing timer interrupt has been
ruled out for the observed callbacks; the evidence does not yet identify
a device operation that can safely be implemented as the fix. No native
completion has been synthesized. All three owned captures exit cleanly
with the source NAND unchanged.

An independent phase-only experiment in
`logs/frame-order-phased-1795986556` delayed CAMOUT source 23 by 250 µs and
HS source 30 by 500 µs. It removed the sampled CAMOUT frame-order mismatch
(35/35 mismatches became 0/35), but left the `0x0307`/`0x0326` dependency
and both readiness bytes unchanged. Event ordering alone has not fixed
native Gamma or Color Mode.

### Isolated asynchronous-policy experiment (negative result)

`logs/offline-settings-pending-1795988796/result.json` records an isolated
snapshot test of two checked, in-memory changes to v4.03 `libObj.so`:
`+0xCA6542` (`85f84840` to `00bf00bf`) skips the PostManager suspension store
for `0xA03B`; `+0xBC5F8C` (`7bd1` to `00bf`) bypasses the generic FinalState
busy branch. Neither change creates a response. These were diagnostic
firmware-policy changes, not normal firmware behavior or production fixes.

Normal QMP button input in the genuine PP1 Gamma picker then used Sony's
ordinary request API. No setter, completion callback, or acknowledgement was
invoked directly. Real queued `0x7673` and `0xA017` replies were delivered;
the normal Gamma `0x75AE` request passed FinalState and reached ObjCamera's
receiver at `+0xCA4C1A`. However, the original Gamma sequence at `+0xBC65BC`
and its expected `0x75AF` response never occurred. The displayed value stayed
STANDARD. The downstream static route leads through `+0xCA2C6C` to scheduler
`+0xD026D0`, but this experiment did not establish that scheduler's blocking
condition. Both changes remain unsuitable as working settings fixes.

The owned guest detached and exited cleanly with status 0 after 337.55 seconds;
the source NAND hash was unchanged. No persistent firmware or production
source was modified.

## FS5 second input interface

The phased native trace in `logs/ee-camcore-start-1795989027/result.json`
recorded a successful first CamCore Start and subsequent returns of `0x8208`.
The FS5 Start route `0x43B1FD14` → `0x43B1F768` → `0x43B1E7D6` enters
`0x43B1E0C6`. There, the second IIF's virtual status method at `0x43B241A2`
tests bit 0 of `0xF3121410` through `0x43B240A8`. `0x43702E8C` sets the
bit when starting the input. The modeled first IIF already clears its run
bit on input-frame end. The second IIF had been served by retained register
storage, so a later Start saw its run bit still set and triggered recovery.

The FS5 board now maps the second IIF run control onto the same input-frame
clock as the first. The `-VirtualImager` launch option enables the two-phase
receiver calibration model and the observed CAMOUT/HS event order. Firmware
and Backup images come from the regular launcher path.

The isolated second-IIF comparison with the original Backup
(`logs/ee-second-iif-candidate-1795989481/result.json`) returned 0 for all
eight sampled Start calls. It recorded one statistics initialization and 12
subsequent statistics cycles. All 13 native requested and completed states
matched at 106 seconds, including `0x0307`. QEMU exited cleanly and the seed
NAND hash matched on exit.

A separate run with the original Backup and no debugger changed **Gamma**
from STANDARD to STILL and **Color Mode** from STANDARD to CINEMA using
ordinary controls. The parent setting screen and each reopened picker read
back the new values. See `logs/native-settings-second-iif-1795989698/`,
especially `30-gamma-reopened.png`, `47-color-applied.png`, and
`50-color-reopened.png`.

The rebuilt Windows launcher was also tested through its browser controls
using `-CamUi -CamUiPort 8786 -VideoSignal -VirtualImager`. Short Down presses
selected **S-LOG3** and **CINEMA** from the stock PP1 pickers. SET returned to
the picture profile page with the new values, and both reopened pickers
still selected the new values. The browser evidence is
`logs/camera-session-20261129T220333Z-r5uedjdh/`, captures 22, 23, 31, and 32.
The rebuilt QEMU passed all 129 FS5 tests in WSL. The camera still displayed
`E:61:44` during the run. This verifies picture profile selection and readback.
See virtual sensor input for a pixel test
using the firmware's selected gamma table.

## Marker comparison

Static tracing maps Marker display property `0x43F` through
`PARAMID_MARKER_DISPLAY` (`0x9A87`) to CID `0x3100` / MID `0x76CC`, expecting
`0x76CD`. Native command `0x4102` copies its display byte into `0x43F02EF8`
and aspect byte into `0x43F02EFC` at handler `0x437CC514`. The bulk sequence
includes this command at `+0xC162BE`.

In the rebuilt browser session, the stock Marker picker continued to show
OFF after key presses and confirmation. The shooting view still drew a
center cross. Repeatable ON/OFF control remains unresolved. The same run
showed Color Mode staying on STANDARD and CAMERA/PAINT color bars staying
OFF. See `logs/camera-session-20261129T185522Z-ifgqnzwf/` for the menu and
shooting captures.

## Evidence and cleanup

Additional local artifacts are `logs/pp-pending-count-1795977500/result.json`
for deferred Gamma requests and
`logs/selector-native-navigation-1795977249/result.json` for normal picker
navigation and screenshots. The original snapshot NAND hash stayed
`6b365ee9be3f1f57ec2e44ede58e77e28e95ab47fab0a62358e75dab6341b1f8`.
All QEMU processes owned by these traces stopped cleanly.
