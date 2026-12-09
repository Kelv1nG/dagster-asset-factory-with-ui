"""Workspace now uses native Dagster for full reports and selected asset reruns."""

import tempfile
import unittest
from pathlib import Path

from tests.report_helpers import SeededWorkspace as Workspace


class ExecutionFacadeTest(unittest.TestCase):
    def test_workspace_full_report_and_selected_rerun(self):
        with tempfile.TemporaryDirectory(prefix="execution facade ") as directory:
            workspace = Workspace(Path(directory))
            try:
                first = workspace.launch("monthly_sales", "2026-10")
                run = workspace.wait_for_run(first["id"])
                self.assertEqual(run["status"], "SUCCESS", run["console"])
                self.assertEqual(set(run["nodes"].values()), {"SUCCESS"})
                rerun = workspace.launch("monthly_sales", "2026-10", asset_id="summary")
                run = workspace.wait_for_run(rerun["id"])
                self.assertEqual(run["status"], "SUCCESS", run["console"])
                self.assertEqual(run["nodes"], {"summary": "SUCCESS"})
                self.assertEqual(len(workspace.outputs("monthly_sales", "2026-10")), 6)
                self.assertEqual(run["backend"], "dagster-api")
            finally:
                workspace.close()
