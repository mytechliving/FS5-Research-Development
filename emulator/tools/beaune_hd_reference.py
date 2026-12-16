"""Stock HD10 reference pixels, calibrated against camera Clip0116 pictures102/105.

This is a memory representation, not a reconstruction, codec, DMA, or interrupt
model. Reference low bits do not prove source precision. UHD is not calibrated.
"""
from operator import index

WIDTH = 1920
HEIGHT = 1080
PADDED_HEIGHT = 1088
SLOT_BYTES = 0x1fe000
PAIR_BYTES = 2 * SLOT_BYTES
TILE_BYTES = 1024
SCATTER = tuple((((i & 8) >> 3) | ((i & 0x1c0) >> 5)) * 32 +
                ((i & 7) | ((i & 0x30) >> 1)) for i in range(512))


def unpack_tile(raw):
    """Decode one32x16 tile, using the same order for Y and interleaved Cb/Cr."""
    if len(raw) != TILE_BYTES:
        raise ValueError('HD reference tile must have1024 bytes')
    values = [0] * 512
    for lane, position in enumerate(SCATTER):
        offset = (lane // 8) * 16 + lane % 8
        high = raw[offset]
        if high & 63:
            raise ValueError('HD reference high-lane padding differs')
        values[position] = (high << 2) | raw[offset + 8]
    return values


def pack_tile(values):
    """Pack ten-bit component values; does not perform reconstruction."""
    if len(values) != 512:
        raise ValueError('HD reference tile must have512 components')
    raw = bytearray(TILE_BYTES)
    for lane, position in enumerate(SCATTER):
        value = index(values[position])
        if not 0 <= value <= 1023:
            raise ValueError('component outside ten-bit range')
        offset = (lane // 8) * 16 + lane % 8
        raw[offset] = (value >> 2) & 192
        raw[offset + 8] = value & 255
    return bytes(raw)


def tile_offset(x, y):
    """Offset within a contiguous pair, crossing to the second slot at x960."""
    x, y = index(x), index(y)
    if not 0 <= x < WIDTH or not 0 <= y < HEIGHT:
        raise ValueError('coordinates outside calibrated active HD geometry')
    return ((x // 32) * (PADDED_HEIGHT // 16) + y // 16) * TILE_BYTES
