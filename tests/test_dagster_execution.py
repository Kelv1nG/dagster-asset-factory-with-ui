"""The production GraphQL adapter runs actual report snapshots and partial reruns."""

import tempfile
import time
import unittest
from pathlib import Path

from report_workbench.dagster_backend.runtime import DagsterRuntime
from report_workbench.dagster_backend.snapshots import SnapshotCatalog
from tests.report_helpers import SeededWorkspace as Workspace


class NativeReportTest(unittest.TestCase):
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
                self.assertEqual(len(workspace.outputs("monthly_sales", "2026-10")), 6)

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
                self.assertEqual(len(workspace.outputs("monthly_sales", "2026-10")), 6)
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
