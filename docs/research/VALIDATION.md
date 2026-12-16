# FS5 port validation — 2026-11-28

These are local executions against the existing FS5 v4.03 files. No physical
camera was connected by this tooling and no firmware source image was changed.

## Confirmed main-processor boot

`logs/pcie-enabled-verified/result.json` records a successful boot of the stock
ARM kernel and ext2 initrd to the stock BusyBox shell, with the experimental
PCIe host enabled. `quad-cpu-check.json` in that directory confirms processors
0, 1, 2 and 3 from the guest's `/proc/cpuinfo`. The host reports no downstream
PCIe device; no Beaune execution or encoding is implied.

The PowerShell entry point also passed end to end:

```powershell
.\run-fs5.ps1 -Smoke
```

The diagnostic boot arguments select `/bin/sh`, enable the serial console, and
increase `log_buf_len` to 128 KiB. Kernel, initrd and original kemco remain
unchanged and are rechecked against `state/v403/inputs.json` before launching.

## Opt-in Beaune boot

`run-fs5.ps1 -CamUi -CamUiPort 8768 -Beaune` booted the stock v4.03 ARM
application through the rebuilt FS5 machine. Linux enumerated Sony
`104d:9093` and bound the original Beaune driver. The driver assigned
three BARs, read the IPL and firmware from virtual NAND, then released
MIPS reset. The upload and descriptor passed byte and hash validation.
`logs/beaune-llxjp6g5/handoff.json`.

The original big-endian MIPS IPL executed 33,177,341 instructions and
reached `0x80000300`. All nine sections expanded by the IPL matched the
reference SHA-256 hashes. The ARM guest also displayed Sony's stock
**CLOCK SET** screen in the ordinary browser view.
`logs/beaune-llxjp6g5/mips.json` and
`logs/beaune-stock-arm-retry-20261129T171238601Z/panel.png`.

Continuing past the verified entry with the same driver upload advanced
the main SPU through its initial progress codes `0x30` through `0x33`.
It stopped at PC `0x800035b0` on a write to the unmapped timing register
`0xb1000044` before the first mailbox result. The timing block's counter
and interrupt behavior remain unverified.
`logs/beaune-llxjp6g5/spu-runtime-final.json`.

The Windows `-CameraSmoke -Beaune` run exited successfully after both
the ARM smoke checks and MIPS loader verification passed.
`logs/camera-smoke-20261129T172730814Z/result.json` and
`logs/beaune-q_lduqjv/mips.json`.

The Linux/WSL test suite with Unicorn and native QEMU enabled passed
112 tests. New native coverage includes endpoint configuration and BAR
sizing, upload capture bounds, idle mailbox state, and a stock-shape
257-sector NAND LDEC request with exact decoded output.

## Native machine checks

The complete Linux/WSL suite passed **99 tests with zero skips** against the
compiled QEMU binary. Set `FS5_QEMU` when running it to include the native
machine and PCIe tests; an ordinary run without that variable skips them.

`tests/test_machine.py` checks the actual compiled QEMU through QMP: boot Image
and kemco bytes at their physical addresses, the one-GiB FS5 ATAG memory bank,
four CPUs, rejection of unsupported A6000 simulation options, invalid RAM/CPU
counts, and refusal to overwrite an existing virtual NAND output.

`tests/test_pcie.py` uses QEMU's native qtest interface to check local PLL-ready
state, link-down state, failed downstream configuration reads, write-one-to-clear
abort status and byte/halfword register accesses. The empty host is a limited
model of the kernel's observed contract; it does not emulate the Beaune endpoint.

The source reproduction check in `logs/source-reproduction.json` also passed:
applying the FS5 patch to the reviewed upstream files reproduces the staged
QEMU sources, all FS5 overlays match, and the checkout is at the pinned commit.
See [BOARD_BRINGUP.md](BOARD_BRINGUP.md) for the CPU and PCIe evidence.

`tests/test_input.py` sends QMP keyboard presses and releases to the LCD
console. It verifies independent Menu and Select ADC values, all four IR
frames, and that releasing an arrow stops the repeats. A separate stock
`sircs.ko` run received the interrupts, decoded all four directional codes,
and reported both press and release events. Its report is
`logs/sircs-stock-driver-20261129T002358/result.json`.

The diagnostic application boot then confirmed that stock `av-cam` sampled
the Menu and Select values into its shared ADC array. Both values returned to
1023 after key release. See
`logs/stock-init-after-nand-reconstruction-and-preloads-input-check-1795929869/result.json`.
These runs measured firmware input reception. The panel did not draw a menu.

## Virtual NAND copy and readback

