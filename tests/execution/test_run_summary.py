import json
import unittest
from pathlib import Path

from report_workbench.execution.run_summary import build_run_summary


class RunSummaryTest(unittest.TestCase):
    def setUp(self):
        self.entry: dict = {
            "id": "a" * 32,
            "report_id": "sales",
            "report_location": "shared",
            "variant": "North",
            "month": "2026-Q3",
            "source_revision": "rev",
            "status": "SUCCESS",
            "created_at": "2026-10-01T01:02:03+00:00",
            "configuration": {
                "steps": {
                    "book": {"type": "excel_report"},
                    "other": {"type": "excel_report"},
                }
            },
            "output_policy": {"root": str(Path.cwd())},
            "nodes": {"book": "SUCCESS", "other": "SKIPPED"},
            "logs": ["private"],
            "console": "private",
            "checks": {
                "a:ok": {
                    "target": "a",
                    "name": "ok",
                    "blocking": False,
                    "status": "PASSED",
                    "count": 0,
                },
                "a:skip": {
                    "target": "a",
                    "name": "skip",
                    "blocking": False,
                    "status": "SKIPPED",
                    "missing_inputs": ["tab1"],
                },
                "b:warn": {
                    "target": "b",
                    "name": "warn",
                    "blocking": False,
                    "status": "FAILED",
                    "count": 3,
                    "sql": "private",
                    "rows": ["private"],
                },
            },
        }

    def test_warning_and_skipped(self):
        summary = build_run_summary(self.entry, [], blocked=set())
        self.assertEqual(
            summary["quality"],
            {
                "status": "WARNING",
                "passed": 1,
                "warnings": 1,
                "skipped": 1,
                "errors": 0,
                "blocking_failures": 0,
            },
        )
        self.assertEqual(summary["execution"]["status"], "SUCCESS")
        self.assertIsNone(summary["execution"]["started_at"])
        self.assertEqual([c["count"] for c in summary["checks"]], [3, None, 0])
        self.assertEqual(summary["checks"][1]["missing_inputs"], ["tab1"])
        self.assertNotIn("private", json.dumps(summary))
        self.assertEqual(summary["period"], "2026-Q3")

    def test_quality_precedence(self):
        checks = self.entry["checks"]
        checks["b:warn"]["blocking"] = True
        for status, expected in [
            ("ERROR", "ERROR"),
            ("FAILED", "FAILED"),
            ("PASSED", "INCOMPLETE"),
        ]:
            checks["b:warn"]["status"] = status
            self.assertEqual(
                build_run_summary(self.entry, [], blocked=set())["quality"]["status"],
                expected,
            )
        self.entry.update(status="FAILURE", nodes={})
        self.entry["checks"] = {"a:skip": checks["a:skip"]}
        self.assertEqual(
            build_run_summary(self.entry, [], blocked=set())["quality"]["status"],
            "INCOMPLETE",
        )
        checks["a:skip"].pop("missing_inputs")
        self.assertEqual(
            build_run_summary(self.entry, [], blocked=set())["quality"]["status"],
            "NOT_EVALUATED",
        )

    def test_single_asset_without_planned_rules(self):
        self.entry.update(asset_id="book", checks={})
        summary = build_run_summary(self.entry, [], blocked=set())
        self.assertEqual(summary["scope"], "asset")
        self.assertEqual(summary["quality"]["status"], "NOT_EVALUATED")
        self.assertEqual([item["asset_id"] for item in summary["outputs"]], ["book"])

    def test_publication_scope(self):
        receipt = {
            "stage": "reports",
            "run_id": self.entry["id"],
            "asset_id": "book",
            "report_id": "sales",
            "location": "shared",
            "period": "2026-Q3",
            "variant": "North",
            "path": str(Path.cwd() / "book.xlsx"),
        }
        unrelated = [
            dict(receipt, **change)
            for change in (
                {"run_id": "old"},
                {"variant": "South"},
                {"stage": "processed"},
                {"path": str(Path.cwd() / ".." / "old.xlsx")},
            )
        ]
        summary = build_run_summary(self.entry, unrelated, blocked={"other"})
        self.assertEqual(
            [o["status"] for o in summary["outputs"]], ["UNKNOWN", "BLOCKED"]
        )
        self.entry["nodes"]["book"] = "FAILURE"
        self.assertEqual(
            build_run_summary(self.entry, unrelated, blocked=set())["outputs"][0][
                "status"
            ],
            "NOT_PUBLISHED",
        )
        self.entry.update(selection_mode="selected", resolved_asset_ids=["book"])
        selected = build_run_summary(
            self.entry, [dict(receipt, partial=True)], blocked=set()
        )
        self.assertEqual(
            selected["outputs"],
            [{"asset_id": "book", "status": "PARTIAL", "path": "book.xlsx"}],
        )
        self.entry.update(check_name="ok", asset_id="a")
        self.assertEqual(
            build_run_summary(self.entry, [receipt], blocked=set())["outputs"], []
        )
