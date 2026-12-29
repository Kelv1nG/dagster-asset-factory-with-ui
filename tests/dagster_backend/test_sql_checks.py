"""Verify the native check result, exact selection and publication gate."""

import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook

from report_workbench.dagster_backend.checks import (
    blocked_by_checks,
    check_inputs,
    plan_checks,
    record_check,
)
from report_workbench.dagster_backend.models import UpstreamRebuildRequired
from tests.report_helpers import SeededWorkspace


class NativeChecksTest(unittest.TestCase):
    def test_unavailable_comparison_skips_only_its_warning_during_an_asset_run(self):
        sql = """
            WITH expected AS (
                SELECT count(*) n FROM "Inputs"."Control" WHERE dt >= $partition_start
            )
            SELECT * FROM expected WHERE n <> (SELECT count(*) FROM processed.result)
            AND 'inputs.data' <> '' -- inputs.data is not a comparison
        """
        config = {
            "steps": {
                "tab1": {"type": "excel_table", "target_table": "inputs.control"},
                "tab2": {"type": "excel_table", "target_table": "inputs.data"},
                "processtab": {
                    "type": "dbt_table",
                    "target_table": "processed.result",
                    "depends_on": ["tab2"],
                },
            },
            "checks": {
                "processtab": {
                    "compare": {"sql": sql},
                    "local": {"sql": "select * from processed.result where false"},
                }
            },
        }
        selected = {"processtab"}
        checks = plan_checks(config, selected, None)
        context = {"configuration": config, "node_revisions": {"tab1": "r"}}
        state = {"nodes": {}, "validated": {}}
        self.assertEqual(check_inputs(state, context, selected, checks), {})
        self.assertEqual(checks["processtab:compare"]["status"], "SKIPPED")
        self.assertEqual(checks["processtab:compare"]["missing_inputs"], ["tab1"])
        self.assertEqual(checks["processtab:local"]["status"], "QUEUED")
        state["nodes"]["tab1"] = "SUCCESS"
        state["validated"]["tab1"] = {
            "revision": "r",
            "inputs": {},
            "fingerprint": "verified",
            "table": "inputs.control",
        }
        checks = plan_checks(config, selected, None)
        self.assertEqual(
            check_inputs(state, context, selected, checks), {"tab1": "verified"}
        )
        self.assertEqual(checks["processtab:compare"]["status"], "QUEUED")
        self.assertEqual(config["steps"]["processtab"]["depends_on"], ["tab2"])
        state["validated"]["tab1"]["revision"] = "stale"
        checks = plan_checks(config, selected, None)
        self.assertEqual(check_inputs(state, context, selected, checks), {})
        self.assertEqual(checks["processtab:compare"]["status"], "SKIPPED")

        # Standalone checks / preview and mandatory gates still require verified inputs.
        only = plan_checks(config, set(), ("processtab", "compare"))
        with self.assertRaises(UpstreamRebuildRequired) as caught:
            check_inputs(state, context, set(), only)
        self.assertEqual(caught.exception.asset_ids, ["processtab", "tab1"])
        config["checks"]["processtab"]["gate"] = {
            "sql": sql,
            "on_failure": "block",
        }
        with self.assertRaises(UpstreamRebuildRequired) as caught:
            check_inputs(state, context, selected, plan_checks(config, selected, None))
        self.assertEqual(caught.exception.asset_ids, ["tab1"])

    def test_selected_processing_runs_when_its_only_warning_input_is_missing(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app = SeededWorkspace(root)
        self.addCleanup(app.close)
        name = "single_row_report"
        report = app.report(name)
        config = report["configuration"]
        config["steps"]["control"] = dict(
            config["steps"]["raw"], target_table="inputs.control"
        )
        config["checks"] = {
            "raw": {
                "compare": {
                    "sql": "select region from inputs.region_metrics except select region from inputs.control",
                    "on_failure": "warn",
                }
            }
        }
        app.save(name, report)
        selected = ("source:region_metrics", "raw", "selected_region")
        launch = app.launch(name, "2026-10", asset_ids=selected)
        result = app.wait_for_run(launch["id"])
        self.assertEqual(result["status"], "SUCCESS", result.get("console", "")[-2000:])
        self.assertEqual(result["nodes"], dict.fromkeys(selected, "SUCCESS"))
        self.assertEqual(result["checks"]["raw:compare"]["status"], "SKIPPED")
        self.assertEqual(result["checks"]["raw:compare"]["missing_inputs"], ["control"])

    def test_preview_and_run_check_infer_table_from_another_schema(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app = SeededWorkspace(root)
        self.addCleanup(app.close)
        name = "single_row_report"
        report = app.report(name)
        config = report["configuration"]
        config["steps"]["control"] = dict(
            config["steps"]["raw"], target_table="inputs.control"
        )
        config["checks"] = {
            "selected_region": {
                "compare": {
                    "sql": """select region from processed.selected_region
                      except select region from inputs.control"""
                }
            }
        }
        saved = app.save(name, report)
        launch = app.launch(
            name,
            "2026-10",
            asset_ids=("source:region_metrics", "raw", "control", "selected_region"),
        )
        first = app.wait_for_run(launch["id"])
        self.assertEqual(first["status"], "SUCCESS", first.get("console", "")[-2000:])
        self.assertEqual(first["checks"]["selected_region:compare"]["status"], "PASSED")
        preview = app.execution.preview_check(
            name, "local", saved["revision"], "2026-10", "selected_region", "compare"
        )
        self.assertEqual(preview["count"], 0)
        launch = app.launch(
            name, "2026-10", asset_id="selected_region", check_name="compare"
        )
        again = app.wait_for_run(launch["id"])
        self.assertEqual(again["nodes"], {})
        self.assertEqual(again["checks"]["selected_region:compare"]["status"], "PASSED")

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
        monitoring = root / "output" / name / "2026-10" / "monitoring"

        def summary(launch):
            path = monitoring / "history" / (launch["id"] + ".json")
            return json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(summary(first)["quality"]["status"], "WARNING")
        self.assertEqual(summary(first)["outputs"][0]["status"], "PUBLISHED")
        self.assertFalse((monitoring / "latest_asset_checks.json").exists())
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
        self.assertEqual(summary(again)["scope"], "check")
        self.assertEqual(summary(again)["outputs"], [])
        report = app.report(name)
        report["configuration"]["checks"]["raw"]["control"]["on_failure"] = "block"
        app.save(name, report)
        blocked = run(asset_ids=("report",))
        self.assertEqual(blocked["status"], "FAILURE")
        self.assertEqual(blocked["checks"]["raw:control"]["status"], "FAILED")
        self.assertEqual(workbook.stat().st_mtime_ns, original)
        self.assertNotIn("render_attempt", blocked)
        self.assertNotIn("report", blocked.get("publications", {}))
        self.assertEqual(summary(blocked)["outputs"][0]["status"], "BLOCKED")
        self.assertFalse((monitoring / "latest_asset_checks.json").exists())
