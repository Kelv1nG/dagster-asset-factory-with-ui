"""Partial runs retain period-specific asset state and reject interrupted inputs."""

import tempfile
import unittest
from pathlib import Path

from report_workbench.dagster_backend.history import RunProjection
from report_workbench.dagster_backend.models import UpstreamRebuildRequired


class RunProjectionTest(unittest.TestCase):
    def test_no_match_is_visible_and_does_not_block_fallback_after_restart(self):
        config = {
            "sources": {
                "mail": {"outlook": {"folder": "Inbox"}},
                "pdf": {"attachment": {"mail": "mail"}},
            }
        }
        entry = {
            **self.entry("source:mail", "SUCCESS"),
            "configuration": config,
            "created_at": "2026-10-10T10:00:00+00:00",
            "mail_outcomes": {"source:mail": "no_match"},
        }
        self.projection.restore_missing([entry])
        self.assertEqual(self.projection.nodes(entry)["source:mail"], "NO_MATCH")
        self.projection.assert_reusable(
            "sales", "local", "2026-10", config, "source:pdf"
        )
        entry["mail_outcomes"] = {"source:mail": "matched"}
        self.projection.record(entry, [self.event("sources__mail", "SUCCESS", 4)])
        self.assertEqual(self.projection.nodes(entry)["source:mail"], "SUCCESS")

    def test_missing_projection_rebuilds_from_run_scoped_cached_events(self):
        first = self.entry("raw", "SUCCESS")
        second = self.entry("summary", "SUCCESS")
        first["created_at"] = "2026-12-01T00:00:00+00:00"
        second["created_at"] = "2026-12-01T00:01:00+00:00"
        self.projection.restore_missing([first, second])
        self.assertEqual(
            self.projection.nodes(second), {"raw": "SUCCESS", "summary": "SUCCESS"}
        )

    def test_later_event_page_preserves_asset_success_before_run_cancellation(self):
        entry = self.entry("raw", "CANCELED")
        entry["nodes"] = {"raw": "RUNNING"}
        self.projection.record(entry, [self.event("raw", "START", 1)])
        entry["nodes"]["raw"] = "SUCCESS"
        self.projection.record(entry, [self.event("raw", "SUCCESS", 2)])
        self.assertEqual(self.projection.nodes(entry), {"raw": "SUCCESS"})
        self.projection.assert_reusable(
            "sales", "local", "2026-10", self.config, "summary"
        )

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.projection = RunProjection(self.root)
        self.config = {
            "steps": {
                "raw": {"type": "excel_table"},
                "summary": {"type": "dbt_table", "depends_on": ["raw"]},
                "report": {"type": "excel_report", "depends_on": ["summary"]},
            }
        }

    def entry(self, asset, status, *, location="local"):
        return {
            "id": asset + status,
            "report_id": "sales",
            "report_location": location,
            "month": "2026-10",
            "configuration": self.config,
            "status": status,
            "nodes": {asset: status},
            "end_time": 3,
        }

    def event(self, asset, status, at):
        return {
            "step_key": "sales__" + asset,
            "event_type": "STEP_" + status,
            "time": at,
        }

    def test_partial_run_preserves_untouched_nodes_and_scopes_local_and_shared(self):
        first = self.entry("raw", "SUCCESS")
        self.projection.record(first, [self.event("raw", "SUCCESS", 1)])
        second = self.entry("summary", "SUCCESS")
        self.projection.record(second, [self.event("summary", "SUCCESS", 2)])
        self.assertEqual(
            self.projection.nodes(second), {"raw": "SUCCESS", "summary": "SUCCESS"}
        )
        self.assertEqual(
            self.projection.nodes(self.entry("summary", "SUCCESS", location="shared")),
            {},
        )

    def test_failed_upstream_blocks_downstream_after_reopening_until_rebuilt(self):
        failed = self.entry("raw", "FAILURE")
        self.projection.record(
            failed, [self.event("raw", "START", 1), self.event("raw", "FAILURE", 2)]
        )
        reopened = RunProjection(self.root)
        with self.assertRaises(UpstreamRebuildRequired) as context:
            reopened.assert_reusable("sales", "local", "2026-10", self.config, "report")
        self.assertEqual(context.exception.asset_ids, ["raw"])
        reopened.assert_reusable("sales", "local", "2026-10", self.config, "raw")
        reopened.record(self.entry("raw", "SUCCESS"), [self.event("raw", "SUCCESS", 4)])
        reopened.assert_reusable("sales", "local", "2026-10", self.config, "report")

    def test_failed_daily_asset_does_not_invalidate_the_following_day(self):
        failed = {**self.entry("raw", "FAILURE"), "month": "2026-10-02"}
        self.projection.record(
            failed, [self.event("raw", "START", 1), self.event("raw", "FAILURE", 2)]
        )
        with self.assertRaises(UpstreamRebuildRequired):
            self.projection.assert_reusable(
                "sales", "local", "2026-10-02", self.config, "report"
            )
        self.projection.assert_reusable(
            "sales", "local", "2026-10-03", self.config, "report"
        )

    def test_canceled_started_asset_is_marked_canceled_but_unstarted_nodes_are_untouched(
        self,
    ):
        entry = self.entry("summary", "CANCELED")
        entry["nodes"] = {"summary": "RUNNING"}
        self.projection.record(entry, [self.event("summary", "START", 1)])
        self.assertEqual(self.projection.nodes(entry), {"summary": "CANCELED"})
        with self.assertRaises(UpstreamRebuildRequired):
            self.projection.assert_reusable(
                "sales", "local", "2026-10", self.config, "report"
            )
