"""Exercise registered steps through the normal Workbench save and run APIs."""

import json
import os
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import duckdb
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from report_workbench.addons import CONFIG_ENV
from report_workbench.api.app import create_app
from report_workbench.components.dbt_table import assert_target_does_not_replace_dbt
from report_workbench.execution.context import ReportWorkspace
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.layout import DEFAULT_TEMPLATE, OutputPolicy
from report_workbench.workspace import Workspace

FIXTURE = """
from typing import Literal
import duckdb
from openpyxl import Workbook
from report_workbench.addons import AddOnStep

class Transform(AddOnStep):
    type: Literal["fixture_copy"] = "fixture_copy"
    target_table: str = "processed.selected_region"
    operation: Literal["copy", "fail"] = "copy"
    source: dict[str, str]
    source_path: dict[str, str]
    template_path: dict[str, str]

    def run(self, workspace, asset_name, base_path):
        if self.operation == "fail":
            raise RuntimeError("Synthetic transform failed before publication")
        assert self.source == {"code": "workplace"}
        assert self.source_path == {"category": "input"}
        assert self.template_path == {"category": "style"}
        with duckdb.connect(str(workspace.database_path)) as connection:
            connection.execute("CREATE SCHEMA IF NOT EXISTS processed")
            connection.execute(
                "CREATE OR REPLACE TABLE processed.selected_region AS "
                "SELECT *, actual_sales - sales_target AS variance "
                "FROM inputs.region_metrics WHERE region = \'North\'"
            )
        workbook = Workbook()
        workbook.active.append([workspace.partition_start.strftime("%Y-%m"), self.operation])
        path = workspace.processed_dir / (asset_name + ".xlsx")
        workbook.save(path)
        workbook.close()
        return {"artifact_type": "duckdb", "preview_path": str(path), "operation": self.operation}
"""


