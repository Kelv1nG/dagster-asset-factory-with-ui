"""Exercise a shared API source, independent JSON extractions, SQL and Excel."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dagster as dg
from dagster.components.core.component_tree import ComponentTreeException
from openpyxl import Workbook, load_workbook

from report_workbench.dagster_backend.freshness import node_revisions
from report_workbench.ingestion.http.authentication import authenticator_digest
from report_workbench.outputs.layout import OutputPolicy
from tests.report_helpers import BUNDLE
from tests.support.definitions import asset_definitions, load_report, source_step
from tests.support.http_source import URL, response

SOURCES = {
    "feed": {
        "api": {
            "url": URL,
            "params": {"month": "{{ reporting_period.calendar_start:YYYY-MM }}"},
        }
    }
}
STEP = {
    "type": "json_table",
    "depends_on": ["source:feed"],
    "target_table": "inputs.orders",
}


class ApiExecutionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ,
                REPORT_WORKSPACE_ROOT=str(self.root / "workspaces"),
            )
        )
        self.auth = self.root / "checkout/api_authenticator.py"
        self.auth.parent.mkdir()
        self.enterContext(
            patch(
                "report_workbench.ingestion.http.authentication.private_directory",
                return_value=self.auth.parent,
            )
        )

    def test_api_table_fans_out(self):
        self.auth.write_text("AUTH = ('test', 'test')")
        book = Workbook()
        book.active["A1"] = "{% for row in inputs.orders %}{{ row.id }}{% endfor %}"
        book.save(self.root / "template.xlsx")
        book.close()
        shutil.copytree(BUNDLE / "dbt", self.root / "dbt")
        (self.root / "dbt/models/summary.sql").write_text(
            "select count(*) as total from inputs.orders"
        )
        with patch(
            "requests.adapters.HTTPAdapter.send",
            return_value=response(b'{"data":[{"id":"A1","items":[1,2]}]}'),
        ) as send:
            loaded = load_report(
                self.root,
                report_id="sales",
                sources=SOURCES,
                steps={
                    "orders": STEP,
                    "detail": {
                        **STEP,
                        "target_table": "inputs.detail",
                        "expand": ["items"],
                        "fields": {
                            "id": "VARCHAR",
                            "item": {"path": ["items"], "type": "INTEGER"},
                        },
                    },
                    "ids": {
                        **STEP,
                        "target_table": "inputs.ids",
                        "fields": {"id": "VARCHAR"},
                    },
                    "summary": {
                        "type": "dbt_table",
                        "dbt_model": "summary",
                        "depends_on": ["orders"],
                    },
                    "report": {
                        "type": "excel_report",
                        "template_path": "template.xlsx",
                        "output_filename": "report.xlsx",
                        "depends_on": ["orders"],
                    },
                },
            )
            send.assert_not_called()
            assets = [
                a for a in loaded.assets or [] if isinstance(a, dg.AssetsDefinition)
            ]
            result = dg.materialize(assets, partition_key="2026-10-01")
            self.assertTrue(result.success)
            meta = result.asset_materializations_for_node("sales__orders")[0].metadata
            self.assertEqual(meta["row_count"].value, 1)
            self.assertTrue(meta["output_version"].value)
            self.assertEqual(meta["artifact_type"].value, "duckdb")
            self.assertEqual(send.call_args.args[0].url, URL + "?month=2026-10")
            dg.materialize(
                assets,
                partition_key="2026-10-01",
                selection=[
                    dg.AssetKey(["sales", "detail"]),
                    dg.AssetKey(["sales", "report"]),
                ],
            )
            self.assertEqual(send.call_count, 1)
        for file, cell, expected in (
            ("inputs/2026-10/detail.xlsx", "B3", 2),
            ("inputs/2026-10/ids.xlsx", "A2", "A1"),
            ("inputs/2026-10/orders.xlsx", "B2", "[1,2]"),
            ("processed/2026-10/summary.xlsx", "A2", 1),
            ("reports/2026-10/report.xlsx", "A1", "A1"),
        ):
            book = load_workbook(self.root / "storage" / file)
            self.assertEqual(book.active[cell].value, expected)
            book.close()

    def test_workbench_source_checks_authenticator_against_launch_journal(self):
        self.auth.write_text("AUTH = ('test', 'local')")
        journal = self.root / "runs/launch.json"
        journal.parent.mkdir()
        journal.write_text(
            json.dumps({"api_authenticator_digest": authenticator_digest()})
        )
        self.enterContext(
            patch.dict(
                os.environ,
                REPORT_OUTPUT_POLICY=json.dumps(
                    OutputPolicy(self.root / "output").as_dict()
                ),
                REPORT_SANDBOX_ROOT=str(self.root),
                REPORT_LOCATION="local",
            )
        )
        loaded = load_report(
            self.root / "config",
            report_id="sales",
            storage_path=None,
            sources=SOURCES,
            steps={},
        )

        def run_source():
            return dg.materialize(
                asset_definitions(loaded),
                partition_key="2026-10-01",
                tags={"analyst_launch": "launch"},
                raise_on_error=False,
            )

        with patch(
            "requests.adapters.HTTPAdapter.send", return_value=response()
        ) as send:
            self.assertTrue(run_source().success)
            send.assert_called_once()
            self.assertIn("Authorization", send.call_args.args[0].headers)

            self.auth.write_text("AUTH = ('test', 'changed')")
            send.reset_mock()
            failed = run_source()
            self.assertFalse(failed.success)
            failure = failed.failure_data_for_node("sales__sources__feed")
            self.assertIn("API authentication changed", str(failure.error))
            send.assert_not_called()

    def test_source_without_table_preserves_all_branches(self):
        loaded = load_report(self.root, report_id="sales", sources=SOURCES, steps={})
        assets = [a for a in loaded.assets or [] if isinstance(a, dg.AssetsDefinition)]
        body = b'{"orders":[{"id":1}],"customers":[{"id":2}]}'
        with patch(
            "requests.adapters.HTTPAdapter.send", return_value=response(body)
        ) as send:
            self.assertTrue(dg.materialize(assets, partition_key="2026-10-01").success)
            send.assert_called_once()
        self.assertEqual(
            (self.root / "storage/sources/2026-10/feed.json").read_bytes(), body
        )

    def test_api_source_rejects_invalid_settings(self):
        for invalid in (
            {"auth": "inline"},
            {"authenticator": None},
            {"headers": {}},
            {"url": "http://bad.test"},
            {"params": {"": "value"}},
            {"records_path": "data.items"},
        ):
            with (
                self.subTest(invalid=invalid),
                self.assertRaises(ComponentTreeException),
            ):
                load_report(
                    self.root,
                    report_id="sales",
                    sources={"feed": {"api": {"url": URL, **invalid}}},
                    steps={"orders": STEP},
                )

    def test_invalid_settings(self):
        for override in (
            {"auth": "inline"},
            {"authenticator": None},
            {"headers": {}},
            {"depends_on": ["source:book"]},
            {"depends_on": []},
            {"depends_on": ["source:feed", "source:feed"]},
            {"depends_on": ["raw"]},
            {"expand": ["items"]},
            {"row_limit": 100001},
            {"url": "http://bad.test"},
            {"target_table": "inputs.sales"},
        ):
            with (
                self.subTest(override=override),
                self.assertRaises(ComponentTreeException),
            ):
                load_report(
                    self.root,
                    report_id="sales",
                    sources=SOURCES,
                    steps={
                        "raw": source_step(target_table="inputs.sales"),
                        "orders": {**STEP, **override},
                    },
                )

    def test_public_import_skips_saved_credentials(self):
        loaded = load_report(
            self.root, report_id="sales", sources=SOURCES, steps={"orders": STEP}
        )
        assets = [a for a in loaded.assets or [] if isinstance(a, dg.AssetsDefinition)]
        with (
            patch(
                "requests.sessions.get_netrc_auth", return_value=("local", "secret")
            ) as netrc,
            patch(
                "requests.adapters.HTTPAdapter.send", return_value=response()
            ) as send,
        ):
            result = dg.materialize(assets, partition_key="2026-10-01")
            self.assertTrue(result.success)
            send.assert_called_once()
            netrc.assert_not_called()
            self.assertNotIn("Authorization", send.call_args.args[0].headers)
        book = load_workbook(self.root / "storage/inputs/2026-10/orders.xlsx")
        self.assertEqual(list(book.active.values), [("price",), (3.25,)])
        book.close()

    def test_broken_authenticator_is_scoped(self):
        loaded = load_report(
            self.root, report_id="sales", sources=SOURCES, steps={"orders": STEP}
        )
        assets = [a for a in loaded.assets or [] if isinstance(a, dg.AssetsDefinition)]
        for code in ("AUTH = None", "raise RuntimeError('sentinel-secret')"):
            self.auth.write_text(code)
            with patch("requests.adapters.HTTPAdapter.send") as send:
                result = dg.materialize(
                    assets, partition_key="2026-10-01", raise_on_error=False
                )
                self.assertFalse(result.success)
                failure = result.failure_data_for_node("sales__sources__feed")
                assert failure is not None
                error = str(failure.error)
                self.assertIn("authentication is unavailable", error)
                self.assertNotIn("sentinel-secret", error)
                send.assert_not_called()

    def test_api_revision_changes(self):
        step = {**STEP, "fields": {"id": "VARCHAR", "items": "JSON"}}
        source = {"api": {"url": URL}}
        report = {
            "configuration": {"sources": {"feed": source}, "steps": {"orders": step}},
            "path": str(self.root),
        }

        def revision(digest):
            return node_revisions(report, None, api_authenticator_digest=digest)[
                "source:feed"
            ]

        before = revision("first")
        self.assertNotEqual(before, revision(None))
        self.assertNotEqual(before, revision("other"))
        original = node_revisions(report, None)["orders"]
        step["fields"] = {"items": "JSON", "id": "VARCHAR"}
        self.assertEqual(before, revision("first"))
        self.assertNotEqual(original, node_revisions(report, None)["orders"])
        swapped = revision("first")
        source["api"]["url"] = URL + "/recent"
        self.assertNotEqual(swapped, revision("first"))
