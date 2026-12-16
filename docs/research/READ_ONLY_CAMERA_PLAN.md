# First physical-camera contact: read-only plan

The FS5 is not explicitly listed in the published OpenMemories compatibility
table. Its stock updater USB ID (`054c:03e2`) is recognized by Sony-PMCA-RE,
and its update can generate the older unsigned updater-shell format, so access
is plausible—but not yet verified on this model. Treat first contact as an
instrumented compatibility test, not as a tweak session.

## Current status

Stage 2 is complete. The camera menu and a read-only normal-mode query both
report v4.02. Windows sees Sony mass storage at `054c:0a75`, matching the
offline v4.02 package, and reports the attached disk read-only. The user
reports `CBKZ-SLMP`, `CBKZ-FS5RIF`, and `CBKZ-FS5HFR` installed. No camera
write, USB-mode change, updater payload, or license operation was performed.

The follow-up Windows scan found the reconnected camera in mass-storage
mode. Windows reported `No Media` and 0 bytes. The sanitized observations
are in `analysis/camera-preflight-2026-11-23.json`.

## Stage 1: record the camera state without USB tools (partially complete)

Capture photographs or notes for:

1. camera model and firmware version (`4.02` confirmed)
2. NTSC/PAL mode and region
3. `SYSTEM > OPTION` installation status
4. operation hours
5. every connected accessory and lens

Use the AC adapter and a charged battery. Remove recording media or write-
protect it if convenient. Do not begin during a paid shoot or when the camera
cannot be left powered down for recovery.

## Stage 2: normal-mode USB identification only (complete)

The first software request should be Sony-PMCA-RE's `info` operation while the
camera is in its normal Mass Storage USB mode. Source review shows that this
path reads model, product code, serial, lens information, and firmware version;
it does not invoke the backup-write or firmware-write commands.

Do not publish the raw log: it contains the serial number. Save it privately,
redact the serial in any shared copy, and hash the original.

The generic interface did not return a model or nonzero product code, but it
did return v4.02, and the USB ID matches the offline package. No inference was
made from a guessed neighboring model.

## Stage 3: decide whether a temporary updater shell is justified

An updater shell is not a pure no-write operation: Sony-PMCA-RE sends a custom
temporary updater payload and boots it from the updater path. Upstream states
that this leaves the installed camera firmware untouched, but FS5 support has
not been demonstrated. It should happen only after Stage 2 logs match the
v4.02 package and after the generated payload and a strict read-only transport
guard are inspected and hash-pinned. This stage is currently paused.

If approved later, the first shell session may use only:

- `info`
- individual `bk r <ID>` property reads
- `pull <REMOTE> <LOCAL>` for known ordinary files
- a clean `exit`

The initial allowlist should include the known regional identity property
`0x01070c11` and ordinary model/version properties. Reading full backup data is
preferable once the transport is verified, but the existing shell UI does not
expose that operation directly; use a reviewed, one-purpose read-only wrapper.

## Forbidden during discovery

Do not run any of the following:

- `bk w`, `bk patch`, `bk s`, `bk lock`, or `bk unlock`
- `tweak`
- `push`
- an interactive Linux shell
- firmware update/repack/flash commands
- `dd` with an output device, filesystem repair, mount-write, or erase tools
- option/license install, uninstall, reset, or key operations
- arbitrary memory writes or a helper copied from another camera

Service mode also changes USB state and may require a driver. It is not the
first probe. If it becomes necessary, build a transport guard like the current
ArcaneLantern kits: an explicit command allowlist that rejects every write,
firmware-update, file-upload, and memory-write request before it reaches USB.

## Success criteria

The first session is complete when it has:

1. identified the camera and v4.02 package consistently
2. recorded the exact normal and updater USB IDs
3. read one or more benign BK4 properties without any write/sync command
4. exited cleanly and cold-booted back to normal operation
5. confirmed normal recording, playback, menu state, and option state

Only after those checks should a full private backup or runtime file inventory
be attempted. Feature-changing experiments belong to a later phase and require
their own rollback and byte-guard design.