class AddOnExecutionTest(unittest.TestCase):
    def test_existing_legacy_dbt_relation_cannot_be_replaced_by_an_addon(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = ReportWorkspace(
                root,
                "sales",
                datetime(2026, 10, 1, tzinfo=UTC),
                datetime(2026, 11, 1, tzinfo=UTC),
            )
            workspace.create()
            with duckdb.connect(str(workspace.database_path)) as connection:
                connection.execute("CREATE SCHEMA processed")
                connection.execute(
                    "CREATE TABLE processed.result AS SELECT 42 AS value"
                )
            with (
                patch(
                    "report_workbench.components.dbt_table.planned_model_relations",
                    return_value={"legacy": "processed.result"},
                ),
                self.assertRaisesRegex(ValueError, "would replace SQL step 'legacy'"),
            ):
                assert_target_does_not_replace_dbt(
                    workspace,
                    root,
                    {"legacy": ("model", "dbt", None)},
                    "processed.result",
                    destination_label="Add-on",
                )

    def test_workbook_receipt_can_be_recovered_without_importing_the_addon(self):
        with tempfile.TemporaryDirectory() as directory:
            sandbox = Path(directory)
            policy = OutputPolicy(sandbox / "output", DEFAULT_TEMPLATE)
            path = policy.file_path("sales", "2026-10", "processed", "transform.xlsx")
            path.parent.mkdir(parents=True)
            book = Workbook()
            book.save(path)
            book.close()
            artifacts = ArtifactStore(sandbox)
            entry = {
                "id": "fixture-run",
                "report_id": "sales",
                "report_location": "local",
                "month": "2026-10",
                "end_time": datetime(2026, 11, 1, tzinfo=UTC).timestamp(),
                "configuration": {"steps": {"transform": {"type": "removed_addon"}}},
                "nodes": {"transform": "SUCCESS"},
                "addon_workbooks": ["transform"],
                "output_policy": policy.as_dict(),
            }
            artifacts.reconcile(entry)
            artifacts.reconcile(entry)
            (registration,) = artifacts.entries()
            self.assertEqual(registration["asset_id"], "transform")
            self.assertEqual(registration["stage"], "processed")
            self.assertEqual(Path(registration["path"]), path)

    def test_addon_saves_copies_and_runs_then_can_be_opened_and_removed_without_registry(
        self,
    ):
        with tempfile.TemporaryDirectory(prefix="wb-addon-run-") as directory:
            root = Path(directory)
            package = root / "external"
            package.mkdir()
            (package / "wb_fixture_transform.py").write_text(FIXTURE, encoding="utf-8")
            manifest = package / "addons.json"
            manifest.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "addons": [
                            {
                                "id": "fixture_copy",
                                "label": "Fixture copy",
                                "backend": "wb_fixture_transform:Transform",
                                "output": "processed_workbook",
                                "input_types": ["duckdb"],
                                "output_types": ["duckdb"],
                                "settings": [
                                    {
                                        "key": "operation",
                                        "label": "Operation",
                                        "kind": "text",
                                    }
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            def forget_module():
                sys.modules.pop("wb_fixture_transform", None)
                sys.path.remove(str(package))

            sys.path.insert(0, str(package))
            self.addCleanup(forget_module)
            workspace_path = root / "workbench"
            report = "single_row_report"
            with patch.dict(
                os.environ,
                {
                    CONFIG_ENV: str(manifest),
                    "PYTHONPATH": os.pathsep.join(
                        [str(package), os.environ.get("PYTHONPATH", "")]
                    ),
                },
            ):
                workspace = Workspace(workspace_path, seed_examples=True)
                try:
                    with TestClient(create_app(workspace)) as client:
                        self.assertEqual(
                            client.get("/api/workspace").json()["addons"][0]["id"],
                            "fixture_copy",
                        )
                        draft = workspace.report(report)
                        settings = {
                            "type": "fixture_copy",
                            "depends_on": ["raw"],
                            "target_table": "processed.selected_region",
                            "operation": "copy",
                            "source": {"code": "workplace"},
                            "source_path": {"category": "input"},
                            "template_path": {"category": "style"},
                        }
                        draft["configuration"]["steps"]["selected_region"] = dict(
                            settings
                        )
                        draft["sql"].pop("selected_region", None)
                        # Core still applies collision checks to an add-on's declared table.
                        draft["configuration"]["steps"]["selected_region"][
                            "target_table"
                        ] = "inputs.region_metrics"
                        with self.assertRaisesRegex(ValueError, "conflicts"):
                            workspace.save(report, draft)
                        draft["configuration"]["steps"]["selected_region"] = dict(
                            settings
                        )
                        saved = workspace.save(report, draft)
                        self.assertEqual(
                            saved["configuration"]["steps"]["selected_region"], settings
                        )
                        workspace.duplicate("addon_copy", report)
                        self.assertEqual(
                            workspace.report("addon_copy")["configuration"]["steps"][
                                "selected_region"
                            ],
                            settings,
                        )
                        for asset in (None, "selected_region"):
                            body = {
                                "report_id": report,
                                "month": "2026-10",
                                "revision": saved["revision"],
                            }
                            if asset:
                                body["asset_id"] = asset
                            response = client.post("/api/runs", json=body)
                            self.assertEqual(response.status_code, 200, response.text)
                            result = workspace.wait_for_run(response.json()["id"])
                            self.assertEqual(
                                result["status"], "SUCCESS", result.get("console")
                            )
                            if asset:
                                self.assertEqual(
                                    result["nodes"], {"selected_region": "SUCCESS"}
                                )
                        outputs = workspace.outputs(report, "2026-10")
                        self.assertTrue(
                            any(
                                # The fixture returns a collection, so the original
                                # single-row expressions cannot be resolved.
                                file["name"] == "region_snapshot.partial.xlsx"
                                and file["partial"]
                                for file in outputs
                            )
                        )
                        preview = next(
                            file
                            for file in outputs
                            if file.get("asset_id") == "selected_region"
                        )
                        book = load_workbook(preview["path"], read_only=True)
                        try:
                            self.assertEqual(
                                next(book.active.values), ("2026-10", "copy")
                            )
                        finally:
                            book.close()
                        published = Path(preview["path"]).read_bytes()
                        draft = workspace.report(report)
                        draft["configuration"]["steps"]["selected_region"][
                            "operation"
                        ] = "fail"
                        failing = workspace.save(report, draft)
                        launch = workspace.launch(
                            report,
                            "2026-10",
                            revision=failing["revision"],
                            asset_id="selected_region",
                        )
                        self.assertEqual(
                            workspace.wait_for_run(launch["id"])["status"], "FAILURE"
                        )
                        self.assertEqual(Path(preview["path"]).read_bytes(), published)
                        draft = workspace.report(report)
                        draft["configuration"]["steps"]["selected_region"][
                            "operation"
                        ] = "copy"
                        workspace.save(report, draft)
                finally:
                    workspace.close()

            core = Workspace(workspace_path)
            try:
                draft = core.report(report)
                self.assertEqual(
                    draft["configuration"]["steps"]["selected_region"], settings
                )
                core.save(report, draft)
                with self.assertRaisesRegex(ValueError, "fixture_copy.*unavailable"):
                    core.launch(report, "2026-10", asset_id="report")
                raw = core.launch(report, "2026-10", asset_id="raw")
                self.assertEqual(core.wait_for_run(raw["id"])["status"], "SUCCESS")
                plain = core.launch("monthly_sales", "2026-10")
                self.assertEqual(core.wait_for_run(plain["id"])["status"], "SUCCESS")
                draft = core.report(report)
                del draft["configuration"]["steps"]["selected_region"]
                draft["configuration"]["steps"]["report"]["depends_on"] = ["raw"]
                saved = core.save(report, draft)
                self.assertNotIn("selected_region", saved["configuration"]["steps"])
            finally:
                core.close()
