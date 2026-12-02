"""First-launch import checks stay separate from full release acceptance."""

import json
import platform
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from report_workbench.packaging_smoke import run_smoke


class PackagingSmokeTest(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Native Windows acceptance")
    def test_import_check_does_not_scan_runtime_or_claim_full_acceptance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "release"
            root.mkdir()
            (root / "release.json").write_text(
                json.dumps(
                    {
                        "build_id": "import-check",
                        "runtime": {"python_version": platform.python_version()},
                    }
                ),
                encoding="utf-8",
            )
            with (
                patch.object(sys, "executable", str(root / "python/python.exe")),
                patch("report_workbench.packaging_smoke.check_imports"),
                patch(
                    "report_workbench.packaging_smoke.payload_hashes",
                    side_effect=AssertionError(
                        "Import checks must not rescan the runtime"
                    ),
                ),
            ):
                result = run_smoke(root, Path(directory) / "sandbox", imports_only=True)
            self.assertEqual(result["imports"], "passed")
            self.assertNotIn("payload_unchanged", result)
            self.assertNotIn("report", result)


if __name__ == "__main__":
    unittest.main()
