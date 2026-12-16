"""Save bounded read-only observations through a running FS5 QEMU qtest socket.

Requires FS5_QEMU_OBSERVER=1 on the emulator launcher. Never issues qtest clock,
write or IRQ commands. Separate reads are not an atomic execution checkpoint.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import socket

REGIONS = {
    'encoder': (0x83e18a00, 0x600),
    'decoder': (0x83e0a500, 0x500),
    'backend': (0x83e1a400, 0x200),
    'pcie': (0x83eb2480, 0x100),
    'gpio0': (0xf2910000, 0x50),
    'codec_controllers': (0x83e09e00, 0x800),
    'avif_dispatch': (0x83ec9200, 0x200),
    'sysv': (0xf3402000, 0x104),
    'evsel': (0xf3c30000, 0x160),
}


class Observer:
    def __init__(self, path):
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.settimeout(10)
        self.socket.connect(str(path))
        self.stream = self.socket.makefile('rwb', buffering=1024 * 1024)

    def close(self):
        self.stream.close()
        self.socket.close()

    def read(self, address, size):
        # Only guest DDR and bounded GPIO/timing/CCNR register observations.
        if not (0 < size <= 65536 and (
                0x80000000 <= address < address + size <= 0xc0000000 or
                0xf2910000 <= address < address + size <= 0xf2910050 or
                0xf3402000 <= address < address + size <= 0xf3402104 or
                0xf3c30000 <= address < address + size <= 0xf3c30160 or
                0xf3880000 <= address < address + size <= 0xf3880080 or
                0xf3886000 <= address < address + size <= 0xf3886100 or
                0xf388b000 <= address < address + size <= 0xf388b070 or
                any(base <= address < address+size <= base+0x2000
                    for base in (0xf3850000, 0xf3950000, 0xf3a50000)))):
            raise ValueError('read outside the permitted observation ranges')
        self.stream.write(f'read {address:#x} {size:#x}\n'.encode())
        self.stream.flush()
        line = self.stream.readline(2 * size + 64).decode().strip()
        if not line.startswith('OK 0x'):
            raise RuntimeError(f'unexpected qtest reply: {line[:100]}')
        data = bytes.fromhex(line[5:])
        if len(data) != size:
            raise RuntimeError('short qtest memory observation')
        return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--ram', action='store_true', help='also save all 1 GiB DDR in bounded reads')
    parser.add_argument('--recording-sources', action='store_true',
                        help='read v4.03 HD60i candidate YC pool and control regions; not an ownership witness')
    parser.add_argument('--sensor-rc-inputs', action='store_true',
                        help='read the synthetic sensor provider destination used by the RC luma AIF hook')
    parser.add_argument('--sensor-rc-alternate-input', action='store_true',
                        help='read the measured 0x293c40-byte two-lane span at the alternate RC input address')
    parser.add_argument('--ccnr', action='store_true', help='save CCNR register banks and retained request tables; read-only and sequential')
    parser.add_argument('--rc-stream', action='store_true',
                        help='read experimental RC PIG/control registers and the 28-word pending command; read-only')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    config = json.loads((args.session / 'observer.json').read_bytes())
    observer = Observer(config['socket'])
    report = {'started_utc': datetime.now(timezone.utc).isoformat(),
              'session': str(args.session), 'regions': [], 'complete': False,
              'scope': 'Running emulator; sequential reads, not an atomic checkpoint.'}
    try:
        regions = dict(REGIONS)
        if args.ram:
            regions['ram'] = (0x80000000, 0x40000000)
        if args.ccnr:
            regions.update(ccnr0=(0xf3850000, 0x2000), ccnr1=(0xf3950000, 0x2000),
                           ccnr2=(0xf3a50000, 0x2000), ccnr_state=(0x83ee7800,0x1000))
        if args.rc_stream:
            regions.update(rc_stream_pig=(0xf3880000, 0x80),
                           rc_stream_control=(0xf3886000, 0x100),
                           rc_stream_command=(0xf388b000, 0x70))
            report['rc_stream_limitation'] = (
                'Reads the experimental QEMU register arrays only; captured words and counters do not establish '
                'physical protocol semantics, image DMA, or frame completion.')
        if args.recording_sources:
            regions.update(yc_candidate_pool=(0xa6c00000, 0x3f5000),
                           image_sync=(0x83f589d4, 0xe8c),
                           yc_descriptor_ring=(0x83dcf9c4, 0x1c50),
                           ssyc_candidate_pages=(0x87900000, 0x10000))
            report['recording_source_limitation'] = (
                'Fixed candidate ranges from the prior HD60i trace and retained DMM audit. '
                'Addresses alone do not establish live allocation or frame ownership.')
        if args.sensor_rc_inputs:
            # sony_fs5_sensor.inc writes synthetic luma through the AIF job's
            # bus address after adding the 0x80000000 RAM base. The current
            # camera model logs lane starts 0x087c9000 and 0x087c9400. Their
            # measured geometry (1242 lines, 2176-byte pitch, 1024/960 active
            # bytes) gives this bounded span through both lanes and row padding.
            regions['sensor_rc_luma_pair'] = (0x887c9000, 0x293c40)
            report['sensor_rc_input_limitation'] = (
                'Synthetic chart-provider destination inferred from the QEMU model and logged AIF jobs. '
                'This is not a camera-captured frame or proof of recorder ownership.')
        if args.sensor_rc_alternate_input:
            # The observed packet carries bus address 0x08a79800. This span
            # translates through the model's 0x80000000 DDR base. It uses the
            # same measured two-lane geometry as the first ping-pong buffer.
            regions['sensor_rc_alternate_input'] = (0x88a79800, 0x293c40)
            report['sensor_rc_alternate_input_limitation'] = (
                'Bounded DDR span starts at the alternate packet input address after adding the model RAM base. '
                'The captured span follows the observed two-lane DMA extents; its encoding/input ownership semantics remain uncalibrated.')
        for name, (address, size) in regions.items():
            digest = hashlib.sha256()
            captured = 0
            row = {'name': name, 'address': hex(address), 'requested_bytes': size}
            report['regions'].append(row)
            with (args.output / (name + '.bin')).open('xb') as target:
                for offset in range(0, size, 65536):
                    data = observer.read(address + offset, min(65536, size - offset))
                    target.write(data)
                    digest.update(data)
                    captured += len(data)
                    row.update(captured_bytes=captured, sha256=digest.hexdigest())
        report['complete'] = True
    finally:
        observer.close()
        report['finished_utc'] = datetime.now(timezone.utc).isoformat()
        (args.output / 'result.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
