"""Output preferences preserve report folders and cannot overwrite protected files."""

import json
import tempfile
import unittest
from pathlib import Path

from report_workbench.report_library import write_configuration
from tests.report_helpers import SeededWorkspace as Workspace
from tests.test_ui import http


class OutputSettingsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.app = Workspace(self.root / "sandbox")
        self.addCleanup(self.app.close)

    def test_saving_output_preferences_preserves_existing_folder_preferences(self):
        shared = self.root / "team"
        shared.mkdir()
        self.app.configure_reports(
            {"shared_reports_path": str(shared), "default_location": "shared"}
        )
        self.app.configure_reports(
            {
                "output_root": str(self.root / "exports"),
                "output_template": "{period}/{report}/{stage}",
            }
        )
        settings = self.app.library.describe()
        self.assertEqual(settings["shared_reports_path"], str(shared))
        self.assertEqual(settings["default_location"], "shared")
        self.assertEqual(settings["output_root"], str(self.root / "exports"))
        self.assertEqual(settings["output_template"], "{period}/{report}/{stage}")
        self.app.configure_reports({"default_location": "local"})
        self.assertEqual(
            self.app.library.describe()["output_root"], str(self.root / "exports")
        )

    def test_preview_is_accurate_without_creating_or_saving_folders(self):
        before = self.app.library.describe()
        status, body = http(
            self.app,
            "/api/output-preview",
            "POST",
            {
                "report_id": "monthly_sales",
                "month": "2026-12",
                "location": "shared",
                "output_root": str(self.root / "exports"),
                "output_template": "{period}/{report}/{stage}",
                "output_filename": "sales.xlsx",
            },
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(
            json.loads(body)["report_path"],
            str(self.root / "exports/shared/2026-12/monthly_sales/reports/sales.xlsx"),
        )
        self.assertEqual(self.app.library.describe(), before)
        self.assertFalse((self.root / "exports").exists())

    def test_invalid_settings_are_atomic_and_preserve_previous_preferences(self):
        before = self.app.library.describe()
        with self.assertRaises(ValueError):
            self.app.configure_reports(
                {"output_template": "{report}/../{period}/{stage}"}
            )
        self.assertEqual(self.app.library.describe(), before)

    def test_reserved_generated_source_names_are_rejected_before_launch(self):
        config = self.app.report("monthly_sales")["configuration"]
        config["sources"]["CON"] = config["sources"].pop("sales_pack")
        for step in config["steps"].values():
            if step.get("source") == "sales_pack":
                step["source"] = "CON"
        write_configuration(self.app.root / "reports/monthly_sales", config)
        with self.assertRaisesRegex(ValueError, "Windows|filename"):
            self.app.launch("monthly_sales", "2026-10")
        self.assertIsNone(self.app.execution.api)
        self.assertEqual(list((self.app.root / "runs").glob("*.json")), [])

    def test_output_preferences_validate_the_configured_source_filename(self):
        config = self.app.report("monthly_sales")["configuration"]
        config["sources"]["sales_pack"].update(
            {
                "filename_mode": "custom",
                "output_filename": "bad:name.xlsx",
            }
        )
        write_configuration(self.app.root / "reports/monthly_sales", config)
        with self.assertRaisesRegex(ValueError, "Windows|filename"):
            self.app.configure_reports({"output_root": str(self.root / "exports")})

    def test_output_preferences_resolve_source_directory_dates_before_overlap_check(
        self,
    ):
        exports = self.root / "exports"
        config = self.app.report("monthly_sales")["configuration"]
        config["sources"]["sales_pack"]["path"] = str(
            exports
            / "monthly_sales"
            / "2026-{{ reporting_period.calendar_end:MM }}"
            / "sources"
            / "Original.xlsx"
        )
        write_configuration(self.app.root / "reports/monthly_sales", config)

        with self.assertRaisesRegex(ValueError, "overlap|original"):
            self.app.configure_reports(
                {
                    "output_root": str(exports),
                    "output_template": "{report}/{period}/{stage}",
                }
            )

    def test_output_preferences_preserve_scoped_source_path_while_resolving_dates(self):
        config = self.app.report("monthly_sales")["configuration"]
        config["sources"]["sales_pack"]["path"] = (
            "{{ source }}/{{ reporting_period.calendar_end:MMDDYYYY }}/Original.xlsx"
        )
        config["sources"]["sales_pack"]["filename_mode"] = "original"
        write_configuration(self.app.root / "reports/monthly_sales", config)

        self.app.configure_reports({"output_root": str(self.root / "exports")})

    def test_output_folder_cannot_overlap_report_definitions(self):
        before = self.app.library.describe()
        with self.assertRaisesRegex(ValueError, "protected|overlap"):
            self.app.configure_reports({"output_root": str(self.app.root / "reports")})
        self.assertEqual(self.app.library.describe(), before)
