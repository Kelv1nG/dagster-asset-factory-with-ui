"""Native job snapshots preserve edits, references, and Local/Shared identity."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dagster as dg
import yaml

from report_workbench.dagster_backend.definitions import load_definitions
from report_workbench.dagster_backend.snapshots import SnapshotCatalog
from report_workbench.report_library import ReportConflict, write_configuration
from tests.report_helpers import SeededWorkspace as Workspace
from tests.report_helpers import directory_link


class DagsterSnapshotsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="report snapshots ")
        self.addCleanup(directory.cleanup)
        self.workspace = Workspace(Path(directory.name) / "sandbox")
        self.addCleanup(self.workspace.close)
        self.catalog = SnapshotCatalog(self.workspace.root, self.workspace.library)

    def prepare(self, location="local"):
        report = self.workspace.report("monthly_sales", location)
        return self.catalog.prepare("monthly_sales", location, report["revision"])

    def test_snapshot_cache_reuses_revision_but_changed_sql_gets_a_new_snapshot(self):
        first = self.prepare()
        self.assertEqual(first, self.prepare())
        sql = self.workspace.root / "reports/monthly_sales/dbt/models/summary.sql"
        original = sql.read_text()
        sql.write_text(original + "\n-- changed trial\n", encoding="utf-8")
        second = self.prepare()
        self.assertNotEqual(first.snapshot_id, second.snapshot_id)
        self.assertEqual(
            (first.snapshot_path / "dbt/models/summary.sql").read_text(), original
        )
        self.assertIn(
            "changed trial",
            (second.snapshot_path / "dbt/models/summary.sql").read_text(),
        )
        with self.assertRaises(ReportConflict):
            self.catalog.prepare("monthly_sales", "local", first.revision)

    def test_output_settings_are_pinned_and_invalidate_the_snapshot_identity(self):
        first = self.prepare()
        self.workspace.configure_reports(
            {
                "output_root": str(self.workspace.root.parent / "exports"),
                "output_template": "{period}/{report}/{stage}",
            }
        )
        second = self.prepare()
        self.assertNotEqual(first.snapshot_id, second.snapshot_id)
        self.assertEqual(first.revision, second.revision)
        self.assertEqual(
            first.output_policy["root"], str(self.workspace.root / "output")
        )
        self.catalog.activate(second)
        descriptor = json.loads(
            (self.workspace.root / "execution/active.json").read_text()
        )
        self.assertEqual(
            descriptor["output_policy"]["template"], "{period}/{report}/{stage}"
        )

    def test_changing_only_excel_marker_text_gets_a_new_loadable_snapshot(self):
        draft = self.workspace.report("monthly_sales")
        draft["configuration"]["steps"]["raw"].update(
            stop_before="END", marker_header="transaction_id"
        )
        saved = self.workspace.save("monthly_sales", draft)
        first = self.prepare()

        saved["configuration"]["steps"]["raw"]["stop_before"] = "TOTAL"
        self.workspace.save("monthly_sales", saved)
        second = self.prepare()
        self.assertNotEqual(first.snapshot_id, second.snapshot_id)

        for snapshot, marker in ((first, "END"), (second, "TOTAL")):
            config = yaml.safe_load(
                (snapshot.snapshot_path / "defs.yaml").read_text(encoding="utf-8")
            )["attributes"]
            raw = config["steps"]["raw"]
            self.assertEqual(raw["stop_before"], marker)
            self.assertEqual(raw["marker_header"], "transaction_id")

        self.catalog.activate(second)
        with patch.dict(os.environ):
            dg.Definitions.validate_loadable(
                load_definitions(self.workspace.root / "execution/active.json")
            )

    def test_native_definitions_have_named_job_and_live_source_references(self):
        prepared = self.prepare()
        self.catalog.activate(prepared)
        config = yaml.safe_load((prepared.snapshot_path / "defs.yaml").read_text())[
            "attributes"
        ]
        self.assertEqual(
            config["sources"]["sales_pack"]["path"],
            str(self.workspace.root / "reports/monthly_sales/source.xlsx"),
        )
        with patch.dict(os.environ):
            definitions = load_definitions(
                self.workspace.root / "execution/active.json"
            )
            dg.Definitions.validate_loadable(definitions)
            job = definitions.resolve_job_def("workbench_report")
            self.assertEqual(job.tags["workbench/snapshot_id"], prepared.snapshot_id)
            self.assertEqual(
                os.environ["REPORT_STORAGE_ROOT"],
                str(self.workspace.root / "output"),
            )
        self.assertEqual(len(prepared.asset_keys), 6)

    def test_snapshot_keeps_workbook_date_expressions_until_the_run_month(self):
        report = self.workspace.report("monthly_sales")
        config = report["configuration"]
        named = "incoming/{{ reporting_period.calendar_end:MMDD }}/source.xlsx"
        direct = (
            "incoming/direct_{{ (reporting_period - 1M).business_end:MMDDYYYY }}.xlsx"
        )
        config["sources"]["sales_pack"]["path"] = named
        config["steps"]["raw"].pop("source", None)
        config["steps"]["raw"]["source_path"] = direct
        self.workspace.save("monthly_sales", report)

        prepared = self.prepare()
        snapshot = yaml.safe_load(
            (prepared.snapshot_path / "defs.yaml").read_text(encoding="utf-8")
        )["attributes"]
        original_folder = self.workspace.root / "reports/monthly_sales"
        self.assertEqual(
            snapshot["sources"]["sales_pack"]["path"],
            str(original_folder / named),
        )
        self.assertEqual(
            snapshot["steps"]["raw"]["source_path"],
            str(original_folder / direct),
        )
        self.catalog.activate(prepared)
        with patch.dict(os.environ):
            dg.Definitions.validate_loadable(
                load_definitions(self.workspace.root / "execution/active.json")
            )

    def test_same_report_id_in_shared_location_has_a_distinct_snapshot_and_scope(self):
        shared = self.workspace.root.parent / "shared"
        shared.mkdir()
        shutil.copytree(
            self.workspace.root / "reports/monthly_sales", shared / "monthly_sales"
        )
        self.workspace.configure_reports({"shared_reports_path": str(shared)})
        local = self.prepare()
        prepared = self.prepare("shared")
        self.assertNotEqual(local.snapshot_id, prepared.snapshot_id)
        self.catalog.activate(prepared)
        with patch.dict(os.environ):
            load_definitions(self.workspace.root / "execution/active.json")
            self.assertEqual(
                os.environ["REPORT_STORAGE_ROOT"],
                str(self.workspace.root / "output/shared"),
            )

    def test_external_template_change_invalidates_cached_snapshot(self):
        folder = self.workspace.root / "reports/monthly_sales"
        external = self.workspace.root.parent / "template.xlsx"
        shutil.copy2(folder / "template.xlsx", external)
        config = self.workspace.report("monthly_sales")["configuration"]
        config["steps"]["report"]["template_path"] = str(external)
        write_configuration(folder, config)
        first = self.prepare()
        external.write_bytes(external.read_bytes() + b"changed")
        second = self.prepare()
        self.assertNotEqual(first.snapshot_id, second.snapshot_id)
        self.assertNotEqual(
            (first.snapshot_path / "_templates/report.xlsx").read_bytes(),
            external.read_bytes(),
        )

    def test_missing_active_descriptor_loads_empty_bootstrap(self):
        definitions = load_definitions(self.workspace.root / "execution/active.json")
        self.assertEqual(list(definitions.assets or []), [])

    def test_code_location_can_load_when_an_old_destination_is_redirected(self):
        prepared = self.prepare()
        self.catalog.activate(prepared)
        root = self.workspace.root / "output"
        root.rmdir()
        moved = self.workspace.root.parent / "moved"
        moved.mkdir()
        directory_link(root, moved)
        with patch.dict(os.environ):
            definitions = load_definitions(
                self.workspace.root / "execution/active.json"
            )
            self.assertIsNotNone(definitions.resolve_job_def("workbench_report"))

    def test_descriptor_cannot_load_a_report_outside_the_snapshot_cache(self):
        descriptor = self.workspace.root / "execution/active.json"
        descriptor.parent.mkdir()
        descriptor.write_text(
            json.dumps(
                {
                    "snapshot_path": str(self.workspace.root / "reports/monthly_sales"),
                    "snapshot_id": "a" * 64,
                    "location": "local",
                }
            )
        )
        with self.assertRaisesRegex(ValueError, "snapshot"):
            load_definitions(descriptor)
