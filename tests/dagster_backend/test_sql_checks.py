"""Verify the native check result, exact selection and publication gate."""

import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook

from report_workbench.dagster_backend.checks import (
    blocked_by_checks,
    plan_checks,
    record_check,
)
from tests.report_helpers import SeededWorkspace


class NativeChecksTest(unittest.TestCase):
    def test_technical_errors_and_missing_results_block_only_affected_reports(self):
        config = {
            "steps": {
                "raw": {"type": "excel_table"},
                "summary": {"type": "dbt_table", "depends_on": ["raw"]},
                "report": {"type": "excel_report", "depends_on": ["summary"]},
                "independent": {"type": "excel_report"},
            },
            "checks": {"raw": {"gate": {"on_failure": "block"}}},
        }
        checks = plan_checks(config, {"report", "independent"}, None)
        entry = {"configuration": config, "checks": checks, "report_id": "sales"}
        self.assertTrue(blocked_by_checks(entry, "report"))
        record_check(
            entry, {"step_key": "sales__raw_gate", "event_type": "STEP_FAILURE"}
        )
        self.assertEqual(checks["raw:gate"]["status"], "ERROR")
        self.assertTrue(blocked_by_checks(entry, "report"))
        self.assertFalse(blocked_by_checks(entry, "independent"))

    def test_check_runs_and_partial_recovery(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app = SeededWorkspace(root)
        self.addCleanup(app.close)
        name = "single_row_report"
        report = app.report(name)
        template = Workbook()
        template.active["A1"] = (
            "{% for row in inputs.region_metrics %}{{ row.region }}{% endfor %}"
        )
        template.save(Path(report["path"]) / "template.xlsx")
        template.close()
        report = app.report(name)
        config = report["configuration"]
        delivery = root / "delivery"
        delivery.mkdir()
        config["steps"]["report"]["delivery_folder"] = str(delivery)
        config["steps"]["report"]["depends_on"] = ["raw"]
        config["checks"] = {
            "raw": {
                "control": {
                    "sql": "select count(*) as records from inputs.region_metrics"
                },
                "complete": {
                    "sql": "select region from inputs.region_metrics where region is null"
                },
            }
        }
        app.save(name, report)

        def run(**kwargs):
            launch = app.launch(name, "2026-10", **kwargs)
            return app.wait_for_run(launch["id"])

        first = run(asset_ids=("source:region_metrics", "raw", "report"))
        self.assertEqual(first["status"], "SUCCESS", first.get("console", "")[-2000:])
        self.assertEqual(first["checks"]["raw:control"]["status"], "FAILED")
        self.assertEqual(first["checks"]["raw:complete"]["status"], "PASSED")
        self.assertEqual(
            set(first["nodes"]), {"source:region_metrics", "raw", "report"}
        )
        workbook = delivery / "region_snapshot.xlsx"
        book = load_workbook(workbook)
        self.assertEqual(book.active["A1"].value, "North")
        book.close()
        original = workbook.stat().st_mtime_ns
        preview = app.execution.preview_check(
            name, "local", app.report(name)["revision"], "2026-10", "raw", "control"
        )
        self.assertEqual(preview["columns"], ["records"])
        self.assertEqual(preview["count"], 1)
        again = run(asset_id="raw", check_name="control")
        self.assertEqual(again["nodes"], {})
        self.assertEqual(again["checks"]["raw:control"]["count"], 1)
        report = app.report(name)
        report["configuration"]["checks"]["raw"]["control"]["on_failure"] = "block"
        app.save(name, report)
        blocked = run(asset_ids=("report",))
        self.assertEqual(blocked["status"], "FAILURE")
        self.assertEqual(blocked["checks"]["raw:control"]["status"], "FAILED")
        self.assertEqual(workbook.stat().st_mtime_ns, original)
        self.assertNotIn("render_attempt", blocked)
        self.assertNotIn("report", blocked.get("publications", {}))
