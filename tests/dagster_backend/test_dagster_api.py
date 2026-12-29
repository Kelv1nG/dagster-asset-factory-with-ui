"""GraphQL contracts keep selection, ownership, errors, and log cursors explicit."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from report_workbench.dagster_backend.graphql import DagsterApi
from report_workbench.dagster_backend.models import (
    EngineOperationError,
    EngineUnavailable,
    PreparedReport,
)


class DagsterApiTest(unittest.TestCase):
    def setUp(self):
        self.api = DagsterApi(12345, workspace_id="owned-sandbox")
        self.api.repository = "__repository__"
        self.prepared = PreparedReport(
            "a" * 64,
            Path("snapshot/report"),
            "monthly_sales",
            "local",
            "revision",
            (("monthly_sales", "summary"),),
        )

    def test_launch_sends_exact_asset_keys_partition_and_ownership_tags(self):
        reply = {
            "launchRun": {
                "__typename": "LaunchRunSuccess",
                "run": {"runId": "native-run"},
            }
        }
        with patch.object(self.api, "execute", return_value=reply) as execute:
            result = self.api.launch(
                self.prepared, "launch-id", "2026-10", self.prepared.asset_keys
            )
        self.assertEqual(result, "native-run")
        params = execute.call_args.args[1]["params"]
        self.assertEqual(
            params["selector"]["assetSelection"],
            [{"path": ["monthly_sales", "summary"]}],
        )
        tags = {tag["key"]: tag["value"] for tag in params["executionMetadata"]["tags"]}
        self.assertEqual(tags["dagster/partition"], "2026-10-01")
        self.assertEqual(tags["analyst_launch"], "launch-id")
        self.assertEqual(tags["workbench/workspace_id"], "owned-sandbox")
        self.assertEqual(execute.call_count, 1)

    def test_launch_excludes_skipped_checks_even_when_none_remain(self):
        reply = {
            "launchRun": {"__typename": "LaunchRunSuccess", "run": {"runId": "native"}}
        }
        checks = {
            "summary:compare": {
                "target": "summary",
                "name": "compare",
                "status": "SKIPPED",
            }
        }
        for expected in (
            [],
            [{"assetKey": {"path": ["monthly_sales", "summary"]}, "name": "local"}],
        ):
            if expected:
                checks["summary:local"] = {
                    "target": "summary",
                    "name": "local",
                    "status": "QUEUED",
                }
            with patch.object(self.api, "execute", return_value=reply) as execute:
                self.api.launch(
                    self.prepared,
                    "launch-id",
                    "2026-10",
                    self.prepared.asset_keys,
                    checks=checks,
                )
            selector = execute.call_args.args[1]["params"]["selector"]
            self.assertEqual(selector["assetCheckSelection"], expected)

    def test_http_200_launch_rejection_is_not_success_and_is_not_retried(self):
        reply = {
            "launchRun": {
                "__typename": "RunConfigValidationInvalid",
                "errors": [{"message": "Bad partition"}],
            }
        }
        with (
            patch.object(self.api, "execute", return_value=reply) as execute,
            self.assertRaisesRegex(EngineOperationError, "Bad partition"),
        ):
            self.api.launch(
                self.prepared, "launch-id", "2026-10", self.prepared.asset_keys
            )
        self.assertEqual(execute.call_count, 1)

    def test_launch_sends_both_dimensions_of_the_selected_variant(self):
        reply = {
            "launchRun": {"__typename": "LaunchRunSuccess", "run": {"runId": "native"}}
        }
        with patch.object(self.api, "execute", return_value=reply) as execute:
            self.api.launch(
                self.prepared,
                "variant-id",
                "2026-Q4",
                self.prepared.asset_keys,
                variant="B",
            )
        metadata = execute.call_args.args[1]["params"]["executionMetadata"]
        tags = {tag["key"]: tag["value"] for tag in metadata["tags"]}
        self.assertEqual(tags["dagster/partition"], "2026-10-01|B")
        self.assertEqual(tags["dagster/partition/period"], "2026-10-01")
        self.assertEqual(tags["dagster/partition/variant"], "B")

    def test_events_decode_materializations_and_build_full_compute_log_keys(self):
        reply = {
            "logsForRun": {
                "__typename": "EventConnection",
                "cursor": "opaque",
                "hasMore": False,
                "events": [
                    {
                        "__typename": "LogsCapturedEvent",
                        "message": "Capturing logs",
                        "timestamp": "1000",
                        "level": "DEBUG",
                        "eventType": "LOGS_CAPTURED",
                        "stepKey": None,
                        "fileKey": "abcdefgh",
                    },
                    {
                        "__typename": "MaterializationEvent",
                        "message": "Materialized",
                        "timestamp": "2000",
                        "level": "DEBUG",
                        "eventType": "ASSET_MATERIALIZATION",
                        "stepKey": "monthly_sales__summary",
                        "assetKey": {"path": ["monthly_sales", "summary"]},
                        "partition": "2026-10-01",
                        "metadataEntries": [
                            {"label": "table", "text": "processed.sales"},
                            {"label": "oversized_json_cells", "intValue": 2},
                            {"label": "table_columns", "text": '["region", "amount"]'},
                        ],
                    },
                ],
            }
        }
        with patch.object(self.api, "execute", return_value=reply):
            page = self.api.events("native-run", None)
        self.assertEqual(page.cursor, "opaque")
        self.assertEqual(
            page.events[0]["log_key"], ("native-run", "compute_logs", "abcdefgh")
        )
        self.assertEqual(page.events[1]["asset_key"], ("monthly_sales", "summary"))
        self.assertEqual(page.events[1]["time"], 2)
        self.assertEqual(page.events[1]["oversized_json_cells"], 2)
        self.assertEqual(
            page.events[1]["table_schema"],
            {"table": "processed.sales", "columns": ["region", "amount"]},
        )

    def test_step_failure_metadata_is_optional_and_validated(self):
        issue = {
            "code": "file.missing",
            "title": "Missing file",
            "message": "Input unavailable.",
            "suggestion": "Check the file.",
        }
        events = []
        for text in (None, "{", "[]", "{}", json.dumps({**issue, "extra": "private"})):
            events.append(
                {
                    "eventType": "STEP_FAILURE",
                    "stepKey": "report__raw",
                    "failureMetadata": {
                        "metadataEntries": [{"label": "workbench_issue", "text": text}]
                    }
                    if text is not None
                    else None,
                }
            )
        reply = {
            "logsForRun": {
                "__typename": "EventConnection",
                "cursor": "c",
                "hasMore": False,
                "events": events,
            }
        }
        with patch.object(self.api, "execute", return_value=reply):
            page = self.api.events("run", None)
        self.assertTrue(all("issue" not in event for event in page.events[:-1]))
        self.assertEqual(page.events[-1]["issue"]["code"], "file.missing")
        self.assertNotIn("private", str(page.events))

    def test_mail_materialization_uses_structured_outcome(self):
        event = {
            "__typename": "MaterializationEvent",
            "eventType": "ASSET_MATERIALIZATION",
            "stepKey": "sales__sources__mail",
            "assetKey": {"path": ["sales", "sources", "mail"]},
            "metadataEntries": [
                {"label": "mail_outcome", "text": "no_match"},
                {"label": "private", "text": "other"},
            ],
        }
        reply = {
            "logsForRun": {
                "__typename": "EventConnection",
                "cursor": "c",
                "hasMore": False,
                "events": [event],
            }
        }
        with patch.object(self.api, "execute", return_value=reply):
            page = self.api.events("run", None)
        self.assertEqual(page.events[0]["mail_outcome"], "no_match")
        self.assertNotIn("other", str(page.events))

    def test_cancel_uses_safe_termination(self):
        with patch.object(
            self.api,
            "execute",
            return_value={"terminateRun": {"__typename": "TerminateRunSuccess"}},
        ) as execute:
            self.api.terminate("native-run")
        self.assertIn("SAFE_TERMINATE", execute.call_args.args[0])

    def test_reload_checks_the_actual_snapshot_exposed_by_the_code_location(self):
        replies = [
            {"reloadRepositoryLocation": {"__typename": "WorkspaceLocationEntry"}},
            {
                "pipelineOrError": {
                    "__typename": "Pipeline",
                    "tags": [{"key": "workbench/snapshot_id", "value": "old"}],
                }
            },
        ]
        with (
            patch.object(self.api, "execute", side_effect=replies),
            self.assertRaisesRegex(EngineUnavailable, "snapshot"),
        ):
            self.api.reload_location("new")
