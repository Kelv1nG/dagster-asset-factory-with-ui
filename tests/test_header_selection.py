"""Discover distinct worksheet tables by their requested columns."""

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

import duckdb
import yaml
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

from report_workbench.components.excel_table import ExcelTableStep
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
    def test_period_headers_resolve_names_and_types_for_each_selected_month(self):
        header = (
            "Sales {{ (reporting_period - 1M).calendar_end:MMDDYYYY }}"
            " - {{ reporting_period.business_end:MMDDYYYY }}"
        )
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "period.xlsx"
            step = selected_step(
                source,
                columns=["region", header],
                column_types={header: "DECIMAL(18,2)"},
            )
            for month, expected in (
                (10, "Sales 09302026 - 10302026"),
                (11, "Sales 10312026 - 11302026"),
            ):
                with self.subTest(month=month):
                    scattered_source(source)
                    workbook = load_workbook(source)
                    workbook["Data"]["D5"] = expected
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
            with self.assertRaisesRegex(RuntimeError, "missing"):
                selected_step(source, columns=["missing"], column_types={}).run(
                    target, "orders"
                )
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
            with self.assertRaisesRegex(RuntimeError, "(?i)ambig|2.*match|exactly one"):
                step.run(target, "orders")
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

    def test_header_columns_can_be_supplied_by_a_dagster_template(self):
        step = ExcelTableStep.resolve_from_yaml(
            "source_path: unused.xlsx\nsheet: Data\ncolumns: '{{ headers }}'\ntarget_table: inputs.orders\n",
            scope={"headers": ["order_id", "amount"]},
        )
        self.assertEqual(step.columns, ["order_id", "amount"])
