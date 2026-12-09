"""Output polling ignores staged workbooks and tolerates atomic replacement."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.report_helpers import SeededWorkspace as Workspace


class OutputListingTest(unittest.TestCase):
    def test_workbook_staging_files_are_not_downloads(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Workspace(Path(directory))
            self.addCleanup(app.close)
            folder = app.root / "resources/monthly_sales/processed/2026-10"
            folder.mkdir(parents=True)
            (folder / ".summary-staging.xlsx").write_bytes(b"unfinished")
            (folder / "summary.xlsx").write_bytes(b"complete")
            self.assertEqual(
                [item["name"] for item in app.outputs("monthly_sales", "2026-10")],
                ["summary.xlsx"],
            )

    def test_disappearing_file_does_not_break_output_polling(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Workspace(Path(directory))
            self.addCleanup(app.close)
            folder = app.root / "resources/monthly_sales/processed/2026-10"
            folder.mkdir(parents=True)
            vanished = folder / "replaced.xlsx"
            vanished.write_bytes(b"old")
            (folder / "summary.xlsx").write_bytes(b"complete")
            original = Path.stat

            def disappear(path, *args, **kwargs):
                if path == vanished:
                    vanished.unlink(missing_ok=True)
                return original(path, *args, **kwargs)

            with patch.object(Path, "stat", disappear):
                result = app.outputs("monthly_sales", "2026-10")
            self.assertEqual([item["name"] for item in result], ["summary.xlsx"])
