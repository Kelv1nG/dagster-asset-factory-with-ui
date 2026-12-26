"""Shared report definitions stay separate from each analyst's execution data."""

import json
import os
import shutil
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import yaml
from openpyxl import load_workbook

from report_workbench.reports.library import (
    ReportConflict,
    copy_bundle,
    report_lock,
    write_configuration,
)
from tests.report_helpers import BUNDLE, directory_link
from tests.report_helpers import SeededWorkspace as Workspace
from tests.support.api import http


class SharedReportTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.shared = self.root / "team-reports"
        shutil.copytree(BUNDLE, self.shared / "monthly_sales")
        self.workspace = Workspace(self.root / "analyst-a")
        self.addCleanup(self.workspace.close)
        self.settings = {
            "shared_reports_path": str(self.shared),
            "default_location": "shared",
        }
        self.workspace.configure_reports(self.settings)

    def test_saved_report_uses_workbench_component_type(self):
        draft = self.workspace.report("monthly_sales", "shared")
        draft["sql"]["summary"] = "select 'East' as region, 10 as sales_amount"
        self.workspace.save("monthly_sales", draft, "shared")
        saved = yaml.safe_load(
            (self.shared / "monthly_sales/defs.yaml").read_text(encoding="utf-8")
        )
        self.assertEqual(
            saved["type"], "report_workbench.components.report.ReportComponent"
        )

    def test_renamed_sql_asset_saves_and_reloads_with_its_model_file(self):
        draft = self.workspace.report("monthly_sales", "shared")
        config = draft["configuration"]
        config["steps"]["regional_summary"] = config["steps"].pop("summary")
        for step in config["steps"].values():
            if "depends_on" in step:
                step["depends_on"] = [
                    "regional_summary" if parent == "summary" else parent
                    for parent in step["depends_on"]
                ]
        draft["sql"]["regional_summary"] = draft["sql"].pop("summary")
        draft["layout"] = {"regional_summary": {"x": 400, "y": 100}}

        saved = self.workspace.save("monthly_sales", draft, "shared")
        self.assertNotIn("summary", saved["configuration"]["steps"])
        self.assertEqual(
            saved["configuration"]["steps"]["report"]["depends_on"],
            ["regional_summary", "product_catalog", "regional_targets", "totals"],
        )
        self.assertEqual(
            saved["sql"]["regional_summary"], draft["sql"]["regional_summary"]
        )
        self.assertEqual(saved["layout"], draft["layout"])
        self.assertTrue(
            (self.shared / "monthly_sales/dbt/models/summary.sql").is_file()
        )
        reloaded = self.workspace.report("monthly_sales", "shared")
        self.assertEqual(reloaded["configuration"], saved["configuration"])
        self.assertEqual(reloaded["sql"], saved["sql"])
        self.assertEqual(reloaded["layout"], saved["layout"])

    def test_settings_persist_and_same_ids_in_shared_and_local_remain_distinct(self):
        reopened = Workspace(self.workspace.root)
        overview = reopened.overview()
        self.assertEqual(overview["report_settings"]["default_location"], "shared")
        self.assertEqual(
            overview["report_settings"]["shared_reports_path"], str(self.shared)
        )
        self.assertEqual(
            {(report["location"], report["id"]) for report in overview["reports"]},
            {
                ("shared", "monthly_sales"),
                ("local", "monthly_sales"),
                ("local", "single_row_report"),
            },
        )
        self.assertEqual(
            reopened.report("monthly_sales", "shared")["location"], "shared"
        )
        self.assertTrue(
            reopened.report("monthly_sales", "local")["path"].startswith(
                str(reopened.root)
            )
        )

    def test_stale_shared_save_returns_conflict_without_overwriting_another_analyst(
        self,
    ):
        other = Workspace(self.root / "analyst-b")
        other.configure_reports(self.settings)
        first = self.workspace.report("monthly_sales", "shared")
        stale = other.report("monthly_sales", "shared")
        first["sql"]["summary"] = "select 'East' as region, 10 as sales_amount"
        saved = self.workspace.save("monthly_sales", first, "shared")
        self.assertNotEqual(saved["revision"], stale["revision"])
        stale["sql"]["summary"] = "select 'West' as region, 99 as sales_amount"
        status, body = http(
            other, "/api/report?report=monthly_sales&location=shared", "PUT", stale
        )
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body)["code"], "report_conflict")
        self.assertEqual(
            self.workspace.report("monthly_sales", "shared")["sql"], saved["sql"]
        )

    def test_changed_template_and_simultaneous_saves_are_detected(self):
        stale = self.workspace.report("monthly_sales", "shared")
        template = self.shared / "monthly_sales/template.xlsx"
        book = load_workbook(template)
        book.active["A1"] = "Changed by another analyst"
        book.save(template)
        book.close()
        with self.assertRaises(ReportConflict):
            self.workspace.save("monthly_sales", stale, "shared")
        fresh = self.workspace.report("monthly_sales", "shared")
        with (
            report_lock(self.shared / "monthly_sales"),
            self.assertRaises(ReportConflict),
        ):
            self.workspace.save("monthly_sales", fresh, "shared")

    def test_external_edit_during_validation_rejects_save_before_any_writes(self):
        folder = self.shared / "monthly_sales"
        draft = self.workspace.report("monthly_sales", "shared")
        draft["sql"]["summary"] = "select 1"
        draft["layout"] = {"summary": {"x": 200, "y": 100}}
        original = (folder / "defs.yaml").read_bytes()
        model = folder / "dbt/models/summary.sql"

        def edit_during_validation(_configuration):
            with self.assertRaises(ReportConflict), report_lock(folder):
                self.fail("Validation must run under the report lock")
            model.write_bytes(b"select 2")

        with self.assertRaises(ReportConflict):
            self.workspace.library.save(
                "monthly_sales", draft, "shared", edit_during_validation
            )
        self.assertEqual(model.read_bytes(), b"select 2")
        self.assertEqual((folder / "defs.yaml").read_bytes(), original)
        self.assertFalse((folder / ".ui-layout.json").exists())

    def test_local_copy_preserves_unsaved_draft_without_editing_shared_report(self):
        draft = self.workspace.report("monthly_sales", "shared")
        original = draft["sql"]["summary"]
        draft["sql"]["summary"] = (
            "select 'Local experiment' as region, 5 as sales_amount"
        )
        draft["layout"] = {"summary": {"x": 20, "y": 90}}
        before = deepcopy(draft)
        result = self.workspace.duplicate(
            "my_sales", "monthly_sales", "shared", "local", draft
        )
        self.assertEqual(result["location"], "local")
        copied = self.workspace.report("my_sales", "local")
        self.assertEqual(copied["configuration"]["report_id"], "my_sales")
        self.assertEqual(copied["sql"], draft["sql"])
        self.assertEqual(copied["layout"], before["layout"])
        self.assertEqual(draft, before)
        self.assertEqual(
            self.workspace.report("monthly_sales", "shared")["revision"],
            before["revision"],
        )
        self.assertEqual(
            self.workspace.report("monthly_sales", "shared")["sql"]["summary"], original
        )
        self.assertTrue(
            (self.workspace.root / "reports/my_sales/template.xlsx").is_file()
        )

    def test_excel_marker_settings_survive_save_reload_and_duplicate(self):
        draft = self.workspace.report("monthly_sales", "shared")
        raw = draft["configuration"]["steps"]["raw"]
        raw.update(stop_before="END", marker_header="transaction_id")
        self.workspace.save("monthly_sales", draft, "shared")

        reloaded = self.workspace.report("monthly_sales", "shared")
        reloaded_raw = reloaded["configuration"]["steps"]["raw"]
        self.assertEqual(reloaded_raw["stop_before"], "END")
        self.assertEqual(reloaded_raw["marker_header"], "transaction_id")

        self.workspace.duplicate("my_sales", "monthly_sales", "shared", "local")
        copied = self.workspace.report("my_sales", "local")
        copied_raw = copied["configuration"]["steps"]["raw"]
        self.assertEqual(copied_raw["stop_before"], "END")
        self.assertEqual(copied_raw["marker_header"], "transaction_id")

    def test_unavailable_share_keeps_local_reports_usable_without_changing_settings(
        self,
    ):
        shutil.rmtree(self.shared)
        overview = self.workspace.overview()
        self.assertTrue(overview["warnings"])
        self.assertEqual(overview["reports"][0]["location"], "local")
        self.assertEqual(overview["report_settings"]["default_location"], "shared")
        self.assertFalse(self.shared.exists())
        with self.assertRaises(ValueError):
            self.workspace.configure_reports(
                {
                    "shared_reports_path": str(self.root / "typo"),
                    "default_location": "shared",
                }
            )

    def test_absolute_paths_inside_bundle_are_rebased_into_snapshot(self):
        source = self.shared / "monthly_sales"
        data = self.workspace.report("monthly_sales", "shared")
        configuration = data["configuration"]
        configuration["sources"]["sales_pack"]["path"] = str(source / "source.xlsx")
        configuration["steps"]["report"]["template_path"] = str(
            source / "template.xlsx"
        )
        configuration["steps"]["summary"]["project_dir"] = str(source / "dbt")
        snapshot = self.root / "snapshot"
        copied = copy_bundle(source, snapshot, data)
        for path in (
            copied["sources"]["sales_pack"]["path"],
            copied["steps"]["report"]["template_path"],
            copied["steps"]["summary"]["project_dir"],
        ):
            self.assertTrue((snapshot / path).resolve().is_relative_to(snapshot))

    def test_read_and_snapshot_reject_a_bundle_while_another_save_is_in_progress(self):
        folder = self.shared / "monthly_sales"
        data = self.workspace.report("monthly_sales", "shared")
        with report_lock(folder):
            with self.assertRaises(ReportConflict):
                self.workspace.report("monthly_sales", "shared")
            with self.assertRaises(ReportConflict):
                copy_bundle(folder, self.root / "snapshot", data)
        self.assertFalse((self.root / "snapshot").exists())

    def test_first_save_during_copy_rejects_and_removes_the_incomplete_copy(self):
        folder = self.shared / "monthly_sales"
        data = self.workspace.report("monthly_sales", "shared")
        snapshot = self.root / "snapshot"

        def start_first_save(destination, configuration):
            with report_lock(folder):
                pass
            write_configuration(destination, configuration)

        with (
            patch(
                "report_workbench.reports.library.write_configuration", start_first_save
            ),
            self.assertRaises(ReportConflict),
        ):
            copy_bundle(folder, snapshot, data)
        self.assertFalse(snapshot.exists())

    def test_home_references_use_the_same_paths_for_snapshot_and_revision(self):
        folder = self.shared / "monthly_sales"
        data = self.workspace.report("monthly_sales", "shared")
        template = self.root / "external-template.xlsx"
        shutil.copy2(folder / "template.xlsx", template)
        data["configuration"]["steps"]["report"]["template_path"] = str(
            Path("~") / os.path.relpath(template, Path.home())
        )
        write_configuration(folder, data["configuration"])
        loaded = self.workspace.report("monthly_sales", "shared")
        snapshot = self.root / "snapshot"
        copied = copy_bundle(folder, snapshot, loaded)
        self.assertEqual(
            (snapshot / copied["steps"]["report"]["template_path"]).read_bytes(),
            template.read_bytes(),
        )
        template.write_bytes(b"changed external template")
        self.assertNotEqual(
            self.workspace.report("monthly_sales", "shared")["revision"],
            loaded["revision"],
        )

    def test_snapshot_preserves_installed_dbt_packages_including_local_links(self):
        folder = self.shared / "monthly_sales"
        packages = folder / "dbt/dbt_packages"
        (packages / "installed/macros").mkdir(parents=True)
        (packages / "installed/macros/amount.sql").write_text(
            "{% macro amount() %}1{% endmacro %}"
        )
        local = self.root / "local-package"
        local.mkdir()
        (local / "dbt_project.yml").write_text("name: local_package\nversion: '1.0'\n")
        directory_link(packages / "local_package", local)
        data = self.workspace.report("monthly_sales", "shared")
        snapshot = self.root / "snapshot"
        copy_bundle(folder, snapshot, data)
        self.assertTrue(
            (snapshot / "dbt/dbt_packages/installed/macros/amount.sql").is_file()
        )
        copied = snapshot / "dbt/dbt_packages/local_package"
        self.assertFalse(copied.is_symlink())
        self.assertFalse(copied.is_junction())
        self.assertEqual(
            (copied / "dbt_project.yml").read_text(),
            (local / "dbt_project.yml").read_text(),
        )

    def test_read_only_shared_report_can_be_opened_and_copied_without_a_save_lock(self):
        folder = self.shared / "monthly_sales"
        folder.chmod(0o555)
        try:
            draft = self.workspace.report("monthly_sales", "shared")
            self.workspace.duplicate(
                "my_sales", "monthly_sales", "shared", "local", draft
            )
            self.assertFalse((folder / ".workbench-save.lock").exists())
            self.assertTrue(
                (self.workspace.root / "reports/my_sales/defs.yaml").exists()
            )
        finally:
            folder.chmod(0o755)

    def test_shared_execution_uses_local_snapshot_and_preserves_external_input_paths(
        self,
    ):
        folder = self.shared / "monthly_sales"
        data = self.workspace.report("monthly_sales", "shared")
        external_input = self.root / "inputs.xlsx"
        shutil.copy2(folder / "source.xlsx", external_input)
        data["configuration"]["sources"]["sales_pack"]["path"] = "../../inputs.xlsx"
        external_assets = self.root / "shared-assets"
        external_assets.mkdir()
        shutil.copy2(folder / "template.xlsx", external_assets / "template.xlsx")
        shutil.copytree(folder / "dbt", external_assets / "dbt")
        data["configuration"]["steps"]["report"]["template_path"] = (
            "../../shared-assets/template.xlsx"
        )
        data["configuration"]["steps"]["summary"]["project_dir"] = (
            "../../shared-assets/dbt"
        )
        data["sql"].pop("summary")
        saved = self.workspace.save("monthly_sales", data, "shared")
        entry = self.workspace.launch(
            "monthly_sales", "2026-10", "shared", saved["revision"]
        )
        snapshot = Path(entry["snapshot_path"])
        self.assertTrue(
            snapshot.is_relative_to(self.workspace.root / "execution/snapshots")
        )
        self.assertEqual(entry["report_location"], "shared")
        (external_assets / "dbt/models/summary.sql").write_text(
            "select * from missing_table"
        )
        book = load_workbook(external_assets / "template.xlsx")
        book.active["A1"] = "Changed after launch"
        book.save(external_assets / "template.xlsx")
        book.close()
        self.workspace.wait_for_run(entry["id"], timeout=120)
        run = self.workspace.runs()[0]
        self.assertEqual(run["status"], "SUCCESS", run["console"])
        output = (
            self.workspace.root
            / "output/shared/monthly_sales/2026-10/reports/monthly_sales.xlsx"
        )
        book = load_workbook(output, data_only=True)
        self.assertEqual(book.active["A1"].value, "Monthly sales - 2026-10")
        self.assertEqual(book.active.cell(book.active.max_row, 2).value, 1400)
        book.close()
        self.assertTrue(
            (
                self.workspace.root
                / "workspaces/shared/monthly_sales/2026-10/data.duckdb"
            ).exists()
        )
        self.assertFalse((folder / "workspaces").exists())
        self.assertEqual(
            len(self.workspace.outputs("monthly_sales", "2026-10", "shared")), 9
        )
        self.assertEqual(
            self.workspace.outputs("monthly_sales", "2026-10", "local"), []
        )


if __name__ == "__main__":
    unittest.main()