`logs/provision-sentinel-readback/result.json` records a successful run in
78.891 seconds. The stock FS5 NAND modules formatted the virtual device and
copied all **506,462,208 logical bytes (483 MiB)** from the existing local dump.
The guest helper then flushed writes, invalidated the block cache, reopened
the device, and compared every byte read back with the source ROM.

The source SHA-256 was unchanged. QEMU exited cleanly and the runner published
`state/fs5-v403.nand`, a 537,935,872-byte physical backing image with SHA-256
`6b365ee9be3f1f57ec2e44ede58e77e28e95ab47fab0a62358e75dab6341b1f8`.
It includes data, spare bytes and the emulator's written-page bitmap; the
original logical dump cannot be used directly as this backing file.

PCIe was explicitly disabled for provisioning because its temporary source
ROM overlaps the future Beaune BAR0 window. This run validates the virtual
NAND stack and complete data round trip, not camera startup or encoding.
Reproduction instructions are in provision/README.md.

The PowerShell launcher also passed a fresh shell smoke test with this NAND
attached using `-Smoke -Nand .\state\fs5-v403.nand`:
`logs/smoke-20261129T044051756Z/result.json`. The launcher always enables
snapshot mode, so guest writes cannot change the backing file.

A separate fresh process reopened that published image and mounted `/setting`
read-only as FAT, compressed `/system` as FAT, and compressed `/usr` as ext2.
Guest SHA-1 checks of `kemco.txt`, `vmlinux.bin`, `initrd.img`, and `bootin.elf`
matched the extracted originals. The base image SHA-256 was unchanged and
QEMU exited cleanly. `logs/snapshot-storage-verified/storage-check.json`
records this 6.55-second pass. These diagnostic mounts explicitly initialized
the stock NAND module with `boot_mode=1`.

## Measured stock-init boundary

`logs/stock-init-with-nand/` records a separate 30-second observation with
the original `/sbin/init`, PCIe enabled and the published NAND in snapshot
mode. Only the kernel log buffer size was changed for diagnostics.

The kernel mounted the ext2 initrd and ran Sony's init. Its default
`nand.ko boot_mode=0` path then failed with
`Register devctrl info failed, stat 0`: the bootloader's MUMIN state at
PA `0x80000000` is absent. Mounts of `/usr`, `/system`, and `/setting` therefore
failed, and Sony init fell back to its BusyBox shell. This was not successful
camera application startup. The backing file SHA-256 remained unchanged.

FS5 NAND initialization parameters alone do not reproduce this handoff.
The separate provisioning test uses the driver's explicit `boot_mode=1`
initialization path; it does not validate the default bootloader handoff.

## Cold camera launcher

`logs/mumin-capture-replay-1795930329/replay-check.json` shows a fresh guest
mounting `/setting`, `/system`, and `/usr` read-only after Sony's NAND module
consumed a reconstructed MUMIN map in its default `boot_mode=0`. Three stock
file hashes matched. The prepared NAND backing hash stayed the same.

The Windows `-CameraSmoke -Display` launch completed both stages. In
`logs/camera-smoke-20261129T054138519Z/result.json`, stock `/sbin/init`
registered the eleven expected NAND partitions and LIRO returned from both
stock application entry points. The test sent no commands to the stock init
guest, which used the UART2 console.

The same run captured the LCD as a 640×480 PPM after 20 seconds of
post-entry observation. It contained zero nonblack pixels. The stock
firmware set the overlay buffer address, briefly enabled it and then
disabled it. The ring-dial latch and removable-LCD detect now match the
observed FS5 behavior. A separate longer test also found both early and
final overlay buffers empty after guest startup and a Menu press.

The write trace in `logs/panel-write-trace-1795931208/result.json` identifies
the stock code that disables the overlay. `av-cam`'s function at VA
`0x43997af0` selects the overlay state, and the falling edge reaches its VPH
setter at `0x439ac570` from LR `0x439ad9eb`. The stock call passes zero,
changing the register from `0x03000232` to `0x03000230`.

`logs/panel-write-trace-1795931330/result.json` also records the input to
that decision. The geometry check at `0x43faade4` stayed valid and the
panel request still selected mode 2. The active output-enable word at
`0x43faad70` cleared, and the software overlay flag at `0x43faae60`
followed it. In `logs/panel-config-trace-1795931560/result.json`, the stock
panel configuration setter at `0x439ae1cc` writes zero to the pending
output-enable word at `0x43fae3bc` before the active word clears. The
captured panel remains black after successful NAND handoff.

## Browser controls

