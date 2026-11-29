"""Real dbt execution checks for the minimal report bundle."""

import shutil
import tempfile
import unittest
from pathlib import Path

import duckdb
from dagster_dbt.errors import DagsterDbtCliRuntimeError
from openpyxl import load_workbook

from tests.report_helpers import BUNDLE, dbt_component, raw_component, workspace


class DbtTableTest(unittest.TestCase):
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
            with self.assertRaises(DagsterDbtCliRuntimeError):
                dbt_component(project_dir=str(project)).run(target, "summary")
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
