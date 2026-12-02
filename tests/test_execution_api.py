"""Our REST API forwards single-asset runs and cancellation to the workspace."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from report_workbench.workspace import Workspace
from tests.test_ui import http


class ExecutionApiTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workspace = Workspace(Path(directory.name))
        self.addCleanup(self.workspace.close)

    def test_run_request_preserves_the_selected_asset(self):
        with patch.object(
            self.workspace, "launch", return_value={"id": "run"}
        ) as launch:
            status, body = http(
                self.workspace,
                "/api/runs",
                "POST",
                {
                    "report_id": "monthly_sales",
                    "month": "2026-10",
                    "asset_id": "summary",
                },
            )
        self.assertEqual(status, 200, body)
        launch.assert_called_once_with(
            "monthly_sales", "2026-10", "local", None, asset_id="summary"
        )

    def test_cancel_route_uses_the_application_launch_id(self):
        with patch.object(
            self.workspace,
            "cancel",
            create=True,
            return_value={"id": "run", "status": "CANCELING"},
        ) as cancel:
            status, body = http(self.workspace, "/api/runs/run/cancel", "POST")
        self.assertEqual(status, 200, body)
        cancel.assert_called_once_with("run")
