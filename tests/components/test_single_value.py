"""Read one worksheet value and expose it directly to SQL and templates."""

import os
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import duckdb
import xlwt
from openpyxl import Workbook, load_workbook

from report_workbench.components.excel_table import ExcelTableStep
from report_workbench.execution.issues import describe_failure
from tests.report_helpers import workspace
from tests.support.definitions import load_report


class SingleValueTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.workspace = workspace(self.root)
        self.path = self.root / "source.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Summary"
        sheet.append(["Total", 0, "Total", False])
        sheet.append([" Total ", 42.25, "Total", 50])
        sheet.append(["Blank", None, "Missing cache", "=1+2"])
        sheet.append(["Error", "#N/A", "October 1031", 77])
        book.save(self.path)
        self.base: dict[str, object] = {
            "type": "excel_table",
            "source_path": str(self.path),
            "sheet": "Summary",
            "target_table": "inputs.balance",
        }

    def read(self, **settings):
        step = ExcelTableStep.model_validate(
            {**self.base, "single_value": {"anchor": "Total", **settings}}
        )
        return step.run(self.workspace, "balance")

    def result(self):
        with duckdb.connect(str(self.workspace.database_path), read_only=True) as db:
            return db.execute("select * from inputs.balance").fetchall()

    def test_quarter_range_in_excel_anchor(self):
        self.workspace = replace(
            self.workspace,
            period_type="quarterly",
            partition_start=datetime(2026, 7, 1, tzinfo=UTC),
            partition_end=datetime(2026, 10, 1, tzinfo=UTC),
        )
        book = load_workbook(self.path)
        book.active.append(["Qtr Return (7/26 - 9/26)", 12])
        book.save(self.path)
        book.close()
        self.read(
            anchor='Qtr Return ({{ run.quarter.calendar_start | date("M/YY") }} - '
            '{{ run.quarter.calendar_end | date("M/YY") }})',
            output="quarter_return",
        )
        self.assertEqual(self.result(), [(12,)])

    def test_order_types_metadata_and_preview(self):
        for pos, value in [("first", 0), (2, False), (3, 42.25), ("last", 50)]:
            with self.subTest(pos=pos):
                self.read(occurrence=pos)
                self.assertEqual(self.result(), [(value,)])
                if pos == 2:
                    self.assertIs(self.result()[0][0], False)
        self.base["column_types"] = {"amount": "DECIMAL(18,2)"}
        meta = self.read(output="amount", within="A2:D2", occurrence=1)
        self.assertEqual(meta["anchor_cell"], "Summary!A2")
        self.assertEqual(meta["value_cell"], "Summary!B2")
        self.assertEqual(meta["row_count"], 1)
        self.assertIsInstance(self.result()[0][0], Decimal)
        book = load_workbook(meta["preview_path"])
        self.assertEqual(list(book.active.values), [("amount",), (42.25,)])
        book.close()

    def test_failures_keep_previous_publication(self):
        preview = Path(self.read(occurrence=3)["preview_path"])
        before = preview.read_bytes()
        for args, message in [
            ({}, "AMBIGUOUS_ANCHOR.*A1.*C1.*A2.*C2"),
            ({"occurrence": 5}, "Occurrence 5.*4"),
            ({"anchor": "Lost"}, "ANCHOR_NOT_FOUND"),
            ({"anchor": "Blank"}, "B3.*blank"),
            ({"anchor": "Missing cache"}, "D3.*cached"),
            ({"anchor": "Error"}, "B4.*#N/A"),
            ({"within": "A1:A2"}, "outside|OUT_OF_BOUNDS"),
        ]:
            with self.subTest(args=args), self.assertRaisesRegex(RuntimeError, message):
                self.read(**args)
        self.base["column_types"] = {"value": "INTEGER"}
        with self.assertRaisesRegex(RuntimeError, "B2.*INTEGER"):
            self.read(occurrence=3)
        self.assertEqual(self.result(), [(42.25,)])
        self.assertEqual(preview.read_bytes(), before)

    def test_incomplete_scan_is_never_selected(self):
        book = Workbook()
        book.active.title = "Summary"
        for i in range(101):
            book.active.append(["Total", i])
        book.save(self.path)
        with self.assertRaisesRegex(RuntimeError, "SCAN_LIMIT_EXCEEDED"):
            self.read(occurrence=1)

    def test_run_issues_identify_the_lookup_without_disclosing_cell_values_or_paths(
        self,
    ):
        for settings, code, detail in [
            ({}, "excel.anchor_ambiguous", "A1, C1, A2, C2"),
            ({"occurrence": 5}, "excel.occurrence_unavailable", "5"),
            ({"anchor": "Lost"}, "excel.anchor_missing", "Lost"),
            ({"anchor": "Missing cache"}, "excel.value_invalid", "D3"),
        ]:
            with self.subTest(settings=settings):
                with self.assertRaises(RuntimeError) as raised:
                    self.read(**settings)
                issue = describe_failure(raised.exception)
                self.assertEqual(issue.code, code)
                self.assertIn("Summary", issue.message)
                self.assertIn(detail, issue.message)
                self.assertNotIn(str(self.root), issue.message)
                self.assertNotIn("42.25", issue.message)
                self.assertTrue(issue.suggestion)
                if code == "excel.anchor_ambiguous":
                    self.assertEqual(issue.field_path, "individual_values.0.occurrence")
                    self.assertEqual(issue.context["matches"], ["A1", "C1", "A2", "C2"])

    def test_legacy_workbook_signed_offsets(self):
        book = xlwt.Workbook()
        sheet = book.add_sheet("Summary")
        sheet.write(0, 0, 99)
        sheet.write(1, 1, "Total")
        path = self.path.with_suffix(".xls")
        book.save(str(path))
        self.base["source_path"] = str(path)
        self.read(row_offset=-1, column_offset=-1)
        self.assertEqual(self.result(), [(99,)])

    def test_invalid_settings(self):
        config = {**self.base, "single_value": {"anchor": "Total"}}
        ExcelTableStep.model_validate(config)
        for bad in [
            {"columns": ["a"]},
            {"table_name": "T"},
            {"blank_rows": 2},
            {"stop_before": "end", "marker_header": "a"},
            {"occurrence": 2},
            {"within": "A1:B2"},
            {"column_types": {"bad": "DOUBLE"}},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ExcelTableStep.model_validate({**config, **bad})
        for bad in [
            {"anchor": " "},
            {"column_offset": 0},
            {"row_offset": True},
            {"output": "_bad"},
            {"occurrence": 0},
            {"occurrence": True},
            {"occurrence": 1.5},
            {"within": "B3:A1"},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ExcelTableStep.model_validate(
                    {**config, "single_value": {"anchor": "Total", **bad}}
                )

    def test_multiple_values_share_a_row_and_fail_together(self):
        entries: list[dict[str, str | int]] = [
            {"anchor": "Total", "occurrence": 3, "data_type": "DECIMAL(18,2)"},
            {"anchor": "Total", "output": "flag", "within": "C1:D1"},
            {"anchor": "October 1031"},
        ]

        def run():
            return ExcelTableStep.model_validate(
                {**self.base, "individual_values": entries}
            ).run(self.workspace, "balance")

        meta = run()
        self.assertEqual(meta["row_count"], 1)
        self.assertEqual(meta["Total anchor_cell"], "Summary!A2")
        self.assertEqual(meta["flag value_cell"], "Summary!D1")
        self.assertEqual(self.result(), [(Decimal("42.25"), False, 77)])
        book = load_workbook(meta["preview_path"])
        self.assertEqual(
            list(book.active.values),
            [("Total", "flag", "October 1031"), (42.25, False, 77)],
        )
        book.close()
        preview = Path(meta["preview_path"]).read_bytes()
        entries[0]["occurrence"] = 1
        entries[-1]["anchor"] = "Missing"
        with self.assertRaisesRegex(RuntimeError, "Missing.*ANCHOR_NOT_FOUND"):
            run()
        self.assertEqual(self.result(), [(Decimal("42.25"), False, 77)])
        self.assertEqual(Path(meta["preview_path"]).read_bytes(), preview)

    def test_value_list_requires_distinct_output_names(self):
        for entries in (
            [],
            [{"anchor": "Total"}, {"anchor": "Other", "output": "total"}],
        ):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                ExcelTableStep.model_validate(
                    {**self.base, "individual_values": entries}
                )

    def test_period_labels_cannot_overwrite_another_output(self):
        step = ExcelTableStep.model_validate(
            {
                **self.base,
                "individual_values": [
                    {"anchor": "October {{ reporting_period.calendar_end:MMDD }}"},
                    {"anchor": "Total", "occurrence": "last", "output": "October 1031"},
                ],
            }
        )
        with self.assertRaisesRegex(RuntimeError, "Duplicate output.*October 1031"):
            step.run(self.workspace, "balance")

    def test_direct_template_and_sql_checks_on_named_source(self):
        template = Workbook()
        template.active["A1"] = "{{ inputs.balance.amount }}"
        template.active["B1"] = "{{ inputs.balance.other }}"
        template.save(self.root / "template.xlsx")
        raw = {
            **self.base,
            "source": "statement",
            "individual_values": [
                {
                    "anchor": "October {{ reporting_period.calendar_end:MMDD }}",
                    "output": "amount",
                    "occurrence": 1,
                },
                {"anchor": "Total", "output": "other", "occurrence": "last"},
            ],
        }
        del raw["source_path"]
        loaded = load_report(
            self.root,
            report_id="sales",
            sources={"statement": {"path": "source.xlsx"}},
            checks={
                "raw": {
                    "matches": {
                        "sql": "SELECT * FROM inputs.balance WHERE amount IS DISTINCT FROM 77"
                    },
                    "mismatch": {
                        "sql": "SELECT * FROM inputs.balance WHERE amount IS DISTINCT FROM 78"
                    },
                }
            },
            steps={
                "raw": raw,
                "report": {
                    "type": "excel_report",
                    "depends_on": ["raw"],
                    "template_path": "template.xlsx",
                    "output_filename": "report.xlsx",
                },
            },
        )
        with patch.dict(
            os.environ, {"REPORT_WORKSPACE_ROOT": str(self.root / "workspaces")}
        ):
            result = loaded.resolve_implicit_global_asset_job_def().execute_in_process(
                partition_key="2026-10-01"
            )
        self.assertTrue(result.success)
        self.assertEqual(
            {
                item.check_name: item.passed
                for item in result.get_asset_check_evaluations()
            },
            {"matches": True, "mismatch": False},
        )
        output = load_workbook(self.root / "storage/reports/2026-10/report.xlsx")
        self.assertEqual(output.active["A1"].value, 77)
        self.assertEqual(output.active["B1"].value, 50)
        output.close()
