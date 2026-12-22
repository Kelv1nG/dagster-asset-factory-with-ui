"""The API input is a real root asset, reusable by SQL and Excel."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dagster as dg
from dagster.components.core.component_tree import ComponentTreeException
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from report_workbench.api.app import create_app
from report_workbench.api_auth import trusted_origins
from report_workbench.dagster_backend.freshness import node_revisions
from tests.report_helpers import BUNDLE, SeededWorkspace
from tests.test_api_client import URL, response
from tests.test_report_component import load_report, source_step

STEP = {
    "type": "api_table",
    "url": URL,
    "params": {"month": "{{ reporting_period.calendar_start:YYYY-MM }}"},
    "target_table": "inputs.orders",
}


class ApiExecutionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ,
                LOCALAPPDATA=str(self.root),
                REPORT_WORKSPACE_ROOT=str(self.root / "workspaces"),
            )
        )
        self.auth = self.root / "ReportWorkbench/authenticator.py"

    def approve(self):
        workspace = SeededWorkspace(self.root / "sandbox")
        self.addCleanup(workspace.close)
        with TestClient(create_app(workspace), base_url="http://localhost") as client:
            self.assertEqual(trusted_origins(), [])
            route = "/api/trusted-origins"
            data = {"origin": "https://sales.example.com"}
            self.assertEqual(
                client.post(
                    route, json=data, headers={"origin": "https://invalid.test"}
                ).status_code,
                400,
            )
            self.assertEqual(client.post(route, json=data).status_code, 403)
            client.headers["origin"] = "http://localhost"
            self.assertEqual(client.post(route, json={"origin": URL}).status_code, 400)
            result = client.post(route, json=data)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(
                client.get("/api/workspace").json()["trusted_api_origins"],
                [data["origin"]],
            )

    def test_api_table_fans_out(self):
        self.approve()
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
                steps={
                    "orders": STEP,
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
                selection=[dg.AssetKey(["sales", "report"])],
            )
            self.assertEqual(send.call_count, 1)
        for file, cell, expected in (
            ("inputs/2026-10/orders.xlsx", "B2", "[1,2]"),
            ("processed/2026-10/summary.xlsx", "A2", 1),
            ("reports/2026-10/report.xlsx", "A1", "A1"),
        ):
            book = load_workbook(self.root / "storage" / file)
            self.assertEqual(book.active[cell].value, expected)
            book.close()

    def test_invalid_settings(self):
        for override in (
            {"auth": "inline"},
            {"authenticator": None},
            {"headers": {}},
            {"depends_on": ["source:book"]},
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
                    steps={
                        "raw": source_step(target_table="inputs.sales"),
                        "orders": {**STEP, **override},
                    },
                )

    def test_missing_authenticator_is_scoped(self):
        self.approve()
        loaded = load_report(self.root, report_id="sales", steps={"orders": STEP})
        assets = [a for a in loaded.assets or [] if isinstance(a, dg.AssetsDefinition)]
        for code in (None, "raise RuntimeError('sentinel-secret')"):
            if code:
                self.auth.write_text(code)
            with patch("requests.adapters.HTTPAdapter.send") as send:
                result = dg.materialize(
                    assets, partition_key="2026-10-01", raise_on_error=False
                )
                self.assertFalse(result.success)
                failure = result.failure_data_for_node("sales__orders")
                assert failure is not None
                error = str(failure.error)
                self.assertIn("authentication is unavailable", error)
                self.assertNotIn("sentinel-secret", error)
                send.assert_not_called()

    def test_api_revision_changes(self):
        step = {**STEP, "fields": {"id": "VARCHAR", "items": "JSON"}}
        report = {"configuration": {"steps": {"orders": step}}, "path": str(self.root)}

        def revision(digest):
            return node_revisions(report, None, api_authenticator_digest=digest)[
                "orders"
            ]

        before = revision("first")
        self.assertNotEqual(before, revision("other"))
        step["fields"] = {"items": "JSON", "id": "VARCHAR"}
        self.assertNotEqual(before, revision("first"))
        swapped = revision("first")
        step["url"] = URL + "/recent"
        self.assertNotEqual(swapped, revision("first"))