The Windows `-CamUi` run loaded the camera panel in Chrome at port 8765.
Chrome decoded the 640×480 LCD, sent all six clickable buttons and three
keyboard shortcuts, and fit the panel into a 390-pixel viewport. Ctrl+C
stopped the QEMU session and HTTP listener.
`logs/camui-browser-20261129T141732975Z/result.json` records the browser requests,
and the same directory contains desktop and mobile captures.

`logs/browser-native-20261129T091844/result.json` verifies the hardware path.
MENU and SEL/SET reached the expected ADC levels and released to idle. The
arrows produced SIRCS codes `0x22d79` through `0x22d7c`, with repeats stopping
after release. The stock guest's LCD remained black in the Chrome run, so
the test verifies button delivery and frame capture.

### LCD and MENU recheck

`logs/display-menu-recheck-20261129T144219Z/result.json` records a fresh
stock boot with the browser server and an independent QMP connection.
Native VPH head 0 and the decoded browser PNG matched pixel for pixel in
four captures. The firmware configured channel 53 for 480 lines with a
1,280-byte stride and briefly set the overlay enable bit. Both overlay
buffers at `0x873c0000` and `0x87456000` contained 614,400 zero bytes
while enabled and after the MENU checks. A browser MENU tap and a separate
600 ms QMP press produced no visible change.

`logs/menu-event-trace-1795963561/result.json` captures the stock
`input.ko` key-send helper receiving MENU code `0x01ab` with pressed
and released states after 100 ms browser taps. The stock polling interval
was 10 ms. This verifies recognition by the driver. The later optional
longer-hold step in that trace stopped at the diagnostic's QMP call.

`logs/vph-render-audit-1795963210/result.json` verifies the compiled
renderer in an independent native fixture. VPH head 0 displayed expected
RGBA4444 and RGBA8888 colors and alpha, and head 1 showed the separate
HDMI surface. The inherited `scan-without-arm` setting allowed the test
pattern to remain visible when the guest overlay enable bit was cleared.
`logs/dmp-ppf-audit-1795963366/result.json` also verifies the 2D fill, copy,
and format-4 detiling paths with nonzero test data.

`logs/panel-source-trace-1795963138/result.json` identifies the upstream
panel disable request. The stock `VDF::VdfDisplayCmdSetPanelOut` sequence
writes zero to its queued configuration at `0x43fa9ff8` before the
software gate and VPH register clear. The follow-up
`logs/panel-completion-trace-1795963439/result.json` returned completion
and recorded both firmware pending flags cleared.

`logs/display-menu-long-sublists-20261129T144403Z/result.json` repeats the
stock boot and MENU checks with `dmp-smaph-s30.long-sublists=on`. The same
two empty buffers and identical black LCD captures persisted with that GPU
setting.

### Stock shooting display before front-controller emulation

The LCD is blank during the default startup with zero MENU presses.
`logs/stock-ui-root-1795964351/result.json` captures the stock
`im.elf` process after Sony's system initialization. Its built-in
view configuration pointer is nonzero and `gbSytmInitializeComplete`
is 1. The mapped view resources at this point are `lang_cmn.uxc` and
`viewRootPowerSw.uxc`. The kernel reports `NORM` in
`/proc/udm/upm_bootmode`.

The optional `viewUnified2.so` load failure takes the built-in
`libObj.so` view configuration path. The stock `libdiablo.so`
`sytmInitialize` function at ELF VA `0x265f5c` attempts a zero-length
write to `/proc/boot_time` if the open succeeds and continues startup
at `0x265f8e` when it fails. The `/dev/debugDriver` message is from
the stock `zou3log.c` debug logging path. The `0x11` warning comes
from `osal_ulogio.ko`'s log-area lookup. The measured configuration
pointer and system initialization flag show that startup reaches
those milestones with the warnings present.

`logs/gpu-submission-audit-1795964222/result.json` records 75 seconds
without input and another 20 seconds after MENU. The instrumented
binary observed 19 four-command P3D lists, two zero fills, and
three PPF transfers. It observed zero draw commands and zero nested
lists. The stock PPF transfer uses flags `0x4401` for RGBA4444 input
and output with vertical flip. The work surface and both LCD overlay
buffers remained empty while SYSV frame interrupts continued.

`logs/stock-ui-root-1795964163/physical-reference-overlay.png` was
decoded from the existing sequential FS5 RAM capture at the identical
address `0x873c0000`. It contains 9,807 nonblack pixels and shows USB
mass-storage preparation. This reference establishes the working
camera's overlay address and pixel layout for that captured state.

### Viewfinder selection and HOLD switch

