"""Fetch once, then extract from the report-owned monthly source snapshot."""

import os
import shutil
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

import dagster as dg
import duckdb
from openpyxl import load_workbook

from tests.report_helpers import SOURCE, directory_link, workspace
from tests.test_report_component import load_report, source_step


def asset_definitions(loaded):
    return [
        asset for asset in loaded.assets or [] if isinstance(asset, dg.AssetsDefinition)
    ]


class ReportSourceTest(unittest.TestCase):
    def test_named_source_path_selects_the_workbook_for_each_report_month(self):
        from report_workbench.report_sources import ReportSource

        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            incoming = root / "incoming"
            originals = {}
            for month, folder in ((10, "1031"), (11, "1130")):
                path = incoming / folder / "Orders.xlsx"
                path.parent.mkdir(parents=True)
                shutil.copyfile(SOURCE, path)
                if month == 11:
                    workbook = load_workbook(path)
                    workbook["Sales"]["G6"] = 999
                    workbook.save(path)
                    workbook.close()
                originals[month] = path
            source = ReportSource(
                path=str(
                    incoming
                    / "{{ reporting_period.calendar_end:MMDD }}"
                    / "Orders.xlsx"
                )
            )
            for month in (10, 11):
                with self.subTest(month=month):
                    target = workspace(
                        root / "runtime", month=month, report_name="sales"
                    )
                    metadata = source.fetch(target, "pack", base_path=root)
                    assert isinstance(metadata["original_path"], str)
                    self.assertTrue(
                        Path(metadata["original_path"]).samefile(originals[month])
                    )
                    self.assertEqual(
                        target.source_path("pack").read_bytes(),
                        originals[month].read_bytes(),
                    )

    def test_original_filename_date_is_shared_by_fetch_and_downstream_import(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            incoming = root / "incoming"
            incoming.mkdir()
            original = incoming / "Orders_1031.xlsx"
            shutil.copyfile(SOURCE, original)
            storage = root / "published"
            loaded = load_report(
                root / "configuration",
                report_id="sales",
                storage_path=str(storage),
                sources={
                    "pack": {
                        "path": str(
                            incoming
                            / "Orders_{{ reporting_period.calendar_end:MMDD }}.xlsx"
                        ),
                        "filename_mode": "original",
                    }
                },
                steps={"raw": source_step(source_path=None, source="pack")},
            )
            with patch.dict(
                os.environ, {"REPORT_WORKSPACE_ROOT": str(root / "runtime")}
            ):
                result = dg.materialize(
                    asset_definitions(loaded),
                    partition_key="2026-10-01",
                    raise_on_error=False,
                )
            self.assertTrue(result.success)
            self.assertEqual(
                (storage / "sources/2026-10/Orders_1031.xlsx").read_bytes(),
                original.read_bytes(),
            )
            self.assertTrue((storage / "inputs/2026-10/raw.xlsx").is_file())

    def test_resolved_original_cannot_overlap_another_generated_workbook(self):
        from datetime import UTC, datetime

        from report_workbench.addons import load_registry
        from report_workbench.components.excel_table import ExcelTableStep
        from report_workbench.components.report import ReportComponent
        from report_workbench.report_sources import ReportSource
        from report_workbench.report_workspace import ReportWorkspace

        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            storage = root / "published"
            original = storage / "inputs/2026-10/raw.xlsx"
            original.parent.mkdir(parents=True)
            shutil.copyfile(SOURCE, original)
            component = ReportComponent(
                report_id="sales",
                storage_path=str(storage),
                sources={
                    "pack": ReportSource(
                        path=str(
                            storage
                            / "inputs"
                            / "{{ reporting_period.calendar_end:YYYY-MM }}"
                            / "raw.xlsx"
                        )
                    )
                },
                steps={
                    "raw": ExcelTableStep(
                        source="pack",
                        sheet="Sales",
                        columns=["transaction_id"],
                        target_table="inputs.sales",
                    )
                },
            )
            target = ReportWorkspace(
                root / "runtime",
                "sales",
                datetime(2026, 10, 1, tzinfo=UTC),
                datetime(2026, 11, 1, tzinfo=UTC),
                storage_path=storage,
            )
            with self.assertRaisesRegex(
                ValueError, "Original workbook conflicts with a generated path"
            ):
                component._validate_paths(target, root, load_registry())

    def test_source_filename_settings_reject_invalid_output_names(self):
        from report_workbench.report_sources import ReportSource

        for settings in (
            {
                "path": "original.xlsx",
                "filename_mode": "custom",
                "output_filename": "../copy.xlsx",
            },
            {
                "path": "original.xlsx",
                "filename_mode": "custom",
                "output_filename": "bad:name.xlsx",
            },
        ):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                ReportSource.model_validate(settings)
        with self.assertRaises(ValueError):
            ReportSource(path="bad:name.xlsx", filename_mode="original").filename_for(
                "pack"
            )

    def test_default_storage_rejects_report_folder_redirects(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            resources = root / "resources"
            resources.mkdir()
            outside = root / "outside"
            outside.mkdir()
            directory_link(resources / "sales", outside)
            loaded = load_report(
                root / "configuration",
                report_id="sales",
                storage_path=None,
                sources={"pack": {"path": str(SOURCE)}},
                steps={"raw": source_step(source_path=None, source="pack")},
            )
            with patch.dict(
                os.environ,
                {
                    "REPORT_WORKSPACE_ROOT": str(root / "runtime"),
                    "REPORT_STORAGE_ROOT": str(resources),
                },
            ):
                result = dg.materialize(
                    asset_definitions(loaded),
                    partition_key="2026-10-01",
                    raise_on_error=False,
                )
            self.assertFalse(result.success)
            self.assertEqual(list(outside.iterdir()), [])
            if os.name == "nt":
                (resources / "sales").rmdir()
            else:
                (resources / "sales").unlink()
            other_report = resources / "other_report"
            other_report.mkdir()
            directory_link(resources / "sales", other_report)
            with patch.dict(
                os.environ,
                {
                    "REPORT_WORKSPACE_ROOT": str(root / "runtime"),
                    "REPORT_STORAGE_ROOT": str(resources),
                },
            ):
                result = dg.materialize(
                    asset_definitions(loaded),
                    partition_key="2026-10-01",
                    raise_on_error=False,
                )
            self.assertFalse(result.success)
            self.assertEqual(list(other_report.iterdir()), [])

    def test_direct_ingestion_cannot_replace_its_original_with_an_inspection_export(
        self,
    ):
        from report_workbench.components.excel_table import ExcelTableStep

        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            original = target.inputs_dir / "raw.xlsx"
            shutil.copyfile(SOURCE, original)
            previous = original.read_bytes()
            step = ExcelTableStep(
                source_path=str(original),
                sheet="Sales",
                columns=["sku", "list_price"],
                target_table="inputs.products",
            )
            with self.assertRaisesRegex(ValueError, "different"):
                step.run(target, "raw")
            self.assertEqual(original.read_bytes(), previous)

    def test_originals_cannot_overlap_any_generated_workbook(self):
        for location in ("inputs/2026-10/raw.xlsx", "sources/2026-10/other.xlsx"):
            with self.subTest(location=location), tempfile.TemporaryDirectory() as root:
                root = Path(root)
                storage = root / "published"
                original = storage / location
                original.parent.mkdir(parents=True)
                shutil.copyfile(SOURCE, original)
                previous = original.read_bytes()
                sources = {"pack": {"path": str(original)}}
                if location.startswith("sources"):
                    other_original = root / "different.xlsx"
                    shutil.copyfile(SOURCE, other_original)
                    workbook = load_workbook(other_original)
                    workbook["Sales"]["G6"] = 250
                    workbook.save(other_original)
                    workbook.close()
                    sources["other"] = {"path": str(other_original)}
                loaded = load_report(
                    root / "configuration",
                    report_id="sales",
                    storage_path=str(storage),
                    sources=sources,
                    steps={
                        "raw": source_step(
                            source_path=None,
                            source="pack",
                            columns=["sku", "list_price"],
                        )
                    },
                )
                with patch.dict(
                    os.environ, {"REPORT_WORKSPACE_ROOT": str(root / "runtime")}
                ):
                    result = dg.materialize(
                        asset_definitions(loaded),
                        partition_key="2026-10-01",
                        raise_on_error=False,
                    )
                self.assertFalse(result.success)
                self.assertEqual(original.read_bytes(), previous)

    def test_names_cannot_collide_when_the_configuration_runs_on_windows(self):
        from dagster.components.core.component_tree import ComponentTreeException

        cases = (
            (
                {"Pack": {"path": "one.xlsx"}, "pack": {"path": "two.xlsx"}},
                {"raw": source_step()},
            ),
            ({"RAW_SOURCE": {"path": "one.xlsx"}}, {"raw": source_step()}),
            (
                {},
                {"raw": source_step(), "RAW": source_step(target_table="inputs.other")},
            ),
        )
        for sources, steps in cases:
            with (
                self.subTest(sources=sources, steps=steps),
                tempfile.TemporaryDirectory() as root,
                self.assertRaises(ComponentTreeException),
            ):
                load_report(root, report_id="sales", sources=sources, steps=steps)

    def test_repeated_source_names_and_direct_snapshot_collisions_are_rejected(self):
        from dagster.components.core.component_tree import ComponentTreeException

        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            (root / "defs.yaml").write_text(
                "type: report_workbench.components.report.ReportComponent\n"
                "attributes:\n"
                "  report_id: sales\n"
                "  sources:\n"
                "    pack: {path: first.xlsx}\n"
                "    pack: {path: second.xlsx}\n"
                "  steps:\n"
                "    raw:\n"
                "      type: excel_table\n"
                "      source: pack\n"
                "      sheet: Sales\n"
                "      columns: [sku]\n"
                "      target_table: inputs.products\n"
            )
            with chdir(root), self.assertRaises(ComponentTreeException) as failure:
                dg.ComponentTree.for_test().build_defs_at_path(root)
            self.assertIn("Duplicate source name", str(failure.exception.__cause__))
            with self.assertRaises(ComponentTreeException) as failure:
                load_report(
                    root,
                    report_id="sales",
                    sources={"raw_source": {"path": "other.xlsx"}},
                    steps={"raw": source_step()},
                )
            self.assertIn("snapshot name conflicts", str(failure.exception.__cause__))

    def test_custom_named_source_does_not_conflict_with_direct_snapshot_by_asset_name(
        self,
    ):
        with tempfile.TemporaryDirectory() as root:
            loaded = load_report(
                root,
                report_id="sales",
                sources={
                    "raw_source": {
                        "path": "other.xlsx",
                        "filename_mode": "custom",
                        "output_filename": "Other Copy.xlsx",
                    }
                },
                steps={"raw": source_step()},
            )
            self.assertEqual(
                loaded.resolve_asset_graph().get_all_asset_keys(),
                {
                    dg.AssetKey(["sales", "sources", "raw_source"]),
                    dg.AssetKey(["sales", "raw"]),
                },
            )

    def test_table_steps_share_one_snapshot_and_reuse_it_after_original_is_removed(
        self,
    ):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            configuration = root / "configuration"
            configuration.mkdir()
            original = configuration / "original.xlsx"
            shutil.copyfile(SOURCE, original)
            storage = root / "published" / "sales"
            loaded = load_report(
                configuration,
                report_id="sales",
                storage_path=str(storage),
                sources={"pack": {"path": "original.xlsx"}},
                steps={
                    "raw": source_step(source_path=None, source="pack"),
                    "products": source_step(
                        source_path=None,
                        source="pack",
                        columns=["sku", "product_name", "list_price"],
                        target_table="inputs.products",
                    ),
                },
            )
            fetch_key = dg.AssetKey(["sales", "sources", "pack"])
            raw_key = dg.AssetKey(["sales", "raw"])
            products_key = dg.AssetKey(["sales", "products"])
            graph = loaded.resolve_asset_graph()
            self.assertEqual(
                graph.get_all_asset_keys(), {fetch_key, raw_key, products_key}
            )
            self.assertEqual(graph.get(raw_key).parent_keys, {fetch_key})
            self.assertEqual(graph.get(products_key).parent_keys, {fetch_key})
            assets = asset_definitions(loaded)
            with patch.dict(
                os.environ, {"REPORT_WORKSPACE_ROOT": str(root / "runtime")}
            ):
                fetched = dg.materialize(
                    assets, selection=[fetch_key], partition_key="2026-10-01"
                )
                self.assertTrue(fetched.success)
                snapshot = storage / "sources/2026-10/pack.xlsx"
                self.assertEqual(snapshot.read_bytes(), original.read_bytes())
                workbook = load_workbook(original)
                workbook["Sales"]["G6"] = 999
                workbook.save(original)
                workbook.close()
                original.unlink()
                extracted = dg.materialize(
                    assets,
                    selection=[raw_key, products_key],
                    partition_key="2026-10-01",
                )
                self.assertTrue(extracted.success)
                self.assertEqual(len(extracted.get_asset_materialization_events()), 2)
                self.assertEqual(
                    list((storage / "sources/2026-10").iterdir()), [snapshot]
                )
                with duckdb.connect(
                    str(root / "runtime/sales/2026-10/data.duckdb"), read_only=True
                ) as connection:
                    self.assertEqual(
                        connection.execute(
                            "SELECT unit_price FROM inputs.sales WHERE transaction_id = 'SALE-001'"
                        ).fetchone(),
                        (100,),
                    )
                    self.assertEqual(
                        connection.execute(
                            "SELECT COUNT(*) FROM inputs.products"
                        ).fetchone(),
                        (3,),
                    )
                self.assertTrue((storage / "inputs/2026-10/raw.xlsx").is_file())
                self.assertTrue((storage / "inputs/2026-10/products.xlsx").is_file())

    def test_default_local_storage_is_resolved_at_execution_time(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            loaded = load_report(
                root / "configuration",
                report_id="sales",
                storage_path=None,
                sources={"pack": {"path": str(SOURCE)}},
                steps={"raw": source_step(source_path=None, source="pack")},
            )
            with patch.dict(
                os.environ,
                {
                    "REPORT_WORKSPACE_ROOT": str(root / "runtime"),
                    "REPORT_STORAGE_ROOT": str(root / "resources"),
                },
            ):
                result = dg.materialize(
                    asset_definitions(loaded), partition_key="2026-10-01"
                )
            self.assertTrue(result.success)
            self.assertTrue(
                (root / "resources/sales/sources/2026-10/pack.xlsx").is_file()
            )
            self.assertTrue(
                (root / "resources/sales/inputs/2026-10/raw.xlsx").is_file()
            )
            self.assertTrue((root / "runtime/sales/2026-10/data.duckdb").is_file())

    def test_original_filename_is_published_and_reused_by_table_steps(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            configuration = root / "configuration"
            configuration.mkdir()
            original = configuration / "Customer Orders.xlsx"
            shutil.copyfile(SOURCE, original)
            storage = root / "published" / "sales"
            loaded = load_report(
                configuration,
                report_id="sales",
                storage_path=str(storage),
                sources={"pack": {"path": original.name, "filename_mode": "original"}},
                steps={"raw": source_step(source_path=None, source="pack")},
            )
            with patch.dict(
                os.environ, {"REPORT_WORKSPACE_ROOT": str(root / "runtime")}
            ):
                fetched = dg.materialize(
                    asset_definitions(loaded),
                    selection=[dg.AssetKey(["sales", "sources", "pack"])],
                    partition_key="2026-10-01",
                )
                self.assertTrue(fetched.success)
                snapshot = storage / "sources/2026-10/Customer Orders.xlsx"
                self.assertEqual(snapshot.read_bytes(), original.read_bytes())
                original.unlink()
                extracted = dg.materialize(
                    asset_definitions(loaded),
                    selection=[dg.AssetKey(["sales", "raw"])],
                    partition_key="2026-10-01",
                )
                self.assertTrue(extracted.success)
                self.assertTrue((storage / "inputs/2026-10/raw.xlsx").is_file())

    def test_custom_filename_is_published_and_reused_by_table_steps(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            original = root / "Original.xlsx"
            shutil.copyfile(SOURCE, original)
            storage = root / "published" / "sales"
            loaded = load_report(
                root / "configuration",
                report_id="sales",
                storage_path=str(storage),
                sources={
                    "pack": {
                        "path": str(original),
                        "filename_mode": "custom",
                        "output_filename": "Incoming Sales.xlsx",
                    }
                },
                steps={"raw": source_step(source_path=None, source="pack")},
            )
            with patch.dict(
                os.environ, {"REPORT_WORKSPACE_ROOT": str(root / "runtime")}
            ):
                result = dg.materialize(
                    asset_definitions(loaded), partition_key="2026-10-01"
                )
            self.assertTrue(result.success)
            self.assertEqual(
                (storage / "sources/2026-10/Incoming Sales.xlsx").read_bytes(),
                original.read_bytes(),
            )

    def test_duplicate_original_filenames_fail_before_a_source_is_copied(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            for directory, filename in (
                (root / "first", "Orders.xlsx"),
                (root / "second", "orders.XLSX"),
            ):
                directory.mkdir()
                shutil.copyfile(SOURCE, directory / filename)
            storage = root / "published" / "sales"
            loaded = load_report(
                root / "configuration",
                report_id="sales",
                storage_path=str(storage),
                sources={
                    "first": {
                        "path": str(root / "first/Orders.xlsx"),
                        "filename_mode": "original",
                    },
                    "second": {
                        "path": str(root / "second/orders.XLSX"),
                        "filename_mode": "original",
                    },
                },
                steps={"raw": source_step(source_path=None, source="first")},
            )
            with patch.dict(
                os.environ, {"REPORT_WORKSPACE_ROOT": str(root / "runtime")}
            ):
                result = dg.materialize(
                    asset_definitions(loaded),
                    selection=[dg.AssetKey(["sales", "sources", "first"])],
                    partition_key="2026-10-01",
                    raise_on_error=False,
                )
            self.assertFalse(result.success)
            self.assertFalse((storage / "sources/2026-10/Orders.xlsx").exists())

    def test_explicit_refresh_replaces_snapshot_without_modifying_original(self):
        from report_workbench.report_sources import ReportSource

        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            original = Path(root) / "original.xlsx"
            shutil.copyfile(SOURCE, original)
            source = ReportSource(path=str(original))
            source.fetch(target, "pack")
            workbook = load_workbook(original)
            workbook["Sales"]["G6"] = 250
            workbook.save(original)
            workbook.close()
            expected = original.read_bytes()
            metadata = source.fetch(target, "pack")
            self.assertEqual(target.source_path("pack").read_bytes(), expected)
            self.assertEqual(original.read_bytes(), expected)
            self.assertEqual(metadata["source_path"], str(target.source_path("pack")))

    def test_failed_copy_and_missing_original_preserve_the_last_snapshot(self):
        from report_workbench.report_sources import ReportSource

        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            original = Path(root) / "original.xlsx"
            shutil.copyfile(SOURCE, original)
            source = ReportSource(path=str(original))
            source.fetch(target, "pack")
            previous = target.source_path("pack").read_bytes()

            def fail_copy(source_path, temporary):
                Path(temporary).write_bytes(b"incomplete")
                raise OSError("copy interrupted")

            with (
                patch(
                    "report_workbench.report_sources.shutil.copyfile",
                    side_effect=fail_copy,
                ),
                self.assertRaisesRegex(OSError, "copy interrupted"),
            ):
                source.fetch(target, "pack")
            self.assertEqual(target.source_path("pack").read_bytes(), previous)
            self.assertEqual(
                list(target.sources_dir.iterdir()), [target.source_path("pack")]
            )
            original.unlink()
            with self.assertRaises(FileNotFoundError):
                source.fetch(target, "pack")
            self.assertEqual(target.source_path("pack").read_bytes(), previous)

    def test_original_cannot_be_the_snapshot_destination(self):
        from report_workbench.report_sources import ReportSource

        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            destination = target.source_path("pack")
            shutil.copyfile(SOURCE, destination)
            previous = destination.read_bytes()
            with self.assertRaisesRegex(ValueError, "different"):
                ReportSource(path=str(destination)).fetch(target, "pack")
            self.assertEqual(destination.read_bytes(), previous)

    def test_missing_named_snapshot_fails_before_extraction(self):
        from report_workbench.components.excel_table import ExcelTableStep

        with tempfile.TemporaryDirectory() as root:
            target = workspace(root)
            step = ExcelTableStep(
                source="pack",
                sheet="Sales",
                columns=["sku"],
                target_table="inputs.products",
            )
            with self.assertRaisesRegex(FileNotFoundError, "Fetch source.*pack"):
                step.run(target, "products")

    def test_unknown_sources_and_invalid_source_selectors_fail_at_load_time(self):
        from dagster.components.core.component_tree import ComponentTreeException

        for fields, message in (
            ({"source_path": None, "source": "missing"}, "Unknown source"),
            ({"source": "pack"}, "exactly one of source"),
            ({"source_path": None}, "exactly one of source"),
        ):
            with self.subTest(fields=fields), tempfile.TemporaryDirectory() as root:
                with self.assertRaises(ComponentTreeException) as failure:
                    load_report(
                        root,
                        report_id="sales",
                        sources={"pack": {"path": "original.xlsx"}},
                        steps={"raw": source_step(**fields)},
                    )
                self.assertIn(message, str(failure.exception.__cause__))
