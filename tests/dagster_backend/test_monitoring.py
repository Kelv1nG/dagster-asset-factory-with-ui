import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from report_workbench.dagster_backend.graphql import DagsterApi
from report_workbench.dagster_backend.models import EventPage, NativeRun
from report_workbench.dagster_backend.monitoring import summary_ready
from report_workbench.runtime.filesystem import write_runtime_state
from tests.report_helpers import SeededWorkspace


class FinalizationTest(unittest.TestCase):
    def test_export_intent_and_final_attempt(self):
        entry: dict = {
            "status": "SUCCESS",
            "events_complete": True,
            "submission_state": "accepted",
        }
        self.assertFalse(summary_ready(entry))
        entry["summary_export"] = {"version": 1}
        for status in ("SUCCESS", "FAILURE", "CANCELED", "INTERRUPTED"):
            entry["status"] = status
            self.assertTrue(summary_ready(entry))
        entry.update(status="FAILURE", collecting_failure=True)
        self.assertFalse(summary_ready(entry))
        entry.update(
            collecting_failure=False, render_attempt={"submission_state": "unknown"}
        )
        self.assertFalse(summary_ready(entry))
        entry.update(
            events_complete=False, render_attempt={"submission_state": "accepted"}
        )
        self.assertFalse(summary_ready(entry))
        entry["render_attempt"]["submission_state"] = "rejected"
        self.assertTrue(summary_ready(entry))
        entry["summary_export"]["complete"] = True
        self.assertFalse(summary_ready(entry))


class MonitoringServiceTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.app = SeededWorkspace(self.root)
        self.addCleanup(self.app.close)
        self.service = self.app.execution
        self.api = Mock(spec=DagsterApi)
        self.service.api = self.api
        self.api.launch.return_value = "native"
        self.api.get_run.return_value = NativeRun(
            "native", "SUCCESS", {}, 10, 20, 9, ()
        )
        self.event = {"check": "raw:control", "passed": False, "count": 2, "time": 12}
        self.api.events.return_value = EventPage([self.event], "final", False)
        self.name = "single_row_report"
        self.folder = self.root / "output" / self.name / "2026-10" / "monitoring"
        self.latest = self.folder / "latest_asset_checks.json"
        self.configure(True)

    def configure(self, checks):
        draft = self.app.report(self.name)
        if checks:
            draft["configuration"]["checks"] = {
                "raw": {"control": {"sql": "select * from inputs.region_metrics"}}
            }
        else:
            draft["configuration"].pop("checks", None)
        self.app.save(self.name, draft)

    def launch(self, **kwargs):
        return self.service.launch(self.name, "2026-10", **kwargs)["id"]

    def test_paged_run_then_remove_checks(self):
        launch = self.launch()
        self.api.events.side_effect = [
            EventPage([], str(n), True) for n in range(10)
        ] + [self.api.events.return_value]
        self.service.run(launch)
        self.assertFalse(self.latest.exists())
        self.service.runs()
        summary = json.loads(self.latest.read_text())
        self.assertEqual(summary["quality"]["warnings"], 1)
        self.assertEqual(summary["checks"][0]["count"], 2)
        self.assertEqual(summary["execution"]["duration_seconds"], 10)
        history = self.folder / "history" / (launch + ".json")
        self.assertEqual(history.read_bytes(), self.latest.read_bytes())
        self.api.events.side_effect = None
        self.api.events.return_value = EventPage([], "final", False)
        self.configure(False)
        self.service.run(self.launch(asset_id="source:region_metrics"))
        self.assertTrue(self.latest.exists())
        self.service.run(self.launch())
        self.assertFalse(self.latest.exists())
        self.assertTrue(history.exists())

    def test_retry_without_execution_or_delivery(self):
        launch = self.launch()

        def deny_latest(path, content):
            if path == self.latest:
                raise PermissionError("private path")
            write_runtime_state(path, content)

        with patch(
            "report_workbench.outputs.monitoring.write_runtime_state",
            side_effect=deny_latest,
        ):
            result = self.service.run(launch)
        assert result is not None
        self.assertEqual(result["status"], "SUCCESS")
        self.assertIn("asset check summary", result["engine_warning"])
        self.assertNotIn("private path", result["engine_warning"])
        self.assertFalse(self.latest.exists())
        with patch(
            "report_workbench.dagster_backend.monitoring.time.time",
            return_value=9999999999,
        ):
            final = self.service.runs()[0]
        self.assertNotIn("engine_warning", final)
        self.assertTrue(self.latest.exists())
        self.api.launch.assert_called_once()
        self.api.events.assert_called_once()

    def test_failure_before_checks_and_late_retry(self):
        self.api.get_run.return_value = NativeRun(
            "native", "FAILURE", {}, 10, 20, 9, ()
        )
        self.api.events.return_value = EventPage([], "final", False)
        old = self.launch()
        with patch(
            "report_workbench.dagster_backend.monitoring.write_summary",
            side_effect=OSError(),
        ):
            self.service.run(old)
        self.configure(False)
        self.service.run(self.launch())
        with patch(
            "report_workbench.dagster_backend.monitoring.time.time",
            return_value=9999999999,
        ):
            self.service.runs()
        self.assertFalse(self.latest.exists())
        recorded = json.loads((self.folder / "history" / (old + ".json")).read_text())
        self.assertEqual(recorded["quality"]["status"], "NOT_EVALUATED")
        self.assertEqual(recorded["execution"]["status"], "FAILURE")

    def test_rejected_launch_still_has_configured_checks(self):
        self.api.launch.side_effect = ValueError("private detail")
        with self.assertRaisesRegex(ValueError, "private detail"):
            self.launch()
        self.service.runs()
        content = self.latest.read_text(encoding="utf-8")
        self.assertNotIn("private detail", content)
        summary = json.loads(content)
        self.assertEqual(summary["quality"]["status"], "NOT_EVALUATED")
        self.assertEqual(summary["checks"][0]["name"], "control")
        self.assertIsNone(summary["checks"][0]["count"])
        self.assertIsNone(summary["execution"]["started_at"])

    def test_pending_summary_outside_recent_history_recovers_on_restart(self):
        # The slot reserved by a batch child uses the same launch journal.
        launch = self.launch(launch_id="f" * 32)
        (entry,) = self.service.entries()
        entry.update(status="SUCCESS", events_complete=True, logs_complete=True)
        entry["checks"]["raw:control"].update(status="PASSED", count=0)
        self.service.write(entry)
        for i in range(31):
            # Simulate newer legacy journals which never requested exports.
            old = {k: v for k, v in entry.items() if k != "summary_export"}
            old.update(id=f"{i:032x}", created_at=f"2099-01-01T00:00:{i:02d}+00:00")
            self.service.write(old)
        self.app.close()
        reopened = SeededWorkspace(self.root)
        self.addCleanup(reopened.close)
        recent = reopened.runs()
        self.assertEqual(len(recent), 30)
        self.assertNotIn(launch, [run["id"] for run in recent])
        self.assertEqual(json.loads(self.latest.read_text())["launch_id"], launch)
        self.assertEqual(len(list((self.folder / "history").glob("*.json"))), 1)
