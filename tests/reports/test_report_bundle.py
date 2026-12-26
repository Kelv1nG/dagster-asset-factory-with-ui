"""A copied report bundle uses its own workbook, SQL model, and template."""

import os
import shutil
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

import dagster as dg
import yaml
from openpyxl import load_workbook

from tests.report_helpers import BUNDLE


class ReportBundleTest(unittest.TestCase):
    def test_copied_bundle_resolves_source_sql_and_template_locally(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            copied = root / "copied_report"
            shutil.copytree(BUNDLE, copied)
            configuration = yaml.safe_load((copied / "defs.yaml").read_text())
            configuration["attributes"]["report_id"] = "copied_sales"
            (copied / "defs.yaml").write_text(yaml.safe_dump(configuration))
            source = load_workbook(copied / "source.xlsx")
            source["Sales"]["G6"] = 150
            source.save(copied / "source.xlsx")
            source.close()
            template = load_workbook(copied / "template.xlsx")
            template.active["A1"] = "Copied {{ report_name }} - {{ partition }}"
            template.save(copied / "template.xlsx")
            template.close()
            sql = copied / "dbt/models/summary.sql"
            sql.write_text(sql.read_text().replace("  and status = 'completed'\n", ""))
            with chdir(copied):
                loaded = dg.ComponentTree.for_test().build_defs_at_path(copied)
            self.assertEqual(
                loaded.resolve_asset_graph().get_all_asset_keys(),
                {
                    dg.AssetKey(["copied_sales", "sources", "sales_pack"]),
                    dg.AssetKey(["copied_sales", "raw"]),
                    dg.AssetKey(["copied_sales", "products"]),
                    dg.AssetKey(["copied_sales", "targets"]),
                    dg.AssetKey(["copied_sales", "summary"]),
                    dg.AssetKey(["copied_sales", "product_catalog"]),
                    dg.AssetKey(["copied_sales", "regional_targets"]),
                    dg.AssetKey(["copied_sales", "totals"]),
                    dg.AssetKey(["copied_sales", "report"]),
                },
            )
            assets = [
                asset
                for asset in loaded.assets or []
                if isinstance(asset, dg.AssetsDefinition)
            ]
            with patch.dict(
                os.environ,
                {
                    "REPORT_WORKSPACE_ROOT": str(root / "workspaces"),
                    "REPORT_STORAGE_ROOT": str(root / "resources"),
                },
            ):
                result = dg.materialize(assets, partition_key="2026-10-01")
            self.assertTrue(result.success)
            self.assertEqual(len(result.get_asset_materialization_events()), 9)
            output = load_workbook(
                root / "resources/copied_sales/reports/2026-10/monthly_sales.xlsx",
                data_only=True,
            )
            self.addCleanup(output.close)
            self.assertEqual(output.active["A1"].value, "Copied copied_sales - 2026-10")
            # Changed copied price adds 100; including the cancelled sale adds 100.
            self.assertEqual(output.active.cell(output.active.max_row, 2).value, 1600)
