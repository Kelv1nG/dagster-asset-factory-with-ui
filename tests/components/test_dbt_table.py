"""Real dbt execution checks for the minimal report bundle."""

import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import duckdb
from dagster_dbt.errors import DagsterDbtCliRuntimeError
from openpyxl import load_workbook

from report_workbench.components.dbt_table import DbtPreflight
from report_workbench.execution.issues import describe_failure
from tests.report_helpers import BUNDLE, dbt_component, raw_component, workspace


class DbtTableTest(unittest.TestCase):
    def test_single_row_rejects_invalid_results_before_replacing_the_table_or_preview(
        self,
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = workspace(root)
            raw_component().run(target, "raw")
            project = root / "row_project"
            shutil.copytree(BUNDLE / "dbt", project)
            step = dbt_component(project_dir=str(project), expected_output="single_row")
            sql = project / "models/summary.sql"
            sql.write_text("select 42 as total")
            result = step.run(target, "summary")
            preview = Path(result["preview_path"])
            previous = preview.read_bytes()
            for count in (0, 2):
                sql.write_text(f"select i as total from range({count}) t(i)")
                with self.assertRaisesRegex(
                    ValueError, f"processed.regional_sales.*exactly one row.*{count}"
                ):
                    step.run(target, "summary")
                self.assertEqual(preview.read_bytes(), previous)
                with duckdb.connect(str(target.database_path), read_only=True) as db:
                    self.assertEqual(
                        db.execute(
                            "select total from processed.regional_sales"
                        ).fetchall(),
                        [(42,)],
                    )

    def test_variant_is_available_to_the_model_in_its_own_database(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = replace(workspace(root), variant="B")
            raw_component().run(target, "raw")
            project = root / "variant_project"
            shutil.copytree(BUNDLE / "dbt", project)
            (project / "models/summary.sql").write_text(
                "select '{{ var(\"variant\") }}' as variant", encoding="utf-8"
            )
            dbt_component(project_dir=str(project)).run(target, "summary")
            with duckdb.connect(
                str(target.database_path), read_only=True
            ) as connection:
                self.assertEqual(
                    connection.execute(
                        "select variant from processed.regional_sales"
                    ).fetchone(),
                    ("B",),
                )

    def test_invocation_dependent_naming_is_reparsed(self):
        with tempfile.TemporaryDirectory() as root:
            project = Path(root)
            macro = project / "generate_alias_name.sql"
            macro.write_text(
                "{% macro generate_alias_name(custom_alias_name, node) %}"
                "{{ node.name }}_{{ run_started_at.strftime('%H%M') }}"
                "{% endmacro %}",
                encoding="utf-8",
            )
            preflight = DbtPreflight()
            variables: dict[str, str | None] = {"duckdb_path": "report.duckdb"}
            with patch(
                "report_workbench.components.dbt_table.parse_project",
                side_effect=[{"invocation": 1}, {"invocation": 2}],
            ):
                self.assertEqual(
                    preflight.manifest(project, project / "first", variables),
                    {"invocation": 1},
                )
                self.assertEqual(
                    preflight.manifest(project, project / "second", variables),
                    {"invocation": 2},
                )

    def test_custom_naming_macro_keeps_preflights_fresh(self):
        with tempfile.TemporaryDirectory() as root:
            project = Path(root)
            first = {
                "macros": {
                    "macro.example.generate_alias_name": {
                        "package_name": "example",
                        "name": "generate_alias_name",
                        "macro_sql": "{% macro generate_alias_name(custom_alias_name, node) %}"
                        "{{ ['summary_a', 'summary_b'] | random }}{% endmacro %}",
                    }
                }
            }
            second = {"macros": {}}
            preflight = DbtPreflight()
            with patch(
                "report_workbench.components.dbt_table.parse_project",
                side_effect=[first, second],
            ):
                self.assertIs(preflight.manifest(project, project / "first", {}), first)
                self.assertIs(
                    preflight.manifest(project, project / "second", {}), second
                )

    def test_skipped_model_cannot_publish_previous_rows_as_a_successful_run(self):
        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            raw_component().run(target, "raw")
            dbt_component().run(target, "summary")
            previous = (target.processed_dir / "summary.xlsx").read_bytes()
            project = Path(root) / "skipped_project"
            shutil.copytree(BUNDLE / "dbt", project)
            for sql in (
                "",
                "{{ config(materialized='ephemeral') }} select 'Changed' as region, 999 as sales_amount",
            ):
                with self.subTest(sql=sql):
                    (project / "models/summary.sql").write_text(sql)
                    with self.assertRaisesRegex(ValueError, "successfully materialize"):
                        dbt_component(project_dir=str(project)).run(target, "summary")
                    self.assertEqual(
                        (target.processed_dir / "summary.xlsx").read_bytes(), previous
                    )

    def test_real_dbt_materializes_isolated_months_and_reruns(self):
        with tempfile.TemporaryDirectory() as root:
            for month, total in ((10, 1400), (11, 200)):
                target = workspace(root, month=month)
                raw_component().run(target, "raw")
                metadata = dbt_component().run(target, "summary")
                if month == 10:
                    second = dbt_component().run(target, "summary")
                    self.assertNotEqual(
                        metadata["dbt_artifacts_path"], second["dbt_artifacts_path"]
                    )
                with duckdb.connect(
                    str(target.database_path), read_only=True
                ) as connection:
                    self.assertEqual(
                        connection.execute(
                            "SELECT SUM(sales_amount) FROM processed.regional_sales"
                        ).fetchone(),
                        (total,),
                    )
                    self.assertEqual(
                        connection.execute(
                            "SELECT COUNT(*) FROM inputs.sales"
                        ).fetchone(),
                        (10,),
                    )
                self.assertTrue(
                    (
                        Path(metadata["dbt_artifacts_path"]) / "run_results.json"
                    ).is_file()
                )
                exported = load_workbook(
                    target.processed_dir / "summary.xlsx", data_only=True
                )
                self.assertEqual(
                    sum(
                        row[1]
                        for row in exported.active.iter_rows(
                            min_row=2, values_only=True
                        )
                    ),
                    total,
                )
                exported.close()
            with duckdb.connect(
                str(workspace(root).database_path), read_only=True
            ) as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*), SUM(sales_amount) FROM processed.regional_sales"
                    ).fetchone(),
                    (4, 1400),
                )

    def test_invalid_dbt_sql_preserves_the_existing_table_and_export(self):
        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            raw_component().run(target, "raw")
            dbt_component().run(target, "summary")
            preview = (target.processed_dir / "summary.xlsx").read_bytes()
            project = Path(root) / "broken_project"
            shutil.copytree(BUNDLE / "dbt", project)
            (project / "models/summary.sql").write_text(
                "select * from missing_source_table"
            )
            with self.assertRaises(DagsterDbtCliRuntimeError) as caught:
                dbt_component(project_dir=str(project)).run(target, "summary")
            issue = describe_failure(caught.exception)
            self.assertEqual(issue.code, "sql.dbt_failed")
            self.assertEqual(issue.field_path, "sql")
            self.assertNotIn(str(project), str(issue))
            with duckdb.connect(
                str(target.database_path), read_only=True
            ) as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT SUM(sales_amount) FROM processed.regional_sales"
                    ).fetchone(),
                    (1400,),
                )
            self.assertEqual(
                (target.processed_dir / "summary.xlsx").read_bytes(), preview
            )
