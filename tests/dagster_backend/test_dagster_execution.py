"""The production GraphQL adapter runs actual report snapshots and partial reruns."""

import tempfile
import time
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook

from report_workbench.dagster_backend.runtime import DagsterRuntime
from report_workbench.dagster_backend.snapshots import SnapshotCatalog
from tests.report_helpers import SeededWorkspace as Workspace


class NativeReportTest(unittest.TestCase):
    def test_template_failure_explains_the_cell_in_run_history(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app = Workspace(root)
        self.addCleanup(app.close)
        name = "single_row_report"
        draft = app.report(name)
        folder = Path(draft["path"])
        report = draft["configuration"]["steps"]["report"]
        report.update(depends_on=["raw"], missing_output="error")
        template = Workbook()
        template.active["C3"] = "{{ data.secret_reference }}"
        template.save(folder / "template.xlsx")
        template.close()
        app.save(name, {**draft, "revision": app.report(name)["revision"]})
        run = app.launch(
            name, "2026-10", asset_ids=("source:region_metrics", "raw", "report")
        )
        result = app.wait_for_run(run["id"])
        self.assertEqual(result["status"], "FAILURE", result["console"])
        (issue,) = result["issues"]
        self.assertEqual(issue["asset_id"], "report")
        self.assertEqual(issue["code"], "template.missing_value")
        self.assertIn("Sheet!C3", issue["message"])
        self.assertNotIn("secret_reference", str(issue))
        self.assertNotIn(str(root), str(issue))

    def test_excel_failure_reaches_run_history_through_native_events(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app = Workspace(root)
        self.addCleanup(app.close)
        name = "single_row_report"
        draft = app.report(name)
        step = draft["configuration"]["steps"]["raw"]
        del step["table_name"], step["column_types"]
        step["columns"] = ["region", "missing_metric"]
        app.save(name, draft)
        run = app.launch(name, "2026-10", asset_ids=("source:region_metrics", "raw"))
        result = app.wait_for_run(run["id"])
        self.assertEqual(result["status"], "FAILURE")
        (issue,) = result["issues"]
        self.assertEqual(issue["asset_id"], "raw")
        self.assertEqual(issue["code"], "excel.table_missing")
        self.assertEqual(issue["severity"], "error")
        self.assertEqual(issue["field_path"], "columns")
        self.assertIn("missing_metric", issue["message"])
        self.assertIn("Metrics", issue["message"])
        self.assertNotIn(str(root), str(issue))
        app.close()
        reopened = Workspace(root)
        self.addCleanup(reopened.close)
        saved = reopened.run(run["id"])
        assert saved is not None
        self.assertEqual(saved["issues"], [issue])

    def test_native_multi_selection(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app = Workspace(root)
        self.addCleanup(app.close)
        name = "single_row_report"
        report = app.report(name)
        folder = Path(report["path"])
        source = root / "metrics.xlsx"
        source.write_bytes((folder / "source.xlsx").read_bytes())
        config = report["configuration"]
        config["sources"]["region_metrics"]["path"] = str(source)
        config["steps"]["report"]["depends_on"] = ["raw"]
        template = Workbook()
        template.active["A1"] = (
            "{% for row in inputs.region_metrics %}{{ row.region }}{% endfor %}"
        )
        template.save(folder / "template.xlsx")
        template.close()
        app.save(name, {**report, "revision": app.report(name)["revision"]})
        revision = app.report(name)["revision"]
        for region in ("North", "Updated"):
            if region == "Updated":
                book = load_workbook(source)
                book.active["B6"] = region
                book.save(source)
                book.close()
            run = app.launch(
                name,
                "2026-10",
                revision=revision,
                asset_ids=("report", "raw", "source:region_metrics"),
            )
            result = app.wait_for_run(run["id"])
            self.assertEqual(result["status"], "SUCCESS", result["console"])
            self.assertEqual(
                [
                    tuple(event["asset_key"])
                    for event in result["logs"]
                    if event.get("asset_key")
                ],
                [(name, "sources", "region_metrics"), (name, "raw"), (name, "report")],
            )
            self.assertNotIn("selected_region", result["nodes"])
            output = (
                root / "output/single_row_report/2026-10/reports/region_snapshot.xlsx"
            )
            rendered = load_workbook(output, data_only=True)
            try:
                self.assertEqual(rendered.active["A1"].value, region)
            finally:
                rendered.close()

    def test_full_report_and_summary_only_rerun_use_graphql_and_the_saved_snapshot(
        self,
    ):
        with tempfile.TemporaryDirectory(prefix="native report ") as directory:
            root = Path(directory)
            workspace = Workspace(root)
            runtime = DagsterRuntime(root)
            try:
                api = runtime.start()
                catalog = SnapshotCatalog(root, workspace.library)
                report = workspace.report("monthly_sales")
                prepared = catalog.prepare("monthly_sales", "local", report["revision"])
                catalog.activate(prepared)
                api.reload_location(prepared.snapshot_id)
                first = api.launch(
                    prepared, "whole-report", "2026-10", prepared.asset_keys
                )
                self.assertEqual(self.wait(api, first), "SUCCESS")
                self.assertEqual(api.find_launch("whole-report")[0].run_id, first)
                self.assertEqual(len(workspace.outputs("monthly_sales", "2026-10")), 9)

                rerun = api.launch(
                    prepared, "summary-only", "2026-10", (("monthly_sales", "summary"),)
                )
                self.assertEqual(self.wait(api, rerun), "SUCCESS")
                events, cursor = [], None
                while True:
                    page = api.events(rerun, cursor)
                    events.extend(page.events)
                    cursor = page.cursor
                    if not page.has_more:
                        break
                materialized = [
                    event["asset_key"] for event in events if event.get("asset_key")
                ]
                self.assertEqual(materialized, [("monthly_sales", "summary")])
                keys = [event["log_key"] for event in events if event.get("log_key")]
                self.assertTrue(keys)
                console = "".join(api.logs(key, None).stdout for key in keys)
                self.assertIn("Running with dbt", console)
                self.assertEqual(len(workspace.outputs("monthly_sales", "2026-10")), 9)
            finally:
                runtime.close()
                workspace.close()

    def wait(self, api, run_id):
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            run = api.get_run(run_id)
            if run.status in {"SUCCESS", "FAILURE", "CANCELED"}:
                if run.status != "SUCCESS":
                    page = api.events(run_id, None)
                    print("\n".join(event["message"] for event in page.events))
                return run.status
            time.sleep(0.2)
        self.fail("Native report did not finish")