`logs/panel-predicate-trace-1795964436/result.json` captures the stock
application selecting the viewfinder with the removable LCD reported closed.
Stock output selectors 1 and 2 converge at `av-cam` VA `0x436becb2` and
submit to the same primary configuration packet. Separate private boots
with ADC1 channel 0 set to 248 and 77 kept the overlay buffers empty.
`logs/lcd-position-adc-comparison-1795964673.json` records the comparison.

The browser's LCD and Viewfinder choices capture VPH head 0. HDMI captures
head 1. The Windows Chrome test received 640×480 PNGs for all three choices.
The two primary captures matched and the HDMI surface had different
pixels. `logs/camui-output-selector-20261129T150928479Z/result.json` records the UI checks.

The stock input trace found `DefRootView::ActionSetHoldKey` inhibiting
MENU because ADC1 channel 8 defaulted to 1023. The FS5 Backup table maps
that reading to HOLD enabled and maps 56–159 to HOLD released. The board
now uses the saved physical sample of 107. The rebuilt emulator entered
the stock MENU subscriber and enqueued press event `0x150200a2` and release
event `0x150200a1`. The LCD still contained zero nonblack pixels before and
after MENU. `logs/menu-unlocked-trace-1795964982/result.json`

### LCD and Viewfinder test signal

FS5 v4.03's `VDF::SystemCmdDebug` test command `0xe0` selects the panel
test pattern through `0xf3445100`. Bits 2:0 select pattern 1 and bit 4
enables it. The VPH model now renders that mode on the primary scanout.
The test uses an approximate 75% RGB palette and places it after the
ordinary panel composition step. The exact Sony palette and placement
still need hardware comparison.

The `-PanelTest` launcher switch keeps those bits active across reset and
stock panel-control writes. It leaves the rest of the register available
to Sony's firmware. Native QEMU verification covered 18 points, including
register-only activation, preservation of overlay memory, normal scanout
after disable, and the explicit launch override.
`logs/native-panel-pattern-1795966258/result.json` and
`logs/panel-test-option-1795966284/result.json`.

The Windows `-CamUi -PanelTest` session returned the same 640×480 pattern
on LCD and Viewfinder after stock application initialization. All eight
vertical bars matched the model's expected RGB values, and HDMI returned
its separate surface.
`logs/panel-test-browser-20261129T153146949Z/panel-validation.json`.
The rebuilt front-controller version also passed the Windows
`-CameraSmoke -PanelTest` launch with 268,800 nonblack pixels.
`logs/camera-smoke-20261129T155653414Z/result.json`.

Sony's CAMERA/PAINT menu sets color bars through a separate video-effect
request upstream of VPH. A successful VPH pattern capture verifies the
primary display output path.

### Stock front-controller startup

The FS5 front-controller model replies to the 128-byte SIO3 exchange with
generated clock, power-switch, and supply status. The initial model with
missing supply data briefly drew Sony's **Battery level low. Exchange
battery.** warning and went black. The production model supplies the
decoded good-supply measurements and presence bit.

The rebuilt Windows `-CamUi` session rendered the stock **CLOCK SET** screen
in the Viewfinder browser view with the panel-test override disabled and
no debugger. The capture is `logs/stock-ui-powered-20261129T155055561Z/clock-set.png`.
Seven normal **SEL/SET** presses completed the dialog and **MENU** opened
the stock camera menu. The same browser session later displayed the
firmware's **FILE FORMAT** selector.
`logs/stock-ui-powered-20261129T155055561Z/09-menu.png` and
`logs/stock-ui-powered-20261129T155055561Z/current-menu.png`.
Native SIO checks verify response type, clock status, power-switch and
supply fields, and the reply checksum. [Front-controller details](FRONT_CONTROLLER.md)

The generated-supply navigation run rendered Sony's XAVC format status
and both audio meters after clock setup. It also reached the stock
**COLOR BAR** page. The YUV source buffer addresses in VPH channel 51
were still zero while channel 53 displayed the firmware overlay.
`logs/stock-supply-navigation-1795967433/navigation-summary.json`.

The stock menu's color-bar effect reaches `VEF::PathProcessColorbar`
through the ordinary VFX path. The firmware can configure pattern 11
using `0xf3801050` or `0xf3901050` and uses the VFX AIF output channels
for the destination buffers. This is separate from the working
panel generator at `0xf3445100`.

The powered stock test invoked Sony's intact **COLOR BAR ON** sender
after clock setup. Out0 open, SetPath, PreparePath, and VEF Open
returned success. The effect request selected 1920×1080 pattern 11.
The capture ended before SetEffect returned, with both VFX generator
registers and the primary YUV buffer addresses still zero.
`logs/colorbar-powered-final-1795967886/colorbar-outcome.json`.

