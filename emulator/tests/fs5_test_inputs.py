"""Select caller-supplied boot inputs for emulator integration tests."""
import os
from pathlib import Path

DEFAULT_INPUTS = Path(__file__).resolve().parents[1] / "state" / "v403"
BOOT_INPUTS = Path(os.environ.get("FS5_TEST_INPUTS", DEFAULT_INPUTS)).expanduser()
QEMU = os.environ.get("FS5_QEMU") if (BOOT_INPUTS / "inputs.json").is_file() else None
