"""Our REST API forwards single-asset runs and cancellation to the workspace."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from tests.report_helpers import SeededWorkspace as Workspace
from tests.support.api import http


class ExecutionApiTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workspace = Workspace(Path(directory.name))
        self.addCleanup(self.workspace.close)

    def test_run_request_preserves_the_selected_asset(self):
        for asset in ("summary", "source:sales_pack"):
            with (
                self.subTest(asset=asset),
                patch.object(
                    self.workspace, "launch", return_value={"id": "run"}
                ) as launch,
            ):
                status, body = http(
                    self.workspace,
                    "/api/runs",
                    "POST",
                    {
                        "report_id": "monthly_sales",
                        "month": "2026-10",
                        "asset_id": asset,
                    },
                )
                self.assertEqual(status, 200, body)
                launch.assert_called_once_with(
                    "monthly_sales",
                    "2026-10",
                    "local",
                    None,
                    asset_id=asset,
                    variant=None,
                    refresh_mail=False,
                )

    def test_selected_request(self):
        data = {
            "report_id": "monthly_sales",
            "month": "2026-10",
            "revision": self.workspace.report("monthly_sales")["revision"],
            "mode": "selected",
            "asset_ids": ["summary", "raw"],
        }
        path = "/api/runs/selection"
        with patch.object(
            self.workspace, "launch", return_value={"id": "run"}
        ) as launch:
            status, body = http(self.workspace, path, "POST", data)
            self.assertEqual(status, 200, body)
            self.assertEqual(launch.call_args.kwargs["asset_ids"], ("summary", "raw"))
            # An accidental post to the legacy endpoint must never run everything.
            self.assertEqual(http(self.workspace, "/api/runs", "POST", data)[0], 422)
            for changes in (
                {"asset_ids": []},
                {"asset_ids": [1]},
                {"asset_id": "raw"},
                {"refresh_mail": True},
                {"revision": None},
                {"mode": "from"},
            ):
                self.assertEqual(
                    http(self.workspace, path, "POST", {**data, **changes})[0], 422
                )
            self.assertEqual(launch.call_count, 1)
        status, body = http(
            self.workspace,
            path,
            "POST",
            {**data, "asset_ids": ["source:sales_pack", "summary"]},
        )
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body)["asset_ids"], ["raw"])
        self.assertEqual(
            json.loads(body)["issues"][0]["code"], "upstream_rebuild_required"
        )

    def test_refresh_is_a_single_mail_asset_run_option(self):
        request = {
            "report_id": "monthly_sales",
            "month": "2026-07",
            "asset_id": "summary",
            "refresh_mail": True,
        }
        status, body = http(self.workspace, "/api/runs", "POST", request)
        self.assertEqual(status, 400, body)
        self.assertIn("Outlook Mail", body.decode())
        with patch.object(
            self.workspace, "launch", return_value={"id": "run"}
        ) as launch:
            status, body = http(
                self.workspace,
                "/api/runs",
                "POST",
                {**request, "asset_id": "source:mail"},
            )
            self.assertEqual(status, 200, body)
            self.assertTrue(launch.call_args.kwargs["refresh_mail"])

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

    def batch(self):
        return {
            "request_id": str(uuid4()),
            "month": "2026-10",
            "reports": [{"report_id": "monthly_sales", "location": "local"}],
        }

    def test_batch_validation_checks_the_period_and_every_location_identity(self):
        base = self.batch()
        valid_report = base["reports"][0]
        for changes, expected_status, message in (
            ({"request_id": "invalid"}, 422, "request_id"),
            ({"month": "2025-12"}, 400, "available month"),
            ({"reports": []}, 422, "reports"),
            ({"reports": [valid_report, valid_report]}, 400, "duplicate"),
            (
                {
                    "reports": [
                        valid_report,
                        {"report_id": "missing", "location": "local"},
                    ]
                },
                400,
                "missing",
            ),
            (
                {"reports": [{"report_id": "monthly_sales", "location": "other"}]},
                422,
                "location",
            ),
        ):
            with self.subTest(changes=changes):
                status, body = http(
                    self.workspace, "/api/run-batches", "POST", {**base, **changes}
                )
                self.assertEqual(status, expected_status, body)
                self.assertIn(message, json.loads(body)["error"].lower())
        status, body = http(self.workspace, "/api/run-batches")
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body), [])

    def test_batch_reuses_an_identical_request_id_and_rejects_a_second_unfinished_batch(
        self,
    ):
        request = self.batch()
        # Keep a separate preparation in progress so the worker cannot take its slot.
        self.workspace.execution.preparing = True
        try:
            status, body = http(self.workspace, "/api/run-batches", "POST", request)
            self.assertEqual(status, 200, body)
            batch = json.loads(body)
            status, body = http(self.workspace, "/api/run-batches", "POST", request)
            self.assertEqual(status, 200, body)
            self.assertEqual(json.loads(body)["id"], batch["id"])
            for changes in ({"month": "2026-11"}, {"request_id": str(uuid4())}):
                status, body = http(
                    self.workspace, "/api/run-batches", "POST", {**request, **changes}
                )
                self.assertEqual(status, 409, body)
            status, body = http(self.workspace, "/api/run-batches")
            self.assertEqual(status, 200, body)
            self.assertEqual([entry["id"] for entry in json.loads(body)], [batch["id"]])
        finally:
            with self.workspace.execution.condition:
                self.workspace.execution.preparing = False
                self.workspace.execution.condition.notify_all()

    def test_run_detail_returns_a_child_run_older_than_the_recent_history(self):
        runs = self.workspace.root / "runs"
        for index in range(31):
            launch_id = f"{index:032x}"
            (runs / f"{launch_id}.json").write_text(
                json.dumps(
                    {
                        "id": launch_id,
                        "backend": "dagster-api",
                        "status": "SUCCESS",
                        "report_id": "monthly_sales",
                        "report_location": "local",
                        "month": "2026-10",
                        "created_at": f"2026-10-{index + 1:02}T00:00:00+00:00",
                        "configuration": {},
                        "events_complete": True,
                        "nodes": {},
                    }
                ),
                encoding="utf-8",
            )
        status, body = http(self.workspace, "/api/runs")
        self.assertEqual(status, 200, body)
        self.assertEqual(len(json.loads(body)), 30)
        oldest = "0" * 32
        self.assertNotIn(oldest, [record["id"] for record in json.loads(body)])
        status, body = http(self.workspace, f"/api/runs/{oldest}")
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["id"], oldest)
        self.assertNotIn("configuration", json.loads(body))
        status, _ = http(self.workspace, f"/api/runs/{'z' * 32}")
        self.assertEqual(status, 404)