The stock color-bar effect is accepted as effect 8, pattern 11. Preparing
the path connects the YC source pin from OSAL queue `0x0055011f` to VEF
queue `0x005a0048`. Periodic frame callbacks continue, but the VEF
`SystemCmdPinSend` input callback (CID `0x1000`, MID `0x0102`) is absent.
The effect never reaches execution, and VPH channel 51 receives no YUV
buffer. Supplying the sensor calibration handshake in a private build
left this behavior unchanged.
`logs/colorbar-vef-frames-1795974495/interpretation.json`.

### Stock setting controls

The body input trace recorded repeated `SLIKEY_ZOOM_HANDLE` events at
speed 8 with the ADC1 channel 5 idle sample at 1023. The FS5 board now
reports 512, inside the neutral band `0x18f..0x270` defined by Backup
property `0x01120000`, key `0x70e6`. Native qtest verifies that the rocker
starts in this band.
`logs/selector-input-trace-1795974661/result.json`.

In a separate stock boot with the centered rocker, **PP1 → SETTING →
GAMMA** opened with STANDARD selected. Repeated Down left the gamma
highlight on STANDARD and left **MARKER → ON/OFF** on OFF. Screen captures
are under `logs/controls-neutral-zoom/`.

The live gamma trace shows Down event `0x150200e2` and repeat event
`0x150200e4` both reaching `ViewSetupSelect`. The native selector sends
gamma value 5 as parameter `0x214` of `model/CAMERA` command `0x40`, then
defers moving the highlight. The same behavior occurs with stock FG
dial events.
`logs/setupselect-policy-native-1795975539/result.json` and
`logs/setupselect-policy-remote-1795975658/result.json`.

The camera model receives command `0x40` and builds picture-profile
message CID `0x3100`, MID `0x75ae`. `MWF::ObjIf::IssueCommandAsync`
dispatches to `CamUser::ObjCamera` at `libObj+0xca590c`, which returns
`0xffff`. All four attempts exited without committing the setting or
publishing a completion notification. The internal path that produces
the return code remains unresolved.
`logs/pp-camera-receiver-1795975990/result.json` and
`logs/pp-ipc-return-1795976110/result.json`.

### Stock transition from XAVC HD to XAVC QFHD

A separate snapshot-backed QEMU run selected **XAVC QFHD** in **REC/OUT SET
→ REC SET → FILE FORMAT** using the stock keys. The stock UI drew
**Executing...** and then **Completed.** Closing that dialog with **MENU**
left the LCD and Viewfinder black, and subsequent **MENU** presses left
the primary display black. The serial shell answered throughout. Guest
uptime advanced and the original `bootin.elf` and `im.elf` processes
retained their PIDs and start times.
`logs/qfhd-normal-navigation-1795968901/restart-observations.json`.

Both modes left VPH channel 51 without a YUV source. The OSD enable bit
in VPH register `0xf3440144` stayed set across the format transition.
The last stock view entries include destruction of view `005` when the
dialog closes. A subsequent **MENU** press and release reached the stock
camera callback and generated queued events `0x150200a2` and
`0x150200a1`. Internal event-queue routing returned success. The trace
still did not reach the renderer's OSD or QFHD change-view entry points.
The return to the shooting view remains unresolved.
`logs/qfhd-menu-readonly-1795969385/result.json` and
`logs/qfhd-menu-terminal-1795969512/result.json`.

A separate run selected **MPEG HD422** from the same **FILE FORMAT**
menu. The dialog also completed, then the primary display went black
after **MENU** closed it. A second **MENU** press left it black. The
guest shell remained responsive and the original camera processes stayed
running. Both format-change runs preserved the backing NAND hash.
`logs/qfhd-normal-navigation-1795969632/nonqfhd-negative-control.json`.

The mode-change runs also exposed a separate startup wait in av-cam
at `0x43714dd0`. The firmware sets bits 0 and 1 of `0xfc0f0044`
in order, polling the corresponding bits of the unmapped status
register `0xfc0f0048` after each request. A private test build reported
the requested bits and let firmware advance into P2S command batches.
LIRO task 90 stopped spinning and waited for messages. The QFHD
shooting view still failed to return after the completion dialog, with
Sony's `E:61:44` overlay visible on the black background in some frames.
The test models the handshake only. The production emulator retains the
original hardware coverage.
`logs/sensor-calibration-navigation-1795969741/serial.log`.

A read-only trace of that private build showed the GUI dequeuing the
**MENU** press and release and delivering both to active view IDs 2, 3,
4, and 7. The GUI kept processing other events. The trace reached
neither of the renderer callbacks used in the probe.
`logs/qfhd-menu-consumer-1795969993/result.json`.

