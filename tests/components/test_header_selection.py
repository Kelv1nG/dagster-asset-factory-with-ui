"""Discover distinct worksheet tables by their requested columns."""

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import duckdb
import yaml
from excel_data_reader import ExcelReader
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

from report_workbench.components.excel_table import ExcelTableStep
from report_workbench.execution.issues import describe_failure
from tests.report_helpers import workspace


def scattered_source(path, *, native=False):
    """Write three independent blocks, including an unselected orders column."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Data"
    for start_row, start_column, rows in (
        (
            5,
            2,
            [
                ("order_id", "note", "amount", "region"),
                ("O1", "ignore", 12.5, "East"),
                ("O2", "ignore", 20, "West"),
            ],
        ),
        (
            3,
            10,
            [
                ("sku", "description", "list_price"),
                ("P1", "Widget", 100),
                ("P2", "Gadget", 50),
            ],
        ),
        (
            18,
            3,
            [("team", "target", "owner"), ("East", 500, "Maya"), ("West", 600, "Leo")],
        ),
    ):
        for row_offset, row in enumerate(rows):
            for column_offset, value in enumerate(row):
                sheet.cell(start_row + row_offset, start_column + column_offset, value)
    if native:
        sheet.add_table(Table(displayName="Orders", ref="B5:E7"))
    workbook.save(path)
    workbook.close()


def marker_source(path):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Data"
    for cell, value in {
        "B2": "column1",
        "D2": "column2",
        "B3": "first",
        "D3": "east",
        "B5": "second",
        "D5": "west",
        "B7": "END",
        "F7": "END",
        "B8": "after",
        "D8": "END",
    }.items():
        sheet[cell] = value
    workbook.save(path)
    workbook.close()


def selected_step(source, **overrides):
    fields = {
        "source_path": str(source),
        "sheet": "Data",
        "columns": ["region", "order_id", "amount"],
        "column_types": {"amount": "DECIMAL(18,2)"},
        "target_table": "inputs.orders",
        **overrides,
    }
    return ExcelTableStep.model_validate(fields)


class HeaderSelectionTest(unittest.TestCase):
    def test_failed_consecutive_search_reports_duplicate_cells_and_gap(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "positions.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "Data"
            sheet.append(
                ["region", "country", "other", None, "Region", "currency", "deviation"]
            )
            sheet.append(["Private value", "Japan", 42, None, "Europe", "EUR", 12])
            workbook.save(source)
            workbook.close()
            step = selected_step(
                source,
                columns=["region", "country", "deviation"],
                column_types={},
                require_consecutive_columns=True,
            )
            with self.assertRaisesRegex(RuntimeError, "TABLE_NOT_FOUND") as raised:
                step.run(workspace(root), "orders")
            message = str(raised.exception)
            for detail in (
                "DUPLICATE_HEADER",
                "Header search on worksheet 'Data'",
                "Require consecutive columns: Yes",
                "Header matches on row 1",
                "No consecutive block of 3 columns",
                "Gaps between matched headers: C1:D1, F1",
                "region: A1, E1",
                "country: B1",
                "deviation: G1",
            ):
                self.assertIn(detail, message)
            self.assertNotIn("Private value", message)

    def test_explanation_is_failure_only_and_cannot_replace_the_original_error(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "scattered.xlsx"
            scattered_source(source)
            target = workspace(root)
            with patch.object(
                ExcelReader, "explain", side_effect=OSError("unavailable")
            ) as explain:
                selected_step(source).run(target, "orders")
                explain.assert_not_called()
                with self.assertRaisesRegex(RuntimeError, "TABLE_NOT_FOUND") as raised:
                    selected_step(source, columns=["absent"]).run(target, "orders")
                explain.assert_called_once()
                self.assertIn(
                    "Header search details unavailable", str(raised.exception)
                )
                self.assertEqual(
                    describe_failure(raised.exception).code, "excel.table_missing"
                )

    def test_missing_header_details_prefer_the_closest_row(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "scattered.xlsx"
            scattered_source(source)
            step = selected_step(
                source, columns=["sku", "region", "order_id", "absent"]
            )
            with self.assertRaisesRegex(RuntimeError, "TABLE_NOT_FOUND") as raised:
                step.run(workspace(root), "orders")
            message = str(raised.exception)
            self.assertLess(message.index("row 5"), message.index("row 3"))
            self.assertIn("region: E5", message)
            self.assertIn("absent: missing", message)
            issue = describe_failure(raised.exception)
            self.assertEqual(issue.context["header_row"], 5)
            self.assertEqual(issue.context["missing_headers"], ["sku", "absent"])
            self.assertNotIn(str(source), issue.message)

    def test_consecutive_headers_isolate_side_by_side_tables_in_any_order(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "positions.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "Data"
            shared = ["total", "benchmark", "deviation"]
            left = ["region", "country", "stocks", "futures/swaps", *shared]
            right = ["Region", "currency", "stocks", "forwards&spot", *shared]
            sheet.append(left + [None] + right)
            japan = ["Asia", "Japan", 1, 2, 3, 4, -1]
            euro = ["Europe", "EUR", 11, 12, 23, 24, -1]
            sheet.append(japan + [None] + euro)
            sheet.append(["END"] + [None] * len(left) + ["END"])
            workbook.save(source)
            workbook.close()
            target = workspace(root)
            settings = {
                "source_path": str(source),
                "sheet": "Data",
                "columns": ["country", "region", *left[2:]],
                "target_table": "inputs.orders",
                "require_consecutive_columns": True,
            }
            for boundary in ({}, {"marker_header": "region", "stop_before": "END"}):
                with self.subTest(boundary=boundary):
                    step = ExcelTableStep.resolve_from_yaml(
                        yaml.safe_dump(settings | boundary)
                    )
                    step.run(target, "orders")
                    with duckdb.connect(
                        str(target.database_path), read_only=True
                    ) as connection:
                        rows = connection.execute(
                            "SELECT * FROM inputs.orders"
                        ).fetchall()
                    self.assertEqual(rows[0], ("Japan", "Asia", 1, 2, 3, 4, -1))
                    self.assertEqual(len(rows), 1 if boundary else 2)

    def test_consecutive_headers_reject_gaps_and_other_selectors(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "scattered.xlsx"
            scattered_source(source)
            step = selected_step(source, require_consecutive_columns=True)
            with self.assertRaisesRegex(RuntimeError, "TABLE_NOT_FOUND"):
                step.run(workspace(root), "orders")
        for selector in (
            {"table_name": "Orders"},
            {"column_pattern": [{"type": "header", "name": "amount"}]},
        ):
            with (
                self.subTest(selector=selector),
                self.assertRaisesRegex(
                    ValueError, "require_consecutive_columns requires columns"
                ),
            ):
                selected_step(
                    "unused.xlsx",
                    columns=None,
                    require_consecutive_columns=True,
                    **selector,
                )

    def test_exact_column_layout_extracts_captured_and_named_columns_in_order(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "layout.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "Data"
            for row in (
                ("other", None, None, None, "DEFINEDCOL1", "definedcol2"),
                (None, "001", "spacer data", "more data", 10, 20),
                (None, "END", None, None, 30, 40),
                (None, "002", None, None, 50, 60),
            ):
                sheet.append(row)
            workbook.save(source)
            workbook.close()

            step = ExcelTableStep.resolve_from_yaml(
                yaml.safe_dump(
                    {
                        "source_path": str(source),
                        "sheet": "Data",
                        "target_table": "inputs.orders",
                        "column_pattern": [
                            {"type": "capture", "name": "someId"},
                            {"type": "skip_blank"},
                            {"type": "skip_blank"},
                            {"type": "header", "name": "definedcol1"},
                            {"type": "header", "name": "definedcol2"},
                        ],
                        "stop_before": "END",
                        "marker_header": "someId",
                        "column_types": {"someId": "INTEGER"},
                    }
                )
            )
            target = workspace(root)
            result = step.run(target, "orders")
            with duckdb.connect(
                str(target.database_path), read_only=True
            ) as connection:
                rows = connection.execute("SELECT * FROM inputs.orders")
                self.assertEqual(
                    [column[0] for column in rows.description],
                    ["someId", "definedcol1", "definedcol2"],
                )
                self.assertEqual(rows.fetchall(), [(1, 10, 20)])
            preview = load_workbook(result["preview_path"], read_only=True)
            try:
                self.assertEqual(
                    list(preview.active.values),
                    [("someId", "definedcol1", "definedcol2"), (1, 10, 20)],
                )
            finally:
                preview.close()

    def test_exact_column_layout_validates_entries_and_selectors(self):
        header = {"type": "header", "name": "definedcol1"}
        cases = (
            ({"column_pattern": [header], "columns": ["definedcol1"]}, "exactly one"),
            (
                {"column_pattern": [{"type": "skip_blank"}]},
                "at least one matched header",
            ),
            ({"column_pattern": [header, {"type": "capture"}]}, "nonempty name"),
            (
                {"column_pattern": [header, {"type": "skip_blank", "name": "id"}]},
                "cannot have a name",
            ),
            (
                {
                    "column_pattern": [
                        header,
                        {"type": "capture", "name": "DEFINEDCOL1"},
                    ]
                },
                "Duplicate column pattern",
            ),
        )
        for overrides, error in cases:
            with (
                self.subTest(overrides=overrides),
                self.assertRaisesRegex(ValueError, error),
            ):
                selected_step("unused.xlsx", **{"columns": None, **overrides})

    def test_exact_column_layout_rejects_missing_occupied_and_repeated_matches(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "layout.xlsx"
            target = workspace(root)
            pattern = [
                {"type": "header", "name": "definedcol1"},
                {"type": "skip_blank"},
                {"type": "header", "name": "definedcol2"},
            ]
            step = selected_step(
                source, columns=None, column_pattern=pattern, column_types={}
            )
            cases = (
                (["definedcol1", None, "other"], "TABLE_NOT_FOUND"),
                (["definedcol1", "occupied", "definedcol2"], "TABLE_NOT_FOUND"),
                (
                    [
                        "definedcol1",
                        None,
                        "definedcol2",
                        "definedcol1",
                        None,
                        "definedcol2",
                    ],
                    "matched 2 tables",
                ),
            )
            for headers, error in cases:
                with self.subTest(headers=headers):
                    workbook = Workbook()
                    workbook.active.title = "Data"
                    workbook.active.append(headers)
                    workbook.active.append([1] * len(headers))
                    workbook.save(source)
                    workbook.close()
                    with self.assertRaisesRegex(RuntimeError, error) as raised:
                        step.run(target, "orders")
                    if headers[1] == "occupied":
                        self.assertIn(
                            "layout did not match at B1", str(raised.exception)
                        )

    def test_exact_column_layout_resolves_period_names_and_rechecks_duplicates(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "layout.xlsx"
            workbook = Workbook()
            workbook.active.title = "Data"
            workbook.active.append(["Amount 20261031", None])
            workbook.active.append([20, 10])
            workbook.save(source)
            workbook.close()
            target = workspace(root)
            pattern = [
                {
                    "type": "header",
                    "name": "Amount {{ reporting_period.calendar_end:YYYYMMDD }}",
                },
                {"type": "capture", "name": "Amount 20261031"},
            ]
            step = ExcelTableStep.resolve_from_yaml(
                yaml.safe_dump(
                    {
                        "source_path": str(source),
                        "sheet": "Data",
                        "target_table": "inputs.orders",
                        "column_pattern": pattern,
                    }
                )
            )
            with self.assertRaisesRegex(
                RuntimeError, "Duplicate column pattern output name"
            ):
                step.run(target, "orders")

    def test_blank_row_count_changes_header_body_boundary(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "blank_rows.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "Data"
            for cell, value in {
                "A1": "id",
                "B1": "amount",
                "A2": "first",
                "B2": 1,
                "A4": "second",
                "B4": 2,
                "A6": "third",
                "B6": 3,
            }.items():
                sheet[cell] = value
            workbook.save(source)
            workbook.close()

            target = workspace(root)
            for count, expected in (
                (1, [("first", 1)]),
                (
                    2,
                    [
                        ("first", 1),
                        (None, None),
                        ("second", 2),
                        (None, None),
                        ("third", 3),
                    ],
                ),
            ):
                with self.subTest(blank_rows=count):
                    name = f"rows_{count}"
                    step = selected_step(
                        source,
                        columns=["id", "amount"],
                        column_types={},
                        target_table=f"inputs.{name}",
                        blank_rows=count,
                    )
                    self.assertEqual(step.run(target, name)["row_count"], len(expected))
                    with duckdb.connect(
                        str(target.database_path), read_only=True
                    ) as connection:
                        self.assertEqual(
                            connection.execute(
                                f"SELECT * FROM inputs.{name}"
                            ).fetchall(),
                            expected,
                        )

    def test_blank_row_count_requires_positive_integer_and_header_default_mode(self):
        for count in (0, -1, 1.5, "not-a-number"):
            with self.subTest(blank_rows=count), self.assertRaises(ValueError):
                selected_step("unused.xlsx", blank_rows=count)
        for overrides in (
            {"columns": None, "table_name": "Orders", "blank_rows": 3},
            {"stop_before": "END", "marker_header": "order_id", "blank_rows": 3},
        ):
            with (
                self.subTest(overrides=overrides),
                self.assertRaisesRegex(ValueError, "blank_rows.*(columns|marker)"),
            ):
                selected_step("unused.xlsx", **overrides)

    def test_marker_settings_validate_before_ingestion(self):
        fields = {
            "source_path": "unused.xlsx",
            "sheet": "Data",
            "columns": ["order_id", "amount"],
            "target_table": "inputs.orders",
        }
        for load in (
            ExcelTableStep.model_validate,
            lambda settings: ExcelTableStep.resolve_from_yaml(yaml.safe_dump(settings)),
        ):
            for mode in ("stop_at", "stop_before"):
                with self.subTest(load=load, mode=mode):
                    step = load(
                        {**fields, mode: "{{ marker }}", "marker_header": "Order-ID"}
                    )
                    self.assertEqual(getattr(step, mode), "{{ marker }}")
                    self.assertEqual(step.marker_header, "Order-ID")

            for settings, message in (
                (
                    {"stop_at": "END", "stop_before": "END", "marker_header": "amount"},
                    "stop_at.*stop_before",
                ),
                ({"stop_at": "_ - ", "marker_header": "amount"}, "marker.*nonempty"),
                ({"stop_at": "END"}, "marker_header.*required"),
                ({"marker_header": "amount"}, "marker_header.*requires"),
                (
                    {"stop_at": "END", "marker_header": "unknown"},
                    "marker_header.*columns",
                ),
                ({"stop_at": "END", "marker_header": "_ -"}, "marker_header.*nonempty"),
                (
                    {
                        "stop_at": "END",
                        "marker_header": "amount",
                        "columns": ["amount", "AMOUNT"],
                    },
                    "marker_header.*columns",
                ),
                (
                    {
                        "stop_at": "END",
                        "marker_header": "amount",
                        "columns": None,
                        "table_name": "Orders",
                    },
                    "table_name",
                ),
                (
                    {
                        "stop_at": "END",
                        "marker_header": "amount",
                        "marker_columns": ["D"],
                    },
                    "marker_columns",
                ),
            ):
                with (
                    self.subTest(load=load, settings=settings),
                    self.assertRaisesRegex(ValueError, message),
                ):
                    load({**fields, **settings})

        expression = "Amount {{ reporting_period.calendar_end:MMDDYYYY }}"
        step = ExcelTableStep.resolve_from_yaml(
            yaml.safe_dump(
                {
                    **fields,
                    "columns": [expression],
                    "stop_before": "END",
                    "marker_header": expression,
                }
            ),
        )
        self.assertEqual(step.columns, [expression])
        self.assertEqual(step.marker_header, expression)

    def test_markers_set_the_body_boundary_in_one_selected_column(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "markers.xlsx"
            marker_source(source)
            target = workspace(root)
            headers = ["column2", "column1"]
            body = [("east", "first"), (None, None), ("west", "second")]
            through_marker = [*body, (None, None), (None, "END")]
            for settings, expected in (
                ({"stop_before": " end ", "marker_header": "COLUMN1"}, body),
                ({"stop_at": "END", "marker_header": "column1"}, through_marker),
                ({}, [*through_marker, ("END", "after")]),
            ):
                with self.subTest(settings=settings):
                    step = selected_step(
                        source, columns=headers, column_types={}, **settings
                    )
                    metadata = step.run(target, "orders")
                    self.assertEqual(metadata["row_count"], len(expected))
                    with duckdb.connect(str(target.database_path)) as connection:
                        result = connection.execute(
                            "SELECT * FROM inputs.orders ORDER BY rowid"
                        )
                        self.assertEqual(
                            [column[0] for column in result.description], headers
                        )
                        self.assertEqual(result.fetchall(), expected)

    def test_missing_and_repeated_markers_preserve_previous_outputs(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "markers.xlsx"
            target = workspace(root)
            fields = {"columns": ["column1", "column2"], "column_types": {}}
            marker_source(source)
            selected_step(source, **fields).run(target, "orders")
            preview = target.inputs_dir / "orders.xlsx"
            previous_export = preview.read_bytes()
            with duckdb.connect(str(target.database_path)) as connection:
                previous_rows = connection.execute(
                    "SELECT * FROM inputs.orders ORDER BY rowid"
                ).fetchall()

            step = selected_step(
                source, **fields, stop_before="END", marker_header="column1"
            )
            for cell, value, diagnostic in (
                ("B7", None, "STOP_MARKER_NOT_FOUND"),
                ("B10", "END", "AMBIGUOUS_STOP_MARKER"),
            ):
                with self.subTest(cell=cell):
                    marker_source(source)
                    workbook = load_workbook(source)
                    workbook["Data"][cell] = value
                    workbook.save(source)
                    workbook.close()
                    with self.assertRaisesRegex(RuntimeError, diagnostic) as raised:
                        step.run(target, "orders")
                    self.assertIn("column1: B2", str(raised.exception))
                    self.assertIn("under 'column1'", str(raised.exception))
                    for context in (
                        "markers.xlsx",
                        "sheet Data",
                        "['column1', 'column2']",
                    ):
                        self.assertIn(context, str(raised.exception))
                    self.assertEqual(preview.read_bytes(), previous_export)
                    with duckdb.connect(str(target.database_path)) as connection:
                        self.assertEqual(
                            connection.execute(
                                "SELECT * FROM inputs.orders ORDER BY rowid"
                            ).fetchall(),
                            previous_rows,
                        )

    def test_valid_header_block_can_match_after_an_ambiguous_marker_projection(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "markers.xlsx"
            marker_source(source)
            workbook = load_workbook(source)
            sheet = workbook["Data"]
            sheet["B11"] = "column1"
            sheet["D11"] = "column2"
            sheet["B12"] = "later block"
            sheet["B13"] = "END"
            workbook.save(source)
            workbook.close()
            target = workspace(root)
            selected_step(
                source,
                columns=["column1", "column2"],
                column_types={},
                stop_before="END",
                marker_header="column1",
            ).run(target, "orders")
            with duckdb.connect(str(target.database_path)) as connection:
                self.assertEqual(
                    connection.execute("SELECT * FROM inputs.orders").fetchall(),
                    [("later block", None)],
                )

    def test_period_headers_resolve_names_and_types_for_each_selected_month(self):
        header = (
            "Sales {{ (reporting_period - 1M).calendar_end:MMDDYYYY }}"
            " - {{ reporting_period.business_end:MMDDYYYY }}"
            ' ({{ run.quarter.label }}, {{ run.period.calendar_end | date("MMM D, YYYY") }})'
        )
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "period.xlsx"
            step = selected_step(
                source,
                columns=["region", header],
                column_types={header: "DECIMAL(18,2)"},
                stop_before="END",
                marker_header=header,
            )
            for month, marker_column, expected in (
                (10, "D", "Sales 09302026 - 10302026 (Q4 2026, Oct 31, 2026)"),
                (11, "C", "Sales 10312026 - 11302026 (Q4 2026, Nov 30, 2026)"),
            ):
                with self.subTest(month=month):
                    scattered_source(source)
                    workbook = load_workbook(source)
                    sheet = workbook["Data"]
                    sheet[f"{marker_column}5"] = expected
                    sheet[f"{marker_column}6"] = 12.5
                    sheet[f"{marker_column}7"] = 20
                    sheet[f"{marker_column}8"] = "END"
                    sheet["E9"] = "END"
                    workbook.save(source)
                    workbook.close()
                    target = workspace(root, month)
                    step.run(target, "orders")
                    with duckdb.connect(str(target.database_path)) as connection:
                        result = connection.execute("SELECT * FROM inputs.orders")
                        self.assertEqual(
                            [column[0] for column in result.description],
                            ["region", expected],
                        )
                        self.assertEqual(
                            result.fetchall(),
                            [("East", Decimal("12.50")), ("West", Decimal("20.00"))],
                        )
                    exported = load_workbook(target.inputs_dir / "orders.xlsx")
                    self.assertEqual(exported.active["B1"].value, expected)
                    exported.close()
            self.assertEqual(step.columns, ["region", header])
            self.assertEqual(step.column_types, {header: "DECIMAL(18,2)"})
            self.assertEqual(step.marker_header, header)

    def test_dagster_defers_period_headers_and_preserves_scoped_templates(self):
        from report_workbench.components.report import ReportComponent

        expression = "{{ (reporting_period - 1M).business_end:MMDDYYYY }}"
        for columns, scope, expected in (
            (
                ["{{ prefix }} " + expression],
                {"prefix": "Sales"},
                ["Sales " + expression],
            ),
            ("{{ headers }}", {"headers": [expression]}, [expression]),
            ([expression], {"reporting_period": "wrong_load_time_value"}, [expression]),
        ):
            with self.subTest(columns=columns):
                resolved = ReportComponent.resolve_from_yaml(
                    yaml.safe_dump(
                        {
                            "report_id": "sales",
                            "steps": {
                                "raw": {
                                    "type": "excel_table",
                                    "source_path": "unused.xlsx",
                                    "sheet": "Data",
                                    "columns": columns,
                                    "column_types": "{{ overrides }}",
                                    "target_table": "inputs.sales",
                                }
                            },
                        }
                    ),
                    scope={**scope, "overrides": {expected[0]: "INTEGER"}},
                )
                self.assertEqual(resolved.steps["raw"].columns, expected)
                self.assertEqual(
                    resolved.steps["raw"].column_types, {expected[0]: "INTEGER"}
                )

    def test_invalid_period_selectors_preserve_previous_results(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "scattered.xlsx"
            scattered_source(source)
            target = workspace(root)
            selected_step(source).run(target, "orders")
            previous = (target.inputs_dir / "orders.xlsx").read_bytes()
            for settings, message in (
                (
                    {"columns": ["{{ reporting_period.business_end:asdfasdf }}"]},
                    "asdfasdf",
                ),
                (
                    {"columns": ["{{ reporting_period.business_end:MMDDYYYY }}"]},
                    "10302026",
                ),
                (
                    {
                        "columns": [
                            "{{ reporting_period.business_end:MMDDYYYY }}",
                            "10302026",
                        ]
                    },
                    "[Dd]uplicate.*10302026",
                ),
                (
                    {
                        "column_types": {
                            "{{ reporting_period.business_end:MMDDYYYY }}": "INTEGER",
                            "10302026": "DOUBLE",
                        }
                    },
                    "[Dd]uplicate.*10302026",
                ),
            ):
                with (
                    self.subTest(settings=settings),
                    self.assertRaisesRegex(RuntimeError, message),
                ):
                    selected_step(source, **settings).run(target, "orders")
                self.assertEqual(
                    (target.inputs_dir / "orders.xlsx").read_bytes(), previous
                )
                with duckdb.connect(str(target.database_path)) as connection:
                    self.assertEqual(
                        connection.execute(
                            "SELECT SUM(amount) FROM inputs.orders"
                        ).fetchone(),
                        (Decimal("32.50"),),
                    )

    def test_normalized_headers_keep_configured_names_types_and_source_coordinates(
        self,
    ):
        for native in (False, True):
            with self.subTest(native=native), tempfile.TemporaryDirectory() as root:
                source = Path(root) / "normalized.xlsx"
                scattered_source(source, native=native)
                target = workspace(root)
                step = selected_step(
                    source,
                    columns=["REGION", "Order-ID", "AMOUNT"],
                    column_types={"AMOUNT": "DECIMAL(18,2)"},
                )
                step.run(target, "orders")
                with duckdb.connect(
                    str(target.database_path), read_only=True
                ) as connection:
                    result = connection.execute("SELECT * FROM inputs.orders")
                    self.assertEqual(
                        [column[0] for column in result.description],
                        ["REGION", "Order-ID", "AMOUNT"],
                    )
                    self.assertEqual(
                        result.fetchall(),
                        [
                            ("East", "O1", Decimal("12.50")),
                            ("West", "O2", Decimal("20.00")),
                        ],
                    )
                preview = target.inputs_dir / "orders.xlsx"
                previous = preview.read_bytes()
                exported = load_workbook(preview, data_only=True)
                self.assertEqual(
                    [cell.value for cell in exported.active[1]],
                    ["REGION", "Order-ID", "AMOUNT"],
                )
                exported.close()
                workbook = load_workbook(source)
                workbook["Data"]["D6"] = 12.501
                workbook.save(source)
                workbook.close()
                with self.assertRaisesRegex(RuntimeError, "column 'AMOUNT'.*Data!D6"):
                    step.run(target, "orders")
                self.assertEqual(preview.read_bytes(), previous)

    def test_three_scattered_tables_project_requested_columns_in_order(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "scattered.xlsx"
            scattered_source(source)
            target = workspace(root)
            cases = [
                (
                    "orders",
                    {},
                    ["region", "order_id", "amount"],
                    [
                        ("East", "O1", Decimal("12.50")),
                        ("West", "O2", Decimal("20.00")),
                    ],
                ),
                (
                    "products",
                    {
                        "columns": ["sku", "description", "list_price"],
                        "column_types": {},
                        "target_table": "inputs.products",
                    },
                    ["sku", "description", "list_price"],
                    [("P1", "Widget", 100), ("P2", "Gadget", 50)],
                ),
                (
                    "targets",
                    {
                        "columns": ["team", "target", "owner"],
                        "column_types": {},
                        "target_table": "inputs.targets",
                    },
                    ["team", "target", "owner"],
                    [("East", 500, "Maya"), ("West", 600, "Leo")],
                ),
            ]
            for name, settings, headers, rows in cases:
                with self.subTest(name=name):
                    metadata = selected_step(source, **settings).run(target, name)
                    self.assertEqual(metadata["row_count"], 2)
                    with duckdb.connect(
                        str(target.database_path), read_only=True
                    ) as connection:
                        result = connection.execute(f"SELECT * FROM inputs.{name}")
                        self.assertEqual(
                            [column[0] for column in result.description], headers
                        )
                        self.assertEqual(result.fetchall(), rows)
                    preview = load_workbook(
                        target.inputs_dir / f"{name}.xlsx", data_only=True
                    )
                    self.addCleanup(preview.close)
                    self.assertEqual(
                        [cell.value for cell in preview.active[1]], headers
                    )
                    self.assertEqual(preview.active.max_row, 3)

    def test_missing_and_ambiguous_headers_preserve_previous_data_and_export(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "scattered.xlsx"
            scattered_source(source)
            target = workspace(root)
            step = selected_step(source)
            step.run(target, "orders")
            previous = (target.inputs_dir / "orders.xlsx").read_bytes()
            with self.assertRaisesRegex(RuntimeError, "missing") as missing:
                selected_step(source, columns=["missing"], column_types={}).run(
                    target, "orders"
                )
            self.assertIn("No matching header cells found", str(missing.exception))
            workbook = load_workbook(source)
            for row_offset, values in enumerate(
                [
                    ["order_id", "note", "amount", "region"],
                    ["DUPLICATE", "ignore", 999, "Elsewhere"],
                ]
            ):
                for column, value in enumerate(values, start=2):
                    workbook["Data"].cell(30 + row_offset, column, value)
            workbook.save(source)
            workbook.close()
            with self.assertRaisesRegex(RuntimeError, "AMBIGUOUS_TABLE") as raised:
                step.run(target, "orders")
            self.assertIn("order_id: B5", str(raised.exception))
            self.assertIn("order_id: B30", str(raised.exception))
            self.assertEqual((target.inputs_dir / "orders.xlsx").read_bytes(), previous)
            with duckdb.connect(
                str(target.database_path), read_only=True
            ) as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT SUM(amount) FROM inputs.orders"
                    ).fetchone(),
                    (Decimal("32.50"),),
                )

    def test_selectors_are_exclusive_and_columns_must_be_nonempty(self):
        for settings in (
            {"columns": None},
            {"table_name": "Orders"},
            {"columns": []},
        ):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                selected_step("unused.xlsx", **settings)

    def test_native_table_selection_still_extracts_the_complete_authored_table(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "native.xlsx"
            scattered_source(source, native=True)
            target = workspace(root)
            selected_step(source, columns=None, table_name="Orders").run(
                target, "orders"
            )
            with duckdb.connect(
                str(target.database_path), read_only=True
            ) as connection:
                result = connection.execute("SELECT * FROM inputs.orders")
                self.assertEqual(
                    [column[0] for column in result.description],
                    ["order_id", "note", "amount", "region"],
                )
                self.assertEqual(
                    result.fetchall(),
                    [
                        ("O1", "ignore", Decimal("12.50"), "East"),
                        ("O2", "ignore", Decimal("20.00"), "West"),
                    ],
                )

    def test_explicit_blank_row_boundary_rejects_native_table_discovery(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "native.xlsx"
            scattered_source(source, native=True)
            target = workspace(root)
            selected_step(source).run(target, "orders")
            preview = target.inputs_dir / "orders.xlsx"
            previous_export = preview.read_bytes()

            with self.assertRaisesRegex(
                RuntimeError, "(?i)blank-row boundary.*native Excel Table"
            ):
                selected_step(source, blank_rows=1).run(target, "orders")
            self.assertEqual(preview.read_bytes(), previous_export)
            with duckdb.connect(
                str(target.database_path), read_only=True
            ) as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT order_id FROM inputs.orders ORDER BY order_id"
                    ).fetchall(),
                    [("O1",), ("O2",)],
                )

    def test_marker_boundary_rejects_native_discovery_before_replacing_outputs(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "native.xlsx"
            scattered_source(source, native=True)
            target = workspace(root)
            selected_step(source).run(target, "orders")
            preview = target.inputs_dir / "orders.xlsx"
            previous_export = preview.read_bytes()

            workbook = load_workbook(source)
            workbook["Data"]["B6"] = "replacement"
            workbook["Data"]["B8"] = "END"
            workbook.save(source)
            workbook.close()
            step = selected_step(source, stop_before="END", marker_header="order_id")
            with self.assertRaisesRegex(
                RuntimeError, "(?i)marker boundary.*native Excel Table"
            ):
                step.run(target, "orders")
            self.assertEqual(preview.read_bytes(), previous_export)
            with duckdb.connect(str(target.database_path)) as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT order_id FROM inputs.orders ORDER BY order_id"
                    ).fetchall(),
                    [("O1",), ("O2",)],
                )

    def test_header_columns_can_be_supplied_by_a_dagster_template(self):
        step = ExcelTableStep.resolve_from_yaml(
            "source_path: unused.xlsx\nsheet: Data\ncolumns: '{{ headers }}'\ntarget_table: inputs.orders\n",
            scope={"headers": ["order_id", "amount"]},
        )
        self.assertEqual(step.columns, ["order_id", "amount"])
