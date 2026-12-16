"""Literal coordinate checks and retained physical samples for the HD model."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from beaune_hd_input import pack_tile,unpack_tile,tile_offset,checked_slot,SLOT_BYTES

class HdTileTests(unittest.TestCase):
    def test_known_bus_lanes(self):
        # Independently specified coordinates, including bank/parity changes.
        for plane,positions in [('Y',[0,1,2,3,4,5,6,7]),('UV',[256,258,260,262,264,266,268,270])]:
            tile=[0]*512
            for i,pos in enumerate(positions):tile[pos]=[0,1,255,256,511,512,768,1023][i]
            raw=pack_tile(tile,plane)
            self.assertEqual(raw[:16],bytes.fromhex('000000404080c0c00001ff00ff0000ff'))
            self.assertEqual(unpack_tile(raw,plane),tile)

    def test_low_bits_survive_synthetic_roundtrip(self):
        for plane in ('Y','UV'):
            for first in (0,512):
                values=list(range(first,first+512))
                self.assertEqual(unpack_tile(pack_tile(values,plane),plane),values)

    def test_reject_invalid_input(self):
        with self.assertRaises(ValueError):unpack_tile(bytes(1023),'Y')
        with self.assertRaises(ValueError):unpack_tile(b'\x01'+bytes(1023),'Y')
        for value in (-1,1024):
            with self.assertRaises(ValueError):pack_tile([value]*512,'Y')
        with self.assertRaises(ValueError):pack_tile([0]*512,'UHD')
        with self.assertRaises(ValueError):tile_offset(1920,0)
        with self.assertRaises(ValueError):tile_offset(0,1080)

    def test_pool_bounds(self):
        backing=bytearray(2*SLOT_BYTES+32)
        slot=checked_slot(backing,16,2*SLOT_BYTES,1,2)
        self.assertEqual(len(slot),SLOT_BYTES)
        slot[0]=7
        self.assertEqual(backing[16+SLOT_BYTES],7)
        with self.assertRaises(ValueError):checked_slot(backing,16,2*SLOT_BYTES,2,2)
        with self.assertRaises(ValueError):checked_slot(backing,16,SLOT_BYTES,0,2)
        with self.assertRaises(ValueError):checked_slot(backing,33,2*SLOT_BYTES,0,2)

if __name__=='__main__':unittest.main()