### Stock shooting-view readiness after a format change

A further owned snapshot run compared normal shooting with the failed return
from **XAVC HD → XAVC QFHD**. Normal MENU mapped to event `0x13007003` in
`ViewMovRec` (view 7), in state 2. `ViewRootSelector` (view 3) was already in
state 2 during this healthy baseline. Selecting the new format moved
`ViewMovRec` to state 3. Closing **Completed.** moved it to state 1, where it
remained after subsequent MENU input. The native shooting overlay disappeared.
The guest process exited at the probe's time limit and the backing NAND SHA-256
remained unchanged. This probe began in XAVC HD and had no attached SD image.
`logs/qfhd-normal-navigation-1795982444/result.json` and
`logs/format-selector-menu-1795982561/result.json` preserve that comparison.

An uninstrumented browser session reproduced **AVCHD → XAVC QFHD** with an
unformatted 64 GiB SDXC card. Sony's REC SET screen confirmed AVCHD before the
change and XAVC QFHD after **Completed.**. The stock overlays disappeared on
menu exit and a subsequent MENU press left only the moving simulated preview.
Serial `/proc/uptime` increased from 50.95 to 61.94 seconds across the change.
The test used a private copy of the persistent NAND and stopped cleanly.
See `logs/camera-session-20261129T201059Z-zdwyi0f2/` for the screenshots and
serial transcript.

Repeating **AVCHD → XAVC QFHD** with the updated `-Sd64` FAT32 card produced
the same overlay failure. In that session MEDIA INFO showed 65,511 MB free.
REC SET confirmed both formats. After **Completed.** and menu exit, the
simulated scene kept moving and MENU left the overlay absent. Guest uptime
increased from 37.92 to 57.39 seconds. The uninstrumented session and captures
are in `logs/camera-session-20261129T212506Z-xkwv94ft/`.

The return trace at `libObj+0x763B14` recorded events `0x68` and `0x67`, followed
by false results from readiness predicates `0x92`, `0x93`, `0x91`, and `0x93`.
A later read confirmed `ViewMovRec+0x13E == 0`. Each predicate checks this byte
before querying property `0x309` of `model/MOVIE_REC_MULTI_MEDIA1` or `MEDIA2`.
Consequently this capture does not establish a failure of media readiness.
`logs/format-selector-movrec-1795982728/result.json` and
`logs/format-selector-menu-1795982894/result.json` contain the observations.

The stock dialog-exit action `0x18E` selects the recording model at
`libObj+0x75BE8C`, arms a dependency group through `0x75BE68`, then clears the
byte at `0x7587A4`. The expected group event 1 or `0x7A` invokes action `0x125`
and `0x76631C`, which sets the byte to 1. Neither event appeared in the bounded
return trace. Group 1 includes `model/CAMERA`, the recording controller, and
both media models. Group `0x7A` uses the recording-controller proxy and both
media models.

Two separate conditions govern these groups. `libObj+0x4627A4` first requires
the outstanding model-request count at `libObj+0x1581C44` to be zero.
`0x461BD0` increments that count before calling `View::requestModel(int)`.
Event `0x1100400B` decrements it at `0x463104` after checking that parameter
`0x1A` has not already been handled. Once this gate permits progress,
`0x462BE0` queries each member through `View::getModelInfo` and requires its
property 0 boolean. The capture did not record the count or identify an
individual unready member. The separate missing `EE_START_CMP` investigation
is a possible shared cause. A device correction still requires a verified
connection to that service or model completion.

The native readiness investigation subsequently traced the camera byte at
`0x43F2922C+0x0B` to `0x43899164`. It compares a status byte at
`0x43F22AD4+0xBDD` with camera member `+0x67C`. The real writer at
`0x4380271A` copies that status from byte `+0x84D` in alternating statistics
buffers observed at `0x43F2BCA8` and `0x43F2C50C`. In the private calibration
probe, the header remained zero. By 104 seconds, status members `+0xBB8` and
`+0xBD0` were both 1, which independently clear the camera readiness byte.
The corresponding status words were both 8. Native `0x43A173F8` initializes
the statistics-buffer status to 8, so this observation alone does not map
Sony's displayed `E:61:44` to a specific hardware fault.
`logs/ee-status-b-writer-1795986733/result.json` records these writes and gates.

