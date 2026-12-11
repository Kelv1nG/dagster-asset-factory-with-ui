import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dagster as dg
import duckdb
import yaml
from openpyxl import load_workbook

from report_workbench.ui_worker import load_report
from tests.report_helpers import BUNDLE


class MonthlySalesTest(unittest.TestCase):
    def test_template_uses_named_tables_on_three_worksheets(self):
        configuration = yaml.safe_load((BUNDLE / "defs.yaml").read_text())
        report = configuration["attributes"]["steps"]["report"]
        self.assertEqual(
            set(report["table_bindings"]),
            {"regional_sales", "product_catalog", "regional_targets"},
        )
        self.assertEqual(set(report["scalar_bindings"]), {"total_sales"})
        workbook = load_workbook(BUNDLE / "template.xlsx")
        self.addCleanup(workbook.close)
        self.assertEqual(
            workbook.sheetnames,
            ["Monthly Sales", "Product Catalog", "Regional Targets"],
        )
        self.assertIn(
            "for sale in regional_sales", workbook["Monthly Sales"]["A4"].value
        )
        self.assertIn(
            "for product in product_catalog", workbook["Product Catalog"]["A4"].value
        )
        self.assertIn(
            "for target in regional_targets", workbook["Regional Targets"]["A4"].value
        )

    def test_monthly_sales_assets_are_loaded_with_configured_dependencies(self):
        graph = load_report(BUNDLE).resolve_asset_graph()
        source_key = dg.AssetKey(["monthly_sales", "raw"])
        summary_key = dg.AssetKey(["monthly_sales", "summary"])
        report_key = dg.AssetKey(["monthly_sales", "report"])
        product_key = dg.AssetKey(["monthly_sales", "products"])
        target_key = dg.AssetKey(["monthly_sales", "targets"])
        fetch_key = dg.AssetKey(["monthly_sales", "sources", "sales_pack"])

        monthly_keys = {
            key for key in graph.get_all_asset_keys() if key.path[0] == "monthly_sales"
        }
        self.assertEqual(
            monthly_keys,
            {fetch_key, source_key, product_key, target_key, summary_key, report_key},
        )
        self.assertEqual(graph.get(fetch_key).parent_keys, set())
        self.assertEqual(graph.get(source_key).parent_keys, {fetch_key})
        self.assertEqual(graph.get(product_key).parent_keys, {fetch_key})
        self.assertEqual(graph.get(target_key).parent_keys, {fetch_key})
        self.assertEqual(graph.get(summary_key).parent_keys, {source_key})
        self.assertEqual(
            graph.get(report_key).parent_keys, {summary_key, product_key, target_key}
        )

    def test_complete_report_repeats_safely_and_keeps_partition_history(self):
        loaded = load_report(BUNDLE)
        assets = [
            asset
            for asset in loaded.assets or []
            if isinstance(asset, dg.AssetsDefinition)
            and any(key.path[0] == "monthly_sales" for key in asset.keys)
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / "state"
            state.mkdir()
            (state / "dagster.yaml").write_text("telemetry:\n  enabled: false\n")
            with patch.dict(
                os.environ,
                {
                    "REPORT_WORKSPACE_ROOT": str(root / "workspaces"),
                    "REPORT_STORAGE_ROOT": str(root / "resources"),
                    "DAGSTER_HOME": str(state),
                },
            ):
                with dg.DagsterInstance.get() as instance:
                    for key, total in [
                        ("2026-10-01", 1400),
                        ("2026-10-01", 1400),
                        ("2026-11-01", 200),
                    ]:
                        folder = root / "workspaces/monthly_sales" / key[:7]
                        manifests = "dbt/*/*/*/manifest.json"
                        before = set(folder.glob(manifests))
                        result = dg.materialize(
                            assets,
                            partition_key=key,
                            instance=instance,
                            run_config={
                                "loggers": {
                                    "console": {"config": {"log_level": "ERROR"}}
                                }
                            },
                        )
                        self.assertTrue(result.success)
                        self.assertEqual(
                            len(result.get_asset_materialization_events()), 6
                        )
                        self.assertEqual(
                            len(set(folder.glob(manifests)) - before), 1, key
                        )
                        with duckdb.connect(
                            str(folder / "data.duckdb"), read_only=True
                        ) as connection:
                            schema = dict(
                                row[:2]
                                for row in connection.execute(
                                    "DESCRIBE inputs.sales"
                                ).fetchall()
                            )
                            self.assertEqual(schema["quantity"], "BIGINT")
                            self.assertEqual(schema["transaction_date"], "TIMESTAMP")
                            self.assertEqual(schema["unit_price"], "DECIMAL(18,2)")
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
                            self.assertEqual(
                                connection.execute(
                                    "SELECT sku, product_name, list_price FROM inputs.products ORDER BY sku"
                                ).fetchall(),
                                [
                                    ("GDT", "Gadget", 50),
                                    ("SVC", "Service", 25),
                                    ("WGT", "Widget", 100),
                                ],
                            )
                            self.assertEqual(
                                connection.execute(
                                    "SELECT sales_region, monthly_target, owner FROM inputs.targets ORDER BY sales_region"
                                ).fetchall(),
                                [
                                    ("East", 450, "Maya"),
                                    ("North", 400, "Leo"),
                                    ("South", 250, "Nina"),
                                    ("West", 500, "Omar"),
                                ],
                            )
                        storage = root / "resources/monthly_sales"
                        month = key[:7]
                        for name in (
                            f"sources/{month}/sales_pack.xlsx",
                            f"inputs/{month}/raw.xlsx",
                            f"inputs/{month}/products.xlsx",
                            f"inputs/{month}/targets.xlsx",
                            f"processed/{month}/summary.xlsx",
                            f"reports/{month}/monthly_sales.xlsx",
                        ):
                            self.assertTrue((storage / name).is_file(), name)
                        self.assertEqual(
                            len(list((storage / "sources" / month).iterdir())), 1
                        )
                        workbook = load_workbook(
                            storage / f"reports/{month}/monthly_sales.xlsx",
                            data_only=True,
                        )
                        self.assertEqual(
                            workbook.active.cell(workbook.active.max_row, 2).value,
                            total,
                        )
                        self.assertEqual(
                            list(
                                workbook["Product Catalog"].iter_rows(
                                    min_row=4, max_row=6, max_col=3, values_only=True
                                )
                            ),
                            [
                                ("GDT", "Gadget", 50),
                                ("SVC", "Service", 25),
                                ("WGT", "Widget", 100),
                            ],
                        )
                        actuals = (
                            [400, 350, 200, 450]
                            if key == "2026-10-01"
                            else [100, 100, 0, 0]
                        )
                        expected_targets = [
                            (region, owner, target, actual, actual - target)
                            for (region, owner, target), actual in zip(
                                [
                                    ("East", "Maya", 450),
                                    ("North", "Leo", 400),
                                    ("South", "Nina", 250),
                                    ("West", "Omar", 500),
                                ],
                                actuals,
                                strict=True,
                            )
                        ]
                        self.assertEqual(
                            list(
                                workbook["Regional Targets"].iter_rows(
                                    min_row=4, max_row=7, max_col=5, values_only=True
                                )
                            ),
                            expected_targets,
                        )
                        workbook.close()
                with dg.DagsterInstance.get() as reopened:
                    self.assertEqual(reopened.get_runs_count(), 3)


if __name__ == "__main__":
    unittest.main()
