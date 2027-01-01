"""Submission journals must survive uncertain network replies and cancellation races."""

import json
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from report_workbench.dagster_backend.execution import (
    BatchReservation,
    ExecutionService,
    RunPartition,
    RunSlotBusy,
)
from report_workbench.dagster_backend.graphql import DagsterApi
from report_workbench.dagster_backend.models import (
    EngineOperationError,
    EngineUnavailable,
    EventPage,
    LogPage,
    NativeRun,
    UpstreamRebuildRequired,
)
from report_workbench.ingestion.http.authentication import load_authenticator
from report_workbench.runtime.filesystem import atomic_text
from tests.report_helpers import SeededWorkspace as Workspace


class ExecutionServiceTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workspace = Workspace(Path(directory.name))
        self.addCleanup(self.workspace.close)
        self.api = Mock(spec=DagsterApi)
        self.api.launch.return_value = "native-id"
        self.api.find_launch.return_value = []
        self.api.events.return_value = EventPage([], "cursor", False)
        self.api.logs.return_value = LogPage("", "", "0")
        self.service = ExecutionService(
            self.workspace.root, self.workspace.library, api=self.api
        )

    def test_journal_retries_transient_windows_sharing_conflicts_only(self):
        entry = {"id": "a" * 32, "backend": "dagster-api", "status": "RUNNING"}
        self.service.write(entry)
        entry["status"] = "SUCCESS"
        conflict = PermissionError("Journal open by another process")
        conflict.winerror = 5
        target = "report_workbench.runtime.filesystem.atomic_text"

        attempts = [conflict]

        def write(path, content):
            if attempts:
                raise attempts.pop()
            atomic_text(path, content)

        with patch(target, side_effect=write):
            self.service.write(entry)
        self.assertEqual(self.service.entries(), [entry])
        with patch(target, side_effect=PermissionError("denied")) as failure:
            with self.assertRaises(PermissionError):
                self.service.write(entry)
            self.assertEqual(failure.call_count, 1)

    def native(self, status="STARTED"):
        return NativeRun(
            "native-id",
            status,
            {"workbench/service_generation": "a" * 32},
            time.time(),
            time.time() if status == "SUCCESS" else None,
            time.time(),
            (("monthly_sales", "summary"),),
        )

    def test_capacity_is_limited_to_distinct_partitions_of_the_owning_batch(self):
        service = self.service
        service.active_batch = BatchReservation("batch", 2)
        entry = {
            "id": "a" * 32,
            "backend": "dagster-api",
            "status": "QUEUED",
            "submission_state": "unknown",
            "batch_id": "batch",
            "report_id": "sales",
            "report_location": "local",
            "month": "2026-10",
            "variant": "A",
        }
        service.write(entry)
        free = RunPartition("local", "sales", "2026-10", "B")
        self.assertTrue(service._has_capacity(free, "batch"))
        for owner in (None, "other"):
            self.assertFalse(service._has_capacity(free, owner))
        for conflict in (
            RunPartition("local", "sales", "2026-10", "A"),
            RunPartition("shared", "sales", "2026-10", "B"),
            RunPartition("local", "other", "2026-10", "B"),
            RunPartition("local", "sales", "2026-11", "B"),
            RunPartition("local", "sales", "2026-10", "_shared"),
            RunPartition("local", "sales", "2026-10", None),
        ):
            self.assertFalse(service._has_capacity(conflict, "batch"), conflict)
        second = {**entry, "id": "b" * 32, "variant": "C", "status": "CANCELING"}
        service.write(second)
        self.assertFalse(service._has_capacity(free, "batch"))
        service.write({**second, "status": "CANCELED"})
        self.assertTrue(service._has_capacity(free, "batch"))
        service.write({**entry, "shared_assets": ["raw"]})
        self.assertFalse(service._has_capacity(free, "batch"))
        pins = {"raw": "v1"}
        service.write(
            {
                **entry,
                "shared_assets": ["raw"],
                "shared_consumer": True,
                "shared_versions": pins,
            }
        )
        self.assertTrue(service._has_capacity(free, "batch", pins))
        self.assertFalse(service._has_capacity(free, "batch", {"raw": "v2"}))
        self.assertFalse(service._has_capacity(free, "batch"))
        self.assertFalse(
            service._has_capacity(
                RunPartition("local", "sales", "2026-10", "_shared"), "batch", pins
            )
        )

    def test_preparation_rejects_unpassed_blocking_checks_but_allows_warnings(self):
        entry = {
            "id": "b" * 32,
            "report_id": "sales",
            "report_location": "local",
            "month": "2026-10",
            "variant": "_shared",
            "shared_preparation": True,
            "events_complete": True,
            "shared_assets": ["raw"],
            "shared_versions": {"raw": "v1"},
        }
        with patch(
            "report_workbench.dagster_backend.execution.shared_selection",
            return_value=(None, entry["shared_versions"]),
        ) as selection:
            for status in ("FAILED", "SKIPPED", "QUEUED"):
                entry["checks"] = {"raw:balance": {"blocking": True, "status": status}}
                self.service.write(entry)
                with self.assertRaisesRegex(ValueError, "blocking shared check"):
                    self.service.verify_preparation(entry)
            selection.assert_not_called()
            entry["checks"] = {
                "raw:balance": {"blocking": True, "status": "PASSED"},
                "raw:quality": {"blocking": False, "status": "FAILED"},
            }
            self.service.write(entry)
            self.service.verify_preparation(entry)
            selection.assert_called_once()

    def test_batch_admission_rejects_a_changed_snapshot_before_reload(self):
        draft = self.workspace.report("monthly_sales")
        draft["configuration"]["variants"] = ["A", "B"]
        self.service.active_batch = BatchReservation("batch", 2)
        self.service.loaded_snapshot = "previous"
        self.service.write(
            {
                "id": "a" * 32,
                "backend": "dagster-api",
                "status": "RUNNING",
                "batch_id": "batch",
                "report_id": "monthly_sales",
                "report_location": "local",
                "month": "2026-10",
                "variant": "A",
                "snapshot_id": "previous",
            }
        )
        with (
            patch.object(self.service, "runs"),
            patch.object(self.service.library, "read", return_value=draft),
            patch.object(
                self.service.catalog,
                "prepare",
                return_value=Mock(snapshot_id="changed"),
            ),
            self.assertRaisesRegex(RunSlotBusy, "switching report snapshots"),
        ):
            self.service.launch(
                "monthly_sales", "2026-10", variant="B", batch_id="batch"
            )
        self.assertEqual(self.service.loaded_snapshot, "previous")
        self.api.reload_location.assert_not_called()
        self.api.launch.assert_not_called()
        self.assertIsNone(self.service._preparing)

    def test_reservation_precedes_snapshot_loading_and_releases_on_error(self):
        def check_reservation(*args, **kwargs):
            self.assertTrue(self.service.busy())
            self.assertEqual(
                self.service._preparing,
                RunPartition("local", "monthly_sales", "2026-10", None),
            )
            with self.assertRaises(RunSlotBusy):
                self.service.launch("monthly_sales", "2026-10")
            raise ValueError("snapshot unavailable")

        with (
            patch.object(
                self.service.catalog, "prepare", side_effect=check_reservation
            ),
            self.assertRaisesRegex(ValueError, "snapshot unavailable"),
        ):
            self.service.launch("monthly_sales", "2026-10")
        self.assertFalse(self.service.busy())
        self.api.launch.assert_not_called()

    def test_activation_io_failure_releases_slot_before_next_launch(self):
        with (
            patch.object(
                self.service.catalog, "activate", side_effect=OSError("locked")
            ),
            self.assertRaisesRegex(OSError, "locked"),
        ):
            self.service.launch("monthly_sales", "2026-10")
        self.api.launch.assert_not_called()
        self.assertFalse(self.service.busy())
        self.assertEqual(self.service.entries()[0]["submission_state"], "rejected")
        self.service.launch("monthly_sales", "2026-10")
        self.api.launch.assert_called_once()

    def test_recovered_identity_survives_status_outage_and_restart(self):
        ids = ("source:sales_pack", "raw")
        self.api.launch.side_effect = EngineUnavailable("Lost reply")
        with self.assertRaises(EngineUnavailable):
            self.service.launch("monthly_sales", "2026-10", asset_ids=ids)
        launch_id = self.service.entries()[0]["id"]
        self.service.cancel(launch_id)
        self.api.find_launch.return_value = [self.native()]
        self.api.get_run.side_effect = EngineUnavailable("Status unavailable")
        self.service.runs()
        self.assertEqual(self.service.entries()[0].get("dagster_run_id"), "native-id")
        reopened = ExecutionService(
            self.workspace.root, self.workspace.library, api=self.api
        )
        self.api.find_launch.reset_mock()
        self.api.get_run.side_effect = None
        self.api.get_run.return_value = self.native()
        restored = reopened.runs()[0]
        self.assertEqual(restored["resolved_asset_ids"], list(ids))
        self.assertEqual(restored["status"], "CANCELING")
        self.api.terminate.assert_called_once_with("native-id")
        self.api.find_launch.assert_not_called()
        self.api.launch.assert_called_once()

    def test_final_event_pages_keep_the_workspace_reserved(self):
        self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        self.api.get_run.return_value = self.native("SUCCESS")
        self.api.events.return_value = EventPage([], "more", True)
        self.assertFalse(self.service.runs()[0]["events_complete"])
        self.assertTrue(self.service.busy())
        with self.assertRaises(RunSlotBusy):
            self.service.launch("single_row_report", "2026-10")
        self.api.events.return_value = EventPage([], "last", False)
        self.service.runs()
        self.assertFalse(self.service.busy())
        self.api.launch.assert_called_once()

    def test_malformed_launch_reply_keeps_slot_until_one_match(self):
        self.api.launch.return_value = None
        with self.assertRaises(EngineUnavailable):
            self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        self.api.find_launch.return_value = [self.native(), self.native()]
        ambiguous = self.service.runs()[0]
        self.assertEqual(ambiguous["submission_state"], "unknown")
        self.assertIn("multiple runs", ambiguous["engine_warning"])
        self.api.get_run.assert_not_called()
        self.assertTrue(self.service.busy())
        self.api.find_launch.return_value = [self.native()]
        self.api.get_run.return_value = self.native("SUCCESS")
        self.assertEqual(self.service.runs()[0]["submission_state"], "accepted")
        self.assertFalse(self.service.busy())
        self.api.launch.assert_called_once()

    def test_one_native_selection(self):
        ids = ("summary", "raw", "source:sales_pack")
        run = self.service.launch("monthly_sales", "2026-10", asset_ids=ids)
        self.assertEqual(self.api.launch.call_count, 1)
        self.assertEqual(
            self.api.launch.call_args.args[-1],
            (
                ("monthly_sales", "sources", "sales_pack"),
                ("monthly_sales", "raw"),
                ("monthly_sales", "summary"),
            ),
        )
        self.assertEqual(run["resolved_asset_ids"], list(reversed(ids)))
        self.assertEqual(run["requested_asset_ids"], list(ids))
        self.assertEqual(run["selection_mode"], "selected")
        self.assertNotIn("input_plans", run)
        self.assertTrue(
            (self.workspace.root / "runs" / (run["id"] + ".json")).is_file()
        )

    def test_selection_retains_scope_during_ambiguous_launch_and_cancel(self):
        ids = ("source:sales_pack", "raw")
        self.api.launch.side_effect = EngineUnavailable("Lost launch response")
        with self.assertRaises(EngineUnavailable):
            self.service.launch("monthly_sales", "2026-10", asset_ids=ids)
        pending = self.service.runs()[0]
        self.assertEqual(pending["submission_state"], "unknown")
        self.assertEqual(pending["resolved_asset_ids"], list(ids))
        with self.assertRaisesRegex(ValueError, "running|submission"):
            self.service.launch("monthly_sales", "2026-10", asset_ids=ids)
        self.assertEqual(self.service.cancel(pending["id"])["status"], "CANCELING")
        self.api.find_launch.return_value = [self.native()]
        self.api.get_run.return_value = self.native()
        self.assertEqual(self.service.runs()[0]["dagster_run_id"], "native-id")
        self.api.terminate.assert_called_once_with("native-id")
        self.api.launch.assert_called_once()

    def test_selection_checks_revision_variant_and_strict_workbooks(self):
        draft = self.workspace.report("monthly_sales")
        old = draft["revision"]
        draft["configuration"]["variants"] = ["North", "South"]
        draft["configuration"]["steps"]["report"]["publication_mode"] = "strict"
        self.workspace.save("monthly_sales", draft)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.service.launch(
                "monthly_sales", "2026-10", revision=old, asset_ids=("report",)
            )
        with self.assertRaisesRegex(ValueError, "variant"):
            self.service.launch("monthly_sales", "2026-10", asset_ids=("report",))
        with self.assertRaises(UpstreamRebuildRequired):
            self.service.launch(
                "monthly_sales", "2026-10", variant="North", asset_ids=("report",)
            )
        self.api.launch.assert_not_called()
        self.assertFalse(self.service.busy())

    def test_missing_boundary_prevents_submission_and_releases_slot(self):
        with self.assertRaises(UpstreamRebuildRequired) as raised:
            self.service.launch(
                "monthly_sales", "2026-10", asset_ids=("raw", "summary")
            )
        self.assertEqual(raised.exception.asset_ids, ["source:sales_pack"])
        self.api.launch.assert_not_called()
        self.assertFalse(self.service.busy())

    def test_single_asset_launch_is_journaled_and_unknown_asset_does_not_submit(self):
        with self.assertRaisesRegex(ValueError, "asset"):
            self.service.launch("monthly_sales", "2026-10", asset_id="missing")
        self.api.launch.assert_not_called()
        entry = self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        self.assertEqual(entry["dagster_run_id"], "native-id")
        self.assertEqual(entry["asset_id"], "summary")
        self.assertEqual(
            self.api.launch.call_args.args[-1], (("monthly_sales", "summary"),)
        )
        self.assertTrue(
            (self.workspace.root / "runs" / (entry["id"] + ".json")).is_file()
        )

    def test_workspace_run_preserves_its_application_build_identity(self):
        self.workspace.execution.api = self.api
        self.api.get_run.return_value = self.native("SUCCESS")
        entry = self.workspace.launch("monthly_sales", "2026-10", asset_id="summary")
        self.assertEqual(entry["build_id"], self.workspace.build_id)
        self.assertIn("configuration", entry)
        self.assertEqual(self.workspace.runs()[0]["build_id"], self.workspace.build_id)
        self.assertNotIn("configuration", self.workspace.runs()[0])

    def test_terminal_legacy_cancel_returns_history_without_a_native_mutation(self):
        self.workspace.execution.api = self.api
        launch_id = "b" * 32
        entry = {
            "id": launch_id,
            "report_id": "monthly_sales",
            "month": "2026-10",
            "report_location": "local",
            "status": "SUCCESS",
            "created_at": "2026-12-01T00:00:00+00:00",
            "configuration": {"steps": {}},
        }
        (self.workspace.root / "runs" / (launch_id + ".json")).write_text(
            json.dumps(entry)
        )
        result = self.workspace.cancel(launch_id)
        self.assertEqual(result["status"], "SUCCESS")
        self.api.terminate.assert_not_called()

    def test_ambiguous_submission_is_not_retried_or_marked_interrupted(self):
        self.api.launch.side_effect = EngineUnavailable("Lost launch response")
        with self.assertRaises(EngineUnavailable):
            self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        runs = self.service.runs()
        self.assertEqual(runs[0]["submission_state"], "unknown")
        self.assertEqual(runs[0]["status"], "QUEUED")
        with self.assertRaisesRegex(ValueError, "running|submission"):
            self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        self.assertEqual(self.api.launch.call_count, 1)
        self.api.find_launch.return_value = [self.native()]
        self.api.get_run.return_value = self.native()
        self.assertEqual(self.service.runs()[0]["dagster_run_id"], "native-id")

    def test_cancel_intent_is_preserved_until_unknown_submission_is_reconciled(self):
        self.api.launch.side_effect = EngineUnavailable("Lost launch response")
        with self.assertRaises(EngineUnavailable):
            self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        entry = self.service.runs()[0]
        self.assertEqual(self.service.cancel(entry["id"])["status"], "CANCELING")
        self.api.terminate.assert_not_called()
        self.api.find_launch.return_value = [self.native()]
        self.api.get_run.return_value = self.native()
        self.service.runs()
        self.api.terminate.assert_called_once_with("native-id")

    def test_cancel_completed_run_and_repeated_cancel_are_idempotent(self):
        entry = self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        self.api.get_run.return_value = self.native("SUCCESS")
        self.assertEqual(self.service.cancel(entry["id"])["status"], "SUCCESS")
        self.assertEqual(self.service.cancel(entry["id"])["status"], "SUCCESS")
        self.api.terminate.assert_not_called()

    def test_status_poll_reconciles_a_run_before_its_lost_launch_reply_returns(self):
        entered, release = threading.Event(), threading.Event()

        def delayed_launch(*_args):
            entered.set()
            release.wait(timeout=10)
            raise EngineUnavailable("Lost reply")

        self.api.launch.side_effect = delayed_launch
        self.api.find_launch.return_value = [self.native("SUCCESS")]
        self.api.get_run.return_value = self.native("SUCCESS")
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                self.service.launch, "monthly_sales", "2026-10", asset_id="summary"
            )
            try:
                self.assertTrue(entered.wait(timeout=5))
                self.assertEqual(self.service.runs()[0]["status"], "SUCCESS")
            finally:
                release.set()
            with self.assertRaises(EngineUnavailable):
                future.result(timeout=10)
        entry = json.loads(
            (
                self.workspace.root
                / "runs"
                / (self.service.entries()[0]["id"] + ".json")
            ).read_text()
        )
        self.assertEqual(entry["status"], "SUCCESS")
        self.assertEqual(entry["dagster_run_id"], "native-id")
        self.assertEqual(entry["submission_state"], "accepted")
        self.assertEqual(entry["event_cursor"], "cursor")

    def test_pending_submission_from_a_previous_session_is_reconciled(self):
        self.api.launch.side_effect = EngineUnavailable("Lost reply")
        with self.assertRaises(EngineUnavailable):
            self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        path = next((self.workspace.root / "runs").glob("*.json"))
        entry = json.loads(path.read_text())
        entry["submission_state"] = "pending"
        path.write_text(json.dumps(entry))
        self.api.find_launch.return_value = [self.native()]
        self.api.get_run.return_value = self.native()
        self.assertEqual(self.service.runs()[0]["dagster_run_id"], "native-id")

    def test_dead_service_generation_is_reconciled_only_after_ownership_proves_it_stopped(
        self,
    ):
        entry = self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        path = self.workspace.root / "runs" / (entry["id"] + ".json")
        saved = json.loads(path.read_text())
        saved["service_generation"] = "a" * 32
        path.write_text(json.dumps(saved))
        canceled = self.native("CANCELED")
        with (
            patch.object(
                self.service.runtime,
                "generation_stopped",
                return_value=True,
                create=True,
            ),
            patch.object(self.api, "recover_stopped_run", create=True) as recover,
        ):
            self.api.get_run.side_effect = [self.native(), canceled]
            result = self.service.runs()[0]
        recover.assert_called_once_with("native-id")
        self.assertEqual(result["status"], "CANCELED")

    def test_a_live_previous_owner_is_never_marked_canceled(self):
        entry = self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        path = self.workspace.root / "runs" / (entry["id"] + ".json")
        saved = json.loads(path.read_text())
        saved["service_generation"] = "a" * 32
        path.write_text(json.dumps(saved))
        self.api.get_run.return_value = self.native()
        with (
            patch.object(
                self.service.runtime,
                "generation_stopped",
                return_value=False,
                create=True,
            ),
            patch.object(self.api, "recover_stopped_run", create=True) as recover,
        ):
            self.assertEqual(self.service.runs()[0]["status"], "RUNNING")
        recover.assert_not_called()

    def test_completion_winning_the_cancel_race_returns_success(self):
        entry = self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        self.api.get_run.side_effect = [self.native(), self.native("SUCCESS")]
        self.api.terminate.side_effect = EngineOperationError("Run already completed")
        self.assertEqual(self.service.cancel(entry["id"])["status"], "SUCCESS")

    def test_crash_before_submission_does_not_leave_workspace_busy(self):
        entry = self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        path = self.workspace.root / "runs" / (entry["id"] + ".json")
        saved = json.loads(path.read_text())
        saved.pop("dagster_run_id")
        saved.update(submission_state="preparing", service_generation="a" * 32)
        path.write_text(json.dumps(saved))
        with patch.object(
            self.service.runtime, "generation_stopped", return_value=True
        ):
            recovered = self.service.runs()[0]
        self.assertEqual(recovered["status"], "FAILURE")
        self.assertFalse(self.service.busy())
        self.api.find_launch.assert_not_called()

    def test_terminal_event_outage_blocks_reuse_until_failure_is_projected(self):
        draft = self.workspace.report("monthly_sales")
        draft["configuration"]["publication"] = {"mode": "strict"}
        self.workspace.save("monthly_sales", draft)
        self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        self.api.get_run.return_value = self.native()
        self.service.runs()
        self.api.get_run.return_value = self.native("CANCELED")
        self.api.events.side_effect = EngineUnavailable(
            "Events temporarily unavailable"
        )
        self.assertEqual(self.service.runs()[0]["status"], "CANCELED")
        with self.assertRaises(EngineUnavailable):
            self.service.launch("monthly_sales", "2026-10", asset_id="report")
        self.assertEqual(self.api.launch.call_count, 1)
        self.api.events.side_effect = None
        self.api.events.return_value = EventPage(
            [
                {
                    "step_key": "monthly_sales__summary",
                    "event_type": "STEP_START",
                    "time": 1,
                }
            ],
            "final",
            False,
        )
        with self.assertRaises(UpstreamRebuildRequired):
            self.service.launch("monthly_sales", "2026-10", asset_id="report")

    def test_preview_uses_verified_source_without_network_or_table(self):
        from report_workbench.outputs.artifacts import ArtifactStore
        from report_workbench.outputs.layout import OutputPolicy
        from report_workbench.outputs.transactions import checksum

        draft = self.workspace.report("monthly_sales")
        source = {"api": {"url": "https://example.test/orders"}}
        draft["configuration"]["sources"]["feed"] = source
        self.workspace.save("monthly_sales", draft)
        settings = {
            "type": "json_table",
            "target_table": "inputs.detail",
            "depends_on": ["source:feed"],
            "fields": {"id": "INTEGER", "item": {"path": ["items"]}},
            "expand": ["items"],
        }

        def preview():
            return self.service.preview_json(
                "monthly_sales", "local", "2026-10", None, settings, source
            )

        with self.assertRaises(ValueError):
            preview()
        self.api.get_run.return_value = self.native("SUCCESS")
        launch = self.service.launch("monthly_sales", "2026-10", asset_id="source:feed")
        policy = OutputPolicy(self.workspace.root / "external")
        path = policy.file_path("monthly_sales", "2026-10", "sources", "feed.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'[{"id":1,"items":[1,2]},{"id":2,"items":[]}]')
        ArtifactStore(self.workspace.root).publish(
            policy,
            "monthly_sales",
            "2026-10",
            "local",
            "source:feed",
            launch["id"],
            [("sources", path)],
        )
        self.api.events.return_value = EventPage(
            [
                {
                    "step_key": "monthly_sales__sources__feed",
                    "event_type": "STEP_SUCCESS",
                    "time": time.time(),
                    "output_version": checksum(path),
                }
            ],
            "success",
            False,
        )
        self.service.runs()
        with patch("requests.adapters.HTTPAdapter.send") as send:
            self.assertEqual(preview()["output_rows"], 3)
            settings["keep_empty"] = False
            self.assertEqual(preview()["output_rows"], 2)
            path.write_bytes(b"[]")
            with self.assertRaises((ValueError, FileNotFoundError)):
                preview()
            send.assert_not_called()

    def test_api_authentication_is_private_and_changes_invalidate_saved_tables(self):
        auth = self.workspace.root / "checkout/api_authenticator.py"
        auth.parent.mkdir()
        self.enterContext(
            patch(
                "report_workbench.ingestion.http.authentication.private_directory",
                return_value=auth.parent,
            )
        )
        draft = self.workspace.report("monthly_sales")
        steps = draft["configuration"]["steps"]
        draft["configuration"]["sources"]["feed"] = {
            "api": {"url": "https://sales.example.com/orders"}
        }
        steps["orders"] = {
            "type": "json_table",
            "depends_on": ["source:feed"],
            "target_table": "inputs.orders",
        }
        steps["report"].update(depends_on=["orders"], publication_mode="strict")
        self.workspace.save("monthly_sales", draft)
        self.api.get_run.return_value = self.native("SUCCESS")
        self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        self.assertEqual(self.service.runs()[0]["status"], "SUCCESS")

        auth.write_text("AUTH = ('user', 'sentinel-secret')")
        launch = self.service.launch(
            "monthly_sales", "2026-10", asset_ids=("source:feed", "orders")
        )
        self.api.events.return_value = EventPage(
            [
                {
                    "step_key": "monthly_sales__sources__feed",
                    "event_type": "STEP_SUCCESS",
                    "time": time.time(),
                    "output_version": "json-file",
                },
                {
                    "step_key": "monthly_sales__orders",
                    "event_type": "STEP_SUCCESS",
                    "time": time.time(),
                    "output_version": "example",
                    "table_schema": {"table": "inputs.orders", "columns": ["id"]},
                },
            ],
            "success",
            False,
        )
        history = self.service.runs()
        entry = next(e for e in self.service.entries() if e["id"] == launch["id"])
        digest = entry["api_authenticator_digest"]
        self.assertTrue(digest)
        self.assertNotIn("sentinel-secret", json.dumps(entry))
        self.assertNotIn(digest, json.dumps([launch, history]))
        self.api.events.return_value = EventPage([], "done", False)
        self.service.launch("monthly_sales", "2026-10", asset_id="report")
        self.service.runs()
        auth.write_text("AUTH = ('user', 'different')")
        with self.assertRaisesRegex(ValueError, "changed"):
            load_authenticator(digest)
        with self.assertRaises(UpstreamRebuildRequired):
            self.service.launch("monthly_sales", "2026-10", asset_id="report")

    def test_replayed_failure_survives_log_rollover_without_duplicates(self):
        self.service.launch("monthly_sales", "2026-10", asset_id="source:sales_pack")
        self.api.get_run.return_value = self.native("FAILURE")
        failure = {
            "step_key": "monthly_sales__sources__sales_pack",
            "event_type": "STEP_FAILURE",
            "time": 1,
            "issue": {"code": "file.missing"},
        }
        self.api.events.side_effect = [
            EventPage([failure, failure], "more", True),
            EventPage([{"message": "later"}] * 100, "done", False),
        ]
        for _ in range(2):
            run = self.service.runs()[0]
            self.assertEqual(len(run["logs"]), 100)
            self.assertNotIn("step_issues", run)
            self.assertEqual(
                run["issues"],
                [{"asset_id": "source:sales_pack", "code": "file.missing"}],
            )

    def test_excel_limit_count_survives_log_rollover(self):
        self.service.launch("monthly_sales", "2026-10")
        self.api.get_run.return_value = self.native("SUCCESS")
        self.api.events.side_effect = [
            EventPage(
                [{"step_key": "monthly_sales__orders", "oversized_json_cells": 2}],
                "more",
                True,
            ),
            EventPage([{"message": "later"}] * 100, "done", False),
        ]
        run = self.service.runs()[0]
        self.assertEqual(len(run["logs"]), 100)
        self.assertEqual(run["oversized_json_cells"], {"orders": 2})

    def test_terminal_event_backlog_blocks_reuse_beyond_one_poll_budget(self):
        self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        self.api.get_run.return_value = self.native("CANCELED")
        self.api.events.return_value = EventPage([], "more", True)
        with self.assertRaises(EngineUnavailable):
            self.service.launch("monthly_sales", "2026-10", asset_id="report")
        self.assertEqual(self.api.launch.call_count, 1)

    def test_new_engine_can_finish_history_without_a_loaded_report_job(self):
        self.service.launch("monthly_sales", "2026-10")
        self.service.loaded_snapshot = None
        self.api.job_tags.side_effect = EngineUnavailable("Report job not loaded")
        self.api.get_run.return_value = self.native("FAILURE")
        self.api.events.return_value = EventPage(
            [
                {
                    "step_key": "monthly_sales__summary",
                    "event_type": "STEP_FAILURE",
                    "time": 1,
                }
            ],
            "final",
            False,
        )
        result = self.service.runs()[0]
        self.assertEqual(result["status"], "FAILURE")
        self.assertEqual(result["issues"][0]["code"], "execution.unexpected")
        self.assertEqual(result["issues"][0]["diagnostic_id"], result["id"])
        self.assertFalse(self.service.busy())
        self.api.job_tags.assert_not_called()
        self.api.launch.assert_called_once()

    def test_failed_activation_does_not_leave_previous_report_marked_loaded(self):
        self.service.launch("monthly_sales", "2026-10")
        self.api.get_run.return_value = self.native("SUCCESS")
        self.service.runs()
        self.api.reload_location.side_effect = EngineUnavailable("Invalid snapshot")
        with self.assertRaises(EngineUnavailable):
            self.service.launch("single_row_report", "2026-10")
        self.api.reload_location.side_effect = None
        self.service.launch("monthly_sales", "2026-10")
        self.assertEqual(self.api.reload_location.call_count, 3)

    def test_unknown_render_submission_reconciles_once_and_keeps_original_failure(self):
        entry = self.service.launch("monthly_sales", "2026-10")
        self.api.get_run.return_value = self.native("FAILURE")
        self.api.events.return_value = EventPage(
            [
                {
                    "step_key": "monthly_sales__summary",
                    "event_type": "STEP_FAILURE",
                    "time": 1,
                },
            ],
            "final",
            False,
        )
        self.api.launch.side_effect = EngineUnavailable("reply lost")
        result = self.service.runs()[0]
        self.assertEqual(result["status"], "RUNNING")
        self.assertTrue(self.service.busy())
        self.assertEqual(result["render_attempt"]["submission_state"], "unknown")
        self.assertEqual(
            self.api.launch.call_args.args[3], (("monthly_sales", "report"),)
        )
        self.assertEqual(self.api.launch.call_args.kwargs["parent_launch"], entry["id"])
        self.service.runs()
        self.api.find_launch.assert_called_with(result["render_attempt"]["id"])
        self.api.find_launch.return_value = [self.native("SUCCESS")]
        self.api.get_run.return_value = self.native("SUCCESS")
        self.api.events.return_value = EventPage(
            [
                {
                    "step_key": "monthly_sales__report",
                    "event_type": "STEP_SUCCESS",
                    "time": 5,
                },
            ],
            "second",
            False,
        )
        for _ in range(2):
            final = self.service.runs()[0]
            self.assertEqual(final["status"], "FAILURE")
            self.assertEqual(final["nodes"]["report"], "SUCCESS")
            self.assertEqual(final["nodes"]["summary"], "FAILURE")
            self.assertEqual(self.api.launch.call_count, 2)

    def test_unselected_skipped_report_is_never_rendered(self):
        self.service.launch(
            "monthly_sales", "2026-10", asset_ids=("source:sales_pack", "raw")
        )
        self.api.get_run.return_value = self.native("FAILURE")
        self.api.events.return_value = EventPage(
            [
                {
                    "step_key": "monthly_sales__raw",
                    "event_type": "STEP_FAILURE",
                    "time": 1,
                },
                {
                    "step_key": "monthly_sales__report",
                    "event_type": "STEP_SKIPPED",
                    "time": 2,
                },
            ],
            "final",
            False,
        )
        result = self.service.runs()[0]
        self.assertEqual(self.api.launch.call_count, 1)
        self.assertNotIn("render_attempt", result)
        self.assertNotIn("report", result["nodes"])
        self.assertNotIn("report", result["asset_nodes"])
        self.assertEqual(result["status"], "FAILURE")

    def test_worker_input_status_supersedes_launch_plan(self):
        self.service.launch("monthly_sales", "2026-10", asset_ids=("report",))
        entry = self.service.entries()[0]
        entry["input_plans"] = {"report": {"summary": {"status": "reused"}}}
        entry["publications"] = {
            "report": {
                "inputs": {"summary": {"status": "stale", "reason": "Table changed"}}
            }
        }
        item = self.service.public(entry)["selection_inputs"][0]
        self.assertEqual(item["status"], "stale")
        self.assertEqual(item["reason"], "Table changed")

    def test_strict_override_does_not_start_another_run(self):
        draft = self.workspace.report("monthly_sales")
        draft["configuration"]["steps"]["report"]["publication_mode"] = "strict"
        self.workspace.save("monthly_sales", draft)
        self.service.launch("monthly_sales", "2026-10")
        self.api.get_run.return_value = self.native("FAILURE")
        self.api.events.return_value = EventPage(
            [
                {
                    "step_key": "monthly_sales__summary",
                    "event_type": "STEP_FAILURE",
                    "time": 1,
                },
            ],
            "final",
            False,
        )
        result = self.service.runs()[0]
        self.assertEqual(result["nodes"]["report"], "SKIPPED")
        self.assertEqual(result["status"], "FAILURE")
        self.assertEqual(self.api.launch.call_count, 1)
        with self.assertRaises(UpstreamRebuildRequired):
            self.service.launch("monthly_sales", "2026-10", asset_id="report")

    def test_terminal_compute_logs_drain_to_the_last_diagnostic(self):
        self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        self.api.get_run.return_value = self.native("SUCCESS")
        self.api.events.return_value = EventPage(
            [{"log_key": ["native-id", "compute_logs", "file"]}], "final", False
        )
        pages = [LogPage("x" * 24000, "", str(i)) for i in range(12)]
        pages += [LogPage("LAST DIAGNOSTIC", "", "last"), LogPage("", "", "last")]
        self.api.logs.side_effect = pages
        for _ in range(4):
            result = self.service.runs()[0]
        self.assertTrue(result["console"].endswith("LAST DIAGNOSTIC"))
        self.assertLessEqual(len(result["console"]), 24000)

    def test_concurrent_cancel_and_poll_do_not_send_duplicate_termination(self):
        entry = self.service.launch("monthly_sales", "2026-10", asset_id="summary")
        self.api.get_run.return_value = self.native()
        entered, release = threading.Event(), threading.Event()

        def terminate(_run_id):
            entered.set()
            release.wait(timeout=5)

        self.api.terminate.side_effect = terminate
        with ThreadPoolExecutor(max_workers=3) as pool:
            cancel = pool.submit(self.service.cancel, entry["id"])
            self.assertTrue(entered.wait(timeout=5))
            poll = pool.submit(self.service.runs)
            repeated = pool.submit(self.service.cancel, entry["id"])
            try:
                time.sleep(0.1)
                self.assertEqual(self.api.terminate.call_count, 1)
            finally:
                release.set()
            cancel.result(timeout=5)
            poll.result(timeout=5)
            repeated.result(timeout=5)
        self.assertEqual(self.api.terminate.call_count, 1)

    def test_rejected_or_uncertain_cancellation_preserves_polling_and_history(self):
        for error in (
            EngineOperationError("Try cancel again"),
            EngineUnavailable("Lost cancel reply"),
        ):
            with self.subTest(error=error):
                self.service = ExecutionService(
                    self.workspace.root, self.workspace.library, api=self.api
                )
                for path in (self.workspace.root / "runs").glob("*.json"):
                    path.unlink()
                self.api.get_run.return_value = self.native()
                self.api.terminate.side_effect = error
                self.api.terminate.reset_mock()
                entry = self.service.launch(
                    "monthly_sales", "2026-10", asset_id="summary"
                )
                result = self.service.cancel(entry["id"])
                self.assertEqual(result["status"], "CANCELING")
                result = self.service.runs()[0]
                self.assertIn("cancel", result["engine_warning"].lower())
                self.assertTrue(self.service.busy())
                self.assertEqual(self.api.terminate.call_count, 1)
                self.api.get_run.return_value = self.native("CANCELED")
                self.assertEqual(self.service.runs()[0]["status"], "CANCELED")
