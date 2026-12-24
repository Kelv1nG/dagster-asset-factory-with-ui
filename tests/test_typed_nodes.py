"""Run real providers and processors through the public Dagster graph."""

import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Literal
from unittest.mock import patch

import dagster as dg
import duckdb
from openpyxl import Workbook, load_workbook

from report_workbench.addons import CONFIG_ENV, HASH_ENV, AddOnStep, load_registry
from report_workbench.output_artifacts import ArtifactStore
from report_workbench.output_layout import OutputPolicy
from report_workbench.publication import checksum
from report_workbench.report_sources import ReportSource, SourceAddOn
from tests.named_provider import NAMED_BOOK
from tests.report_helpers import raw_component, workspace
from tests.test_report_component import load_report
from tests.test_report_sources import asset_definitions
from tests.test_source_addons import EXAMPLES, JSON_SOURCE


class Normalize(AddOnStep):
    type: Literal["normalize"] = "normalize"

    def run(self, workspace, asset_name, base_path):
        book = workspace.inputs["source:book"]
        assert book.path.name == f"book.{book.type}"
        assert book.path.is_file()
        result = Workbook()
        result.active.append(["original"])
        result.active.append([book.type])
        result.save(workspace.staging_path)
        result.close()
        return {"artifact_type": "xlsx"}


class Consume(AddOnStep):
    type: Literal["consume"] = "consume"

    def run(self, workspace, asset_name, base_path):
        (workspace.directory / "consumer-started").touch()
        artifact = workspace.inputs[self.depends_on[0]]
        assert artifact.path.name == "normalized.xlsx"
        book = load_workbook(artifact.path, read_only=True)
        try:
            assert book.active["A2"].value in {"xls", "xlsx"}
        finally:
            book.close()
        return {}


class Parse(AddOnStep):
    type: Literal["parse"] = "parse"

    def run(self, workspace, asset_name, base_path):
        artifact = workspace.inputs["source:feed"]
        assert artifact.type == "json"
        value = json.loads(artifact.path.read_text())
        workspace.staging_path.write_text(json.dumps(value["payload"]))
        return {"artifact_type": "json"}


class TypedNodesTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="wb-types-"))
        )
        self.runtime = self.root / "workspaces/typed/2026-10"
        self.policy = OutputPolicy(self.root / "output")
        self.store = ArtifactStore(self.root)
        packages = [str(EXAMPLES / name) for name in ("json_source", "workbook_source")]
        self.enterContext(patch.object(sys, "path", packages + sys.path))
        manifest = json.loads((EXAMPLES / "addons.json").read_text())
        manifest["addons"].append(NAMED_BOOK)
        for cls, inputs, outputs in [
            (Normalize, ["xls", "xlsx"], ["xlsx"]),
            (Consume, ["xlsx"], []),
            (Parse, ["json"], ["json"]),
        ]:
            manifest["addons"].append(
                {
                    "id": cls.__name__.lower(),
                    "label": cls.__name__,
                    "backend": f"{__name__}:{cls.__name__}",
                    "input_types": inputs,
                    "output_types": outputs,
                }
            )
        config = self.root / "addons.json"
        config.write_text(json.dumps(manifest))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    CONFIG_ENV: str(config),
                    HASH_ENV: "",
                    "REPORT_WORKSPACE_ROOT": str(self.root / "workspaces"),
                    "REPORT_OUTPUT_POLICY": json.dumps(self.policy.as_dict()),
                    "REPORT_SANDBOX_ROOT": str(self.root),
                    "REPORT_LOCATION": "local",
                },
            )
        )

    def graph(self, key, **steps):
        return asset_definitions(
            load_report(
                self.root / "config",
                report_id="typed",
                storage_path=None,
                sources={
                    "book": {"addon": {"id": "period_book", "settings": {"key": key}}},
                    "feed": JSON_SOURCE,
                },
                steps=steps,
            )
        )

    def materialize(self, assets, launch):
        return dg.materialize(
            assets, partition_key="2026-10-01", tags={"analyst_launch": launch}
        )

    def named_graph(self, key, name="book", **steps):
        return asset_definitions(
            load_report(
                self.root / "config",
                report_id="typed",
                storage_path=None,
                sources={
                    name: {
                        "addon": {"id": "named_book", "settings": {"object_ref": key}}
                    }
                },
                steps=steps,
            )
        )

    def test_hypothetical_addon_name_does_not_reserve_a_snapshot(self):
        def run(key):
            assets = self.named_graph(
                key,
                name="raw_source",
                raw={
                    "type": "excel_table",
                    "source_path": "original.xls",
                    "sheet": "Sales",
                    "columns": ["region"],
                    "target_table": "inputs.sales",
                },
            )
            return dg.materialize(
                assets,
                selection=[dg.AssetKey(["typed", "sources", "raw_source"])],
                partition_key="2026-10-01",
                tags={"analyst_launch": "snapshot"},
            )

        self.assertTrue(run("orders.xls").success)
        with self.assertRaisesRegex(dg.Failure, "raw_source.xls.*conflict"):
            run("raw_source.xls")
        self.assertFalse(
            self.policy.file_path(
                "typed", "2026-10", "sources", "raw_source.xls"
            ).exists()
        )

    def test_source_collision_preserves_first_owner(self):
        self.materialize(
            self.named_graph("Sales_{{ reporting_period.calendar_end:MM }}.xlsx"),
            "first",
        )
        (item,) = self.store.entries()
        path = self.store.download(item["id"])
        self.assertEqual(path.name, "Sales_10.xlsx")
        for key in (
            "sales_10.xlsx",
            "Sales_{{ reporting_period.calendar_start:MM }}.xlsx",
        ):
            with self.assertRaisesRegex(dg.Failure, "conflict.*source:book"):
                self.materialize(self.named_graph(key, name="other"), "conflict")
            self.assertEqual(self.store.download(item["id"]), path)
        unowned = path.with_name("private.xlsx")
        unowned.write_bytes(b"private")
        with self.assertRaisesRegex(dg.Failure, "unowned"):
            self.materialize(self.named_graph(unowned.name), "unowned")
        self.assertEqual(unowned.read_bytes(), b"private")
        self.assertEqual(self.store.entries(), [item])

    def test_local_source_ownership_survives_switch_back(self):
        registry = load_registry()
        target = workspace(self.root)

        def publish(key, name="book", ws=target):
            result = SourceAddOn(id="named_book", settings={"object_ref": key}).fetch(
                ws, name, registry
            )
            return Path(str(result["source_path"]))

        a = publish("A.xls")
        publish("B.xlsx")
        self.assertEqual(publish("A.xls"), a)
        with self.assertRaisesRegex(ValueError, "conflict"):
            publish("a.xls", "other")
        (self.root / "B.xlsx").write_bytes(b"new snapshot")
        with self.assertRaisesRegex(ValueError, "conflict"):
            ReportSource(
                path=str(self.root / "B.xlsx"), filename_mode="original"
            ).fetch(target, "other")
        other = replace(target, variant="north")
        other.create()
        self.assertNotEqual(publish("A.xls", "other", other), a)

    def test_registration_failure_restores_file_and_record(self):
        self.materialize(self.named_graph("A.xls"), "first")
        (initial,) = self.store.entries()
        path = self.store.download(initial["id"])
        before = path.read_bytes()
        for target in (
            "report_workbench.report_sources.write_file_record",
            "report_workbench.output_artifacts.ArtifactStore._register",
        ):
            with (
                patch(target, side_effect=OSError("record failure")),
                self.assertRaisesRegex(dg.Failure, "record failure"),
            ):
                self.materialize(self.named_graph("A.xls"), "next")
            self.assertEqual(self.store.download(initial["id"]).read_bytes(), before)
            self.assertFalse(self.store.type_record("next", "sources", "book").exists())
            self.assertEqual(self.store.entries(), [initial])

    def test_dynamic_excel_import_and_partial_rerun(self):
        for managed in (True, False):
            if not managed:
                del os.environ["REPORT_OUTPUT_POLICY"]
                os.environ["REPORT_STORAGE_ROOT"] = str(self.root / "storage")
            for key in (
                "incoming/some_file.xls",
                "incoming/August sales.xlsx",
                "incoming/some_file.xls",
            ):
                with self.subTest(managed=managed, key=key):
                    assets = self.named_graph(
                        key,
                        raw={
                            "type": "excel_table",
                            "source": "book",
                            "sheet": "Sales",
                            "columns": ["region", "period"],
                            "target_table": "inputs.sales",
                        },
                    )
                    self.assertTrue(
                        self.materialize(
                            assets, f"fetch-{len(self.store.entries())}"
                        ).success
                    )
                    with patch(
                        "tests.named_provider.source_file_result",
                        side_effect=AssertionError("refetched"),
                    ):
                        self.assertTrue(
                            dg.materialize(
                                assets,
                                selection=[dg.AssetKey(["typed", "raw"])],
                                partition_key="2026-10-01",
                                tags={
                                    "analyst_launch": f"import-{len(self.store.entries())}"
                                },
                            ).success
                        )
                    with duckdb.connect(
                        str(self.runtime / "data.duckdb"), read_only=True
                    ) as db:
                        self.assertEqual(
                            db.execute("select * from inputs.sales").fetchall(),
                            [("North", "2026-10")],
                        )
            with self.assertRaisesRegex(dg.Failure, "produced.*xls.*accepts.*xlsx"):
                dg.materialize(
                    self.named_graph(
                        "incoming/some_file.xls",
                        consumer={"type": "consume", "depends_on": ["source:book"]},
                    ),
                    selection=[dg.AssetKey(["typed", "consumer"])],
                    partition_key="2026-10-01",
                    tags={"analyst_launch": "consumer"},
                )

    def test_single_registration_switches_formats_and_imports_equivalent_rows(self):
        registry = load_registry()
        for kind in ("xlsx", "xls"):
            with self.subTest(kind=kind):
                assets = self.graph(
                    f"sales.{kind}",
                    raw={
                        "type": "excel_table",
                        "sheet": "Sales",
                        "source": "book",
                        "columns": ["region", "period"],
                        "target_table": "inputs.sales",
                    },
                    normalized={"type": "normalize", "depends_on": ["source:book"]},
                    consumer={"type": "consume", "depends_on": ["normalized"]},
                    reimport={
                        "type": "excel_table",
                        "sheet": "Sheet",
                        "depends_on": ["normalized"],
                        "columns": ["original"],
                        "target_table": "inputs.original",
                    },
                    parsed={"type": "parse", "depends_on": ["source:feed"]},
                )
                self.assertIs(load_registry(), registry)
                self.assertTrue(self.materialize(assets, kind).success)
                outputs = {
                    item["asset_id"]: Path(item["path"])
                    for item in self.store.outputs("typed", "2026-10", run_id=kind)
                }
                path = outputs["source:book"]
                self.assertEqual(path.name, f"book.{kind}")
                self.assertTrue(
                    path.read_bytes().startswith(
                        bytes.fromhex("D0CF11E0A1B11AE1") if kind == "xls" else b"PK"
                    )
                )
                self.assertEqual(json.loads(outputs["parsed"].read_text()), [42])
                with duckdb.connect(
                    str(self.runtime / "data.duckdb"), read_only=True
                ) as db:
                    self.assertEqual(
                        db.execute("select * from inputs.sales").fetchall(),
                        [("North", "2026-10")],
                    )
                    self.assertEqual(
                        db.execute("select * from inputs.original").fetchall(),
                        [(kind,)],
                    )

    def test_native_reads_recorded_basename(self):
        del os.environ["REPORT_OUTPUT_POLICY"]
        assets = self.graph(
            "sales.xlsx",
            raw={
                "type": "excel_table",
                "sheet": "Sales",
                "source": "book",
                "columns": ["region", "period"],
                "target_table": "inputs.sales",
            },
        )
        os.environ["REPORT_STORAGE_ROOT"] = str(self.root / "storage")
        target = replace(
            workspace(self.root, report_name="typed"),
            storage_path=self.root / "storage/typed",
        )
        target.create()
        named = target.source_path("book", "August sales.xlsx")
        entry = load_registry().get("period_book")
        assert entry and entry.provider
        entry.provider(
            settings={"key": "sales.xlsx", "region": "Named"},
            period=target.period,
            variant=None,
            staging_path=named,
        )
        target.source_path("book").write_bytes(b"decoy")
        record = self.runtime / "artifacts/sources/book"
        record.parent.mkdir(parents=True)
        record.write_text(
            json.dumps(
                {
                    "artifact_type": "xlsx",
                    "filename": named.name,
                    "sha256": checksum(named),
                }
            )
        )

        def run():
            return dg.materialize(
                assets,
                selection=[dg.AssetKey(["typed", "raw"])],
                partition_key="2026-10-01",
            )

        self.assertTrue(run().success)
        named.write_bytes(b"modified")
        with self.assertRaisesRegex(dg.Failure, "changed|corrupt"):
            run()
        named.unlink()
        with self.assertRaisesRegex(dg.Failure, "August sales"):
            run()

    def test_native_rerun_and_direct_path_use_legacy_workbook(self):
        del os.environ["REPORT_OUTPUT_POLICY"]
        os.environ["REPORT_STORAGE_ROOT"] = str(self.root / "storage")
        assets = self.graph(
            "sales.xls",
            raw={
                "type": "excel_table",
                "sheet": "Sales",
                "source": "book",
                "columns": ["region", "period"],
                "target_table": "inputs.sales",
            },
        )
        self.materialize(assets, "initial")
        self.assertTrue(
            dg.materialize(
                assets,
                selection=[dg.AssetKey(["typed", "raw"])],
                partition_key="2026-10-01",
            ).success
        )
        original = self.root / "storage/typed/sources/2026-10/book.xls"
        target = workspace(self.root)
        source = ReportSource(path=str(original))
        self.assertEqual(source.fetch(target, "local")["artifact_type"], "xls")
        self.assertTrue(target.source_path("local", "local.xls").is_file())
        step = raw_component(
            source_path=str(original), columns=["region", "period"], column_types={}
        )
        metadata = step.run(target, "direct")
        self.assertEqual(metadata["row_count"], 1)
        self.assertEqual(Path(str(metadata["source_path"])).name, "direct_source.xls")

    def test_recovery_only_registers_the_type_published_by_that_run(self):
        assets = self.graph(
            "sales.xls", parsed={"type": "parse", "depends_on": ["source:feed"]}
        )
        self.materialize(assets, "recover")
        unrelated = self.policy.file_path("typed", "2026-10", "sources", "book.xlsx")
        unrelated.write_bytes(b"old")
        journal = {
            "id": "recover",
            "report_id": "typed",
            "month": "2026-10",
            "report_location": "local",
            "output_policy": self.policy.as_dict(),
            "end_time": 1,
            "configuration": {
                "sources": {"book": {"addon": {"id": "period_book"}}},
                "steps": {"parsed": {"type": "parse"}},
            },
            "nodes": {"source:book": "SUCCESS", "parsed": "SUCCESS"},
        }
        for item in self.store.entries():
            (self.store.folder / (item["id"] + ".json")).unlink()
        self.store.reconcile(journal)
        self.assertEqual(
            {item["name"] for item in self.store.entries()}, {"book.xls", "parsed.json"}
        )

    def test_mismatch_stops_before_processor_even_with_a_previous_xlsx(self):
        self.materialize(self.graph("sales.xlsx"), "previous")
        assets = self.graph(
            "sales.xls", consumer={"type": "consume", "depends_on": ["source:book"]}
        )
        with self.assertRaisesRegex(
            dg.Failure, r"source:book.*produced.*xls.*consumer.*accepts.*xlsx"
        ):
            self.materialize(assets, "current")
        self.assertFalse((self.runtime / "consumer-started").exists())

    def test_json_cannot_connect_to_workbook_processors(self):
        for upstream in ("source:feed", "parsed"):
            with self.subTest(upstream=upstream), self.assertRaises(Exception) as error:
                self.graph(
                    "sales.xls",
                    parsed={"type": "parse", "depends_on": ["source:feed"]},
                    normalized={"type": "normalize", "depends_on": [upstream]},
                )
            self.assertRegex(str(error.exception.__cause__), "json.*xls, xlsx")

    def test_unknown_return_type_cannot_replace_a_published_file(self):
        target = workspace(self.root)
        source = SourceAddOn(id="period_book")
        entry = load_registry().get("period_book")
        assert entry is not None
        metadata = source.fetch(target, "book", load_registry())
        path = Path(str(metadata["source_path"]))
        before = path.read_bytes()
        for invalid in ("json", "../xls", None):
            with self.subTest(invalid=invalid):

                def bad_provider(*, staging_path, value=invalid, **kwargs):
                    staging_path.write_bytes(b"invalid")
                    return value

                registry = replace(
                    load_registry(), entries=(replace(entry, provider=bad_provider),)
                )
                with self.assertRaisesRegex(ValueError, "period_book.*expected.*xls"):
                    source.fetch(target, "book", registry)
                self.assertEqual(path.read_bytes(), before)
