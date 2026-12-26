"""Interrupted dbt runs clean up even when Windows tree termination times out."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from report_workbench.dbt_cli import run_model


class DbtInterruptionTest(unittest.TestCase):
    def test_taskkill_timeout_preserves_interruption_and_waits_for_child(self):
        process = Mock(pid=123)
        process.wait.side_effect = [KeyboardInterrupt(), None]
        process.poll.return_value = None
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("report_workbench.dbt_cli.os.name", "nt"),
            patch("report_workbench.dbt_cli.subprocess.Popen", return_value=process),
            patch(
                "report_workbench.dbt_cli.subprocess.run",
                side_effect=subprocess.TimeoutExpired("taskkill", 10),
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            run_model(Path(directory), Path(directory) / "artifacts", "summary", {})
        process.kill.assert_called_once()
        self.assertEqual(process.wait.call_count, 2)