A second bounded trace observed `0x43A17F08`, the native statistics collection
cycle, exactly once at 66.5 seconds. It selected descriptor 1 in the table at
`0x43FC47CC` with stride `0x38`. That descriptor retained its initial status 8
and three zero readiness bytes, so the cycle left the output status at 8.
Descriptor 0 held a populated header and readiness bytes `{1, 0, 1}`. At 89
seconds the statistics RAM pointer was valid (`0x8A570000`), but the next
collection gate at `0x43A23960` had values `0x440325A8=1`,
`0x440325A2=0`, and `0x440AC686=2`. Its required equality between the last two
bytes failed. The trace ended after 115 seconds without another collection
cycle. These are startup observations from the private calibration model,
and a correction still needs the corresponding native event source plus an
uninstrumented AVCHD-to-QFHD validation. Both owned guests stopped and retained
the seed NAND hash. See `logs/ee-stats-completion-1795987050/result.json` and
its `inspect-result.json`.

A combined counter-write and collection trace narrowed this condition further.
The normal frame callback at `0x43A2255C` runs and increments the counter
through 0, 1, and 2. One collection cycle follows. Native operation `0x16`
then repeatedly reopens through `0x437E082C`, calling `0x43A22B5C` and zeroing
the counter at `0x43A22B9A`. The watchpoint captured 15 such stores and 17
counter increments. Subsequent collection gates see 1 while the required
load delay remains 2. The captured operation records and current frame IDs
advance by approximately four frames between reopens. This establishes a
repeated stop/start lifecycle, while its triggering completion or expiry
condition remains under investigation. The trace reached the collection
cycle once and never reached the raw-statistics collector `0x43A5B4D8`.
`logs/ee-load-delay-reset-1795987635/result.json` contains the shared timeline.
The owned guest exited normally after 103 seconds of tracing and retained the
seed NAND hash. No device or firmware changes were made for this diagnosis.

The closer was subsequently identified as the stock `S-Ele Refresh!` path:
`0x437DC768` calls `0x43B542C6`, which closes the active imaging operations.
At each captured refresh, the error byte `0x43F03903` was zero, configuration
byte `0x44000933` was 1, and refresh-request latch `0x44027CD3` was 1.
The 64-byte configuration at `0x44000914` exactly matches the corresponding
bytes in the saved physical HD and 4K DDR captures. Those captures have a
zero refresh-request latch. This provides no basis for changing the camera
configuration. See `logs/ee-idt-close-policy-1795988357` and
`logs/ee-sensor-refresh-writer-1795988556`.

The explicit timing comparison in
`logs/ee-camout-phased-order-1795988792` used CAMOUT source 23 at +250 microseconds
and source 30 at +500 microseconds. It recorded no calls from the native
`Lost CAMOUT_V` detector at `0x437DD0D6`. Nevertheless, all eight captured
refresh requests originated at `0x4385BFF4`, following `CamCore Start Error`.
The native camera object's Start method is dispatched by `0x43B1CAA2` through
vtable member `+0x0C`. The comparison still recorded 16 counter resets, one
statistics collection cycle, and the `0x0307`/`0x0326` dependency mismatch.
The phase change alone therefore does not resolve native settings completion.
Both new probes and the timing comparison stopped normally with unchanged
seed NAND hashes.

`logs/ee-camcore-start-1795989027` resolves the Start error directly. Handle 1
resolves to object `0x43EE9380`, vtable `0x44050A68`, and Thumb target
`0x43B1FD15`. The first call returns zero, followed by four captured returns
of `0x8208`. The wrapper invokes a nested camera object and adds `0x8000`
to its error. The nested backend at `0x43E74930` uses register base
`0xF3121000`. Its readiness method `0x43B241A2` reads bit 0 of
`0xF3121410`; a set run bit produces `0x0208`. The inherited emulator models
the first IIF at `0xF3120000` and clears its equivalent `+0x410` run bit at
input-frame completion. Its `0x500`-byte window does not include this second
IIF register.

`logs/ee-second-iif-candidate-1795989481` tested a private model of that second
run register with the original Backup settings. Writes retain the requested
run state, and the existing input-frame completion clears bit 0. The test
also enabled the previously investigated sensor calibration handshake and
the explicit event phases above. All eight sampled native Start returns
were zero. The IDT operation reset only once, its delay counter reached two,
and statistics metadata cycles continued with status zero. All 13 native
requested/completed dependency pairs matched at 106 seconds, including
`0x0307`. No refresh or Lost CAMOUT call was captured. This establishes the
native startup improvement. Normal UI Gamma/Color SET and reopen validation
is a separate test. The owned guest stopped normally after 118.94 seconds
and its seed NAND hash was unchanged.

### Marker command anchors

