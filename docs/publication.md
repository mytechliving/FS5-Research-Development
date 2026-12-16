# Publication notes

This public tree was built using an explicit source allowlist and fresh Git history. The private research workspace includes artifacts whose contents are unsuitable for redistribution. The publication inventory was kept privately because filenames and identifying metadata can themselves be sensitive.

| Public | Kept private |
| --- | --- |
| Authored research summaries, small original analysis tools, synthetic parser test code, and publication checks | All Sony-supplied firmware, update payloads, unpacked images, vendor binaries and manuals. |
| Public tool and documentation links | Camera flash and RAM backups, media, device-specific settings, raw observations and logs, generated decompilation, VM and emulator state, third-party checkouts, and experimental flasher/patch packages. |
| QEMU overlay, patches, host tools, test source and emulator findings | Local builds, writable NAND and SD images, guest logs, generated files, and private experiment fixtures. |

The tools operate on user-supplied data. Keep locally generated reports, clips, firmware and emulator state outside the Git index. The public-tree checker rejects unexpected indexed paths and checks the contents of allowed files for common secrets and identifying strings. Human review remains necessary for substantive additions.

The QEMU overlay and marked source retain their existing GPL notices. Third-party projects remain governed by their own terms. The maintainer has not selected an umbrella license for the remaining original materials.
