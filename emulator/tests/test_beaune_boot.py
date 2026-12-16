# SPDX-License-Identifier: GPL-2.0-or-later
"""Use the current interpreter unless a Beaune interpreter is selected."""
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import fs5_beaune_boot


class BeaunePythonSelectionTests(unittest.TestCase):
    def test_prefers_current_interpreter(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("FS5_BEAUNE_PYTHON", None)
            with mock.patch.object(fs5_beaune_boot.subprocess, "run") as run:
                run.return_value = mock.Mock(returncode=0)
                self.assertEqual(fs5_beaune_boot.select_python(), sys.executable)
                self.assertEqual(run.call_args.args[0], [sys.executable, "-c", "import unicorn"])

    def test_explicit_python_override_is_preserved(self):
        with mock.patch.dict(os.environ, {"FS5_BEAUNE_PYTHON": "/custom/python"}):
            with mock.patch.object(fs5_beaune_boot.subprocess, "run") as run:
                run.return_value = mock.Mock(returncode=0)
                self.assertEqual(fs5_beaune_boot.select_python(), "/custom/python")
                self.assertEqual(run.call_args.args[0], ["/custom/python", "-c", "import unicorn"])


if __name__ == "__main__":
    unittest.main()
