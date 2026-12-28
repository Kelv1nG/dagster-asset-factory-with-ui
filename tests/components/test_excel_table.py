import shutil
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

from report_workbench.components.excel_table import ExcelTableStep
from report_workbench.execution.issues import describe_failure
from tests.report_helpers import COLUMN_TYPES, SOURCE, raw_component, workspace


class ExcelTableTest(unittest.TestCase):
    def test_direct_source_path_resolves_previous_month_date_before_copy(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            original = root / "Sales_09302026.xlsx"
            shutil.copyfile(SOURCE, original)
            target = workspace(root / "runtime")
            step = ExcelTableStep(
                source_path="Sales_{{ (reporting_period - 1M).calendar_end:MMDDYYYY }}.xlsx",
                sheet="Sales",
                columns=list(COLUMN_TYPES),
                target_table="inputs.sales",
            )
            metadata = step.run(target, "raw", base_path=root)
            assert isinstance(metadata["source_path"], str)
            self.assertEqual(
                Path(metadata["source_path"]).read_bytes(), original.read_bytes()
            )
            self.assertEqual(metadata["row_count"], 10)

    def test_inclusive_marker_in_numeric_column_preserves_previous_outputs(self):
        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            raw_component().run(target, "raw")
            preview = target.inputs_dir / "raw.xlsx"
            previous_export = preview.read_bytes()

            source = Path(root) / "marker-price.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "Sales"
            sheet.append(["transaction_id", "unit_price"])
            sheet.append(["new", 60])
            sheet["B5"] = "END"
            workbook.save(source)
            workbook.close()
            step = ExcelTableStep(
                source_path=str(source),
                sheet="Sales",
                columns=["transaction_id", "unit_price"],
                column_types={"unit_price": "DECIMAL(18,2)"},
                target_table="inputs.sales",
                stop_at="END",
                marker_header="unit_price",
            )
            with self.assertRaisesRegex(RuntimeError, "column 'unit_price'.*Sales!B5"):
                step.run(target, "raw")
            self.assertEqual(preview.read_bytes(), previous_export)
            with duckdb.connect(str(target.database_path)) as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*), MIN(unit_price) FROM inputs.sales"
                    ).fetchone(),
                    (10, Decimal("50.00")),
                )

    def test_inferred_headers_remain_literal_text_in_inspection_workbooks(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "literal_headers.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "Sales"
            headers = ["=2+2", "#N/A", "unit_price"]
            sheet.append(headers)
            for cell in sheet[1]:
                cell.data_type = "s"
            sheet.append(["literal", "text", 12.5])
            sheet.add_table(Table(displayName="SalesTransactions", ref="A1:C2"))
            workbook.save(source)
            workbook.close()
            target = workspace(root)
            raw_component(
                source_path=str(source),
                columns=None,
                table_name="SalesTransactions",
                column_types={},
            ).run(target, "raw")
            with duckdb.connect(str(target.database_path)) as connection:
                self.assertEqual(
                    [
                        row[0]
                        for row in connection.execute(
                            "DESCRIBE inputs.sales"
                        ).fetchall()
                    ],
                    headers,
                )
            for data_only in (False, True):
                exported = load_workbook(
                    target.inputs_dir / "raw.xlsx", data_only=data_only
                )
                self.addCleanup(exported.close)
                self.assertEqual([cell.value for cell in exported.active[1]], headers)
                self.assertEqual(
                    [cell.data_type for cell in exported.active[1]], ["s", "s", "s"]
                )
                self.assertEqual(exported.active["C2"].value, 12.5)

    def test_omitted_and_empty_overrides_infer_every_column(self):
        fields = raw_component().model_dump(exclude={"column_types"})
        components = [
            ExcelTableStep(**fields),
            raw_component(column_types={}),
        ]
        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            for component in components:
                component.run(target, "raw")
                with duckdb.connect(str(target.database_path)) as connection:
                    schema = dict(
                        row[:2]
                        for row in connection.execute(
                            "DESCRIBE inputs.sales"
                        ).fetchall()
                    )
                    self.assertEqual(list(schema), list(COLUMN_TYPES))
                    self.assertEqual(schema["quantity"], "BIGINT")
                    self.assertEqual(schema["transaction_date"], "TIMESTAMP")
                    self.assertEqual(schema["unit_price"], "BIGINT")
                    self.assertEqual(
                        connection.execute(
                            "SELECT COUNT(*) FROM inputs.sales"
                        ).fetchone(),
                        (10,),
                    )

    def test_partial_override_retains_all_source_columns_and_decimal_amounts(self):
        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            raw_component(column_types={"unit_price": "DECIMAL(18,2)"}).run(
                target, "raw"
            )
            with duckdb.connect(str(target.database_path)) as connection:
                columns = connection.execute("DESCRIBE inputs.sales").fetchall()
                self.assertEqual([row[0] for row in columns], list(COLUMN_TYPES))
                self.assertEqual(
                    dict(row[:2] for row in columns)["unit_price"], "DECIMAL(18,2)"
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT quantity, unit_price FROM inputs.sales "
                        "WHERE transaction_id = 'SALE-001'"
                    ).fetchone(),
                    (2, Decimal("100.00")),
                )
            exported = load_workbook(target.inputs_dir / "raw.xlsx", data_only=True)
            self.addCleanup(exported.close)
            self.assertEqual(
                [cell.value for cell in exported.active[1]], list(COLUMN_TYPES)
            )
            self.assertEqual(exported.active["F2"].data_type, "n")
            self.assertEqual(exported.active["F2"].value, 100)

    def test_ingestion_preserves_types_exports_rows_and_replaces_on_rerun(self):
        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            component = raw_component()
            for _ in range(2):
                metadata = component.run(target, "raw")
                self.assertEqual(metadata["row_count"], 10)
                with duckdb.connect(str(target.database_path)) as connection:
                    self.assertEqual(
                        connection.execute(
                            "SELECT COUNT(*) FROM inputs.sales"
                        ).fetchone(),
                        (10,),
                    )
                    self.assertEqual(
                        connection.execute(
                            "SELECT transaction_date, unit_price FROM inputs.sales ORDER BY transaction_id LIMIT 1"
                        ).fetchone(),
                        (date(2026, 10, 2), Decimal("100.00")),
                    )
            exported = load_workbook(target.inputs_dir / "raw.xlsx", data_only=True)
            self.addCleanup(exported.close)
            self.assertEqual(exported.active.max_row, 11)
            self.assertEqual(
                [cell.value for cell in exported.active[1]], list(COLUMN_TYPES)
            )

    def test_missing_source_wrong_table_and_missing_columns_are_explicit_errors(self):
        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            cases = [
                ({"source_path": str(Path(root) / "missing.xlsx")}, "missing.xlsx"),
                ({"columns": None, "table_name": "MissingTable"}, "MissingTable"),
                ({"column_types": {"missing_column": "VARCHAR"}}, "missing_column"),
            ]
            for fields, message in cases:
                with (
                    self.subTest(fields=fields),
                    self.assertRaisesRegex(
                        (FileNotFoundError, RuntimeError), message
                    ) as caught,
                ):
                    raw_component(**fields).run(target, "raw")
                issue = describe_failure(caught.exception)
                self.assertIn(issue.field_path, fields)
                self.assertNotIn(str(root), str(issue))

    def test_invalid_overrides_preserve_the_previous_table_and_export(self):
        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            raw_component().run(target, "raw")
            preview = (target.inputs_dir / "raw.xlsx").read_bytes()
            for column_types in (
                {"missing_column": "VARCHAR"},
                {"unit_price": "BOGUS"},
                {"unit_price": "DECIMAL(2,3)"},
            ):
                with (
                    self.subTest(column_types=column_types),
                    self.assertRaises(RuntimeError),
                ):
                    raw_component(column_types=column_types).run(target, "raw")
                with duckdb.connect(str(target.database_path)) as connection:
                    self.assertEqual(
                        connection.execute(
                            "SELECT COUNT(*), MIN(unit_price) FROM inputs.sales"
                        ).fetchone(),
                        (10, Decimal("50.00")),
                    )
                self.assertEqual((target.inputs_dir / "raw.xlsx").read_bytes(), preview)

    def test_invalid_numeric_input_preserves_existing_table(self):
        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            raw_component().run(target, "raw")
            bad_source = Path(root) / "bad.xlsx"
            workbook = load_workbook(SOURCE)
            workbook["Sales"]["G6"] = "not a price"
            workbook.save(bad_source)
            workbook.close()
            with self.assertRaises(RuntimeError) as caught:
                raw_component(source_path=str(bad_source)).run(target, "raw")
            issue = describe_failure(caught.exception)
            self.assertEqual(issue.code, "excel.conversion")
            self.assertEqual(issue.field_path, "column_types")
            self.assertIn("Sales!G6", issue.message)
            self.assertNotIn("not a price", str(issue))
            with duckdb.connect(str(target.database_path)) as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*), MIN(unit_price) FROM inputs.sales"
                    ).fetchone(),
                    (10, Decimal("50.00")),
                )

    def test_lossy_numeric_input_is_rejected_without_replacing_data(self):
        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            raw_component().run(target, "raw")
            preview = (target.inputs_dir / "raw.xlsx").read_bytes()
            for cell, value, column in (
                ("F6", 1.6, "quantity"),
                ("F6", "1.6", "quantity"),
                ("G6", 100.001, "unit_price"),
            ):
                with self.subTest(cell=cell, value=value):
                    bad_source = Path(root) / "lossy.xlsx"
                    workbook = load_workbook(SOURCE)
                    workbook["Sales"][cell] = value
                    workbook.save(bad_source)
                    workbook.close()
                    with self.assertRaisesRegex(RuntimeError, f"row 1.*{column}"):
                        raw_component(source_path=str(bad_source)).run(target, "raw")
                    with duckdb.connect(str(target.database_path)) as connection:
                        self.assertEqual(
                            connection.execute(
                                "SELECT quantity, unit_price FROM inputs.sales "
                                "WHERE transaction_id = 'SALE-001'"
                            ).fetchone(),
                            (2, Decimal("100.00")),
                        )
                    self.assertEqual(
                        (target.inputs_dir / "raw.xlsx").read_bytes(), preview
                    )
