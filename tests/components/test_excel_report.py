"""Template context comes only from directly connected DuckDB assets."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import duckdb
import polars as pl
from excel_template_writer.diagnostics import (
    TemplateCompilationError,
    TemplateRenderError,
)
from openpyxl import Workbook, load_workbook

from report_workbench.components.excel_report import ExcelReportStep
from report_workbench.domain.artifacts import Artifact
from report_workbench.execution.issues import describe_failure
from report_workbench.execution.sql_checks import table_signature
from report_workbench.ingestion.tables import publish_input
from report_workbench.reports.publication import PublicationSettings
from tests.report_helpers import workspace


class ExcelReportTest(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.target = workspace(root)
        self.template = Path(root) / "template.xlsx"
        self.output = self.target.report_path("test.xlsx")

    def render(self, *rows, inputs=None, output_filename="test.xlsx", **settings):
        book = Workbook()
        for row in rows:
            book.active.append(row)
        book.save(self.template)
        book.close()
        inputs = inputs or {}
        step = ExcelReportStep(
            depends_on=list(inputs),
            template_path=str(self.template),
            output_filename=output_filename,
            **settings,
        )
        return step.run(replace(self.target, inputs=inputs), "report")

    def values(self):
        book = load_workbook(self.output, data_only=True)
        try:
            return list(book.active.values)
        finally:
            book.close()

    def test_output_filename_preserves_spaces_after_variant_and_date_resolution(self):
        self.target = replace(self.target, variant="ABC123")
        result = self.render(
            ["{{ run.variant }}"],
            output_filename=(
                "{{ run.variant }} Factor Attribution "
                '{{ run.period.calendar_end | date("YYYYMMDD") }}.xlsx'
            ),
        )
        self.output = (
            self.target.reports_dir / "ABC123 Factor Attribution 20261031.xlsx"
        )
        self.assertEqual(Path(result["report_path"]), self.output)
        self.assertEqual(self.values(), [("ABC123",)])

    def test_no_connections_need_no_database_and_preserve_unbound_tags_and_repeats(
        self,
    ):
        missing = "{% for row in inputs.sales %}{{ row.amount }}{% endfor %}"
        result = self.render(["{{ partition }} / {{ missing }}"], [missing])
        self.assertEqual(self.values(), [("2026-10 / {{ missing }}",), (missing,)])
        self.assertEqual(result["diagnostic_count"], 2)
        self.assertFalse(self.target.database_path.exists())

    def test_run_dates_survive_missing_variant_and_invalid_formats_preserve_output(
        self,
    ):
        row = [
            '{{ run.period.business_end | date("MMM D, YYYY") }} / {{ run.variant }}'
        ]
        for policy, suffix in (("preserve", "{{ run.variant }}"), ("blank", "")):
            result = self.render(row, missing_output=policy)
            self.assertEqual(result["diagnostic_count"], 1)
            self.assertEqual(self.values(), [("Oct 30, 2026 / " + suffix,)])
        previous = self.output.read_bytes()
        with self.assertRaises(TemplateRenderError):
            self.render(row, missing_output="error")
        with self.assertRaises(TemplateCompilationError) as caught:
            self.render(['{{ run.period.calendar_end | date("YYY") }}'])
        self.assertIn("Sheet!A1", describe_failure(caught.exception).message)
        self.assertEqual(self.output.read_bytes(), previous)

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

    def test_public_paths_share_only_direct_values_and_follow_renames(self):
        path = self.target.database_path
        with duckdb.connect(str(path)) as db:
            db.execute(
                "CREATE TABLE main.sales AS SELECT 12 amount UNION ALL SELECT 38"
            )
            db.execute('CREATE TABLE main.info AS SELECT 50 AS "Total Sales"')
        inputs = {
            "regional": Artifact("duckdb", path, "main.sales"),
            "totals": Artifact("duckdb", path, "main.info", "single_row"),
        }
        step = ExcelReportStep(
            depends_on=list(inputs),
            template_path=str(self.template),
            output_filename="test.xlsx",
        )
        context = step._context(
            replace(self.target, inputs={**inputs, "other": inputs["regional"]})
        )
        self.assertEqual(set(context["data"]), set(inputs))
        self.assertIs(context["data"]["regional"], context["main"]["sales"])
        self.assertIs(context["data"]["totals"], context["main"]["info"])
        self.render(
            ["{% for row in data.regional %}{{ row.amount }}{% endfor %}"],
            ['{{ data.totals["Total Sales"] }}'],
            inputs=inputs,
        )
        self.assertEqual(self.values(), [(12,), (38,), (50,)])
        with duckdb.connect(str(path)) as db:
            db.execute("ALTER TABLE main.sales RENAME TO relocated")
        inputs["regional"] = Artifact("duckdb", path, "main.relocated")
        self.render(
            ["{% for row in data.regional %}{{ row.amount }}{% endfor %}"],
            inputs=inputs,
        )
        self.assertEqual(self.values(), [(12,), (38,)])
        self.render(
            [
                '{{ data.totals["Total Sales"] }}',
                '{{ data.New["Total Sales"] }}',
                '{{ main.info["Total Sales"] }}',
            ],
            inputs={"New": inputs["totals"]},
        )
        self.assertEqual(self.values(), [('{{ data.totals["Total Sales"] }}', 50, 50)])

    def test_variant_and_connected_rows_follow_the_same_selection(self):
        for variant, amount in (("PH", 12), ("SG", 38)):
            self.target = replace(self.target, variant=variant)
            self.target.create()
            self.output = self.target.report_path("test.xlsx")
            path = self.target.database_path
            with duckdb.connect(str(path)) as db:
                db.execute(
                    "CREATE OR REPLACE TABLE main.sales AS SELECT ? AS amount", [amount]
                )
            self.render(
                ["{% for r in data.raw %}{{ r.amount }}{% endfor %}"],
                ["{{ run.variant }}"],
                inputs={"raw": Artifact("duckdb", path, "main.sales")},
            )
            self.assertEqual(self.values(), [(amount,), (variant,)])

    def test_data_schema_requires_exact_match_even_for_unavailable_inputs(self):
        path = self.target.database_path
        publish_input(self.target, "sales", "data.sales", pl.DataFrame({"amount": [5]}))
        with duckdb.connect(str(path)) as db:
            self.assertEqual(table_signature(db, "data.sales")[0], ["amount"])
            db.execute("CREATE TABLE main.reported AS SELECT 99 AS amount")
        sales = Artifact("duckdb", path, "data.sales", "single_row")
        other = Artifact("duckdb", path, "main.reported", "single_row")
        self.render(["{{ data.sales.amount }}"], inputs={"sales": sales})
        self.assertEqual(self.values(), [(5,)])
        for names in (["sales", "raw"], ["raw", "sales"]):
            step = ExcelReportStep(
                depends_on=names,
                template_path=str(self.template),
                output_filename="test.xlsx",
            )
            for plan in (
                None,
                {
                    "sales": {"status": "success"},
                    "raw": {"status": "failed", "table": "data.sales"},
                },
            ):
                with self.assertRaisesRegex(ValueError, "raw.*data.sales.*data.raw"):
                    step._context(
                        replace(
                            self.target,
                            inputs={"raw": sales, "sales": other},
                            input_plan=plan,
                        )
                    )
        self.render(["{{ main.reported.amount }}"], inputs={"_private": other})
        self.assertEqual(self.values(), [(99,)])

    def test_partial_omits_both_names_for_stale_rows(self):
        path = self.target.database_path
        with duckdb.connect(str(path)) as db:
            db.execute("CREATE TABLE main.stale AS SELECT 99 AS amount")
            db.execute("CREATE TABLE main.current_sales AS SELECT 7 AS amount")
        self.target = replace(
            self.target,
            input_plan={
                "old": {"status": "stale", "table": "main.stale"},
                "new": {"status": "success", "table": "main.current_sales"},
            },
        )
        inputs = {
            "old": Artifact("duckdb", path, "main.stale", "single_row"),
            "new": Artifact("duckdb", path, "main.current_sales", "single_row"),
        }
        row = [
            "{{ data.new.amount }}",
            "{{ data.old.amount }}",
            "{{ main.stale.amount }}",
        ]
        for policy in ("preserve", "blank"):
            result = self.render(row, inputs=inputs, missing_output=policy)
            self.assertTrue(result["partial"])
            book = load_workbook(result["report_path"])
            try:
                self.assertEqual(
                    [book.active.cell(1, col).value for col in (1, 2, 3)],
                    [7, *(row[1:] if policy == "preserve" else [None, None])],
                )
            finally:
                book.close()
        with self.assertRaises(TemplateRenderError):
            self.render(row, inputs=inputs, missing_output="error")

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
                    ["{{ data.s.range }}", "{{ main.sales.range }}"],
                    inputs={"s": Artifact("duckdb", path, "main.sales", "single_row")},
                )
            self.assertEqual(self.values(), [("previous",)])

    def test_empty_collection_is_present_and_missing_connected_table_fails(self):
        path = self.target.database_path
        with duckdb.connect(str(path)) as db:
            db.execute("CREATE TABLE main.empty_sales(amount INTEGER)")
        self.render(
            ["{% for r in data.s %}{{ r.amount }}{% endfor %}"],
            ["{% for r in main.empty_sales %}{{ r.amount }}{% endfor %}"],
            ["end"],
            inputs={"s": Artifact("duckdb", path, "main.empty_sales")},
        )
        self.assertEqual(self.values(), [(None,), (None,), ("end",)])
        with self.assertRaisesRegex(duckdb.Error, "missing_sales"):
            self.render(
                ["test"], inputs={"s": Artifact("duckdb", path, "main.missing_sales")}
            )
        self.assertEqual(self.values(), [(None,), (None,), ("end",)])

    def test_missing_template_identifies_the_setting_without_the_path(self):
        step = ExcelReportStep(
            template_path=str(self.template), output_filename="test.xlsx"
        )
        with self.assertRaises(FileNotFoundError) as caught:
            step.run(self.target, "report")
        issue = describe_failure(caught.exception)
        self.assertEqual(issue.code, "template.missing")
        self.assertEqual(issue.field_path, "template_path")
        self.assertNotIn(str(self.template), str(issue))

    def test_template_errors_locate_the_cell_without_echoing_expressions(self):
        for cell, kind, code in (
            ("{{ secret }}", TemplateRenderError, "template.missing_value"),
            ("{% secret %}", TemplateCompilationError, "template.syntax"),
        ):
            with self.subTest(cell=cell), self.assertRaises(kind) as caught:
                self.render(["test", cell], missing_output="error")
            issue = describe_failure(caught.exception)
            self.assertEqual(issue.code, code)
            self.assertIn("Sheet!B1", issue.message)
            self.assertNotIn("secret", str(issue))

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

    def test_no_eligible_tables_respect_inheritance_and_keep_both_last_good_files(self):
        self.render(["last complete"])
        complete = self.output.read_bytes()
        missing = "{% for row in inputs.sales %}{{ row.amount }}{% endfor %}"
        self.target = replace(
            self.target,
            input_plan={
                "raw": {
                    "status": "skipped",
                    "table": "inputs.sales",
                    "reason": "upstream failure",
                }
            },
        )
        inputs = {"raw": Artifact("duckdb", self.target.database_path, "inputs.sales")}
        metadata = self.render([missing], inputs=inputs)
        partial = self.output.with_suffix(".partial.xlsx")
        self.assertEqual(Path(metadata["report_path"]), partial)
        self.assertTrue(json.loads(metadata["publication"])["partial"])
        self.assertFalse(self.target.database_path.exists())
        book = load_workbook(partial)
        try:
            self.assertEqual(book.active["A1"].value, missing)
        finally:
            book.close()
        previous = partial.read_bytes()
        with self.assertRaises(TemplateCompilationError):
            self.render(["{% invalid %}"], inputs=inputs)
        with self.assertRaises(TemplateRenderError):
            self.render([missing], inputs=inputs, missing_output="error")
        step = ExcelReportStep(
            depends_on=["raw"],
            template_path=str(self.template),
            output_filename="test.xlsx",
        )
        with self.assertRaisesRegex(ValueError, "Unavailable report inputs"):
            step.run(self.target, "report", defaults=PublicationSettings(mode="strict"))
        self.assertEqual(self.output.read_bytes(), complete)
        self.assertEqual(partial.read_bytes(), previous)

    def test_unconnected_expression_in_workbench_is_partial_even_with_no_failed_steps(
        self,
    ):
        self.render(["last complete"])
        self.target = replace(self.target, sandbox_path=self.template.parent)
        metadata = self.render(["{{ disconnected.total }}"])
        self.assertEqual(self.values(), [("last complete",)])
        self.assertEqual(
            Path(metadata["report_path"]), self.output.with_suffix(".partial.xlsx")
        )

    def test_template_cannot_be_the_output_file(self):
        self.render(["previous"])
        with self.assertRaisesRegex(ValueError, "template"):
            ExcelReportStep(
                template_path=str(self.output), output_filename="test.xlsx"
            ).run(self.target, "report")
        self.assertEqual(self.values(), [("previous",)])
