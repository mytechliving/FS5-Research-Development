# FS5 4K/2K Super Slow implementation trace

## Result

The v4.02 firmware contains the 4K/2K Super Slow modes that Sony documents
for external SDI RAW capture with the CBKZ-FS5RIF option. Static tracing
found these parts of the implementation.

1. compiled UXC resources and user-facing labels;
2. `libObj.so` view selection and construction paths;
3. an `Is2KrawSsmHFR` predicate that reads image-frame-rate and RAW-output
   state; and
4. referenced 2K/4K Super Slow code and diagnostics inside `av-cam.bin`.

Sony lists a 100/120 fps 4K burst and 2K capture up to 200/240 fps on
supported external recorders. The trace has yet to establish any internal
4K/2K Super Slow recording format. [Sony manual, pp. 70–72](https://pro.sony/support/res/manuals/4581/45c09361d5346b078e5d8e7a34719757/45818491M.pdf),
[Sony RAW option](https://pro.sony/ue_US/pdf/products/software-licences-and-updates/cbkz-fs5rif)

v4.02 is the primary target because it is the version confirmed on the
connected camera. v4.03 is used as a control. The relevant routes and local
instruction shapes are the same in both releases.

## Evidence ladder

| Layer | Static evidence | What it proves | What it does not prove |
| --- | --- | --- | --- |
| Labels/resources | `2K SUPER SLOW`, `4K SUPER SLOW`, `4K/2K SUPER SLOW`; dedicated UXC resources | Sony shipped presentation data for the modes | The FS5 exposes the menus |
| Application routes | `view/2KSUPERSLOW_REC`, `view/4KSUPERSLOW_REC`, format/frame-rate/timing routes, and constructors in `libObj.so` | Executable application code can construct and select the views | The FS5 product path selects them |
| Mode predicate | `Is2KrawSsmHFR` reads three parameter values and classifies a 2K RAW HFR state | This is a concrete state test, not a free-floating label | The predicate is true on an FS5 or is sufficient by itself |
| Image-processing code | Referenced 2K/4K Super Slow diagnostics and mode branches in `av-cam.bin` | The shared processing image includes real Super Slow logic | The FS5 sensor/recorder supports the required mode |
| Product support | Sony documents the 4K/2K menus and SDI RAW output | The licensed external capture path is supported | Internal capture and its hardware limits |

## Application routes in `libObj.so`

The application library contains these explicit route names:

```text
view/4KSSM_OUTPUT_FORMAT_60
view/4KSSM_OUTPUT_FORMAT_50
view/4KSSM_REC_TIMING
view/2KSSM_OUTPUT_FORMAT_60
view/2KSSM_OUTPUT_FORMAT_50
view/4KSSM_FRAMERATE_60
view/4KSSM_FRAMERATE_50
view/2KSSM_FRAMERATE_60
view/2KSSM_FRAMERATE_50
view/SUPERSLOW_REC
view/4KSUPERSLOW_REC
view/2KSUPERSLOW_REC
```

Counting only references that resolve to the beginning of each route string
(and excluding references into compiler-merged suffixes) produces the same
result in v4.02 and v4.03:

| Route | Exact references | Distinct `.ARM.exidx` function ranges |
| --- | ---: | ---: |
| `view/4KSUPERSLOW_REC` | 45 | 43 |
| `view/2KSUPERSLOW_REC` | 44 | 43 |

Machine-readable counts: `analysis/superslow-route-xref-counts-v402-v403.json`.
These replace counts from a scan that aligned the PC for the Thumb register
`ADD` as well as for the literal `LDR`. The `ADD` reads the instruction
address plus four. [Armv7-A/R architecture reference](https://documentation-service.arm.com/static/5f8dc043f86e16515cdbbc92)

Concrete v4.02 paths, with their v4.03 controls, include:

| Purpose | v4.02 range | v4.03 range | Comparison |
| --- | --- | --- | --- |
| Movie-record view router selects among `2KSUPERSLOW_REC`, `4KSUPERSLOW_REC`, `SQ_REC_HFR`, and `SQ_REC` | `0x7597c4..0x7598ea` | `0x75979c..0x7598c2` | 133 instructions; identical normalized operands |
| S&Q path routes to `4KSUPERSLOW_REC` | `0x777d74..0x777e02` | `0x777d54..0x777de2` | 62 instructions; identical normalized operands |
| HFR-view construction instantiates `view/2KSUPERSLOW_REC` and `model/MOVIE_REC_UNBUF_SHS` | `0x77a984..0x77abdc` | `0x77a964..0x77abbc` | 210 instructions; identical normalized operands |
| Super Slow router selects S&Q or 2K Super Slow | `0x7a61fc..0x7a62cc` | `0x7a61dc..0x7a62ac` | 93 instructions; identical normalized operands |

The supporting reports are:

- `analysis/view-movrec-route-v402-v403.json`
- `analysis/view-sqrec-4k-route-v402-v403.json`
- `analysis/view-sqrec-hfr-constructor-v402-v403.json`
- `analysis/view-superslow-router-v402-v403.json`

## `Is2KrawSsmHFR` state predicate

The predicate occupies `0xbb5c60..0xbb5d84` in v4.02 and
`0xcbdd2c..0xcbde50` in v4.03. Both ranges contain 96 instructions and have
identical normalized operand sequences.

Adjacent diagnostic names associate its three parameter reads with:

| Parameter ID | Diagnostic name | Observed condition |
| --- | --- | --- |
| `0x9503` | `EE_TYPE` | must equal `3` |
| `0x98aa` | `CCM_IMAGE_FRAME_RATE` | must equal `0x3b3` or `0x3b4` |
| `0x99d7` | `RAW_OUTPUT_MODE` | compared with `0x4c4` |

The frame-rate constants are adjacent to 120p/240p diagnostics, so that
interpretation is likely but is not yet an authoritative enum decode. If the
first two tests pass, the third value selects result class `0x13b7` when it
equals `0x4c4` and `0x13b8` otherwise. Failed preconditions select `0x13b9`.
Nearby text suggests these are RAW-output-off/on classifications, but that
mapping remains an inference.

This predicate is important because it joins RAW-output state to a 2K Super
Slow HFR decision. It is not evidence that changing any one stored property
would safely enable the mode.

Machine-readable comparison: `analysis/is2krawssmhfr-v402-v403.json`.

## Image-processing implementation in `av-cam.bin`

The ORIL image contains referenced diagnostics rather than isolated UI text:

```text
2KSuperSlowMotion error: IMAGE_FRAME_RATE=%d (enum)
4KSuperSlowMotion[Buffering] ...
4KSuperSlowMotion[Transfer] ...
SuperSlowMotion...
Sequence_SuperSlowMotion.cpp
Sequence_SuperSlowMotionSplit.cpp
```

Direct Thumb PC-relative references include:

| Anchor | v4.02 | v4.03 |
| --- | --- | --- |
| `4KSuperSlowMotion[Buffering]` | string `0x7c61de`; code `0x3174e0/0x3174e2` | string `0x7c635e`; code `0x31763c/0x31763e` |
| `Sequence_SuperSlowMotion.cpp` | string `0x7c7f13`; code `0x325d04/0x325d08` | string `0x7c8093`; code `0x325e60/0x325e64` |

The local v4.02 mode-selection range `0x3174d0..0x317530` is byte-for-byte
identical to v4.03 `0x31762c..0x31768c` (96 bytes; SHA-256
`BEFA1886E8897A182F72F6105E86852D053B1112971B50830177823DA369CE97`).
It branches on the mode value at structure offset `0x21c`. The table maps
values 1–4 respectively to constants `0x26`, `0x25`, `0x2b`, and `0x2c`.
The branch-table fallback uses the `SuperSlowMotion[Buffering]` suffix
at `0x7c61e0` and selects `0x26`. The meaning of the four input values
still needs an enum or caller-side decode.

A second sequence-local range, v4.02 `0x325ce0..0x325d68` versus v4.03
`0x325e3c..0x325ec4`, has identical mnemonic and normalized-operand shapes.
See:

- `analysis/avcam-4k2k-superslow-local-v402-v403.json`
- `analysis/avcam-sequence-superslow-local-v402-v403.json`

## Resource and release controls

The relevant UXC resources are byte-identical between v4.02 and v4.03:

| Resource | Bytes | SHA-256 |
| --- | ---: | --- |
| `viewSuperslowRec.uxc` | 3,728 | `A67140FE1FCA54013E1016BAF6B534E055117B99C67FA23F42268DCDC091F02C` |
| `viewSqRec_HFR.uxc` | 1,168 | `A1BCC1FB99AA02DAFA56E79AD1DAEBE2B1194A90C1C27FAA7DBF6DB994A45F29` |
| `viewRawOutputFormat.uxc` | 276 | `364D26A9825E41DD43968950CA4CEC801D14C03ABB9CE89246F4F82E80047497` |

Rizin's seeded recursive analysis found 48,782 automatic functions in the
v4.02 ORIL project and 51,129 in v4.03. That difference is analysis instability
caused by shifted data/code boundaries and recursive discovery; it is **not**
evidence that v4.03 added 2,347 functions. Claims here rely on direct string
references and matched local instruction ranges instead.

The FS5 ORIL projects use canonical file offsets and runtime base
`0x43541000`. CSV exports are under
`analysis/retool/exports/fs5_avcam_v402` and
`analysis/retool/exports/fs5_avcam_v403`.

## Open code questions

The structure at offset `0x21c` and the source of its four mode values
remain unnamed. For the separate question of internal capture, the unresolved
link is from the FS5 recording profile to the compressed encoder and its
writer. See the v4.02 recording and output scan.
