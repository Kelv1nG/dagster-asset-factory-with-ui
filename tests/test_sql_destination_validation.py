"""SQL destinations are explicit without changing legacy dbt projects."""

import shutil
import tempfile
import unittest
from pathlib import Path

import dagster as dg
import duckdb
from dagster.components.core.component_tree import ComponentTreeException

from report_workbench.report_workspace import PROJECT_ROOT
from tests.report_helpers import BUNDLE, dbt_component, raw_component, workspace
from tests.test_report_component import load_report, source_step


class SqlDestinationValidationTest(unittest.TestCase):
    def test_sql_destination_requires_schema_and_table_identifiers(self):
        for target in ("summary", "finance.bad-name", "finance.table.extra"):
            with (
                self.subTest(target=target),
                tempfile.TemporaryDirectory() as root,
                self.assertRaises(ComponentTreeException) as failure,
            ):
                load_report(
                    root,
                    report_id="sales",
                    steps={
                        "raw": source_step(),
                        "summary": {
                            "type": "dbt_table",
                            "dbt_model": "summary",
                            "target_table": target,
                        },
                    },
                )
            self.assertRegex(
                str(failure.exception.__cause__), "schema.table|identifier"
            )

    def test_sql_destination_cannot_claim_an_excel_destination(self):
        with (
            tempfile.TemporaryDirectory() as root,
            self.assertRaises(ComponentTreeException) as failure,
        ):
            load_report(
                root,
                report_id="sales",
                steps={
                    "raw": source_step(target_table="inputs.sales"),
                    "summary": {
                        "type": "dbt_table",
                        "dbt_model": "summary",
                        "target_table": "INPUTS.SALES",
                    },
                },
            )
        self.assertRegex(
            str(failure.exception.__cause__), "(?i)destination.*(conflict|collision)"
        )

    def test_sql_destinations_are_unique_ignoring_case(self):
        with (
            tempfile.TemporaryDirectory() as root,
            self.assertRaises(ComponentTreeException) as failure,
        ):
            load_report(
                root,
                report_id="sales",
                steps={
                    "first": {
                        "type": "dbt_table",
                        "dbt_model": "first",
                        "target_table": "finance.result",
                    },
                    "second": {
                        "type": "dbt_table",
                        "dbt_model": "second",
                        "target_table": "FINANCE.RESULT",
                    },
                },
            )
        self.assertRegex(
            str(failure.exception.__cause__), "(?i)destination.*(conflict|collision)"
        )

    def test_same_table_name_in_distinct_schemas_is_allowed(self):
        with tempfile.TemporaryDirectory() as root:
            definitions = load_report(
                root,
                report_id="sales",
                steps={
                    "first": {
                        "type": "dbt_table",
                        "dbt_model": "first",
                        "target_table": "finance.result",
                    },
                    "second": {
                        "type": "dbt_table",
                        "dbt_model": "second",
                        "target_table": "audit.result",
                    },
                },
            )
        self.assertIsInstance(definitions, dg.Definitions)

    def test_runtime_rejects_dbt_output_that_differs_from_explicit_destination(self):
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT) as root:
            target = workspace(root)
            raw_component().run(target, "raw")
            with duckdb.connect(str(target.database_path)) as connection:
                connection.execute("CREATE SCHEMA IF NOT EXISTS processed")
                connection.execute(
                    "CREATE TABLE processed.regional_sales AS "
                    "SELECT 'sentinel' AS region, 999 AS sales_amount"
                )
            step = dbt_component(target_table="finance.summary")
            with self.assertRaisesRegex(
                ValueError, "finance.summary.*processed.regional_sales"
            ):
                step.run(target, "summary")
            with duckdb.connect(
                str(target.database_path), read_only=True
            ) as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT region, sales_amount FROM processed.regional_sales"
                    ).fetchall(),
                    [("sentinel", 999)],
                )
            self.assertFalse((target.processed_dir / "summary.xlsx").exists())

    def test_legacy_sql_cannot_replace_another_declared_destination(self):
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT) as root:
            target = workspace(root)
            raw_component().run(target, "raw")
            with duckdb.connect(str(target.database_path)) as connection:
                connection.execute("CREATE SCHEMA IF NOT EXISTS processed")
                connection.execute(
                    "CREATE TABLE processed.regional_sales AS "
                    "SELECT 'sentinel' AS region, 999 AS sales_amount"
                )
            with self.assertRaisesRegex(ValueError, "processed.regional_sales.*raw"):
                dbt_component().run(
                    target,
                    "summary",
                    protected_tables={"raw": "processed.regional_sales"},
                )
            with duckdb.connect(
                str(target.database_path), read_only=True
            ) as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT region, sales_amount FROM processed.regional_sales"
                    ).fetchall(),
                    [("sentinel", 999)],
                )

    def test_sql_steps_from_distinct_projects_cannot_share_a_relation(self):
        for explicit_target in ("processed.regional_sales", None):
            with (
                self.subTest(explicit_target=explicit_target),
                tempfile.TemporaryDirectory(dir=PROJECT_ROOT) as root,
            ):
                target = workspace(root)
                raw_component().run(target, "raw")
                with duckdb.connect(str(target.database_path)) as connection:
                    connection.execute("CREATE SCHEMA IF NOT EXISTS processed")
                    connection.execute(
                        "CREATE TABLE processed.regional_sales AS "
                        "SELECT 'sentinel' AS region, 999 AS sales_amount"
                    )
                peer_project = shutil.copytree(BUNDLE / "dbt", Path(root) / "peer_dbt")
                step = dbt_component(target_table=explicit_target)
                with self.assertRaisesRegex(
                    ValueError, "processed.regional_sales.*(first|second)"
                ):
                    step.run(
                        target,
                        "first",
                        peer_models={"second": ("summary", str(peer_project), None)},
                    )
                with duckdb.connect(
                    str(target.database_path), read_only=True
                ) as connection:
                    self.assertEqual(
                        connection.execute(
                            "SELECT region, sales_amount FROM processed.regional_sales"
                        ).fetchall(),
                        [("sentinel", 999)],
                    )

    def test_legacy_sql_without_target_still_materializes_dbt_relation(self):
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT) as root:
            target = workspace(root)
            raw_component().run(target, "raw")
            metadata = dbt_component().run(target, "summary")
            self.assertEqual(metadata["table"], "processed.regional_sales")
            with duckdb.connect(
                str(target.database_path), read_only=True
            ) as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT SUM(sales_amount) FROM processed.regional_sales"
                    ).fetchone(),
                    (1400,),
                )

    def test_excel_cannot_replace_existing_legacy_sql_output(self):
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT) as root:
            target = workspace(root)
            target.create()
            with duckdb.connect(str(target.database_path)) as connection:
                connection.execute("CREATE SCHEMA processed")
                connection.execute(
                    "CREATE TABLE processed.regional_sales AS "
                    "SELECT 'sentinel' AS region, 999 AS sales_amount"
                )
            with self.assertRaisesRegex(
                RuntimeError, "processed.regional_sales.*summary"
            ):
                raw_component(target_table="processed.regional_sales").run(
                    target,
                    "raw",
                    dbt_models={"summary": ("summary", str(BUNDLE / "dbt"), None)},
                )
            with duckdb.connect(
                str(target.database_path), read_only=True
            ) as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT region, sales_amount FROM processed.regional_sales"
                    ).fetchall(),
                    [("sentinel", 999)],
                )

    def test_excel_skips_dbt_parse_when_destination_does_not_exist(self):
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT) as root:
            target = workspace(root)
            metadata = raw_component().run(
                target,
                "raw",
                dbt_models={
                    "summary": ("summary", str(Path(root) / "missing_dbt"), None)
                },
            )
            self.assertEqual(metadata["table"], "inputs.sales")


if __name__ == "__main__":
    unittest.main()
