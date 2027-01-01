"""A validated version is scoped to its graph, period, variant and location."""

import tempfile
import unittest
from pathlib import Path

import duckdb

from report_workbench.components.report import table_signature
from report_workbench.dagster_backend.freshness import input_plan, node_revisions
from report_workbench.dagster_backend.history import RunProjection
from report_workbench.dagster_backend.models import UpstreamRebuildRequired
from report_workbench.reports.publication import publication_settings


class ReportFreshnessTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config: dict = {
            "steps": {
                "raw": {"type": "excel_table", "target_table": "inputs.sales"},
                "summary": {
                    "type": "dbt_table",
                    "target_table": "processed.total",
                    "depends_on": ["raw"],
                    "dbt_model": "summary",
                },
                "other": {"type": "excel_table", "target_table": "inputs.other"},
                "report": {
                    "type": "excel_report",
                    "depends_on": ["raw", "summary", "other"],
                },
            }
        }
        self.report: dict = {
            "configuration": self.config,
            "path": str(self.root),
            "sql": {"summary": "select 1"},
        }
        self.projection = RunProjection(self.root)
        self.scope = {
            "report_id": "sales",
            "report_location": "local",
            "month": "2026-10",
            "variant": "north",
        }
        self.history = []
        self.record("raw", "summary", "other")

    def entry(self):
        return {
            **self.scope,
            "id": str(len(self.history) + 1),
            "configuration": self.config,
            "node_revisions": node_revisions(self.report, None),
        }

    def record(self, *nodes, status="SUCCESS", content="1"):
        entry = self.entry()
        index = int(entry["id"])
        entry.update(
            nodes=dict.fromkeys(nodes, status),
            status=status,
            created_at=f"2026-10-01T00:00:0{index}+00:00",
            end_time=index,
            fingerprints=dict.fromkeys(nodes, content),
            table_schemas={
                name: {"table": self.config["steps"][name]["target_table"]}
                for name in nodes
                if not name.startswith("source:")
            },
        )
        self.projection.record(
            entry,
            [
                {
                    "event_type": "STEP_" + status,
                    "step_key": "sales__" + name,
                    "time": index,
                }
                for name in nodes
            ],
        )
        self.history.append(entry)

    def statuses(self, **overrides):
        entry = {**self.entry(), **overrides}
        plan = input_plan(
            self.projection.read(entry), entry, "report", current_run=False
        )
        return [item["status"] for item in plan.values()]

    def test_replacing_raw_invalidates_only_its_descendants_and_survives_rebuild(self):
        self.record("raw")
        self.assertEqual(self.statuses(), ["reused"] * 3)
        self.record("raw", content="2")
        self.assertEqual(self.statuses(), ["reused", "stale", "reused"])
        self.record("summary", content="3")
        self.assertEqual(self.statuses(), ["reused"] * 3)
        self.record("raw", status="FAILURE")
        self.assertEqual(self.statuses(), ["failed", "stale", "reused"])
        self.projection.path(self.scope).unlink()
        self.projection.restore_missing(self.history)
        self.assertEqual(self.statuses(), ["failed", "stale", "reused"])
        self.assertEqual(
            self.projection.read(self.scope)["validated"]["raw"]["run_id"], "3"
        )

    def test_skipped_input_blocks_single_and_selected_reuse_after_rebuild(self):
        self.record("raw", status="SKIPPED")
        self.history[-1]["status"] = "FAILURE"
        for rebuilt in (False, True):
            with self.subTest(rebuilt=rebuilt):
                if rebuilt:
                    self.projection.path(self.scope).unlink()
                    self.projection.restore_missing(self.history)
                self.assertEqual(self.statuses(), ["skipped", "stale", "reused"])
                with self.assertRaises(UpstreamRebuildRequired) as blocked:
                    self.projection.assert_reusable(
                        "sales",
                        "local",
                        "2026-10",
                        self.config,
                        "summary",
                        variant="north",
                    )
                self.assertEqual(blocked.exception.asset_ids, ["raw"])
        self.record("raw")
        self.assertEqual(self.statuses(), ["reused"] * 3)

    def test_mixed_input_plan(self):
        from report_workbench.dagster_backend.freshness import selection_plans
        from report_workbench.dagster_backend.selection import resolve_selection

        selection = resolve_selection(self.config, ("report", "summary"))
        self.record("summary", status="FAILURE")
        state = self.projection.read(self.scope)
        plans = selection_plans(state, self.entry(), selection)
        self.assertEqual(plans["report"]["summary"], {"status": "selected"})
        self.assertEqual(plans["summary"]["raw"]["status"], "reused")
        self.assertEqual(plans["report"]["other"]["status"], "reused")
        state["nodes"]["raw"] = "FAILURE"
        with self.assertRaises(UpstreamRebuildRequired) as err:
            selection_plans(state, self.entry(), selection)
        self.assertEqual(err.exception.asset_ids, ["raw"])

    def test_selected_producer_is_never_reused(self):
        entry = {**self.entry(), "resolved_asset_ids": ["summary", "report"]}
        plan = input_plan(
            self.projection.read(self.scope), entry, "report", current_run=True
        )
        self.assertEqual(
            [item["status"] for item in plan.values()], ["reused", "stale", "reused"]
        )

    def test_selected_import_requires_the_validated_workbook(self):
        from report_workbench.dagster_backend.freshness import selection_plans
        from report_workbench.dagster_backend.selection import resolve_selection

        self.config["sources"] = {"book": {"path": "in.xlsx"}}
        self.config["steps"]["raw"]["source"] = "book"
        self.record("source:book", content="original")
        selection = resolve_selection(self.config, ("raw",))
        state = self.projection.read(self.scope)
        plan = selection_plans(state, self.entry(), selection)
        self.assertEqual(plan["raw"]["source:book"]["file_checksum"], "original")
        state["validated"]["source:book"]["fingerprint"] = None
        with self.assertRaises(UpstreamRebuildRequired):
            selection_plans(state, self.entry(), selection)

    def test_source_versions_follow_content(self):
        self.config["sources"] = {"book": {"addon": {"id": "named_book"}}}
        self.config["steps"]["raw"]["source"] = "book"
        self.record("source:book", content="original")
        self.record("raw", "summary")
        self.record("source:book", content="original")
        self.assertEqual(self.statuses(), ["reused"] * 3)
        self.record("source:book", content="changed")
        self.assertEqual(self.statuses(), ["stale", "stale", "reused"])
        self.projection.path(self.scope).unlink()
        self.projection.restore_missing(self.history)
        self.assertEqual(self.statuses(), ["stale", "stale", "reused"])

    def test_isolation_and_revisions(self):
        for scope in [
            {"variant": "south"},
            {"report_location": "shared"},
            {"month": "2026-11"},
            {"report_id": "cost"},
        ]:
            self.assertEqual(self.statuses(**scope), ["missing"] * 3)
        self.config["publication"] = {"mode": "strict"}
        self.assertEqual(self.statuses(), ["reused"] * 3)
        self.report["sql"]["summary"] = "select 2"
        self.assertEqual(self.statuses(), ["reused", "stale", "reused"])
        self.config["steps"]["raw"]["sheet"] = "a new sheet"
        self.assertEqual(self.statuses(), ["stale", "stale", "reused"])

    def test_current_run_never_substitutes_a_previous_success(self):
        self.record("raw", "other")
        entry = self.history[-1]
        plan = input_plan(
            self.projection.read(entry), entry, "report", current_run=True
        )
        self.assertEqual(plan["summary"]["status"], "stale")
        self.assertEqual(plan["raw"]["status"], "success")

    def test_empty_table_is_valid_and_row_or_schema_changes_are_detected(self):
        with duckdb.connect() as db:
            db.execute("CREATE TABLE main.sales(amount INTEGER)")
            _, empty = table_signature(db, "main.sales")
            db.execute("INSERT INTO main.sales VALUES (1)")
            _, initial = table_signature(db, "main.sales")
            db.execute("UPDATE main.sales SET amount = 2")
            _, replaced = table_signature(db, "main.sales")
            db.execute("ALTER TABLE main.sales RENAME amount TO sales")
            _, renamed = table_signature(db, "main.sales")
            self.assertEqual(len({empty, initial, replaced, renamed}), 4)

    def test_external_model_is_part_of_its_revision(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "models" / "summary.sql"
            path.parent.mkdir()
            path.write_text("select 1")
            self.config["steps"]["summary"]["project_dir"] = folder
            self.report["sql"].clear()
            self.record("summary")
            path.write_text("select 2")
            self.assertEqual(self.statuses(), ["reused", "stale", "reused"])

    def test_report_defaults_can_be_overridden_one_setting_at_a_time(self):
        defaults = publication_settings(self.config, "report")
        self.assertEqual(
            (defaults.mode, defaults.missing_output, defaults.delivery),
            ("partial", "preserve", "complete_only"),
        )
        self.config["publication"] = {
            "mode": "strict",
            "missing_output": "blank",
            "delivery": "include_partial",
        }
        self.config["steps"]["report"]["delivery_policy"] = "complete_only"
        chosen = publication_settings(self.config, "report")
        self.assertEqual(
            (chosen.mode, chosen.missing_output, chosen.delivery),
            ("strict", "blank", "complete_only"),
        )
