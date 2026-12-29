import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import dagster as dg
import duckdb

from report_workbench.execution.sql_checks import (
    evaluate,
    inferred_check_inputs,
    validate_sql,
)
from tests.report_helpers import SOURCE
from tests.support.definitions import load_report, source_step


class SqlChecksTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "data.duckdb"
        with duckdb.connect(self.path) as db:
            db.execute("create schema inputs")
            db.execute("create table inputs.a as select i from range(30) t(i)")
            db.execute("create table inputs.b as select 435 as total")
            db.execute("create table inputs.other as select 0 as i")

    def query(self, sql, fingerprint=None):
        return evaluate(
            self.path,
            {"inputs.a": fingerprint, "inputs.b": None},
            sql,
            date(2026, 10, 1),
            date(2026, 11, 1),
        )

    def test_dependencies_come_only_from_qualified_sql_in_scope(self):
        rule = {
            "sql": """with part as (select i from "Inputs"."A" where $partition_start < $partition_end),
                      ranked as (select i, row_number() over(order by i) rn from part)
                      select i from ranked where rn > (select total from inputs.b)
                      union all select i from inputs.a where 'inputs.other' = '' -- inputs.other
                   """,
        }
        config = {
            "steps": {
                "source": {"target_table": "inputs.a"},
                "control": {"target_table": "inputs.b"},
                "unused": {"target_table": "inputs.other"},
            },
            "checks": {"source": {"tie": rule}},
        }
        self.assertEqual(inferred_check_inputs(config), {"source:tie": ["control"]})
        rule["sql"] = "select i from inputs.a where false"
        self.assertEqual(inferred_check_inputs(config), {"source:tie": []})
        for sql, pattern in (
            ("select * from inputs.renamed", "inputs.renamed"),
            ("select * from a", "schema.table"),
            ("select * from memory.inputs.a", "schema.table"),
            ("select * from (with x as (select 1) from x) s, x", "schema.table"),
            ("select * from query('select 1')", "query"),
            ("show tables", "SELECT"),
            ("describe inputs.a", "SELECT"),
            ("select * from read_csv('missing.csv')", "read_csv"),
            ("select * from 'missing.csv'", "schema.table"),
            ("delete from inputs.a", "SELECT"),
        ):
            rule["sql"] = sql
            with (
                self.subTest(sql=sql),
                self.assertRaisesRegex(ValueError, "source.tie.*" + pattern),
            ):
                inferred_check_inputs(config)

    def test_view_cannot_substitute_for_a_declared_table(self):
        with duckdb.connect(self.path) as db:
            db.execute("create view inputs.v as select * from inputs.other")
        with self.assertRaisesRegex(ValueError, "inputs.v"):
            evaluate(
                self.path,
                {"inputs.v": None},
                "from inputs.v",
                date(2026, 10, 1),
                date(2026, 11, 1),
            )

    def test_native_variant_compares_independent_tables_and_reuses_both(self):
        root = self.path.parent
        steps = {
            name: source_step(source_path=str(SOURCE), target_table="inputs." + name)
            for name in ("actual", "control")
        }
        query = """WITH values_to_check AS (
            SELECT (SELECT sum(quantity) FROM inputs.actual) AS actual,
                   (SELECT sum(quantity) FROM inputs.control) AS expected
        ) SELECT * FROM values_to_check WHERE actual IS DISTINCT FROM expected"""
        loaded = load_report(
            root,
            report_id="sales",
            variants=["east", "west"],
            steps=steps,
            checks={"actual": {"tie_out": {"sql": query}}},
        )
        job = loaded.resolve_implicit_global_asset_job_def()
        with patch.dict(os.environ, {"REPORT_WORKSPACE_ROOT": str(root)}):
            result = job.execute_in_process(
                partition_key=dg.MultiPartitionKey(
                    {"period": "2026-10-01", "variant": "east"}
                )
            )
            self.assertTrue(result.success)
            self.assertTrue(result.get_asset_check_evaluations()[0].passed)
            db_path = root / "sales/2026-10/variant=east/data.duckdb"
            with duckdb.connect(db_path) as db:
                db.execute("update inputs.control set quantity = 0")
            check_key = dg.AssetCheckKey(dg.AssetKey(["sales", "actual"]), "tie_out")
            checked = job.get_subset(
                asset_selection=set(), asset_check_selection={check_key}
            ).execute_in_process(
                partition_key=dg.MultiPartitionKey(
                    {"period": "2026-10-01", "variant": "east"}
                )
            )
            self.assertFalse(checked.get_asset_check_evaluations()[0].passed)
            self.assertFalse(checked.get_asset_materialization_events())

    def test_reject_blocking_check_on_downstream_comparison(self):
        from dagster.components.core.component_tree import ComponentTreeException

        steps = {
            "raw": source_step(),
            "summary": {
                "type": "dbt_table",
                "depends_on": ["raw"],
                "dbt_model": "summary",
                "target_table": "processed.summary",
            },
        }
        for rule in (
            {"sql": "select * from processed.summary"},
            {"sql": "with s as (from processed.summary) from s"},
        ):
            with self.subTest(rule=rule):
                with self.assertRaises(ComponentTreeException) as caught:
                    load_report(
                        self.path.parent,
                        report_id="sales",
                        steps=steps,
                        checks={"raw": {"gate": {**rule, "on_failure": "block"}}},
                    )
                self.assertIn("cycle", str(caught.exception.__cause__))

    def test_scalar_and_table_share_zero_row_rule(self):
        sql = """with amounts as (
          select (select sum(i) from inputs.a) as actual,
                 (select total from inputs.b) as expected
        ) select * from amounts where actual is distinct from expected"""
        self.assertEqual(self.query(sql).count, 0)
        mismatch = self.query(sql.replace("sum(i)", "sum(i)+1"))
        self.assertEqual(mismatch.count, 1)
        self.assertEqual(mismatch.columns, ["actual", "expected"])
        self.assertEqual(mismatch.rows, [["436", "435"]])
        self.assertEqual(self.query("select true;").count, 1)
        rows = self.query(
            "select i from inputs.a where $partition_start < $partition_end"
        )
        self.assertEqual(rows.count, 30)
        self.assertEqual(len(rows.rows), 20)

    def test_equal_totals_can_hide_offsetting_row_errors(self):
        with duckdb.connect(self.path) as db:
            db.execute(
                "create or replace table inputs.a as select * from (values ('North', 360), ('South',190)) t(region,amount)"
            )
            db.execute(
                "create or replace table inputs.b as select * from (values ('North', 350), ('South',200)) t(region,amount)"
            )
        self.assertEqual(
            self.query("""select 1 where
            (select sum(amount) from inputs.a) is distinct from (select sum(amount) from inputs.b)
        """).count,
            0,
        )
        differences = self.query("""
            select region, a.amount - b.amount as delta from inputs.a a
            full outer join inputs.b b using(region)
            where a.amount is distinct from b.amount order by region
        """)
        self.assertEqual(differences.rows, [["North", "10"], ["South", "-10"]])

    def test_reject_writes_stale_inputs_and_external_or_undeclared_reads(self):
        for sql in ["delete from inputs.a", "select 1; select 2", "", "select $bad"]:
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                validate_sql(sql)
        for sql in [
            "select * from inputs.other",
            "select * from read_csv('missing.csv')",
        ]:
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                self.query(sql)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.query("select * from inputs.a", "wrong")
