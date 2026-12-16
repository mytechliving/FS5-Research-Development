SONY PXW-FS5 v4.03 av-cam.bin - OFFLINE DECOMPILATION

Input and format
---------------
Input: FS5_Extracted_Firmware/FS5_Firmware_Analysis/main_boot/av-cam.bin
Size: 12,014,616 bytes (0xB75418).
SHA-256: 50b9fe88e23f0622517e94f27b1a5bfb1aa83f470f47ba16f85ee97f2ac33b5f
This is byte-identical to the copy extracted from the stock v4.03 update.
The original input was preserved. No firmware was executed and no camera or USB
interface was accessed during this analysis.

The file is already a raw ORIL image with directly decodable ARM/Thumb code.
No additional outer decompression is required. This does not exclude compressed
assets inside the image. It is not an ELF executable with a native section table
and a complete symbol/type database.

The header stubs independently corroborate image base 0x43541000. For file-backed
addresses, image VA = 0x43541000 + file offset; end-exclusive is 0x440B6418.
These are linked image coordinates, not independently verified physical RAM
addresses. Unmapped metadata pointers were not converted into invented sections.

Files to read
-------------
crosscheck/selected-recording-functions.c
    Start here: four reviewed recording-related routines, with a separate
    SELECTED_FUNCTION_REVIEW.txt describing what was checked and what is inferred.
exports/av-cam-v403.decompiled-complete.c
    Final address-sorted C-like pseudocode, including the successful isolated retry.
exports/complete-index.csv
    File offset, image VA, name, body size, result and direct line in that file.
exports/decompiled/av_cam_*.c
    The original decompiler output split into 1 MiB file-offset groups.
exports/disassembly.txt
    Inferred instructions with file offset, image address and exact source bytes.
exports/functions.csv
    Inferred function boundaries, instruction mode and prototype.
exports/references.csv
    Instruction-origin references only; not a complete data-pointer inventory.
exports/raw-ascii-strings.csv
    Raw printable ASCII runs, minimum eight bytes. Some are accidental byte runs.
exports/recording-string-candidates.csv
    Keyword-filtered navigation aids, not proof of functionality.
exports/complete-summary.json, validation.json, completion-hashes.json
    Final outcome, independent export consistency checks and final artifact hashes.
    summary.json and artifact-hashes.json preserve the original bulk-pass results.
exports/bookmarks.csv, logs/
    Analyzer diagnostics, including unresolved cases. Earlier log warnings can
    refer to mode interpretations subsequently corrected in the project.
project/FS5_V403_AVCAM_VERIFIED.gpr
    Reusable Ghidra project. Open-Project.cmd launches it with the portable JDK.

Useful recording-related entry candidates
----------------------------------------
File offset   Image VA     Analyst annotation from diagnostic-string references
0x000CE4AC    0x4360F4AC  ExCodecEnc::ActivateEncode
0x000D453C    0x4361553C  McVioCtrlEnc::ExecuteTrans
0x000DF090    0x43620090  McPinMain::SetYcData
0x000E2304    0x43623304  McSyncSetMode::SetHardWareInfo

These names are explicit analyst annotations, not recovered original symbols.
Fresh v4.03 prologues, references and supporting evidence are in crosscheck/.
The references do not prove that the camera can internally encode UHD at 10 bits.

Analysis method and limits
--------------------------
Ghidra 12.2, generic ARM/Thumb v7 little endian, default compiler model. The flat
file is imported at the corroborated image base. Original section permissions,
ABI variations, dynamic relocation and uninitialized memory layout are not
fully recovered. No guessed BSS or physical memory mapping was added.

The initial ARM branch, nine header pointers, known ARM entry wrappers and five
Thumb call destinations were checked independently with Capstone. Header words
and metadata are data rather than function seeds. Verified interworking stubs
and one additional Thumb function receive explicit mode corrections. See
format/ and crosscheck/ for exact byte evidence and boundaries.

Prior Rizin CSVs were not bulk-imported: their candidate functions include header
data and printable strings. Their reported caller column also does not represent
the containing caller. See crosscheck/EXPORT_QUALITY_REVIEW.txt.

The C output is inferred pseudocode, not original source and not a buildable
firmware tree. Compiler optimization, unknown types, indirect calls and mixed
code/data can cause incorrect signatures, boundaries or control flow. A completed
decompilation is not proof that its reconstruction is correct. Unrecognized
ranges are not silently presented as fully recovered code. Remaining warnings
and failed routines must be inspected before using their conclusions.

Reproduction
------------
Run-Analysis.ps1 repeats the offline import and export into a NEW directory, then
checks the result against the pinned source image. It refuses an existing output
directory. It does not communicate with a device. The current source/tools paths
are resolved relative to this research checkout.

Official tool downloads and checksums are recorded under tooling/. Sources:
https://github.com/NationalSecurityAgency/ghidra/releases/tag/Ghidra_12.2_build
https://ghidra.re/ghidra_docs/api/ghidra/app/decompiler/DecompInterface.html
Portable Ghidra/JDK are under fs5-research/tools; global PATH/JAVA_HOME were not
changed. The GUI launcher is supplied for manual use and was not opened here.

Run outcome
-----------
Automatic analysis completed successfully in approximately 930 seconds, without
reaching its timeout. Bulk decompilation took 190 seconds.

All 52,123 candidate functions now have pseudocode. The bulk pass completed
52,122; one routine at file offset 0x002AF368 reached its 45-second timeout.
The separate retry succeeded in 46 seconds with a 180-second limit, without
WARNING comments. Its output is incorporated in the final complete file/index.
The final index positions were independently checked for all 52,123 candidates.

246 function blocks contain WARNING comments. These counts describe tool
outcomes, not verified original functions. The bulk-pass C/index, original
failure record, retry output and logs are retained for provenance.

The independent validation passed for all 2,172,423 exported instructions:
5,644,642 instruction bytes match their source offsets exactly. All 52,123 index
entries and their C block positions were checked, along with the initial modes,
eleven interworking stubs and protected header/literal/string data ranges.
Byte agreement establishes export consistency, not semantic correctness of all
candidate functions or completeness of code recovery.

There are 920,499 instruction-origin references, 30,135 raw ASCII runs of at
least eight bytes, and 900 recording-keyword string candidates. The combined
bulk pseudocode file is 44,478,933 bytes; the assembly listing is 124,530,751 bytes.
The input SHA-256 remains unchanged. The saved Ghidra project completed its
post-analysis and save successfully.

All four curated recording functions produced complete C blocks without
decompiler error messages or WARNING comments. Their verified byte-level
comparisons and residual type/boundary uncertainties are documented separately.

The initial abandoned import FS5_V403_AVCAM is diagnostic residue from an early
context-setup error; use FS5_V403_AVCAM_VERIFIED.gpr via Open-Project.cmd.

The complete-file integration is reproducible with scripts/integrate_retry.py
after a matching bulk export and successful FS5Retry.java output. The integrated
outputs are created exclusively and the original bulk artifacts are preserved.
