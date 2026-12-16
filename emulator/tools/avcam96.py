# SPDX-License-Identifier: GPL-2.0-or-later
"""Build a transient FS5 v4.03 QFHD mode 0x96 image for the emulator."""

import argparse
import hashlib
from pathlib import Path


IMAGE_BASE = 0x43541000
STOCK_SHA256 = "50b9fe88e23f0622517e94f27b1a5bfb1aa83f470f47ba16f85ee97f2ac33b5f"
CANDIDATE_SHA256 = "54b284cfea485d53388415dcc52533bac87125914449819430d72dda93e42c5a"

# ActiveComplete recognizes the single additional Beaune mode and uses the
# stock normal activation path. Its unknown-mode error remains reachable.
# CBZ plus a branch collapses the stock 0/1 leaf, freeing the two Thumb
# instructions for CMP #0x96 / BEQ. Redirect the high-mode miss to that test.
DISPATCH_EDITS = (
    (0x43610C72, "002b48d0012b28e0", "8bb133e0962b46d0"),
    (0x43610CDA, "31d1", "ccd1"),
)

# The QFHD 24p trial uses layout 7, mode 0x96, and profile_idc 110.
# The stock surface depth and chroma fields stay at 8-bit 4:2:0.
PRESET_EDITS = (
    (0x43BE7218, "05060324", "05070396"),
    (0x43BE8518, "86ef3364", "86ef336e"),
)


def corrected_image(stock_bytes: bytes) -> bytes:
    """Return the complete test image derived from the exact stock firmware."""
    digest = hashlib.sha256(stock_bytes).hexdigest()
    if digest != STOCK_SHA256:
        raise ValueError(f"Expected stock FS5 v4.03 av-cam.bin, got SHA-256 {digest}")

    image = bytearray(stock_bytes)
    for address, original, replacement in DISPATCH_EDITS + PRESET_EDITS:
        offset = address - IMAGE_BASE
        before = bytes.fromhex(original)
        after = bytes.fromhex(replacement)
        if len(before) != len(after) or image[offset:offset + len(before)] != before:
            raise ValueError(f"Unexpected FS5 instruction or preset at 0x{address:08x}")
        image[offset:offset + len(before)] = after

    if hashlib.sha256(image).hexdigest() != CANDIDATE_SHA256:
        raise ValueError("The resulting FS5 image failed its integrity check")
    return bytes(image)


def create_candidate(source: Path, destination: Path) -> None:
    """Write a new candidate file. An existing destination is never replaced."""
    image = corrected_image(source.read_bytes())
    stream = destination.open("xb")
    try:
        with stream:
            stream.write(image)
    except OSError:
        destination.unlink(missing_ok=True)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="original v4.03 av-cam.bin")
    parser.add_argument("destination", type=Path, help="new emulator image")
    args = parser.parse_args()
    try:
        create_candidate(args.source, args.destination)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"{CANDIDATE_SHA256}  {args.destination}")


if __name__ == "__main__":
    main()
