"""Cancel the production dbt asset through native GraphQL, then rerun it."""

import tempfile
import time
import unittest
from pathlib import Path

import psutil

from tests.report_helpers import SeededWorkspace as Workspace


class NativeCancellationTest(unittest.TestCase):
    def test_cancel_running_dbt_asset_releases_database_for_a_rerun(self):
        with tempfile.TemporaryDirectory(prefix="native cancel ") as directory:
            workspace = Workspace(Path(directory))
            try:
                first = workspace.launch("monthly_sales", "2026-10")
                self.assertEqual(
                    workspace.wait_for_run(first["id"])["status"], "SUCCESS"
                )
                report = workspace.report("monthly_sales")
                original_sql = report["sql"]["summary"]
                report["sql"]["summary"] = (
                    "select sum(sin(i)) as total from range(10000000000) as t(i)"
                )
                workspace.save("monthly_sales", report)
                slow = workspace.launch("monthly_sales", "2026-10", asset_id="summary")
                child = self.wait_for_query(workspace)
                canceled = workspace.cancel(slow["id"])
                self.assertEqual(canceled["status"], "CANCELING")
                final = workspace.wait_for_run(slow["id"], timeout=30)
                self.assertEqual(final["status"], "CANCELED", final["console"])
                child.wait(timeout=10)
                report = workspace.report("monthly_sales")
                report["sql"]["summary"] = original_sql
                workspace.save("monthly_sales", report)
                rerun = workspace.launch("monthly_sales", "2026-10", asset_id="summary")
                result = workspace.wait_for_run(rerun["id"])
                self.assertEqual(result["status"], "SUCCESS", result["console"])
                self.assertEqual(result["nodes"], {"summary": "SUCCESS"})
            finally:
                workspace.close()

    def wait_for_query(self, workspace):
        tree = workspace.execution.runtime.process
        assert tree is not None
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            for process in psutil.Process(tree.pid).children(recursive=True):
                try:
                    command = process.cmdline()
                    if (
                        "report_workbench.dbt_cli" not in command
                        or "--log-path" not in command
                    ):
                        continue
                    log = Path(command[command.index("--log-path") + 1]) / "dbt.log"
                    if log.exists() and "range(10000000000)" in log.read_text(
                        encoding="utf-8", errors="replace"
                    ):
                        return process
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            time.sleep(0.1)
        self.fail("The production dbt query did not start")
