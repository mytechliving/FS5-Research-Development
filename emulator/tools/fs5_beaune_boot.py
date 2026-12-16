#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pass the stock ARM driver's captured Beaune boot data to the MIPS runner."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from prepare import InputError, read_bounded

MIPS_RUNNER = Path(__file__).with_name("beaune_mips.py")
BOOT_WAIT_SECONDS = 120
IMAGES = {
    "ipl.bin": (20024, "55515014b4128292fd22546061df8bedb9cd63ae041c3f18fb8b21943a147c3c"),
    "firmware.bin": (1433540, "d7bd3e40fb8d5d0590497580ba44f5d65af353bfdd6f09cfedb3055f303c4f55"),
    "descriptor.bin": (0x24, None),
}


def select_python() -> str:
    if not MIPS_RUNNER.is_file():
        raise InputError(f"Beaune MIPS runner is missing: {MIPS_RUNNER}")
    python = os.path.expanduser(os.environ.get("FS5_BEAUNE_PYTHON", sys.executable))
    try:
        check = subprocess.run([python, "-c", "import unicorn"],
                               capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InputError(f"cannot run the Beaune Python interpreter {python}: {exc}") from exc
    if check.returncode:
        raise InputError(f"Beaune requires Unicorn 2.1.4 in {python}. "
                         "See the FS5 README for installation.")
    return python


def verify_upload(source: Path) -> dict:
    """Match the driver's upload to the firmware used by the FS5 profile."""
    metadata = json.loads(read_bounded(source / "boot.json", 16384))
    if not isinstance(metadata, dict):
        raise InputError("invalid Beaune boot metadata")
    files = {}
    descriptor = b""
    for name, (size, expected_hash) in IMAGES.items():
        data = read_bounded(source / name, size)
        digest = hashlib.sha256(data).hexdigest()
        if len(data) != size or (expected_hash is not None and digest != expected_hash):
            raise InputError(f"unexpected FS5 Beaune upload: {name}")
        files[name] = {"bytes": size, "sha256": digest}
        if name == "descriptor.bin":
            descriptor = data
    return {"stage": "arm-upload", "passed": True, "endpoint": metadata,
            "files": files, "descriptor_hex": descriptor.hex()}


def write_report(path: Path, report: dict) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")


def run_boot(source: Path, output: Path, generation: int, *, replace_process: bool) -> int:
    handoff = output / "handoff.json"
    try:
        if 'FS5_BEAUNE_INITIALIZATION_DEVICE_FIXTURE' in os.environ:
            if (os.environ['FS5_BEAUNE_INITIALIZATION_DEVICE_FIXTURE'] not in ('0', '1') or
                any(os.environ.get(name) != '1' for name in (
                    'FS5_BEAUNE_NATIVE_STARTUP', 'FS5_BEAUNE_NATIVE_COMMAND',
                    'FS5_BEAUNE_HOST_RESULT_READY_FIXTURE', 'FS5_BEAUNE_SCHEDULE_SECONDARY_COMMANDS')) or
                'FS5_BEAUNE_TRANSPORT_COMMAND_LIMIT' not in os.environ):
                raise InputError('initialization device fixture needs explicit 0/1 and bounded native secondary command transport')
        deadline = time.monotonic() + BOOT_WAIT_SECONDS
        while not (source / "boot.json").is_file():
            if time.monotonic() >= deadline:
                raise InputError("stock Beaune driver did not publish a boot upload before timeout")
            time.sleep(0.05)
        receipt = verify_upload(source)
        if receipt['endpoint'].get('generation', 1) != generation:
            raise InputError('Beaune boot generation mismatch')
        write_report(handoff, receipt)
        print(f"Beaune ARM upload verified. Running stock MIPS IPL. Results: {output}",
              file=sys.stderr, flush=True)
        native_startup = os.environ.get('FS5_BEAUNE_NATIVE_STARTUP') == '1'
        runner = Path(__file__).with_name('beaune_system.py') if native_startup else MIPS_RUNNER
        argv = [sys.executable, str(runner), "--ipl", str(source / "ipl.bin"),
                "--firmware", str(source / "firmware.bin"),
                "--descriptor", str(source / "descriptor.bin"),
                "--output", str(output / "mips.json")]
        if native_startup:
            argv.extend(('--clock-gear-fixture','2','--publish-results-dir',str(source)))
            if receipt['endpoint'].get('shared_ddr'):
                if generation != 1:
                    raise InputError('shared DDR native ownership requires a fresh machine')
                argv.extend(['--shared-ddr',str(source/'shared-ddr.bin')])
            if os.environ.get('FS5_BEAUNE_NATIVE_COMMAND') == '1':
                argv.append('--capture-host-command')
                argv.extend(['--transport-wait-seconds',os.environ.get('FS5_BEAUNE_TRANSPORT_WAIT','60')])
                if 'FS5_BEAUNE_TRANSPORT_COMMAND_LIMIT' in os.environ:
                    argv.extend(['--transport-command-limit',os.environ['FS5_BEAUNE_TRANSPORT_COMMAND_LIMIT']])
                    if os.environ.get('FS5_BEAUNE_HOST_RESULT_READY_FIXTURE') == '1':
                        argv.append('--host-result-ready-fixture')
                    if os.environ.get('FS5_BEAUNE_SCHEDULE_SECONDARY_COMMANDS') == '1':
                        argv.append('--schedule-secondary-commands')
            if 'FS5_BEAUNE_INITIALIZATION_DEVICE_FIXTURE' in os.environ:
                argv.extend(['--initialization-device-fixture',os.environ['FS5_BEAUNE_INITIALIZATION_DEVICE_FIXTURE']])
            if 'FS5_BEAUNE_INITIALIZATION_DEFERRED_TIMERS' in os.environ:
                argv.extend(['--initialization-deferred-timers',os.environ['FS5_BEAUNE_INITIALIZATION_DEFERRED_TIMERS']])
            if 'FS5_BEAUNE_RECORDING_START_GUARD_FIXTURES' in os.environ:
                if (os.environ['FS5_BEAUNE_RECORDING_START_GUARD_FIXTURES'] != '1' or
                    os.environ.get('FS5_BEAUNE_INITIALIZATION_DEVICE_FIXTURE') != '1'):
                    raise InputError('recording guards require explicit value1 and ready initialization fixture1')
                argv.append('--recording-start-guard-fixtures')
            if 'FS5_BEAUNE_TIME_QUERY_BOUNDARIES' in os.environ:
                if os.environ.get('FS5_BEAUNE_RECORDING_START_GUARD_FIXTURES') != '1':
                    raise InputError('time-query boundaries require explicit recording guard fixtures')
                argv.extend(['--time-query-boundaries',os.environ['FS5_BEAUNE_TIME_QUERY_BOUNDARIES']])
            if 'FS5_BEAUNE_ALTERNATING_QUERY_FIELDS' in os.environ:
                if (os.environ['FS5_BEAUNE_ALTERNATING_QUERY_FIELDS'] != '1' or
                        os.environ.get('FS5_BEAUNE_TIME_QUERY_BOUNDARIES', '0') == '0'):
                    raise InputError('alternating query fields require explicit value1 and query boundaries')
                argv.append('--alternating-query-fields')
            if 'FS5_BEAUNE_TIMERS_BEFORE_QUERY_BOUNDARY' in os.environ:
                if os.environ.get('FS5_BEAUNE_TIME_QUERY_BOUNDARIES', '0') == '0':
                    raise InputError('query interval timers require explicit query boundaries')
                argv.extend(['--timers-before-query-boundary', os.environ['FS5_BEAUNE_TIMERS_BEFORE_QUERY_BOUNDARY']])
            if os.environ.get('FS5_BEAUNE_VDI_SLOT_TRACE') == '1':
                argv.append('--vdi-slot-trace')
        # Preserve the owned process group across the handoff to the MIPS tool.
        if replace_process:
            os.execv(sys.executable, argv)
        # Inherit the launcher's owned process group so cancellation includes
        # the native child. No detached or shared runner is reused across boots.
        return subprocess.call(argv)
    except (InputError, OSError, ValueError) as exc:
        if not handoff.exists():
            write_report(handoff, {"stage": "arm-upload", "passed": False, "error": str(exc)})
        print(f"Beaune boot: {exc}", file=sys.stderr)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument('--boot-count', type=int, choices=range(1, 9),
                        default=int(os.environ.get('FS5_BEAUNE_BOOT_COUNT', '1')),
                        help='bounded independent native boot executions, default one')
    args = parser.parse_args()
    if not 1 <= args.boot_count <= 8:
        parser.error('boot count must be between one and eight')
    for generation in range(1, args.boot_count + 1):
        source, output = args.source, args.output
        if generation > 1:
            name = f'boot-{generation:08d}'
            source, output = source / name, output / name
            output.mkdir(exist_ok=False)
        result = run_boot(source, output, generation, replace_process=args.boot_count == 1)
        if result: return result
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
