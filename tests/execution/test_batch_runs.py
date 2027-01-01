"""Durable batches use real sandbox journals and a controllable Dagster boundary."""

import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

import yaml

from report_workbench.dagster_backend.freshness import SharedInputsChanged
from report_workbench.dagster_backend.graphql import DagsterApi
from report_workbench.dagster_backend.models import (
    EngineOperationError,
    EngineUnavailable,
    EventPage,
    LogPage,
    NativeRun,
)
from report_workbench.execution.settings import ExecutionSettings
from tests.report_helpers import SeededWorkspace as Workspace
from tests.support.api import http


class BatchRunsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workspace = Workspace(Path(directory.name) / "sandbox")
        self.addCleanup(self.workspace.close)
        self.api = Mock(spec=DagsterApi)
        self.calls = []
        self.variants = []
        self.max_active = 1
        self.statuses = {}
        self.changed = threading.Condition()
        self.lose_launch = False
        self.api.launch.side_effect = self.launch
        self.api.get_run.side_effect = self.native
        self.api.find_launch.side_effect = self.find_launch
        self.api.terminate.side_effect = lambda run_id: self.finish(run_id, "CANCELED")
        self.api.events.return_value = EventPage([], "cursor", False)
        self.api.logs.return_value = LogPage("", "", "0")
        self.workspace.execution.api = self.api

    def launch(
        self, prepared, launch_id, month, keys, *, variant=None, parent_launch=None
    ):
        with self.changed:
            if list(self.statuses.values()).count("STARTED") >= self.max_active:
                raise AssertionError("Dagster was asked to exceed the run limit")
            native_id = f"native-{len(self.calls)}"
            self.statuses[native_id] = "STARTED"
            self.calls.append(
                (prepared.report_id, prepared.location, launch_id, month, keys)
            )
            self.variants.append(variant)
            self.changed.notify_all()
        if self.lose_launch:
            raise EngineUnavailable(
                "The engine accepted the run but its reply was lost"
            )
        return native_id

    def native(self, run_id):
        with self.changed:
            status = self.statuses[run_id]
            _, _, _, _, keys = self.calls[int(run_id.split("-")[-1])]
            return NativeRun(
                run_id, status, {}, 1, None if status == "STARTED" else 2, 1, keys
            )

    def find_launch(self, launch_id):
        with self.changed:
            for index, (_, _, submitted_id, _, _) in enumerate(self.calls):
                if submitted_id == launch_id:
                    return [self.native(f"native-{index}")]
        return []

    def finish(self, run_id, status="SUCCESS"):
        with self.changed:
            self.statuses[run_id] = status

    def wait_for_launch(self, index):
        with self.changed:
            self.assertTrue(self.changed.wait_for(lambda: len(self.calls) > index, 8))
            return self.calls[index]

    def get_batch(self, batch_id):
        status, body = http(self.workspace, f"/api/run-batches/{batch_id}")
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def wait_for_batch(self, batch_id, predicate):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            batch = self.get_batch(batch_id)
            if predicate(batch):
                return batch
            time.sleep(0.05)
        self.fail(f"Batch state did not advance: {batch}")

    def post_batch(self, reports, request_id=None, month="2026-10"):
        status, body = http(
            self.workspace,
            "/api/run-batches",
            "POST",
            {
                "request_id": request_id or str(uuid4()),
                "month": month,
                "reports": [
                    {"report_id": report_id, "location": location}
                    for report_id, location in reports
                ],
            },
        )
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def test_manual_publication_continues_when_browser_stops_polling(self):
        self.workspace.start_engine()

        def events(run_id, cursor):
            if cursor:
                return EventPage([], cursor, False)
            failed = run_id == "native-0"
            return EventPage(
                [
                    {
                        "step_key": "monthly_sales__summary"
                        if failed
                        else "monthly_sales__report",
                        "event_type": "STEP_FAILURE" if failed else "STEP_SUCCESS",
                        "time": 1 if failed else 2,
                    }
                ],
                "final",
                False,
            )

        self.api.events.side_effect = events
        self.workspace.launch("monthly_sales", "2026-10")
        self.finish("native-0", "FAILURE")
        with self.changed:
            self.assertTrue(
                self.changed.wait_for(lambda: len(self.calls) == 2, timeout=8)
            )
        self.assertEqual(self.calls[1][-1], (("monthly_sales", "report"),))
        self.finish("native-1", "SUCCESS")

    def test_explicit_rejection_does_not_strand_the_next_report(self):
        def reject_first(prepared, launch_id, *args, **kwargs):
            entry = self.workspace.execution.journal.read(launch_id)
            self.assertEqual(entry["submission_state"], "pending")
            if prepared.report_id == "monthly_sales":
                raise EngineOperationError("Launch rejected")
            return self.launch(prepared, launch_id, *args, **kwargs)

        self.api.launch.side_effect = reject_first
        batch = self.post_batch(
            [("monthly_sales", "local"), ("single_row_report", "local")]
        )
        self.assertEqual(self.wait_for_launch(0)[0], "single_row_report")
        self.finish("native-0")
        done = self.wait_for_batch(
            batch["id"], lambda item: item["status"] == "COMPLETE"
        )
        self.assertEqual(
            [row["status"] for row in done["items"]], ["FAILURE", "SUCCESS"]
        )
        self.assertEqual(done["items"][0]["error"], "Launch rejected")
        self.assertEqual(done["run_slots"]["occupied"], 0)
        self.api.find_launch.assert_not_called()

    def test_july_batch_preserves_period(self):
        self.post_batch([("monthly_sales", "local")], month="2026-07")
        self.assertEqual(self.wait_for_launch(0)[3], "2026-07")
        self.finish("native-0")

    def test_history_counts_preparation_once_and_never_persists_live_waits(self):
        batch = self.shared_batch(mixed=True)
        launch = self.wait_for_launch(0)[2]
        with patch(
            "report_workbench.execution.batches.outlook_waiting",
            side_effect=lambda root, key: key == launch,
        ):
            detail = self.get_batch(batch["id"])
            status, body = http(self.workspace, "/api/run-batches")
            self.assertEqual(status, 200)
            for view in (detail, json.loads(body)[0]):
                self.assertEqual(view["run_slots"], {"occupied": 1, "limit": 3})
                self.assertEqual(view["preparations"][0]["wait_reason"], "outlook")
                self.assertEqual(
                    [item["wait_reason"] for item in view["items"]],
                    ["preparation", "preparation", "earlier_report"],
                )
        saved = self.workspace.batch_runs.get(batch["id"])
        assert saved
        self.assertNotIn("run_slots", saved)
        self.assertNotIn("wait_reason", saved["preparations"][0])
        self.assertIsNone(
            self.get_batch(batch["id"])["preparations"][0].get("wait_reason")
        )
        self.finish("native-0", "FAILURE")
        self.wait_for_launch(1)
        self.finish("native-1")
        done = self.wait_for_batch(
            batch["id"], lambda record: record["status"] == "COMPLETE"
        )
        self.assertEqual(done["run_slots"]["occupied"], 0)
        self.assertTrue(all(not item.get("wait_reason") for item in done["items"]))

    def copy_report(self, report_id, location="local"):
        source = self.workspace.report_path("monthly_sales")
        folder = self.workspace.library.root(location) / report_id
        shutil.copytree(source, folder)
        definitions = folder / "defs.yaml"
        doc = yaml.safe_load(definitions.read_text(encoding="utf-8"))
        doc["attributes"]["report_id"] = report_id
        definitions.write_text(yaml.safe_dump(doc), encoding="utf-8")

    def test_five_reports_wait_for_the_slot_and_advance_after_failure_without_polling(
        self,
    ):
        shared = self.workspace.root / "shared"
        shared.mkdir()
        self.workspace.configure_reports({"shared_reports_path": str(shared)})
        self.copy_report("monthly_sales", "shared")
        self.copy_report("third")
        self.copy_report("fifth")
        selected = [
            ("monthly_sales", "local"),
            ("monthly_sales", "shared"),
            ("third", "local"),
            ("single_row_report", "local"),
            ("fifth", "local"),
        ]
        self.workspace.launch("monthly_sales", "2026-10", asset_id="summary")
        batch = self.post_batch(selected)
        self.assertEqual([item["status"] for item in batch["items"]], ["WAITING"] * 5)
        with self.changed:
            self.assertFalse(self.changed.wait_for(lambda: len(self.calls) > 1, 0.35))
        self.finish("native-0")
        for index, selection in enumerate(selected, 1):
            report_id, location, launch_id, month, keys = self.wait_for_launch(index)
            self.assertEqual((report_id, location), selection)
            self.assertEqual(month, "2026-10")
            self.assertGreater(len(keys), 1)
            self.assertTrue(
                (self.workspace.root / "runs" / f"{launch_id}.json").is_file()
            )
            self.finish(f"native-{index}", "FAILURE" if index == 2 else "SUCCESS")
        batch = self.wait_for_batch(
            batch["id"], lambda entry: entry["status"] == "COMPLETE"
        )
        self.assertEqual(
            [item["status"] for item in batch["items"]],
            ["SUCCESS", "FAILURE", "SUCCESS", "SUCCESS", "SUCCESS"],
        )
        self.assertEqual(
            [item["launch_id"] for item in batch["items"]],
            [call[2] for call in self.calls[1:]],
        )
        self.assertTrue(batch["items"][1]["error"])

    def shared_batch(self, *, mixed=False):
        draft = self.workspace.report("monthly_sales")
        config = draft["configuration"]
        config["variants"] = ["A", "B"]
        config["sources"]["sales_pack"]["scope"] = "shared"
        config["steps"] = {"raw": config["steps"]["raw"]}
        draft["sql"] = {}
        self.workspace.save("monthly_sales", draft)
        reports = [
            {"report_id": "monthly_sales", "location": "local", "refresh_shared": True}
        ]
        if mixed:
            reports.append({"report_id": "single_row_report", "location": "local"})
        return self.workspace.batch_runs.create(uuid4(), "2026-10", reports)

    def test_failed_preparation_blocks_its_variants_and_continues_next_report(self):
        batch = self.shared_batch(mixed=True)
        _, _, launch_id, _, keys = self.wait_for_launch(0)
        self.assertEqual(keys, (("monthly_sales", "sources", "sales_pack"),))
        self.assertEqual(self.variants, ["_shared"])
        self.finish("native-0", "FAILURE")
        self.assertEqual(self.wait_for_launch(1)[0], "single_row_report")
        self.finish("native-1")
        done = self.wait_for_batch(batch["id"], lambda b: b["status"] == "COMPLETE")
        (prep,) = done["preparations"]
        self.assertEqual(prep["launch_id"], launch_id)
        self.assertEqual(prep["status"], "FAILURE")
        self.assertTrue(prep["error"])
        self.assertEqual(prep["shared_versions"], {})
        for item in done["items"][:2]:
            self.assertTrue(item["blocked_by_shared"])
            self.assertIsNone(item["launch_id"])
            self.assertEqual(item["status"], "FAILURE")
            self.assertNotIn("refresh_shared", item)
        self.assertEqual(done["items"][2]["status"], "SUCCESS")
        self.assertEqual(self.variants, ["_shared", None])
        self.assertFalse(self.workspace.busy())

    def test_preparation_waits_for_final_events_before_verifying_outputs(self):
        batches = self.workspace.batch_runs
        with patch.object(batches, "start"):
            batch = self.shared_batch()
        batches._advance(batch)
        self.finish("native-0")
        self.api.events.return_value = EventPage([], "more", True)
        with patch.object(self.workspace.execution, "verify_preparation") as verify:
            batches._advance(self.get_batch(batch["id"]))
            pending = self.get_batch(batch["id"])
            verify.assert_not_called()
            self.assertEqual(pending["preparations"][0]["status"], "RUNNING")
            self.assertTrue(all(row["status"] == "WAITING" for row in pending["items"]))
            self.api.events.return_value = EventPage([], "last", False)
            batches._advance(pending)
            verify.assert_called_once()
            self.assertTrue(verify.call_args.args[0]["events_complete"])
        self.assertEqual(self.variants, ["_shared"])

    def test_preparation_requires_verified_outputs_even_after_native_success(self):
        batch = self.shared_batch()
        self.wait_for_launch(0)
        self.finish("native-0")
        done = self.wait_for_batch(batch["id"], lambda b: b["status"] == "COMPLETE")
        self.assertIn("Shared inputs", done["preparations"][0]["error"])
        self.assertEqual(self.variants, ["_shared"])
        self.assertTrue(all(row["blocked_by_shared"] for row in done["items"]))

    def test_changed_pin_never_discards_an_already_submitted_sibling(self):
        batches = self.workspace.batch_runs
        service = self.workspace.execution
        with patch.object(batches, "start"):
            batch = self.shared_batch()
        service.loaded_snapshot = "prepared"
        pins = {
            "snapshot_id": "prepared",
            "shared_assets": ["source:sales_pack"],
            "shared_versions": {"source:sales_pack": "v1"},
        }
        with patch.object(
            service,
            "launch",
            side_effect=[
                {**pins, "status": "SUCCESS", "events_complete": True},
                {**pins, "status": "QUEUED", "submission_state": "unknown"},
                SharedInputsChanged("Shared inputs changed"),
            ],
        ) as launch:
            batches._advance(batch)
            batches._advance(self.get_batch(batch["id"]))
        pending = self.get_batch(batch["id"])
        submitted, blocked = pending["items"]
        self.assertEqual(submitted["status"], "STARTING")
        self.assertEqual(
            submitted["launch_id"], launch.call_args_list[1].kwargs["launch_id"]
        )
        self.assertTrue(blocked["blocked_by_shared"])
        self.assertIsNone(blocked["launch_id"])
        self.assertTrue(self.workspace.busy())
        with patch.object(
            service,
            "run",
            return_value={
                **pins,
                "status": "SUCCESS",
                "events_complete": True,
            },
        ) as reconcile:
            batches._advance(pending)
        reconcile.assert_called_once_with(submitted["launch_id"])
        done = self.get_batch(batch["id"])
        self.assertEqual(done["status"], "COMPLETE")
        self.assertEqual(done["items"][0]["shared_versions"], pins["shared_versions"])

    def test_restart_reconciles_ambiguous_shared_refresh_without_repeating_it(self):
        self.lose_launch = True
        self.api.find_launch.side_effect = None
        self.api.find_launch.return_value = []
        batch = self.shared_batch()
        launch_id = self.wait_for_launch(0)[2]
        self.workspace.close()
        self.api.find_launch.side_effect = self.find_launch
        self.workspace = Workspace(self.workspace.root)
        self.addCleanup(self.workspace.close)
        self.workspace.execution.api = self.api
        resumed = self.workspace.batch_runs.resume(batch["id"])
        assert resumed
        self.assertEqual(resumed["preparations"][0]["launch_id"], launch_id)
        self.finish("native-0", "CANCELED")
        done = self.wait_for_batch(batch["id"], lambda b: b["status"] == "COMPLETE")
        self.assertEqual(done["preparations"][0]["status"], "CANCELED")
        self.assertTrue(all(row["blocked_by_shared"] for row in done["items"]))
        self.assertEqual(self.variants, ["_shared"])

    def variant_batch(self, limit=3, *, mixed=False):
        self.max_active = limit
        draft = self.workspace.report("monthly_sales")
        draft["configuration"]["variants"] = list("ABCDE")
        self.workspace.save("monthly_sales", draft)
        batches = self.workspace.batch_runs
        batches.configure(
            ExecutionSettings(max_concurrent_runs=limit, max_concurrent_outlook=1)
        )
        reports = [{"report_id": "monthly_sales", "location": "local"}]
        if mixed:
            reports.append({"report_id": "single_row_report", "location": "local"})
        return batches.create(uuid4(), "2026-10", reports)

    def test_refills_free_slots_out_of_order_and_waits_before_switching_reports(self):
        batch = self.variant_batch(mixed=True)
        self.wait_for_launch(2)
        self.assertEqual(self.variants, list("ABC"))
        with patch(
            "report_workbench.execution.batches.outlook_waiting",
            side_effect=lambda root, key: key == self.calls[1][2],
        ):
            view = self.get_batch(batch["id"])
        self.assertEqual(view["run_slots"], {"occupied": 3, "limit": 3})
        self.assertEqual(
            [r.get("wait_reason") for r in view["items"]],
            [None, "outlook", None, "capacity", "capacity", "earlier_report"],
        )
        self.assertEqual(self.api.reload_location.call_count, 1)
        self.finish("native-1", "FAILURE")
        self.wait_for_launch(3)
        self.assertEqual(self.variants, list("ABCD"))
        self.assertEqual(self.statuses["native-0"], "STARTED")
        self.assertEqual(self.statuses["native-2"], "STARTED")
        self.workspace.execution.cancel(self.calls[2][2])
        self.wait_for_launch(4)
        self.api.terminate.assert_called_once_with("native-2")
        self.assertEqual(self.variants, list("ABCDE"))
        self.finish("native-3")
        self.finish("native-4")
        pending = self.wait_for_batch(
            batch["id"], lambda b: b["items"][4]["status"] == "SUCCESS"
        )
        self.assertEqual(pending["items"][5]["status"], "WAITING")
        self.assertEqual(self.api.reload_location.call_count, 1)
        self.finish("native-0")
        self.assertEqual(self.wait_for_launch(5)[0], "single_row_report")
        self.assertEqual(self.api.reload_location.call_count, 2)
        self.finish("native-5")
        done = self.wait_for_batch(batch["id"], lambda b: b["status"] == "COMPLETE")
        self.assertEqual(
            [r["status"] for r in done["items"]],
            ["SUCCESS", "FAILURE", "CANCELED", "SUCCESS", "SUCCESS", "SUCCESS"],
        )
        self.assertEqual(len({r["snapshot_id"] for r in done["items"][:5]}), 1)
        self.assertEqual(len({r["launch_id"] for r in done["items"]}), 6)

    def test_variant_mail_overlaps_and_launches_keep_the_batch_outlook_limit(self):
        self.max_active = 2
        draft = self.workspace.report("monthly_sales")
        config = draft["configuration"]
        config["variants"] = ["A", "B", "C"]
        config["sources"]["mail"] = {
            "outlook": {"folder": "Inbox", "subject": ["Sales"]}
        }
        self.workspace.save("monthly_sales", draft)
        batches = self.workspace.batch_runs
        batches.configure(
            ExecutionSettings(max_concurrent_runs=2, max_concurrent_outlook=2)
        )
        batch = self.post_batch([("monthly_sales", "local")])
        self.assertEqual([row["run_limit"] for row in batch["items"]], [2, 2, 2])
        self.wait_for_launch(1)
        batches.configure(
            ExecutionSettings(max_concurrent_runs=1, max_concurrent_outlook=1)
        )
        self.finish("native-0")
        self.wait_for_launch(2)
        self.assertEqual(self.variants, ["A", "B", "C"])
        self.assertEqual(
            [
                entry["max_concurrent_outlook"]
                for entry in self.workspace.execution.entries()
            ],
            [2, 2, 2],
        )
        self.finish("native-1")
        self.finish("native-2")
        self.wait_for_batch(batch["id"], lambda b: b["status"] == "COMPLETE")

    def test_ambiguous_render_keeps_its_slot_while_siblings_advance(self):
        batches = self.workspace.batch_runs
        with patch.object(batches, "start"):
            batch = self.variant_batch(2)

        def advance():
            batches._advance(self.get_batch(batch["id"]))
            return self.get_batch(batch["id"])

        advance()
        self.api.events.side_effect = lambda run_id, cursor: EventPage(
            [
                {
                    "step_key": "monthly_sales__summary",
                    "event_type": "STEP_FAILURE",
                    "time": 1,
                }
            ]
            if run_id == "native-0" and not cursor
            else [],
            "end",
            False,
        )
        self.lose_launch = True
        self.api.find_launch.side_effect = None
        self.api.find_launch.return_value = []
        self.finish("native-0", "FAILURE")
        rendering = advance()
        self.assertEqual(self.variants, ["A", "B", "A"])
        self.assertEqual(
            self.api.launch.call_args.kwargs["parent_launch"], self.calls[0][2]
        )
        self.assertEqual(rendering["items"][0]["status"], "RUNNING")
        self.lose_launch = False
        self.finish("native-1")
        advance()
        self.assertEqual(self.variants, ["A", "B", "A", "C"])
        self.api.find_launch.side_effect = self.find_launch
        self.finish("native-2")
        after_render = advance()
        self.assertEqual(after_render["items"][0]["status"], "FAILURE")
        self.assertEqual(self.variants, ["A", "B", "A", "C", "D"])
        self.finish("native-3")
        self.finish("native-4")
        advance()
        self.finish("native-5")
        self.assertEqual(advance()["status"], "COMPLETE")
        self.assertEqual(self.variants, ["A", "B", "A", "C", "D", "E"])
        self.assertEqual(self.api.reload_location.call_count, 1)

    def test_nonshared_batch_keeps_snapshot_after_all_active_slots_drain(self):
        batches = self.workspace.batch_runs
        with patch.object(batches, "start"):
            batch = self.variant_batch(1)
        batches._advance(batch)
        self.finish("native-0")
        with patch.object(
            self.workspace.execution.catalog,
            "prepare",
            return_value=Mock(snapshot_id="changed"),
        ):
            batches._advance(self.get_batch(batch["id"]))
        done = self.get_batch(batch["id"])
        self.assertEqual(done["status"], "COMPLETE")
        self.assertEqual(done["items"][0]["status"], "SUCCESS")
        for row in done["items"][1:]:
            self.assertEqual(row["status"], "FAILURE")
            self.assertIn("snapshot changed", row["error"])
        self.assertEqual(self.variants, ["A"])

    def test_active_delivery_reserves_final_and_partial_paths(self):
        batches = self.workspace.batch_runs
        with patch.object(batches, "start"):
            batch = self.variant_batch(2)
        with patch(
            "report_workbench.dagster_backend.execution.delivery_destinations",
            side_effect=[
                {"report": {"path": "first.xlsx", "partial_path": "shared.xlsx"}},
                {"report": {"path": "shared.xlsx"}},
                {},
                {},
                {},
            ],
        ):
            batches._advance(batch)
        result = self.get_batch(batch["id"])
        self.assertEqual(self.variants, ["A", "C"])
        self.assertEqual(result["items"][1]["status"], "FAILURE")
        self.assertIn("delivery path", result["items"][1]["error"])

    def test_legacy_batch_with_saved_limits_stays_sequential(self):
        batches = self.workspace.batch_runs
        with patch.object(batches, "start"):
            batch = self.variant_batch()
        self.max_active = 1
        for row in batch["items"]:
            del row["run_limit"]
        batches._write(batch)
        for i, variant in enumerate("ABCDE"):
            batches._advance(self.get_batch(batch["id"]))
            self.assertEqual(
                self.get_batch(batch["id"])["run_slots"], {"occupied": 1, "limit": 1}
            )
            self.assertEqual(self.variants, list("ABCDE")[: i + 1])
            self.assertEqual(self.variants[-1], variant)
            self.finish(f"native-{i}")
        batches._advance(self.get_batch(batch["id"]))
        self.assertEqual(self.get_batch(batch["id"])["status"], "COMPLETE")

    def test_restart_reconciles_every_unknown_launch_and_keeps_original_limit(self):
        self.lose_launch = True
        self.api.find_launch.side_effect = None
        self.api.find_launch.return_value = []
        batch = self.variant_batch(2)
        self.wait_for_launch(1)
        self.workspace.close()
        self.lose_launch = False
        self.api.find_launch.side_effect = self.find_launch
        self.workspace = Workspace(self.workspace.root)
        self.addCleanup(self.workspace.close)
        self.workspace.execution.api = self.api
        self.workspace.start_engine()
        paused = self.wait_for_batch(
            batch["id"],
            lambda b: all(row["status"] == "RUNNING" for row in b["items"][:2]),
        )
        self.assertEqual(paused["status"], "PAUSED")
        self.assertEqual(paused["run_slots"], {"occupied": 2, "limit": 2})
        self.assertEqual(paused["items"][2]["wait_reason"], "paused")
        self.assertEqual(
            [row["launch_id"] for row in paused["items"][:2]],
            [call[2] for call in self.calls],
        )
        self.finish("native-1")
        self.finish("native-0")
        self.wait_for_batch(
            batch["id"],
            lambda b: all(row["status"] == "SUCCESS" for row in b["items"][:2]),
        )
        self.assertEqual(self.variants, ["A", "B"])
        self.workspace.batch_runs.configure(
            ExecutionSettings(max_concurrent_runs=1, max_concurrent_outlook=1)
        )
        self.workspace.batch_runs.resume(batch["id"])
        self.wait_for_launch(3)
        self.assertEqual(self.variants, list("ABCD"))
        self.finish("native-3")
        self.wait_for_launch(4)
        self.finish("native-2")
        self.finish("native-4")
        self.wait_for_batch(batch["id"], lambda b: b["status"] == "COMPLETE")
        self.assertEqual(self.variants, list("ABCDE"))

    def test_expands_all_variants_and_retries_only_the_failed_variant(self):
        self.max_active = 3
        draft = self.workspace.report("monthly_sales")
        draft["configuration"]["variants"] = ["A", "B", "C"]
        self.workspace.save("monthly_sales", draft)
        reports = [
            {"report_id": "monthly_sales", "location": "local"},
            {"report_id": "single_row_report", "location": "local"},
        ]
        request_id = uuid4()
        batch = self.workspace.batch_runs.create(request_id, "2026-10", reports)
        self.assertEqual(
            [item.get("variant") for item in batch["items"]], ["A", "B", "C", None]
        )
        for index in range(4):
            self.wait_for_launch(index)
            self.finish(f"native-{index}", "FAILURE" if index == 1 else "SUCCESS")
        done = self.wait_for_batch(
            batch["id"], lambda entry: entry["status"] == "COMPLETE"
        )
        self.assertEqual(
            [item["status"] for item in done["items"]],
            ["SUCCESS", "FAILURE", "SUCCESS", "SUCCESS"],
        )
        self.assertEqual(self.variants, ["A", "B", "C", None])
        self.assertFalse(self.workspace.busy())
        self.assertEqual(
            {entry["batch_id"] for entry in self.workspace.execution.entries()},
            {batch["id"]},
        )
        run = self.workspace.run(done["items"][1]["launch_id"])
        assert run is not None
        self.assertEqual(run["variant"], "B")

        draft = self.workspace.report("monthly_sales")
        draft["configuration"]["variants"] = ["D", "B"]
        self.workspace.save("monthly_sales", draft)
        # Compare replay at the same boundary. Live slot counts and wait
        # reasons belong to the HTTP response and never to the saved journal.
        replay = self.post_batch(
            [(row["report_id"], row["location"]) for row in reports], str(request_id)
        )
        self.assertEqual(replay, done)
        self.assertEqual(
            self.workspace.batch_runs.create(request_id, "2026-10", reports),
            self.workspace.batch_runs.get(batch["id"]),
        )
        with self.assertRaisesRegex(ValueError, "Choose a configured variant"):
            self.workspace.batch_runs.create(
                uuid4(), "2026-10", [{**reports[0], "variants": [None]}]
            )
        changed = {"max_concurrent_runs": 1, "max_concurrent_outlook": 2}
        status, body = http(self.workspace, "/api/settings/execution", "PUT", changed)
        self.assertEqual(status, 200, body)
        retry = self.workspace.batch_runs.create(
            uuid4(), "2026-10", [{**reports[0], "variants": ["B"]}]
        )
        self.assertEqual(retry["execution_settings"], changed)
        self.wait_for_launch(4)
        self.finish("native-4")
        self.wait_for_batch(retry["id"], lambda entry: entry["status"] == "COMPLETE")
        self.assertEqual(self.variants, ["A", "B", "C", None, "B"])

    def test_waiting_reports_with_changed_or_removed_definitions_fail_individually(
        self,
    ):
        self.copy_report("deleted")
        self.workspace.launch("monthly_sales", "2026-10")
        batch = self.post_batch(
            [
                ("monthly_sales", "local"),
                ("deleted", "local"),
                ("single_row_report", "local"),
            ]
        )
        definitions = self.workspace.report_path("monthly_sales") / "defs.yaml"
        definitions.write_text(
            definitions.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8"
        )
        (self.workspace.report_path("deleted") / "defs.yaml").unlink()
        self.finish("native-0")
        self.assertEqual(self.wait_for_launch(1)[0], "single_row_report")
        self.finish("native-1")
        batch = self.wait_for_batch(
            batch["id"], lambda entry: entry["status"] == "COMPLETE"
        )
        self.assertEqual(
            [item["status"] for item in batch["items"]],
            ["FAILURE", "FAILURE", "SUCCESS"],
        )
        self.assertIn("changed", batch["items"][0]["error"])
        self.assertIn("does not exist", batch["items"][1]["error"])
        self.assertIsNone(batch["items"][0]["launch_id"])
        self.assertIsNone(batch["items"][1]["launch_id"])

    def test_restart_reconciles_the_same_native_run_and_pauses_waiting_items(self):
        self.workspace.batch_runs.configure(
            ExecutionSettings(max_concurrent_runs=1, max_concurrent_outlook=1)
        )
        draft = self.workspace.report("monthly_sales")
        draft["configuration"]["variants"] = ["A", "B"]
        self.workspace.save("monthly_sales", draft)
        self.lose_launch = True
        self.api.find_launch.return_value = []
        original_find = self.api.find_launch.side_effect
        self.api.find_launch.side_effect = None
        batch = self.post_batch(
            [("monthly_sales", "local"), ("single_row_report", "local")]
        )
        _, _, launch_id, _, _ = self.wait_for_launch(0)
        self.workspace.close()
        journal = self.workspace.root / "runs" / f"{launch_id}.json"
        self.assertEqual(json.loads(journal.read_text())["submission_state"], "unknown")
        self.assertEqual(json.loads(journal.read_text())["variant"], "A")

        self.lose_launch = False
        self.api.find_launch.side_effect = original_find
        self.workspace = Workspace(self.workspace.root)
        self.addCleanup(self.workspace.close)
        self.workspace.execution.api = self.api
        self.workspace.start_engine()
        paused = self.wait_for_batch(
            batch["id"],
            lambda entry: (
                entry["status"] == "PAUSED" and entry["items"][0]["status"] == "RUNNING"
            ),
        )
        self.assertEqual(paused["items"][0]["launch_id"], launch_id)
        self.assertEqual([item["variant"] for item in paused["items"][:2]], ["A", "B"])
        self.finish("native-0")
        self.wait_for_batch(
            batch["id"], lambda entry: entry["items"][0]["status"] == "SUCCESS"
        )
        with self.changed:
            self.assertFalse(self.changed.wait_for(lambda: len(self.calls) > 1, 0.35))
        status, body = http(
            self.workspace, f"/api/run-batches/{batch['id']}/resume", "POST"
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(self.wait_for_launch(1)[0], "monthly_sales")
        self.assertEqual(self.variants, ["A", "B"])
        self.finish("native-1")
        self.assertEqual(self.wait_for_launch(2)[0], "single_row_report")
        self.finish("native-2")
        self.wait_for_batch(batch["id"], lambda entry: entry["status"] == "COMPLETE")
