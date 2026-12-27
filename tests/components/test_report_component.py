"""Report containers resolve local step configuration into isolated asset graphs."""

import os
import shutil
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

import dagster as dg
import duckdb
import yaml
from dagster.components.core.component_tree import ComponentTreeException
from openpyxl import Workbook, load_workbook

from tests.report_helpers import BUNDLE, SOURCE
from tests.support.definitions import load_report, source_step


class ReportComponentTest(unittest.TestCase):
    def test_report_only_run_resolves_dbt_alias_and_uses_declared_shape(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            book = Workbook()
            book.active["A1"] = "{{ processed.regional_sales.amount }}"
            book.active["B1"] = "{{ data.regional.amount }}"
            book.save(root / "template.xlsx")
            book.close()
            loaded = load_report(
                root,
                report_id="sales",
                steps={
                    "regional": {
                        "type": "dbt_table",
                        "project_dir": str(BUNDLE / "dbt"),
                        "dbt_model": "summary",
                        "expected_output": "single_row",
                    },
                    "report": {
                        "type": "excel_report",
                        "depends_on": ["regional"],
                        "template_path": "template.xlsx",
                        "output_filename": "report.xlsx",
                    },
                },
            )
            folder = root / "workspaces/sales/2026-10"
            folder.mkdir(parents=True)
            with duckdb.connect(str(folder / "data.duckdb")) as db:
                db.execute("CREATE SCHEMA processed")
                db.execute(
                    "CREATE TABLE processed.regional_sales AS SELECT 77 AS amount"
                )
            with patch.dict(
                os.environ, {"REPORT_WORKSPACE_ROOT": str(root / "workspaces")}
            ):
                result = dg.materialize(
                    [
                        a
                        for a in loaded.assets or []
                        if isinstance(a, dg.AssetsDefinition)
                    ],
                    selection=[dg.AssetKey(["sales", "report"])],
                    partition_key="2026-10-01",
                )
            self.assertTrue(result.success)
            output = load_workbook(root / "storage/reports/2026-10/report.xlsx")
            try:
                self.assertEqual(output.active["A1"].value, 77)
                self.assertEqual(output.active["B1"].value, 77)
            finally:
                output.close()

    def test_workbook_path_dates_survive_definition_loading_with_scoped_templates(self):
        from report_workbench.components.report import ReportComponent

        token = "{{ reporting_period.calendar_end:MMDD }}"
        resolved = ReportComponent.resolve_from_yaml(
            yaml.safe_dump(
                {
                    "report_id": "sales",
                    "sources": {
                        "pack": {"path": "{{ folder }}/" + token + "/sales.xlsx"}
                    },
                    "steps": {
                        "raw": source_step(
                            source_path="{{ folder }}/sales_" + token + ".xlsx"
                        )
                    },
                }
            ),
            scope={"folder": "incoming"},
        )
        self.assertEqual(
            resolved.sources["pack"].path, "incoming/" + token + "/sales.xlsx"
        )
        self.assertEqual(
            resolved.steps["raw"].source_path, "incoming/sales_" + token + ".xlsx"
        )

    def test_workbench_component_loads_from_yaml(self):
        with tempfile.TemporaryDirectory() as root:
            loaded = load_report(
                root,
                report_id="sales",
                steps={"raw": source_step()},
            )
            self.assertIsInstance(loaded, dg.Definitions)

    def test_nested_step_fields_resolve_dagster_templates(self):
        from report_workbench.components.report import ReportComponent

        resolved = ReportComponent.resolve_from_yaml(
            yaml.safe_dump(
                {
                    "report_id": "sales",
                    "steps": {
                        "raw": source_step(source_path="{{ source }}"),
                        "summary": {
                            "type": "dbt_table",
                            "depends_on": ["{{ source_step }}"],
                            "dbt_model": "{{ model }}",
                            "project_dir": "{{ project }}",
                        },
                        "report": {
                            "type": "excel_report",
                            "depends_on": ["summary"],
                            "template_path": "{{ template }}",
                            "output_filename": "report.xlsx",
                            "missing_output": "{{ policy }}",
                        },
                    },
                }
            ),
            scope={
                "source": "source.xlsx",
                "source_step": "raw",
                "model": "summary",
                "project": "dbt",
                "template": "template.xlsx",
                "policy": "blank",
            },
        )
        raw = resolved.steps["raw"].model_dump()
        summary = resolved.steps["summary"].model_dump()
        report = resolved.steps["report"].model_dump()
        self.assertEqual(raw["source_path"], "source.xlsx")
        self.assertEqual(summary["depends_on"], ["raw"])
        self.assertEqual(summary["dbt_model"], "summary")
        self.assertEqual(summary["project_dir"], "dbt")
        self.assertEqual(report["template_path"], "template.xlsx")
        self.assertEqual(report["missing_output"], "blank")
        self.assertEqual(summary["expected_output"], "table")

    def test_step_collection_fields_resolve_dagster_templates(self):
        from report_workbench.components.report import ReportComponent

        resolved = ReportComponent.resolve_from_yaml(
            yaml.safe_dump(
                {
                    "report_id": "sales",
                    "steps": {
                        "raw": source_step(column_types="{{ overrides }}"),
                        "summary": {
                            "type": "dbt_table",
                            "depends_on": "{{ upstream }}",
                            "dbt_model": "summary",
                        },
                        "report": {
                            "type": "excel_report",
                            "depends_on": ["summary"],
                            "template_path": "template.xlsx",
                            "output_filename": "report.xlsx",
                        },
                    },
                }
            ),
            scope={
                "overrides": {"unit_price": "DECIMAL(18,2)"},
                "upstream": ["raw"],
            },
        )
        self.assertEqual(
            resolved.steps["raw"].column_types, {"unit_price": "DECIMAL(18,2)"}
        )
        self.assertEqual(resolved.steps["summary"].depends_on, ["raw"])
        self.assertEqual(resolved.steps["report"].depends_on, ["summary"])

    def test_reserved_schema_and_old_sql_bindings_are_rejected(self):
        from report_workbench.components.excel_report import ExcelReportStep

        report = {"template_path": "template.xlsx", "output_filename": "report.xlsx"}
        for name in ("table_bindings", "row_bindings", "scalar_bindings"):
            with self.assertRaisesRegex(ValueError, name):
                ExcelReportStep.model_validate({**report, name: {}})
        for table in ("partition.data", "_private.data", "run.data", "inputs._hidden"):
            with (
                tempfile.TemporaryDirectory() as root,
                self.assertRaises(ComponentTreeException) as caught,
            ):
                load_report(
                    root,
                    report_id="sales",
                    steps={
                        "raw": source_step(target_table=table),
                        "report": dict(report, type="excel_report", depends_on=["raw"]),
                    },
                )
            self.assertIn("reserved or inaccessible", str(caught.exception.__cause__))

    def test_ambiguous_data_schema_fails_only_for_workbook_connections(self):
        with tempfile.TemporaryDirectory() as root:
            steps = {"raw": source_step(target_table="data.sales")}
            load_report(root, report_id="sales", steps=steps)
        with (
            tempfile.TemporaryDirectory() as root,
            self.assertRaises(ComponentTreeException) as caught,
        ):
            load_report(
                root,
                report_id="sales",
                steps={
                    **steps,
                    "report": {
                        "type": "excel_report",
                        "depends_on": ["raw"],
                        "template_path": "template.xlsx",
                        "output_filename": "report.xlsx",
                    },
                },
            )
        self.assertRegex(str(caught.exception.__cause__), "raw.*data.sales.*data.raw")

    def test_duplicate_yaml_step_names_fail_before_a_step_is_discarded(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            (path / "defs.yaml").write_text(
                "type: report_workbench.components.report.ReportComponent\n"
                "attributes:\n"
                "  report_id: sales\n"
                "  steps:\n"
                "    raw:\n"
                "      type: excel_table\n"
                "      source_path: first.xlsx\n"
                "      sheet: Sales\n"
                "      table_name: SalesTransactions\n"
                "      target_table: inputs.first\n"
                "    raw:\n"
                "      type: excel_table\n"
                "      source_path: second.xlsx\n"
                "      sheet: Sales\n"
                "      table_name: SalesTransactions\n"
                "      target_table: inputs.second\n"
            )
            with chdir(path), self.assertRaises(ComponentTreeException) as failure:
                dg.ComponentTree.for_test().build_defs_at_path(path)
            self.assertIn("Duplicate step name", str(failure.exception.__cause__))

    def test_forward_and_multiple_dependencies_use_the_report_namespace(self):
        with tempfile.TemporaryDirectory() as root:
            loaded = load_report(
                root,
                report_id="sales",
                steps={
                    "report": {
                        "type": "excel_report",
                        "depends_on": ["summary"],
                        "template_path": "template.xlsx",
                        "output_filename": "report.xlsx",
                    },
                    "summary": {
                        "type": "dbt_table",
                        "depends_on": ["raw", "adjustments"],
                        "dbt_model": "summary",
                    },
                    "raw": source_step(),
                    "adjustments": source_step(target_table="inputs.adjustments"),
                },
            )
            dg.Definitions.validate_loadable(loaded)
            graph = loaded.resolve_asset_graph()
            self.assertEqual(
                graph.get_all_asset_keys(),
                {
                    dg.AssetKey(["sales", "raw"]),
                    dg.AssetKey(["sales", "adjustments"]),
                    dg.AssetKey(["sales", "summary"]),
                    dg.AssetKey(["sales", "report"]),
                },
            )
            self.assertEqual(
                graph.get(dg.AssetKey(["sales", "summary"])).parent_keys,
                {dg.AssetKey(["sales", "raw"]), dg.AssetKey(["sales", "adjustments"])},
            )
            self.assertEqual(
                graph.get(dg.AssetKey(["sales", "report"])).parent_keys,
                {dg.AssetKey(["sales", "summary"])},
            )
            for key in graph.get_all_asset_keys():
                node = graph.get(key)
                self.assertEqual(node.group_name, "sales")
                self.assertIsInstance(
                    node.partitions_def, dg.MonthlyPartitionsDefinition
                )

    def test_omitted_dependencies_create_a_source_asset(self):
        with tempfile.TemporaryDirectory() as root:
            loaded = load_report(root, report_id="sales", steps={"raw": source_step()})
            node = loaded.resolve_asset_graph().get(dg.AssetKey(["sales", "raw"]))
            self.assertEqual(node.parent_keys, set())

    def test_runners_keep_their_step_names_and_report_relative_paths(self):
        with tempfile.TemporaryDirectory() as root:
            report = Path(root) / "configuration"
            report.mkdir()
            shutil.copyfile(SOURCE, report / "source.xlsx")
            loaded = load_report(
                report,
                report_id="sales",
                steps={
                    "first": source_step(),
                    "second": source_step(target_table="inputs.second"),
                },
            )
            assets = [
                asset
                for asset in loaded.assets or []
                if isinstance(asset, dg.AssetsDefinition)
            ]
            with patch.dict(
                os.environ, {"REPORT_WORKSPACE_ROOT": str(Path(root) / "workspaces")}
            ):
                result = dg.materialize(assets, partition_key="2026-10-01")
            self.assertTrue(result.success)
            folder = Path(root) / "workspaces/sales/2026-10"
            storage = report / "storage"
            for name in ("first.xlsx", "second.xlsx"):
                self.assertTrue((storage / "inputs/2026-10" / name).is_file(), name)
            for name in ("first_source.xlsx", "second_source.xlsx"):
                self.assertTrue((storage / "sources/2026-10" / name).is_file(), name)
            with duckdb.connect(
                str(folder / "data.duckdb"), read_only=True
            ) as connection:
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM inputs.sales").fetchone(),
                    (10,),
                )
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM inputs.second").fetchone(),
                    (10,),
                )

    def test_identity_is_stable_across_folders_and_distinct_across_report_ids(self):
        with tempfile.TemporaryDirectory() as root:
            first = load_report(
                Path(root) / "original", report_id="sales", steps={"raw": source_step()}
            )
            moved = load_report(
                Path(root) / "renamed", report_id="sales", steps={"raw": source_step()}
            )
            other = load_report(
                Path(root) / "other", report_id="other", steps={"raw": source_step()}
            )
            self.assertEqual(
                first.resolve_asset_graph().get_all_asset_keys(),
                moved.resolve_asset_graph().get_all_asset_keys(),
            )
            merged = dg.Definitions.merge(first, other)
            dg.Definitions.validate_loadable(merged)
            self.assertEqual(
                merged.resolve_asset_graph().get_all_asset_keys(),
                {dg.AssetKey(["sales", "raw"]), dg.AssetKey(["other", "raw"])},
            )

    def test_invalid_identifiers_and_empty_reports_fail_at_load_time(self):
        cases = [
            ({"report_id": "../sales", "steps": {"raw": source_step()}}, "identifier"),
            (
                {"report_id": "sales", "steps": {"bad/name": source_step()}},
                "identifier",
            ),
            ({"report_id": "sales", "steps": {}}, "at least 1"),
        ]
        for attributes, message in cases:
            with (
                self.subTest(attributes=attributes),
                tempfile.TemporaryDirectory() as root,
                self.assertRaises(ComponentTreeException) as failure,
            ):
                load_report(root, **attributes)
            self.assertRegex(str(failure.exception.__cause__), message)

    def test_unknown_self_and_cyclic_dependencies_fail_at_load_time(self):
        cases = [
            (
                {"raw": source_step(depends_on=["missing"])},
                "Unknown dependency.*missing",
            ),
            ({"raw": source_step(depends_on=["other/raw"])}, "identifier"),
            ({"raw": source_step(depends_on=["raw"])}, "depend on itself"),
            (
                {
                    "raw": source_step(depends_on=["summary"]),
                    "summary": {
                        "type": "dbt_table",
                        "dbt_model": "summary",
                        "depends_on": ["raw"],
                    },
                },
                "cycle",
            ),
        ]
        for steps, message in cases:
            with (
                self.subTest(steps=steps),
                tempfile.TemporaryDirectory() as root,
                self.assertRaises(ComponentTreeException) as failure,
            ):
                load_report(root, report_id="sales", steps=steps)
            self.assertRegex(str(failure.exception.__cause__), message)

    def test_unknown_types_and_malformed_step_settings_fail_at_load_time(self):
        for step in (
            source_step(type="unknown"),
            source_step(report_name="sales"),
            source_step(asset_name="raw"),
            source_step(upstream_asset_keys=[]),
            source_step(depends_on="raw"),
            {"type": "dbt_table"},
            {key: value for key, value in source_step().items() if key != "type"},
        ):
            with (
                self.subTest(step=step),
                tempfile.TemporaryDirectory() as root,
                self.assertRaises(ComponentTreeException),
            ):
                load_report(root, report_id="sales", steps={"raw": step})