The stock marker path converts application property `0x43F` to parameter
`0x9A87` at `libObj+0x47DE68`. ON is enum `0x540`, and OFF is `0x53F`.
`0x4C16EC` sends `CID3100/MID76CC` (`SET_META_DATA`) and expects `76CD`.
`0xBC9DC0` packs native command `0x4102` with the display boolean at byte 8
and aspect at byte 9. AV-CAM handler `0x437CC514` stores them at
`0x43F02EF8` and `0x43F02EFC`, then returns 1. The firmware contains
`ACT_Marker_BI` and `ACT_Marker_EVF_BI` widgets. The bounded static audit did
not establish which marker completion or rendering gate prevents ON from
applying, or verify an alternate working stock control.

### Session logs, saved Backup, and simulated preview

The Windows browser launcher opened a separate writable profile. An ordinary
guest file written to `/setting` and flushed with `sync` survived a full QEMU
stop and restart. The provisioned NAND input retained its original SHA-256.
`logs/camera-session-20261129T183948Z-wre3oecv/` and
`logs/camera-session-20261129T184312Z-57mcgn0v/` contain both serial transcripts
and the session exit reports.

The stock application rewrote `Backup.bin` during the format-change run. On
restart, the handoff stage read the new image from the profile and verified
its SHA-1 against the bytes staged in emulated RAM. The launcher checked its
BK4 checksum and boot-image table. The stock application started with the
saved clock setup and opened its menu without asking for CLOCK SET again.
The FILE FORMAT picker still showed XAVC HD.
`logs/camera-session-20261129T185117Z-ny6gjeyr/`.

During the stock XAVC QFHD transition, the simulated scene remained visible
through **Executing...** and **Completed.** After dismissing the dialog,
the scene continued moving while the stock shooting overlay and MENU view
did not return. `logs/camera-session-20261129T184312Z-57mcgn0v/qfhd-07-after-wait.png`
and `qfhd-09-menu-after-close.png` record that sequence.

## Native settings completion trace

Normal Gamma controls reach the stock camera model. A prior picture-profile
request (`0x75AE`) remains pending, so subsequent changes are deferred by Sony's
`FinalStateSetCommon`; its `0xFFFF` return does not establish a failed transport.
An owned startup trace observed the initial transport returning 0 and native
`av-cam` command `0x4066` receiving and storing the actual 54-byte parameters.

The follow-up bulk sequence trace observed its pin calls returning promptly:
interface 1 returned 0, and the unconnected interface 8 returned `0x7001`.
The stock completion and notification helpers were then reached and returned 0.
The next trace proves that the reply condition is enabled and that the actual
`0x7673` completion and wrapped notification reach `ObjCamera::PostManager`.
They are buffered because EE_NEUTRAL posted the stock hold message `0xA03B`.
EE_START was submitted, but its `0x7501` completion, which would post the
release message `0xA03C`, did not occur during the bounded startup trace.
No firmware busy flag or completion message was forced.

Evidence is in `logs/pp-startup-native-1795978285/result.json` and
`logs/pp-startup-native-1795978663/result.json`,
`logs/pp-postmanager-1795982457/result.json`, and
`logs/ee-neutral-order-1795982719/result.json`. All owned QEMU processes stopped
normally and the original NAND hash was unchanged. Exact addresses, caveats,
and the Marker comparison are in [NATIVE_SETTINGS.md](NATIVE_SETTINGS.md).

## Failures that established missing behavior

- Initial kernel startup faulted before UART registration because the FS5
  configures NAND-controller registers at PA `0x202a0` even without a NAND file.
  The controller is now always present.
- Stock PCIe initialization timed out in `pcie_ctl_start` and reached a kernel
  BUG before UART registration. Explicitly disabling PCIe established the first
  shell boot. The separate empty-host model subsequently enabled shell boot
  with PCIe on.
- Ordinary `read(/dev/mem)` cannot read the provisioning ROM at PA `0x40000000`:
  the FS5 kernel rejects physical addresses below `0x80000000` on that path.
  A small, compiled ARM helper now uses the supported mmap path. Its successful
  source-header check was observed in the real provisioning guest.
- The initial synthetic NAND bad-block list lacked its `0xffff` terminator.
  The stock FS5 module scanned 768 entries and appended six reserved boot blocks,
  producing the observed invalid count of 774. An empty factory-bad list must
  begin with `0xffff`; the stock module reserves blocks 0–5 itself.

Failed provisioning attempts remain under `logs/` and in clearly named
`.incomplete-*` state directories. They did not publish a bootable NAND image.

## Still separate from this validation

The physical boot ROM, stock UI rendering, sub-micro controls, sensor/ISP,
stable display operation, Beaune MIPS execution, codec engines, DMA/AIF video
transfer, and real recording fidelity require additional implementation and
tests. An isolated AVC header routine or a working Linux shell does not validate
those paths.
