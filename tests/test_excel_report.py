"""Template context comes only from directly connected DuckDB assets."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import duckdb
from excel_template_writer.diagnostics import TemplateRenderError
from openpyxl import Workbook, load_workbook

from report_workbench.components.excel_report import ExcelReportStep
from report_workbench.report_workspace import Artifact
from tests.report_helpers import workspace


class ExcelReportTest(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.target = workspace(root)
        self.template = Path(root) / "template.xlsx"
        self.output = self.target.report_path("test.xlsx")

    def render(self, *rows, inputs=None, **settings):
        book = Workbook()
        for row in rows:
            book.active.append(row)
        book.save(self.template)
        book.close()
        inputs = inputs or {}
        step = ExcelReportStep(
            depends_on=list(inputs),
            template_path=str(self.template),
            output_filename="test.xlsx",
            **settings,
        )
        return step.run(replace(self.target, inputs=inputs), "report")

    def values(self):
        book = load_workbook(self.output, data_only=True)
        try:
            return list(book.active.values)
        finally:
            book.close()

    def test_no_connections_need_no_database_and_preserve_unbound_tags_and_repeats(
        self,
    ):
        missing = "{% for row in inputs.sales %}{{ row.amount }}{% endfor %}"
        result = self.render(["{{ partition }} / {{ missing }}"], [missing])
        self.assertEqual(self.values(), [("2026-10 / {{ missing }}",), (missing,)])
        self.assertEqual(result["diagnostic_count"], 2)
        self.assertFalse(self.target.database_path.exists())

    def test_direct_relations_share_schemas_and_preserve_native_types(self):
        path = self.target.database_path
        with duckdb.connect(str(path)) as db:
            db.execute("CREATE SCHEMA inputs; CREATE SCHEMA processed")
            db.execute(
                "CREATE TABLE inputs.sales AS SELECT * FROM (VALUES (12),(38)) s(amount)"
            )
            db.execute("CREATE TABLE inputs.private_data AS SELECT 999 AS amount")
            db.execute("CREATE TABLE processed.sales AS SELECT 50 AS total, true AS ok")
            db.execute('CREATE TABLE processed.info AS SELECT 7 AS "sales amount"')
        inputs = {
            "raw": Artifact("duckdb", path, "inputs.sales"),
            "summary": Artifact("duckdb", path, "processed.sales", "single_row"),
            "info": Artifact("duckdb", path, "processed.info", "single_row"),
        }
        self.render(
            ["{% for row in inputs.sales %}{{ row.amount }}{% endfor %}"],
            ["{{ processed.sales.total }}", "{{ processed.sales.ok }}"],
            [
                "{{ processed.info['sales amount'] }}",
                "{{ inputs.private_data[0].amount }}",
            ],
            inputs=inputs,
        )
        self.assertEqual(
            self.values(),
            [
                (12, None),
                (38, None),
                (50, True),
                (7, "{{ inputs.private_data[0].amount }}"),
            ],
        )

    def test_single_row_is_checked_even_on_report_only_runs(self):
        path = self.target.database_path
        self.render(["previous"])
        for count in (0, 2):
            with duckdb.connect(str(path)) as db:
                db.execute(
                    f"CREATE OR REPLACE TABLE main.sales AS SELECT * FROM range({count})"
                )
            with self.assertRaisesRegex(
                ValueError, f"main.sales.*exactly one row.*{count}"
            ):
                self.render(
                    ["{{ main.sales.range }}"],
                    inputs={"s": Artifact("duckdb", path, "main.sales", "single_row")},
                )
            self.assertEqual(self.values(), [("previous",)])

    def test_empty_collection_is_present_and_missing_connected_table_fails(self):
        path = self.target.database_path
        with duckdb.connect(str(path)) as db:
            db.execute("CREATE TABLE main.empty_sales(amount INTEGER)")
        self.render(
            ["{% for r in main.empty_sales %}{{ r.amount }}{% endfor %}"],
            ["end"],
            inputs={"s": Artifact("duckdb", path, "main.empty_sales")},
        )
        self.assertEqual(self.values(), [(None,), ("end",)])
        with self.assertRaisesRegex(duckdb.Error, "missing_sales"):
            self.render(
                ["test"], inputs={"s": Artifact("duckdb", path, "main.missing_sales")}
            )
        self.assertEqual(self.values(), [(None,), ("end",)])

    def test_strict_and_invalid_templates_preserve_published_report(self):
        self.render(["previous"])
        for cell, settings in (
            ("{{ missing }}", {"missing_output": "error"}),
            ("{% if unknown %}yes{% endif %}", {}),
        ):
            with self.assertRaises(TemplateRenderError):
                self.render([cell], **settings)
            self.assertEqual(self.values(), [("previous",)])
        self.render(["Value {{ missing }}"], missing_output="blank")
        self.assertEqual(self.values(), [("Value ",)])

    def test_template_cannot_be_the_output_file(self):
        self.render(["previous"])
        with self.assertRaisesRegex(ValueError, "template"):
            ExcelReportStep(
                template_path=str(self.output), output_filename="test.xlsx"
            ).run(self.target, "report")
        self.assertEqual(self.values(), [("previous",)])
