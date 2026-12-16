# Recording pipeline findings

The original analysis focused on Sony PXW-FS5 v4.03. Shared-library addresses below are image-relative. AV-CAM addresses are firmware virtual addresses. These coordinates describe the reviewed build and should be rechecked before comparing a different version.

```mermaid
flowchart LR
  A[START/STOP and movie-record model] --> B[Media admission]
  B --> C[libObj and libmpr recorder]
  C --> D[AV-CAM open and start]
  E[Sensor and DFE] --> F[YC surfaces and VIO/AIF]
  F --> G[Beaune encoder]
  D --> G
  G --> H[Encoded access units]
  H --> I[MXF writer and SD]
```

| Boundary | Finding | Evidence |
| --- | --- | --- |
| Application entry | Stock QFHD reached `libObj+0xACA6B8` and `libmpr+0x8264D8` after virtual media admission. | QEMU trace of original firmware. |
| Media ready | Feature `0x20D` intersects an active middleware factor mask with a table row. A stock 60 Mb/s QFHD trial passed this check with the virtual card advertising Class 10. A separate UHS test failed card initialization. | Instruction review and controlled QEMU comparison. |
| AVSC setup | At `0x43636892`, `LDRH` reads the command at message offset 2. The table branch at `0x4363689C` dispatches command 0 to the setup path. Command 1 has a separate start handler at `0x4363652C`. | Original AV-CAM instructions and a runtime command-0 observation. |
| AVC presets | The stock table at `0x43BE7AD0` contains 64-byte rows. Bytes 8–11 encode macroblock dimensions, level and profile. HD row 30 and QFHD row 39 differ in geometry, level and profile. | Static table decode and isolated preset-selector replay. |
| Frame transfer | `0x43620374` receives YC frame messages and the VIO path at `0x4361553C` consumes descriptor data. | Instruction review. Native UHD sample packing and source precision remain open. |
| Encoder output | The encoded-write notification path at `0x4360FE24` reads an access-unit index, subtype and write pointer. | Instruction review. An advancing pointer tied to a real QFHD picture remains to be validated. |

The CXD90009/DFE investigation identified separate front-end firmware artifacts and candidate paths that merit correlation with source-buffer ownership. Their role in preserving UHD precision has not been established. Beaune sequence-header generation establishes which settings can be signaled. Encoder input precision and encoded picture output each require separate observations.

The buffer-capacity hypothesis remains open. A capacity or layout failure must be tied to the exact allocation, ownership and completion boundary. The media admission result identifies an earlier independent blocker in the emulator.
