import tempfile
import unittest
from pathlib import Path

import duckdb
from excel_template_writer.diagnostics import TemplateRenderError
from openpyxl import Workbook, load_workbook

from tests.report_helpers import (
    dbt_component,
    ingest_reference_tables,
    raw_component,
    render_component,
    workspace,
)


class RowBindingTest(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.target = workspace(root)
        self.template = Path(root) / "row.xlsx"
        self.output = self.target.report_path("monthly_sales.xlsx")
        with duckdb.connect(str(self.target.database_path)) as connection:
            connection.execute(
                "CREATE TABLE sales AS SELECT * FROM (VALUES "
                "(DATE '2026-10-01', 'North', 420, TRUE), "
                "(DATE '2026-11-01', 'South', 610, FALSE)) "
                "AS monthly_sales(sale_date, region, amount, on_target)"
            )
        workbook = Workbook()
        workbook.save(self.template)
        workbook.close()

    def render(self, **bindings):
        maps = {"table_bindings": {}, "scalar_bindings": {}, **bindings}
        render_component(
            template_path=str(self.template),
            **maps,
        ).run(self.target, "report")

    def test_row_fields_render_native_cell_types_for_the_partition(self):
        workbook = load_workbook(self.template)
        workbook.active.append(
            [
                "{{ selected.region }}",
                "{{ selected['sales amount'] }}",
                "{{ selected.on_target }}",
            ]
        )
        workbook.save(self.template)
        workbook.close()
        self.render(
            row_bindings={
                "selected": 'SELECT region, amount AS "sales amount", on_target FROM sales '
                "WHERE sale_date >= $partition_start AND sale_date < $partition_end"
            }
        )
        output = load_workbook(self.output, data_only=True)
        self.addCleanup(output.close)
        cells = output.active[1]
        self.assertEqual([cell.value for cell in cells], ["North", 420, True])
        self.assertEqual([cell.data_type for cell in cells], ["s", "n", "b"])

    def test_bad_row_queries_preserve_published_report(self):
        self.render()
        previous = self.output.read_bytes()
        for query, error in (
            ("SELECT region FROM sales WHERE FALSE", "'selected'.*exactly one row"),
            ("SELECT region FROM sales", "'selected'.*exactly one row"),
            ("SELECT 1 AS amount, 2 AS amount", "'selected'.*duplicate column names"),
            ("DELETE FROM sales", "exactly one SELECT"),
        ):
            with self.subTest(query=query):
                with self.assertRaisesRegex(ValueError, error):
                    self.render(row_bindings={"selected": query})
                self.assertEqual(self.output.read_bytes(), previous)

    def test_invalid_row_names_preserve_published_report(self):
        self.render()
        previous = self.output.read_bytes()
        for name, other_bindings, error in (
            ("shared", {"table_bindings": {"shared": "SELECT 2"}}, "must be unique"),
            ("shared", {"scalar_bindings": {"shared": "SELECT 2"}}, "must be unique"),
            ("report_name", {}, "cannot replace.*report_name"),
            ("partition", {}, "cannot replace.*partition"),
            ("two words", {}, "Invalid identifier.*two words"),
            ("_private", {}, "Row binding '_private'.*template"),
            ("true", {}, "Row binding 'true'.*template"),
            ("false", {}, "Row binding 'false'.*template"),
            ("none", {}, "Row binding 'none'.*template"),
            ("null", {}, "Row binding 'null'.*template"),
            ("and", {}, "Row binding 'and'.*template"),
            ("or", {}, "Row binding 'or'.*template"),
            ("not", {}, "Row binding 'not'.*template"),
        ):
            with self.subTest(name=name, other_bindings=other_bindings):
                with self.assertRaisesRegex(ValueError, error):
                    self.render(row_bindings={name: "SELECT 1"}, **other_bindings)
                self.assertEqual(self.output.read_bytes(), previous)


class ExcelReportTest(unittest.TestCase):
    def test_report_contains_summary_rows_and_numeric_total(self):
        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            raw_component().run(target, "raw")
            ingest_reference_tables(target)
            dbt_component().run(target, "summary")
            component = render_component()
            template = Path(component.template_path).read_bytes()
            component.run(target, "report")
            output = load_workbook(
                target.report_path("monthly_sales.xlsx"), data_only=True
            )
            self.addCleanup(output.close)
            self.assertEqual(output.active["A1"].value, "Monthly sales - 2026-10")
            self.assertEqual(
                list(
                    output.active.iter_rows(
                        min_row=4, max_row=8, max_col=2, values_only=True
                    )
                ),
                [
                    ("East", 400),
                    ("North", 350),
                    ("South", 200),
                    ("West", 450),
                    ("Total sales", 1400),
                ],
            )
            self.assertEqual(Path(component.template_path).read_bytes(), template)

    def test_empty_month_renders_a_zero_total(self):
        with tempfile.TemporaryDirectory() as root:
            target = workspace(root, month=12)
            raw_component().run(target, "raw")
            ingest_reference_tables(target)
            dbt_component().run(target, "summary")
            render_component().run(target, "report")
            output = load_workbook(
                target.report_path("monthly_sales.xlsx"), data_only=True
            )
            self.addCleanup(output.close)
            self.assertIsNone(output.active["A4"].value)
            self.assertEqual(output.active["A5"].value, "Total sales")
            self.assertEqual(output.active["B5"].value, 0)
            self.assertEqual(
                list(
                    output["Regional Targets"].iter_rows(
                        min_row=4, max_row=7, min_col=4, max_col=5, values_only=True
                    )
                ),
                [(0, -450), (0, -400), (0, -250), (0, -500)],
            )

    def test_bad_bindings_and_render_failures_preserve_published_report(self):
        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            raw_component().run(target, "raw")
            ingest_reference_tables(target)
            dbt_component().run(target, "summary")
            render_component().run(target, "report")
            output = target.report_path("monthly_sales.xlsx")
            previous = output.read_bytes()
            for query in (
                "SELECT region FROM processed.regional_sales",
                "SELECT 1, 2",
                "DELETE FROM inputs.sales",
            ):
                with self.subTest(query=query), self.assertRaises(ValueError):
                    render_component(scalar_bindings={"total": query}).run(
                        target, "report"
                    )
                self.assertEqual(output.read_bytes(), previous)
            broken_template = Path(root) / "broken.xlsx"
            workbook = Workbook()
            workbook.active["A1"] = "{{ missing_variable }}"
            workbook.save(broken_template)
            workbook.close()
            template_bytes = broken_template.read_bytes()
            with self.assertRaises(TemplateRenderError):
                render_component(template_path=str(broken_template)).run(
                    target, "report"
                )
            self.assertEqual(output.read_bytes(), previous)
            self.assertEqual(broken_template.read_bytes(), template_bytes)

    def test_template_cannot_be_the_output_file(self):
        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            raw_component().run(target, "raw")
            ingest_reference_tables(target)
            dbt_component().run(target, "summary")
            render_component().run(target, "report")
            output = target.report_path("monthly_sales.xlsx")
            previous = output.read_bytes()
            with self.assertRaisesRegex(ValueError, "template"):
                render_component(template_path=str(output)).run(target, "report")
            self.assertEqual(output.read_bytes(), previous)
