# FS5 recording frame handoff on v4.03

The earliest confirmed failure in the internal QFHD trials is **Beaune rejecting the recording sequence at setup**. The ARM sends two commands. The first initializes Beaune in QFHD mode `0x24`. The second requests the AVC profile, depth and chroma. In that mode Beaune accepts 8-bit 4:2:0 under profiles 100, 110 and 122. Requesting either 10-bit or 4:2:2 triggers a value error before Beaune forwards the sequence for encoding. The physical ARM recorder registered that error when the profile-110 10-bit recording started. Physical mailbox timeline · Native Beaune validation · ARM recorder state and replay

### Recording controls and failures

All tests used internal XAVC at 24000/1001 fps. QFHD was 3840×2160 at 100 Mb/s. Stock HD was 1920×1080 at 50 Mb/s. The detail column gives the native checker result. The last column identifies which results were independently recovered from the camera.

| Recording | AVC profile | Samples requested | Native detail | Physical evidence |
| --- | ---: | --- | --- | --- |
| QFHD | 100 | 8-bit 4:2:0 | Accepted | Stock recording completed |
| QFHD | 110 | 8-bit 4:2:0 | Accepted | Clip0103 decoded, 192 frames |
| QFHD | 122 | 8-bit 4:2:0 | Accepted | Clip0102 decoded, 168 frames |
| QFHD | 110 | 10-bit 4:2:0 | `0x10` | Freeze. Beaune reply and ARM error both recovered |
| QFHD | 122 | 8-bit 4:2:2 | `0x20` | Freeze. Beaune reply and ARM error both recovered |
| QFHD | 122 | 10-bit 4:2:0 | `0x10` | Freeze. ARM reason recovered. The Beaune detail is from replay |
| QFHD | 122 | 10-bit 4:2:2 | `0x30` | Freeze. Beaune reply and ARM error both recovered |
| HD | 122 | 10-bit 4:2:2 | Accepted | Clip0104 decoded, 144 frames |

The QFHD profile-110 control decodes as `yuv420p`, AVC level 5.1. Stock HD decodes as `yuv422p10le`, level 4.1. The sequence validator reproduced all eight results from the paired initialization and sequence packets saved on the physical camera. Clip0102 validation · Clip0103 validation · Clip0104 validation

### From the ARM preset to the Beaune error

1. In `av-cam.bin`, `0x4360D280` and `0x4360D2C4` use the same row selector at `0x4360CFB4`. The first copies a 56-byte initialization template from `0x43BE6918`. The second reads a separate 64-byte AVC sequence template at `0x43BE7AD0`. Replaying the first builder with eight saved encoder states reproduced the transmitted mode and dimensions in every case. Other initialization fields are filled later. The QFHD trials sent row 41’s mode `0x24` and the HD control sent row 32’s mode `0x30`. Editing the sequence template left the QFHD initialization mode in place. ARM replay and table inventory
2. Beaune receives the initialization as wire command `0x00` and the sequence as `0x11`. Its dispatcher maps `0x11` to internal index 10. Under mode `0x24`, the validator at `0x80038550` checks wire byte `0x3F` at `0x80038A68` for depth and byte `0x3E` at `0x80038A94` for chroma. Nonzero requests set detail bits `0x10` and `0x20`, respectively. The native checker returns 5. Its wrapper emits result `0x05`, reason `0x15`, the detail mask, and the first 48 bytes of the rejected sequence. The two selector bytes fall outside the echo and were checked in the original 64-byte request. Native MIPS replay
3. The physical profile-110 depth run acquired a new error packet in the first start snapshot. Its slot retained an older timestamp, so the precise reply time is unknown. In separate QFHD trials, the 4:2:2-only and combined errors had fresh timestamps 141 and 552 Beaune counter ticks after their respective sequence packets. Replaying the error builder reproduced the reason, detail and echoed bytes for all three. In the chroma-only case the camera’s result contained a timebase of one and the replay used zero. Physical counter and packet comparisons
4. The ARM independently confirms receipt. The result dispatcher calls `0x43AA1C40` for result `0x05`. Its error table names reason `0x15` **ResCom Value** and assigns diagnostic `0xE00A`. The physical profile-110 depth trial went from no error before Record to reason `0x15`, count one, in its first start snapshot. That state persisted across four snapshots. Both working controls retained a count of zero. Replaying the captured result on the stock ARM dispatcher produced the same error owner, reason and count, and reached the firmware call that posts event 2 with payload word 7. ARM result replay

### What the frame addresses establish

On the ARM side, the recorder selects a queued image descriptor using its SSYC timing metadata. It accepts the requested frame key or the preceding key and marks the selected descriptor in use. One branch can reuse a cached surface address. In a replay of three post-Stop RAM captures, a fresh selection emitted a VIO frame packet. An unavailable descriptor or unmatched key emitted none with reuse disabled. The queue was empty after Stop, so each replay linked one retained descriptor in private emulator memory. Native ARM frame selection and driver results

The driver caches the two transfer addresses before it checks its handle. With a matching active handle, the stock HD layout started one simulated AIF channel. QFHD started two, with the second address 1,920 bytes beyond the first. With a disabled or mismatched handle it wrote neither start register, even though both cached addresses were populated. The physical traces establish the sequence rejection. They cannot establish that a fresh frame was transferred during the freeze or what sample precision Beaune would receive on another route. Replay script · Captured input layouts

### Remaining question for QFHD and DCI

Scanning the 81 initialization slots between the two ARM tables found twelve 3840×2160 templates, all in modes `0x22` or `0x24`. Both modes have the same depth and chroma checks. None of those slots specifies a 4096-wide input. Another ARM routine at `0x4360E97C` can adjust the mode after template selection. The open question is whether any internal recorder branch coordinates an alternative initialization with a UHD or DCI source surface, matching channel configuration, and the requested sample packing. These traces establish the limit of the tested recording route. The silicon’s maximum capability remains open. Template inventory · Earlier internal-width routing replay

### Offline reproduction

Run these commands from the workspace root. The probes read the archived firmware and camera captures and print JSON. The camera can stay disconnected.

```powershell
.\fs5-research\.venv-review\Scripts\python.exe -B .\fs5-research\scripts\fs5_frame_handoff_timeline.py
.\fs5-research\.venv-review\Scripts\python.exe -B .\fs5-research\scripts\fs5_beaune_sequence_check.py
.\fs5-research\.venv-review\Scripts\python.exe -B .\fs5-research\scripts\fs5_arm_record_result.py
.\fs5-research\.venv-review\Scripts\python.exe -B .\fs5-research\scripts\fs5_arm_vio_handoff.py
```
