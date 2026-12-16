#!/usr/bin/env python3
"""Read H.264 SPS format fields from Sony XAVC MXF clips without decoding frames."""

from __future__ import annotations

import argparse
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from fractions import Fraction
from pathlib import Path
from typing import BinaryIO


HEADER_KEY = bytes.fromhex("060e2b34020501010d0102010102")
PICTURE_KEY = bytes.fromhex("060e2b34010201010d01030115")
KLV_PREFIX = bytes.fromhex("060e2b34")
START_CODE = re.compile(rb"\x00\x00\x00?\x01")
EMULATION_BYTE = re.compile(rb"(?<=\x00\x00)\x03(?=[\x00-\x03])")
HIGH_PROFILES = {44, 83, 86, 100, 110, 118, 122, 128, 134, 135, 138, 139, 244}
CHROMA = {0: "monochrome", 1: "4:2:0", 2: "4:2:2", 3: "4:4:4"}
MAX_HEADER_POSITION = 16 * 1024 * 1024
MAX_SIDECAR_SIZE = 256 * 1024


class Bits:
    def __init__(self, data: bytes):
        self.data = data
        self.position = 0

    def read(self, width: int) -> int:
        if self.position + width > len(self.data) * 8:
            raise ValueError("incomplete SPS")
        value = 0
        for pos in range(self.position, self.position + width):
            value = (value << 1) | ((self.data[pos // 8] >> (7 - pos % 8)) & 1)
        self.position += width
        return value

    def ue(self) -> int:
        leading = 0
        while not self.read(1):
            leading += 1
            if leading > 31:
                raise ValueError("invalid Exp-Golomb value")
        return (1 << leading) - 1 + self.read(leading)

    def se(self) -> int:
        value = self.ue()
        return (value + 1) // 2 if value & 1 else -(value // 2)


def read_vui(bits: Bits) -> dict[str, object]:
    rates: list[int] = []
    result: dict[str, object] = {"nal_hrd_bitrates_bps": rates}
    if not bits.read(1):  # vui_parameters_present_flag
        return result
    if bits.read(1) and bits.read(8) == 255:  # Extended sample aspect ratio.
        bits.read(32)
    if bits.read(1):  # overscan_info_present_flag
        bits.read(1)
    if bits.read(1):  # video_signal_type_present_flag
        bits.read(4)
        if bits.read(1):  # colour_description_present_flag
            bits.read(24)
    if bits.read(1):  # chroma_loc_info_present_flag
        bits.ue()
        bits.ue()
    if bits.read(1):  # timing_info_present_flag
        ticks, time_scale = bits.read(32), bits.read(32)
        bits.read(1)  # fixed_frame_rate_flag
        if ticks and time_scale:
            timing = Fraction(time_scale, 2 * ticks)
            result["nominal_frame_rate"] = [timing.numerator, timing.denominator]
    if not bits.read(1):  # nal_hrd_parameters_present_flag
        return result
    entries = bits.ue() + 1
    if entries > 32:
        raise ValueError("invalid HRD buffer count")
    scale = bits.read(4)
    bits.read(4)  # cpb_size_scale
    for _ in range(entries):
        rates.append((bits.ue() + 1) << (6 + scale))
        bits.ue()  # cpb_size_value_minus1
        bits.read(1)  # cbr_flag
    return result


def sps_format(ebsp: bytes, *, include_avc_metadata: bool = False) -> dict[str, object]:
    bits = Bits(EMULATION_BYTE.sub(b"", ebsp))
    profile = bits.read(8)
    constraints = bits.read(8)
    level = bits.read(8)
    if bits.ue() > 31 or constraints & 3:
        raise ValueError("invalid SPS header")
    chroma = 1
    separate_planes = 0
    luma_depth = chroma_depth = 8
    if profile in HIGH_PROFILES:
        chroma = bits.ue()
        if chroma not in CHROMA:
            raise ValueError("invalid chroma format")
        if chroma == 3:
            separate_planes = bits.read(1)
        luma_depth = 8 + bits.ue()
        chroma_depth = 8 + bits.ue()
        if max(luma_depth, chroma_depth) > 14:
            raise ValueError("invalid bit depth")
        bits.read(1)  # transform bypass flag
        if bits.read(1):  # scaling matrices present
            for n in range(12 if chroma == 3 else 8):
                if bits.read(1):
                    last = next_value = 8
                    for _ in range(16 if n < 6 else 64):
                        if next_value:
                            next_value = (last + bits.se()) % 256
                        last = next_value or last

    if bits.ue() > 12:  # log2_max_frame_num_minus4
        raise ValueError("invalid frame number field")
    poc_type = bits.ue()
    if poc_type == 0:
        bits.ue()
    elif poc_type == 1:
        bits.read(1)
        bits.se()
        bits.se()
        offsets = bits.ue()
        if offsets > 255:
            raise ValueError("invalid picture order count")
        for _ in range(offsets):
            bits.se()
    elif poc_type != 2:
        raise ValueError("invalid picture order mode")
    max_ref_frames = bits.ue()
    bits.read(1)  # gaps_in_frame_num_value_allowed_flag
    width = 16 * (1 + bits.ue())
    height_in_map_units = 1 + bits.ue()
    frame_only = bits.read(1)
    height = 16 * height_in_map_units * (2 - frame_only)
    if not frame_only:
        bits.read(1)  # mb_adaptive_frame_field_flag
    bits.read(1)  # direct_8x8_inference_flag
    if bits.read(1):
        crop_x, crop_y = {0: (1, 1), 1: (2, 2), 2: (2, 1), 3: (1, 1)}[
            0 if separate_planes else chroma
        ]
        width -= (bits.ue() + bits.ue()) * crop_x
        height -= (bits.ue() + bits.ue()) * crop_y * (2 - frame_only)
    if not (16 <= width <= 16384 and 16 <= height <= 16384):
        raise ValueError("invalid picture dimensions")
    result: dict[str, object] = dict(
        width=width,
        height=height,
        profile_idc=profile,
        level_idc=level,
        chroma=CHROMA[chroma],
        luma_bits=luma_depth,
        chroma_bits=chroma_depth,
    )
    if include_avc_metadata:
        result.update(profile_constraints=constraints, max_ref_frames=max_ref_frames)
        result.update(read_vui(bits))
    return result


def value_length(stream: BinaryIO) -> int:
    size = stream.read(1)
    if not size:
        raise ValueError("missing KLV length")
    if size[0] < 128:
        return size[0]
    length_bytes = size[0] & 127
    if not 1 <= length_bytes <= 8:
        raise ValueError("unsupported KLV length")
    length = stream.read(length_bytes)
    if len(length) != length_bytes:
        raise ValueError("incomplete KLV length")
    return int.from_bytes(length, "big")


def read_xavc(path: Path) -> dict[str, object] | None:
    limit = min(path.stat().st_size, MAX_HEADER_POSITION)
    with path.open("rb") as stream:
        header = stream.read(65536).find(HEADER_KEY)
        if header < 0:
            raise ValueError("MXF header not found")
        stream.seek(header)
        while stream.tell() + 17 <= limit:
            key = stream.read(16)
            if not key.startswith(KLV_PREFIX):
                raise ValueError("invalid KLV key")
            length = value_length(stream)
            value_start = stream.tell()
            value_end = value_start + length
            if value_start >= limit:
                break
            if key.startswith(PICTURE_KEY):
                data = stream.read(min(length, 16384, limit - value_start))
                units = list(START_CODE.finditer(data))
                for marker, following in zip(units, units[1:]):
                    position = marker.end()
                    if data[position] & 31 == 7:
                        try:
                            return sps_format(data[position + 1 : following.start()])
                        except ValueError:
                            continue
            if value_end >= limit:
                break
            stream.seek(value_end)
    return None


def sidecar_fields(path: Path) -> dict[str, str]:
    sidecar = path.with_name(path.stem + "M01.XML")
    try:
        with sidecar.open("rb") as stream:
            xml = stream.read(MAX_SIDECAR_SIZE + 1)
        if len(xml) > MAX_SIDECAR_SIZE or b"\x00" in xml or b"<!DOCTYPE" in xml.upper():
            return {}
        root = ET.fromstring(xml)
    except (OSError, ET.ParseError):
        return {}
    fields = {}
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag == "VideoFrame" and re.fullmatch(r"\d{1,3}(?:\.\d{1,3})?[pi]", node.get("formatFps", "")):
            fields["format_fps"] = node.attrib["formatFps"]
        if tag == "Device" and re.fullmatch(r"PXW-[A-Z0-9-]{2,20}", node.get("modelName", "")):
            fields["camera_model"] = node.attrib["modelName"]
    return fields


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip_folder", type=Path)
    args = parser.parse_args()
    counts: Counter[str] = Counter()
    paths = sorted(p for p in args.clip_folder.iterdir() if p.suffix.lower() == ".mxf")
    unreadable = 0
    for path in paths:
        try:
            fmt = read_xavc(path)
        except (OSError, ValueError):
            fmt = None
        if fmt is None:
            unreadable += 1
            continue
        fmt.update(sidecar_fields(path))
        counts[json.dumps(fmt, sort_keys=True)] += 1
    print(json.dumps({
        "mxf_files": len(paths),
        "mxf_files_without_parsed_sps": unreadable,
        "avc_formats": [dict(json.loads(key), clips=count) for key, count in sorted(counts.items())],
    }, indent=2))


if __name__ == "__main__":
    main()
