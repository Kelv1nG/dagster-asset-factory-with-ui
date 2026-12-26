"""Creating independent report starters without copying another report."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from report_workbench.reports.library import write_configuration
from tests.report_helpers import SeededWorkspace as Workspace
from tests.support.api import http


class CreateReportTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.workspace = Workspace(self.root / "sandbox")
        self.addCleanup(self.workspace.close)

    def create(self, report_id="new_report", location="local"):
        return http(
            self.workspace,
            "/api/reports/create",
            "POST",
            {"report_id": report_id, "location": location},
        )

    def test_create_starter_loads_saves_and_preserves_other_reports(self):
        before = self.workspace.report("monthly_sales")
        status, body = self.create()
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body), {"id": "new_report", "location": "local"})
        folder = self.workspace.root / "reports/new_report"
        self.assertEqual({path.name for path in folder.iterdir()}, {"defs.yaml"})
        self.assertEqual(
            yaml.safe_load((folder / "defs.yaml").read_text())["type"],
            "report_workbench.components.report.ReportComponent",
        )
        draft = self.workspace.report("new_report")
        config = draft["configuration"]
        self.assertEqual(config["report_id"], "new_report")
        self.assertIsNone(config["storage_path"])
        self.assertEqual(
            config["sources"],
            {"workbook": {"path": "source.xlsx", "filename_mode": "original"}},
        )
        self.assertEqual(
            config["steps"]["raw"],
            {
                "type": "excel_table",
                "source": "workbook",
                "sheet": "Sheet1",
                "columns": ["Column1"],
                "target_table": "inputs.data",
            },
        )
        self.assertEqual(
            config["steps"]["report"],
            {
                "type": "excel_report",
                "depends_on": ["raw"],
                "template_path": "template.xlsx",
                "output_filename": "new_report.xlsx",
            },
        )
        self.assertEqual(draft["sql"], {})
        self.assertEqual(draft["layout"], {})
        self.assertIn(
            {
                "id": "new_report",
                "location": "local",
                "steps": 2,
                "compatibility": {
                    "status": "current",
                    "supported": "0.1",
                    "stored": "0.1",
                    "message": "",
                },
                "period_type": "monthly",
            },
            self.workspace.overview()["reports"],
        )
        config["sources"]["workbook"]["path"] = "my_workbook.xlsx"
        saved = self.workspace.save("new_report", draft)
        self.assertEqual(saved["configuration"], config)
        self.assertEqual(self.workspace.report("monthly_sales"), before)

    def test_same_id_can_be_created_in_local_and_shared_folders(self):
        shared = self.root / "shared"
        shared.mkdir()
        self.workspace.configure_reports({"shared_reports_path": str(shared)})
        for location in ("local", "shared"):
            status, body = self.create(location=location)
            self.assertEqual(status, 200, body)
        self.assertTrue((shared / "new_report/defs.yaml").is_file())
        self.assertEqual(
            self.workspace.report("new_report", "shared")["location"], "shared"
        )

    def test_invalid_names_locations_and_unavailable_shares_create_nothing(self):
        for name in ("../outside", "bad-name", "", "folder/name"):
            with self.subTest(name=name):
                self.assertIn(self.create(name)[0], (400, 422))
        self.assertEqual(self.create(location="unknown")[0], 422)
        self.assertEqual(self.create(location="shared")[0], 400)
        shared = self.root / "shared"
        shared.mkdir()
        self.workspace.configure_reports({"shared_reports_path": str(shared)})
        shared.rmdir()
        self.assertEqual(self.create(location="shared")[0], 400)
        self.assertFalse(shared.exists())
        self.assertEqual(
            {path.name for path in (self.workspace.root / "reports").iterdir()},
            {"monthly_sales", "single_row_report"},
        )

    def test_existing_report_and_unfinished_folder_are_never_overwritten(self):
        original = self.workspace.report("monthly_sales")
        folder = self.workspace.root / "reports/new_report"
        folder.mkdir()
        (folder / "keep.txt").write_text("keep")
        for name in ("monthly_sales", "new_report"):
            status, body = self.create(name)
            self.assertEqual(status, 400, body)
            self.assertIn("already exists", json.loads(body)["error"])
        self.assertEqual((folder / "keep.txt").read_text(), "keep")
        self.assertEqual(self.workspace.report("monthly_sales"), original)

    def test_active_run_and_validation_failure_create_nothing(self):
        with patch.object(self.workspace, "busy", return_value=True):
            status, body = self.create()
            self.assertEqual(status, 400, body)
        with patch.object(
            self.workspace, "validate", side_effect=ValueError("invalid")
        ):
            status, body = self.create()
            self.assertEqual(status, 400, body)
        self.assertFalse((self.workspace.root / "reports/new_report").exists())

    def test_write_failure_removes_only_the_incomplete_new_folder(self):
        def failed_write(folder, configuration):
            (folder / "partial.tmp").write_text("partial")
            raise OSError("disk full")

        with (
            patch("report_workbench.reports.library.write_configuration", failed_write),
            self.assertRaisesRegex(OSError, "disk full"),
        ):
            self.workspace.create("new_report")
        self.assertFalse((self.workspace.root / "reports/new_report").exists())
        self.assertEqual(len(self.workspace.overview()["reports"]), 2)

    def test_share_removed_during_creation_is_not_recreated(self):
        shared = self.root / "shared"
        shared.mkdir()
        self.workspace.configure_reports({"shared_reports_path": str(shared)})
        moved = self.root / "moved-share"

        def move_share_before_write(folder, configuration):
            shared.rename(moved)
            write_configuration(folder, configuration)

        with (
            patch(
                "report_workbench.reports.library.write_configuration",
                move_share_before_write,
            ),
            self.assertRaises(FileNotFoundError),
        ):
            self.workspace.create("new_report", "shared")
        self.assertFalse(shared.exists())
        self.assertFalse((moved / "new_report/defs.yaml").exists())
