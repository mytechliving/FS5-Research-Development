# Stock FS5 internal XAVC-L input buffer extents

The v4.03 camera retained a 2,073,600-byte DMM extent for a 1920×1080 YC buffer and an 8,294,400-byte extent for a 3840×2160 YC buffer. Both physical addresses occur in the recorder's YC descriptor ring. The captured images were taken after Stop.

| Capture under `Sony-PMCA-RE-master` | Unit | Physical address | Bytes in first extent |
| --- | --- | --- | ---: |
| `fs5-hd-2398-50m-after-rec.bin` | `0x295` | `0xa6dfa400` | 2,073,600 |
| `fs5-qfhd-2398-100m-SDCard-after-rec.bin` | `0x2d9` | `0x90000000` | 8,294,400 |

In both files, ARM VA `0x43f589d4` holds vtable `0x440521b8`. Its RTTI names `Camera::Sync::ImageParam_Sync`. Constructor `0x43856d88` initializes its first 40-byte memory handle at object offset `0x1c`. Native `MemoryHandle::AllocNew` at `0x43928c24` and `MemoryHandle::AllocShare` at `0x43928d00` place the extent count at handle offset 2 and copy each returned segment into an eight-byte address/size pair starting at offset 8. Both retained handles report one extent. The handle initialization routine sets the handle ID to `0xffff` and clears the extent fields. IDs in these snapshots are `0xb126` and `0x25d1`.

The third capture, `fs5-qfhd-2398-100m-after-rec.bin`, has records at file offsets `0x03306184`, `0x033061d4` and `0x033061fc` containing the YC addresses `0x8d000000`, `0x8dfd2000` and `0x8e7bb000`, each immediately followed by `0x007e9000`. The QFHD SD-card capture contains the same record layout for three YC addresses at `0x03301184`, `0x033011ac` and `0x033011d4`.

### Verify the extents from PowerShell at the workspace root

```powershell
@'
from pathlib import Path
import struct

for capture in ("fs5-hd-2398-50m-after-rec.bin", "fs5-qfhd-2398-100m-SDCard-after-rec.bin"):
    with (Path("Sony-PMCA-RE-master") / capture).open("rb") as source:
        source.seek(0x3f589d4)
        assert struct.unpack("<I", source.read(4))[0] == 0x440521b8
        source.seek(0x3f589f0)
        handle, count, flag, unit, address, size = struct.unpack("<HBBIII", source.read(16))
        print(capture, hex(handle), count, hex(unit), hex(address), size)
'@ | python -B -
```

### Compressed source evidence

The v4.03 SSYC reader at `0x43afec9a` traverses the entry directory using `0x43afec70`. The stock VDF path at `0x436bae00` requests entry type 0 and passes its payload to `VDF::set_vph_dcd_info` at `0x436b96a0`. Offline execution of both the reader and the DCD setter against all eight matching saved headers returned the type-0 payload at header offset `0x40` and DCD enable value 1 from payload offset `0x2f`. This identifies how Sony's VDF consumer interprets the field.

In each of the two retained HD surfaces, 32,398 of 32,400 aligned 64-byte blocks have bytes `fc ff` at offsets 6 and 7. Counts for the six QFHD surfaces range from 129,440 to 129,541 of 129,600 blocks per surface. These are measurements across the entire reported span. The compressed input's luminance/chroma precision and block coding remain unresolved. A 4096×2160 packed YUYV frame needs 17,694,720 bytes. It exceeds the stock QFHD extent by 9,400,320 bytes.

The stock files used for this comparison and their SHA-256 values appear in the physical capture inventory. Individual YC descriptors and addresses are listed in the retained pipeline state.
