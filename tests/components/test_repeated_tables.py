"""Select one worksheet block without mixing repeated headers or bodies."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import duckdb
import xlwt
from excel_data_reader import ExcelReader
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

from report_workbench.components.excel_table import ExcelTableStep
from tests.report_helpers import workspace


class RepeatedTableTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name) / "blocks.xlsx"
        self.target = workspace(folder.name)
        self.preview = self.target.inputs_dir / "orders.xlsx"

    def blocks(self, positions, *, native=False, markers=False):
        book = Workbook()
        sheet = book.active
        sheet.title = "Data"
        sheet["L1"] = "Unrelated"
        for number, (row, column) in enumerate(positions, 1):
            for offset, header in enumerate(("ID", "Amount", "Region")):
                sheet.cell(row, column + offset, header)
                sheet.cell(row + 1, column + offset, number * 10 + offset)
            if markers:
                sheet.cell(row + 2, column, "END")
        if native:
            sheet.add_table(Table(displayName="Actuals", ref="A12:C13"))
        book.save(self.source)
        book.close()

    def step(self, **kwargs):
        if "column_pattern" not in kwargs and "table_name" not in kwargs:
            kwargs.setdefault("columns", ["Region", "ID", "Amount"])
        return ExcelTableStep.model_validate(
            dict(
                source_path=str(self.source),
                sheet="Data",
                target_table="inputs.orders",
                **kwargs,
            )
        )

    def rows(self):
        with duckdb.connect(str(self.target.database_path), read_only=True) as db:
            return db.execute("SELECT * FROM inputs.orders").fetchall()

    def test_within_imports_middle_block(self):
        self.blocks([(3, 1), (3, 5), (3, 9)])
        result = self.step(within="E3:G500").run(self.target, "orders")
        self.assertEqual(result["source_range"], "Data!E3:G4")
        self.assertEqual(self.rows(), [(22, 20, 21)])
        book = load_workbook(self.preview, read_only=True)
        self.addCleanup(book.close)
        self.assertEqual(
            list(book.active.values), [("Region", "ID", "Amount"), (22, 20, 21)]
        )

    def test_stacked_occurrence_uses_worksheet_order_and_scoped_matches(self):
        self.blocks([(3, 1), (12, 1), (21, 1)], native=True)
        result = self.step(occurrence=2).run(self.target, "orders")
        self.assertEqual(result["source_range"], "Data!A12:C13")
        self.assertEqual(self.rows(), [(22, 20, 21)])
        self.step(within="A12:C30", occurrence=2).run(self.target, "orders")
        self.assertEqual(self.rows(), [(32, 30, 31)])
        self.blocks([(5, 1), (8, 1), (11, 1)])
        self.step(occurrence=2, blank_rows=1).run(self.target, "orders")
        self.assertEqual(self.rows(), [(22, 20, 21)])

    def test_exact_layout_prevents_mixed_columns(self):
        pattern = [{"type": "header", "name": h} for h in ("ID", "Amount", "Region")]
        for gap in (0, 1):
            with self.subTest(gap=gap):
                self.blocks([(3, 1), (3, 4 + gap), (3, 7 + 2 * gap)])
                self.step(column_pattern=pattern, occurrence=2, within="A1:K50").run(
                    self.target, "orders"
                )
                self.assertEqual(self.rows(), [(20, 21, 22)])

    def test_selection_failures_preserve_existing_outputs(self):
        self.blocks([(3, 1)])
        self.step().run(self.target, "orders")
        previous = self.preview.read_bytes()
        for positions, options, message in (
            ([(3, 1), (3, 5), (3, 9)], {}, "overlap.*Exact column layout"),
            (
                [(3, 1), (3, 4), (3, 7)],
                {"require_consecutive_columns": True},
                "overlap",
            ),
            ([(3, 1), (6, 1), (9, 1)], {}, "overlap.*Body rules"),
            ([(3, 1), (12, 1), (21, 1)], {"occurrence": 4}, "Occurrence 4.*3.*A12:C13"),
            ([(3, 1)], {"within": "G1:J50"}, "G1:J50"),
            ([(3, 1)], {"occurrence": 2}, "Occurrence 2"),
        ):
            with self.subTest(options=options, positions=positions):
                self.blocks(positions)
                with self.assertRaisesRegex(RuntimeError, message):
                    self.step(**{"occurrence": 1, **options}).run(self.target, "orders")
                self.assertEqual(self.preview.read_bytes(), previous)
                self.assertEqual(self.rows(), [(12, 10, 11)])

    def test_provisional_match_is_not_selectable(self):
        self.blocks([(3, 1)])
        self.step().run(self.target, "orders")
        previous = self.preview.read_bytes()
        self.blocks([(3, 1), (12, 1), (21, 1)])
        open_reader = ExcelReader.open
        with (
            patch.object(
                ExcelReader,
                "open",
                side_effect=lambda path: open_reader(path, max_candidates=1),
            ),
            self.assertRaisesRegex(RuntimeError, "SCAN_LIMIT_EXCEEDED"),
        ):
            self.step(occurrence=1).run(self.target, "orders")
        self.assertEqual(self.preview.read_bytes(), previous)
        self.assertEqual(self.rows(), [(12, 10, 11)])

    def test_scoped_search_cannot_reinterpret_clipped_native_table(self):
        self.blocks([(3, 1), (12, 1), (21, 1)], native=True)
        self.step(within="A12:C13", columns=["ID", "Amount"]).run(self.target, "orders")
        for area in ("A12:C12", "A12:B13"):
            with (
                self.subTest(area=area),
                self.assertRaisesRegex(RuntimeError, "Actuals.*A12:C13"),
            ):
                self.step(within=area, columns=["ID", "Amount"]).run(
                    self.target, "orders"
                )
        self.assertEqual(self.rows(), [(20, 21)])

    def test_range_limits_repeated_stop_markers(self):
        self.blocks([(3, 1), (12, 1), (21, 1)], markers=True)
        marker = {"stop_before": "END", "marker_header": "ID"}
        self.step(**marker, within="A12:C14").run(self.target, "orders")
        self.assertEqual(self.rows(), [(22, 20, 21)])
        with self.assertRaisesRegex(RuntimeError, "STOP_MARKER_NOT_FOUND"):
            self.step(**marker, within="A12:C13").run(self.target, "orders")

    def test_invalid_selection_settings(self):
        for key, values in (
            (
                "within",
                (
                    "",
                    "A:B",
                    "A0:B2",
                    "B3:A4",
                    "A4:B2",
                    "A1:XFE5",
                    "Data!A1:B5",
                    "A1:B1048577",
                ),
            ),
            ("occurrence", (False, 0, -1, 1.5, "2")),
        ):
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    self.step(**{key: value})
        for options in ({"within": "A1:B2"}, {"occurrence": 1}):
            with self.assertRaises(ValueError):
                self.step(table_name="Actuals", **options)

    def test_legacy_sheet_and_dagster_yaml(self):
        source = self.source.with_suffix(".xls")
        book = xlwt.Workbook()
        sheet = book.add_sheet("Data")
        for row in (2, 11, 20):
            sheet.write(row, 0, "ID")
            sheet.write(row + 1, 0, row)
        book.save(str(source))
        step = ExcelTableStep.resolve_from_yaml(
            f"source_path: '{source}'\nsheet: Data\ncolumns: [ID]\n"
            "within: A3:A30\noccurrence: 2\ntarget_table: inputs.orders\n"
        )
        step.run(self.target, "orders")
        self.assertEqual(self.rows(), [(11,)])
