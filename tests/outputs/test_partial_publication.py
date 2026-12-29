"""Workbench must distinguish a previous workbook from the current report inputs."""

import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path

import duckdb
from openpyxl import load_workbook

from tests.report_helpers import SeededWorkspace


class PartialReportTest(unittest.TestCase):
    def test_selected_failure_preserves_independent_data(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app = SeededWorkspace(root)
        self.addCleanup(app.close)
        name = "single_row_report"
        draft = app.report(name)
        steps = draft["configuration"]["steps"]
        steps["report"]["depends_on"].append("raw")
        delivery = root / "delivery"
        delivery.mkdir()
        steps["other"] = {
            **steps["report"],
            "output_filename": "other.xlsx",
            "delivery_folder": str(delivery),
        }
        template = Path(draft["path"]) / "template.xlsx"
        workbook = load_workbook(template)
        workbook.active["A20"] = (
            "{% for row in inputs.region_metrics %}{{ row.region }}{% endfor %}"
        )
        workbook.save(template)
        workbook.close()
        app.save(name, {**draft, "revision": app.report(name)["revision"]})

        def run(*ids):
            item = app.launch(name, "2026-10", asset_ids=ids)
            return app.wait_for_run(item["id"], timeout=180)

        first = run("raw", "source:region_metrics")
        self.assertEqual(first["status"], "SUCCESS", first["console"])
        self.assertCountEqual(first["nodes"], ["raw", "source:region_metrics"])
        done = run("report", "selected_region")
        self.assertEqual(done["status"], "SUCCESS", done["console"])
        self.assertEqual(
            done["nodes"], {"selected_region": "SUCCESS", "report": "SUCCESS"}
        )
        inputs = done["publications"]["report"]["inputs"]
        self.assertEqual(inputs["raw"]["status"], "reused")
        self.assertEqual(inputs["selected_region"]["status"], "success")
        output = root / "output/single_row_report/2026-10/reports/region_snapshot.xlsx"
        complete = load_workbook(output, data_only=True)
        try:
            self.assertEqual(complete.active["C6"].value, 1250)
            self.assertEqual(complete.active["A20"].value, "North")
        finally:
            complete.close()
        before = output.read_bytes()
        # A new session must recover only the verified external input.
        app.close()
        app = SeededWorkspace(root)
        self.addCleanup(app.close)
        draft = app.report(name)
        draft["sql"]["selected_region"] = "select * from inputs.region_metrics"
        app.save(name, draft)
        failed = run("report", "selected_region")
        self.assertEqual(failed["status"], "FAILURE")
        self.assertEqual(failed["render_attempt"]["reports"], ["report"])
        self.assertEqual(
            [(issue["asset_id"], issue["code"]) for issue in failed["issues"]],
            [("selected_region", "sql.row_count")],
        )
        inputs = failed["publications"]["report"]["inputs"]
        self.assertEqual(inputs["selected_region"]["status"], "failed")
        self.assertEqual(inputs["raw"]["status"], "reused")
        self.assertEqual(output.read_bytes(), before)
        self.assertFalse((delivery / "other.xlsx").exists())
        self.assertFalse((output.parent / "other.partial.xlsx").exists())
        book = load_workbook(output.with_suffix(".partial.xlsx"))
        try:
            self.assertEqual(book.active["A20"].value, "North")
            self.assertEqual(
                book.active["C6"].value, "{{ data.selected_region.actual_sales }}"
            )
        finally:
            book.close()

    def test_failed_single_row_then_selected_render_never_reuses_old_table(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
            root = Path(folder)
            delivery = root / "delivery"
            delivery.mkdir()
            app = SeededWorkspace(root / "sandbox")
            stack.callback(app.close)
            name = "single_row_report"
            draft = app.report(name)
            config = draft["configuration"]
            config["checks"] = {
                "raw": {
                    "regions": {
                        "sql": "select * from inputs.region_metrics where region is null"
                    }
                }
            }
            report = config["steps"]["report"]
            report["depends_on"].append("raw")
            report["delivery_folder"] = str(delivery)
            template = Path(draft["path"]) / "template.xlsx"
            book = load_workbook(template)
            book.active["A20"] = (
                "{% for row in inputs.region_metrics %}{{ row.region }}{% endfor %}"
            )
            book.save(template)
            book.close()
            app.save(name, {**draft, "revision": app.report(name)["revision"]})

            def run(asset=None):
                item = app.launch(name, "2026-10", asset_id=asset)
                return app.wait_for_run(item["id"], timeout=180)

            first = run()
            self.assertEqual(first["status"], "SUCCESS", first["console"])
            output = (
                root
                / "sandbox/output/single_row_report/2026-10/reports/region_snapshot.xlsx"
            )
            previous = output.read_bytes()
            latest = output.parent.parent / "monitoring/latest_asset_checks.json"
            initial = json.loads(latest.read_text(encoding="utf-8"))
            self.assertEqual(initial["quality"]["status"], "PASSED")
            self.assertEqual(initial["outputs"][0]["status"], "PUBLISHED")
            self.assertEqual((delivery / output.name).read_bytes(), previous)
            draft = app.report(name)
            draft["sql"]["selected_region"] = "select * from inputs.region_metrics"
            app.save(name, draft)
            failed = run()
            self.assertEqual(failed["status"], "FAILURE")
            self.assertEqual(failed["nodes"]["selected_region"], "FAILURE")
            self.assertEqual(failed["nodes"]["report"], "SUCCESS", failed["console"])
            self.assertIn("render_attempt", failed)
            partial = output.with_suffix(".partial.xlsx")
            summary = json.loads(latest.read_text(encoding="utf-8"))
            self.assertEqual(summary["launch_id"], failed["id"])
            self.assertEqual(summary["execution"]["status"], "FAILURE")
            self.assertEqual(summary["outputs"][0]["status"], "PARTIAL")
            self.assertTrue(summary["outputs"][0]["path"].endswith(partial.name))
            self.assertEqual(len(list((latest.parent / "history").glob("*.json"))), 2)
            for result in (failed, run("report")):
                self.assertEqual(
                    result["publications"]["report"]["inputs"]["raw"]["status"],
                    "success" if result is failed else "reused",
                )
                detail = result["publications"]["report"]
                self.assertTrue(detail["partial"])
                self.assertEqual(
                    detail["inputs"]["selected_region"]["status"], "failed"
                )
                self.assertTrue(detail["diagnostics"])
                self.assertEqual(result["deliveries"], [])
                self.assertEqual(output.read_bytes(), previous)
                self.assertEqual((delivery / output.name).read_bytes(), previous)
                self.assertFalse((delivery / partial.name).exists())
                book = load_workbook(partial)
                try:
                    self.assertEqual(
                        book.active["C6"].value,
                        "{{ data.selected_region.actual_sales }}",
                    )
                    self.assertEqual(book.active["A20"].value, "North")
                finally:
                    book.close()
            outputs = [
                item
                for item in app.outputs(name, "2026-10")
                if item["stage"] == "reports"
            ]
            self.assertEqual(
                {item["name"] for item in outputs}, {output.name, partial.name}
            )
            self.assertTrue(all(item["available"] for item in outputs))
            draft = app.report(name)
            draft["configuration"]["steps"]["report"]["delivery_policy"] = (
                "include_partial"
            )
            app.save(name, draft)
            delivered = run("report")
            self.assertEqual(delivered["deliveries"][0]["status"], "delivered")
            self.assertEqual(
                (delivery / partial.name).read_bytes(), partial.read_bytes()
            )
            self.assertEqual((delivery / output.name).read_bytes(), previous)

            # A table modified outside the recorded step is not valid simply
            # because its name and columns still match.
            database = app.root / "workspaces/single_row_report/2026-10/data.duckdb"
            with duckdb.connect(str(database)) as connection:
                connection.execute(
                    "update inputs.region_metrics set region = 'unexpected'"
                )
            empty = run("report")
            info = empty["publications"]["report"]
            self.assertEqual(json.loads(latest.read_text(encoding="utf-8")), summary)
            self.assertEqual(info["inputs"]["raw"]["status"], "stale")
            self.assertCountEqual(info["missing_inputs"], ["raw", "selected_region"])
            book = load_workbook(partial)
            try:
                self.assertIn(
                    "{% for row in inputs.region_metrics", book.active["A20"].value
                )
            finally:
                book.close()
            self.assertEqual(output.read_bytes(), previous)
