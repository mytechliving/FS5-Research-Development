"""Stock HD Beaune input tile representation, calibrated against Clips 115/116.

This models a memory representation only. It does not model the ARM compressed
source, the Imola transfer, interrupts, or encoder processing. The observed
physical samples have zero low two bits; synthetic low-bit preservation below
is a representation test, not evidence that hardware delivers those bits.
"""
from operator import index

WIDTH=1920
HEIGHT=1080
PADDED_HEIGHT=1088
SLOT_BYTES=WIDTH*PADDED_HEIGHT*2
TILE_SAMPLES=512
TILE_BYTES=1024

def _scatter(plane):
    if plane not in ('Y','UV'):
        raise ValueError('plane must be Y or UV')
    masks=(1,2,4,8,32,64,128,256,48) if plane=='Y' else (8,1,2,4,32,64,128,256,48)
    phase=0 if plane=='Y' else 256
    return tuple(sum(((((lane&mask).bit_count()&1)^((phase>>bit)&1))<<bit)
                     for bit,mask in enumerate(masks)) for lane in range(512))

SCATTER={p:_scatter(p) for p in ('Y','UV')}

def unpack_tile(raw,plane):
    """Return 32x16 row-major component values from one canonical bus tile."""
    if len(raw)!=TILE_BYTES:
        raise ValueError('HD tile must contain exactly 1024 bytes')
    scatter=SCATTER.get(plane)
    if scatter is None:raise ValueError('plane must be Y or UV')
    out=[0]*TILE_SAMPLES
    for lane,position in enumerate(scatter):
        byte=(lane//8)*16+lane%8
        high=raw[byte]
        if high&63:raise ValueError('nonzero padding in HD high-bit lane')
        out[position]=(high<<2)|raw[byte+8]
    return out

def pack_tile(values,plane):
    """Encode a 32x16 tile without discarding the low two component bits."""
    if len(values)!=TILE_SAMPLES:
        raise ValueError('HD tile must contain exactly 512 component samples')
    scatter=SCATTER.get(plane)
    if scatter is None:raise ValueError('plane must be Y or UV')
    out=bytearray(TILE_BYTES)
    for lane,position in enumerate(scatter):
        value=index(values[position])
        if not 0<=value<=1023:raise ValueError('component outside ten-bit range')
        byte=(lane//8)*16+lane%8
        out[byte]=(value>>2)&192
        out[byte+8]=value&255
    return bytes(out)

def tile_offset(x,y):
    """Byte offset of an HD tile; reject unsupported geometry and padding rows."""
    if not 0<=x<WIDTH or not 0<=y<HEIGHT:
        raise ValueError('coordinates outside verified active HD geometry')
    return ((y//16)*(WIDTH//32)+x//32)*TILE_BYTES

def checked_slot(memory,base,allocation_bytes,slot,slot_count):
    """Bound a modeled write to a complete declared stock HD slot."""
    for value in (base,allocation_bytes,slot,slot_count):index(value)
    if base<0 or slot_count<=0 or not 0<=slot<slot_count:
        raise ValueError('invalid pool or slot')
    if allocation_bytes!=slot_count*SLOT_BYTES:
        raise ValueError('allocation does not match verified HD representation')
    end=base+allocation_bytes
    if end>len(memory):raise ValueError('pool extends outside modeled memory')
    start=base+slot*SLOT_BYTES
    return memoryview(memory)[start:start+SLOT_BYTES]
