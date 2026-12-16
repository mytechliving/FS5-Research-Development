# Current repository review

Reviewed 2026-11-23. The four local snapshots are pinned to the commits below
so later changes can be compared reproducibly.

| Project | Local commit | What is established | FS5 lesson |
| --- | --- | --- | --- |
| [leogenot/sony-a7iv-feature-research](https://github.com/leogenot/sony-a7iv-feature-research) | `12582457829e34eae7211df5b0c599fa46b7e5e1` | A7 IV 6.02 extraction, authenticated service mode, checksum-valid backup capture, read-only filesystem access, and static product-gate analysis. Shutter-angle display was verified from one persisted setting. The custom-LUT implementation exists but remains blocked by product-class logic. De-squeeze is a strong but untested candidate. | Separate “property exists” from “feature is reachable.” Trace storage through model logic, product/menu predicates, and the executable consumer before proposing a write. |
| [ArcaneLantern/a7iv-open-gate-test](https://github.com/ArcaneLantern/a7iv-open-gate-test) | `cf52b5bfd45c774123407e385dab7125a212209d` | A firmware-6.02 field kit that applies temporary RAM changes for 3840x2560 and 5760x3840 recording, display framing, and preview cycling. Cold boot restores stock. The kit pins helper hashes and has extensive byte guards/read-back/undo logic, although its short README contains a stale 100-Mbit/s sentence after saying 5.7K was raised to 300 Mbit/s. | Reuse the safety pattern, not addresses or binaries. Recording changes span sensor/ISP geometry, output size, encoder tables, display, metadata, bandwidth, and playback. |
| [ArcaneLantern/a7siii-open-gate-test](https://github.com/ArcaneLantern/a7siii-open-gate-test) | `3d721da11885a9dd780150fad4e556b9610b4731` | On one A7S III running 5.01, the current kit produced 3840x2560 HEVC 23.976p 4:2:2 10-bit. The port required five iterations to correct the sensor window, timing, 10/12-bit receiver configuration, and 4:3-panel display geometry. 60p distorted the image and crashed the test camera. | Even a close modern relative needs body-specific tables and timing. The FS5 must be treated as a new platform. Start read-only and insist on exact-version and expected-byte guards for any later RAM experiment. |
| [qn06142/zv-e10-re](https://github.com/qn06142/zv-e10-re) | `7b4a48c4941ed5f3f55efe4da85b55e817cf78a5` | A broad ZV-E10 research tree with reproducible ORIL analysis, a Rizin-based `retool` pipeline, canonical file-offset addressing, UXC resource work, and hardware/emulation experiments. Its body-specific results are not FS5 findings. | The ORIL and UXC methodology transfers. Its `retool` pipeline was adapted offline for both FS5 `av-cam.bin` releases; ZV-E10 runtime bases, symbols, patches, and hardware assumptions do not transfer. |
| [ArcaneLantern organization](https://github.com/ArcaneLantern) | Organization currently exposes the two test kits above plus its profile repository. | The profile summarizes the A7 IV results and points back to the field kits. | There is no published FS5 port or generic Sony “enable hidden feature” mechanism to adopt. |

## A6000 references

**nicolvus/a6000-fw-decomp.** The project traces still capture from BIONZ code
to the separate Darwin shutter controller and reports silent capture on an
A6000. Its evidence includes cross-references between modules, checks against
the actual instruction bytes, and emulation of individual firmware routines.
The A6000 also has `av-cam.bin` and `libObj.so`, which makes the static tracing
workflow relevant. The FS5 video investigation leads to its Beaune AVC encoder.
[A6000 research context](https://github.com/nicolvus/a6000-fw-decomp/blob/main/CONTEXT.md),
[A6000 test status](https://github.com/nicolvus/a6000-fw-decomp/wiki/14-Estado-actual)

**CliffVale/sony-a6000-firmware-research.** The project matched all five
published A6000 v3.21 partitions byte-for-byte against a camera NAND dump.
This establishes provenance for those code images. The FS5 v4.02 official
update already provides `av-cam.bin` in `nflasha3` and the Beaune codec files in
`nflasha15`. Matching either partition against live FS5 NAND remains open.
The two updater packages use the `CXD90014` crypter selection in fwtool. The
OpenMemories hardware map documents distinct imaging chips for these cameras,
Regulus for the A6000 and Sirius for the FS5.
[A6000 partition verification](https://github.com/CliffVale/sony-a6000-firmware-research/blob/main/docs/04-verification.md),
[Updater unpacking](https://github.com/CliffVale/sony-a6000-firmware-research/blob/main/docs/02-phase1-unpacking.md),
[Sony hardware map](https://github.com/ma1co/OpenMemories-Docs/blob/master/hardware.rst)

The FS5 follow-up applied the isolated-routine approach to its stock Beaune
code. A CPU emulator ran the geometry, sample format, and AVC header routines
with a synthetic 3840×2160 profile. The emitted headers decoded as High 10
4:2:0 and High 4:2:2 10-bit, with 8-bit UHD as a control.
FS5 emulation results

## ZV-E1 2.02 open-gate kit

The supplied local snapshot matches the pasted `zv_apply.py`, and all twelve
write-helper files match their declared SHA-256 hashes. The kit stages separate
RAM changes for raw buffer capacity, sensor readout, output geometry, and the
XAVC S/HS recording descriptors. Optional steps change the display and C2
preview. It targets a 3840×2560 recording at 23.98p. The service sessions stage
and clean up helper and result files on the camera's RAM disk, including the
diagnostic sessions advertised as read-only.

The first on-camera attempt read back the intended values, then restarted when
movie mode began. The port notes attribute the failure to a 10,325,504-byte raw
buffer with a full-height frame requiring 12,212,224 bytes. The revision raises
the buffer capacity to 26,214,400 bytes and changes two sensor-record bytes.
The repo documents an emulated allocator test and supplies no ZV-E1 recording
from this revision. Its restore path can leave the buffer capacity elevated
until a cold boot when a movie buffer is open.

For the FS5, the useful comparison is the dependency between the acquisition
buffer, image format, and recording configuration. Sony's stock FS5 firmware
sends video to a separate Beaune codec with its own AVC profile setup. Ordinary
FS5 USB mass storage exposes clip files. The ZV-E1 kit uses a different
service interface and body-specific helpers. FS5 internal recording trace

## What transfers to the FS5

1. Preserve and hash the official update and all live-camera captures.
2. Build a complete offline inventory before touching hardware.
3. Distinguish a retained backup setting from a product gate and from a
   multi-subsystem RAM patch.
4. For any future experiment, require exact firmware identity, expected bytes
   at every site, read-back after each write, an automatic undo path, and a
   cold-boot recovery test.
5. Keep device backups private; they may contain serial and license material.
6. For raw ORIL images, retain canonical file offsets, record the runtime base
   separately, seed analysis from known vectors, and verify claims with direct
   xrefs or matched instruction ranges rather than automatic function counts.

## What does not transfer

- The A7 IV/A7S III references use an ARM64 `appFw.so` application and body-specific
  service helpers. The FS5 v4.03 Linux/userland objects are 32-bit ARM and its
  main application is split across `libObj.so`, `libmpr.so`, `libdiablo.so`,
  `av-cam.bin`, the Beaune codec image, and a Furud FPGA bitstream.
- A7 IV/A7S III function addresses, byte sequences, sensor modes, encoder
  records, and uploaded `libJit.so` binaries must not be used on the FS5.
- “String present” is weak evidence. All reviewed Sony builds contain large
  amounts of shared cross-product UI and implementation code.

## A7 III follow-up, November 26, 2026

[ArcaneLantern/a7iii-open-gate-test](https://github.com/ArcaneLantern/a7iii-open-gate-test)
was reviewed at `02693bba7b1c9cfb3805f3aed2a8ecee112f8ea6`. Its helper targets
32-bit ARM, making it a relevant older software-family comparison. Its Kit 1
uses authenticated service-file reads with mount/unmount operations. Kit 2,
including `dump`, uploads and executes a model-specific library and creates
and deletes files. Neither is a verified FS5 implementation or a continuation
of the FS5 updater-preparation session.

The extracted FS5 v4.03 `DeviceInfo.xml` exactly matches the A7 III kit's
517-byte known-answer file. That precheck cannot establish model/version.
Kit 1 subsequently compares several required files; Kit 2 uploads its helper
after the XML precheck. Its native patch guards run after loading, and the dump
includes fixed A7 III physical-memory reads. Do not infer that an unchanged
kit will safely refuse the wrong camera. The FS5 remains on its queried 4.03;
the synthetic 4.04 GUARD candidate did not install another firmware version.

The detailed applicability review
records the pinned source, actual local hash comparison, claimed versus
observed results, and the automatic review block that prevented new FS5 native
Jiritsu command tracing. No repository code or camera command was executed
during this follow-up.

## FX6 debug-dump follow-up, November 26, 2026

The supplied FX6 runner matches
[ArcaneLantern/fx6-open-gate-test](https://github.com/ArcaneLantern/fx6-open-gate-test)
at `6259cd107eaf7817c3550ef656e48bcc2a24b031`. The user identified the debug dump
as the immediate priority. This workflow uploads and executes an AArch64
helper, writes a result and attempts cleanup; it is not a generic stock USB
RAM-read operation. The FX6 binaries cannot be reused as FS5 ARM32 binaries.
Process, main physical and coprocessor address spaces require separate maps.
The shared control XML also matches the FS5 v4.03 file exactly, so that check
alone cannot establish target identity.

The debug-dump compatibility review
preserves the source comparisons, helper-header evidence, effects and remaining
access requirements. No FX6 kit code or camera command was executed, and no FS5
debug dump was obtained. This review did not retry previously blocked FS5 native
payload or service-command tracing work.
