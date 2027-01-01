"""Observe real Dagster workers at the mailbox boundary without using Outlook."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4


class RecordingMailbox:
    def find_messages(self, *, subjects, **filters):
        (Path(os.environ["TEST_MAIL_LOG"]) / subjects[0]).touch()
        return []


class VariantMonitoringTest(unittest.TestCase):
    def test_concurrent_shared_readers_while_outlook_slot_is_occupied(self):
        import multiprocessing
        from concurrent.futures import ProcessPoolExecutor
        from datetime import date

        import duckdb

        from report_workbench.execution.shared_tables import attach
        from report_workbench.execution.sql_checks import evaluate
        from report_workbench.ingestion.outlook.mailbox import outlook_slot

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        shared = root / "_shared" / "data.duckdb"
        shared.parent.mkdir()
        with duckdb.connect(str(shared)) as db:
            db.execute(
                "create schema inputs; create table inputs.sales as select 25 as quantity"
            )
        # Keep A attached until B has completed a real SQL check in another process.
        with (
            outlook_slot(root, None),
            duckdb.connect(":memory:") as first,
            ProcessPoolExecutor(
                max_workers=1, mp_context=multiprocessing.get_context("spawn")
            ) as second,
        ):
            attach(first, shared)
            query = "select quantity from wb_shared.inputs.sales"
            self.assertEqual(first.execute(query).fetchone(), (25,))
            result = second.submit(
                evaluate,
                root / "B" / "data.duckdb",
                {"inputs.sales": None},
                "select quantity from inputs.sales",
                date(2026, 10, 1),
                date(2026, 11, 1),
                shared_tables={"inputs.sales"},
            ).result(timeout=45)
            self.assertEqual(result.count, 1)
            self.assertEqual(result.rows, [["25"]])
            self.assertEqual(first.execute(query).fetchone(), (25,))

    def test_cancel_one_waiting_variant_and_release_its_sibling(self):
        from report_workbench.ingestion.outlook.mailbox import outlook_slot
        from tests.report_helpers import SeededWorkspace
        from tests.support.api import http

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "WORKBENCH_OUTLOOK_ADAPTER": "tests.integration.test_variant_monitoring:RecordingMailbox",
                    "TEST_MAIL_LOG": str(root),
                    "PYTHONPATH": os.pathsep.join(
                        [
                            str(Path(__file__).resolve().parents[2]),
                            os.environ.get("PYTHONPATH", ""),
                        ]
                    ),
                },
            )
        )
        workspace = SeededWorkspace(root)
        self.addCleanup(workspace.close)
        report = "monthly_sales"
        draft = workspace.report(report)
        config = draft["configuration"]
        config["variants"] = ["A", "B"]
        config["sources"] = {
            "account_mail": {
                "outlook": {"folder": "Inbox", "subject": ["mail-{{ run.variant }}"]}
            }
        }
        config["steps"] = {}
        draft["sql"] = {}
        workspace.save(report, draft)
        request = uuid4()

        def wait_until(predicate):
            deadline = time.monotonic() + 180
            while True:
                status, payload = http(workspace, f"/api/run-batches/{request}")
                self.assertEqual(status, 200, payload)
                batch = json.loads(payload)
                if predicate(batch):
                    return batch
                if (
                    batch["status"] in {"PAUSED", "COMPLETE"}
                    or time.monotonic() >= deadline
                ):
                    self.fail(f"Expected worker checkpoint was not reached: {batch}")
                time.sleep(0.25)

        # Both workers must independently reach their search before either may proceed.
        with outlook_slot(root, None):
            workspace.batch_runs.create(
                request, "2026-10", [{"report_id": report, "location": "local"}]
            )
            pending = wait_until(
                lambda batch: all(
                    item["wait_reason"] == "outlook" for item in batch["items"]
                )
            )
            self.assertEqual(pending["run_slots"], {"occupied": 2, "limit": 3})
            self.assertFalse(list(root.glob("mail-*")))
            workspace.cancel(pending["items"][0]["launch_id"])
            waiting = wait_until(
                lambda batch: batch["items"][0]["status"] == "CANCELED"
            )
            self.assertEqual(waiting["items"][1]["wait_reason"], "outlook")
            self.assertEqual(waiting["run_slots"]["occupied"], 1)

        done = wait_until(lambda batch: batch["status"] == "COMPLETE")
        self.assertEqual([r["status"] for r in done["items"]], ["CANCELED", "SUCCESS"])
        self.assertEqual(done["run_slots"]["occupied"], 0)
        self.assertEqual(list(root.glob("mail-*")), [root / "mail-B"])
