"""Source add-ons through public report, run and download flows."""

import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import yaml
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from report_workbench.addons import CONFIG_ENV, HASH_ENV, load_registry
from report_workbench.api.app import create_app
from report_workbench.output_artifacts import ArtifactStore
from report_workbench.output_layout import OutputPolicy
from report_workbench.report_sources import SourceAddOn
from report_workbench.workspace import Workspace
from tests.report_helpers import workspace as make_workspace

EXAMPLES = Path(__file__).resolve().parents[1] / "examples/source_addons"
REPORT = "single_row_report"
JSON_SOURCE = {
    "addon": {
        "id": "period_json",
        "settings": {"payload": "[42]"},
    }
}
BOOK_SOURCE = {
    "addon": {
        "id": "period_book",
        "settings": {"region": "South"},
    }
}


class SourceAddOnTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="wb-src-")))
        self.root = root / "sandbox"
        packages = [str(EXAMPLES / name) for name in ("json_source", "workbook_source")]
        self.enterContext(patch.object(sys, "path", packages + sys.path))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    CONFIG_ENV: str(EXAMPLES / "addons.json"),
                    HASH_ENV: "",
                    "PYTHONPATH": os.pathsep.join(
                        [*packages, os.environ.get("PYTHONPATH", "")]
                    ),
                },
            )
        )

    def test_source_only_yaml_can_omit_processing_steps(self):
        workspace = Workspace(self.root)
        self.addCleanup(workspace.close)
        folder = self.root / "reports/feed"
        folder.mkdir()
        definition = {
            "type": "report_workbench.components.report.ReportComponent",
            "attributes": {
                "schema_version": "0.1",
                "report_id": "feed",
                "sources": {"data": JSON_SOURCE},
            },
        }
        (folder / "defs.yaml").write_text(yaml.safe_dump(definition), encoding="utf-8")
        self.assertEqual(
            [item["id"] for item in workspace.overview()["reports"]], ["feed"]
        )
        draft = workspace.report("feed")
        self.assertEqual(draft["configuration"]["steps"], {})
        workspace.save("feed", draft)

    def test_unowned_json_is_protected_before_publishing(self):
        target = make_workspace(self.root)
        policy = OutputPolicy(self.root / "output")
        target = replace(target, output_policy=policy, sandbox_path=self.root)
        path = target.source_path("feed", "feed.json")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"other owner's file")
        with self.assertRaisesRegex(ValueError, "unowned"):
            target.create()

    def test_registry_checks_source_contract_and_handles_missing_package(self):
        manifest = self.root.parent / "test-addons.json"
        original = json.loads((EXAMPLES / "addons.json").read_text(encoding="utf-8"))
        source = original["addons"][0]
        os.environ[CONFIG_ENV] = str(manifest)
        for change in (
            {"output_types": []},
            {"output_types": ["json", "json"]},
            {"input_types": ["xlsx"]},
            {"output_types": ["../json"]},
            {"output": "processed_workbook"},
            {"backend": "json:loads"},
        ):
            with (
                self.subTest(change=change),
                self.assertRaisesRegex(ValueError, "period_json"),
            ):
                manifest.write_text(
                    json.dumps({"version": 1, "addons": [{**source, **change}]})
                )
                load_registry()
        source["backend"] = "absent_workplace_package:fetch"
        manifest.write_text(json.dumps(original))
        registry = load_registry()
        self.assertEqual([entry["id"] for entry in registry.public()], ["period_book"])
        config = {"sources": {"feed": JSON_SOURCE, "book": BOOK_SOURCE}, "steps": {}}
        registry.assert_available(config, "source:book")
        with self.assertRaisesRegex(ValueError, "period_json.*unavailable"):
            registry.assert_available(config, "source:feed")

    def test_settings_and_output_are_checked_against_provider_declaration(self):
        registry = load_registry()
        for change in (
            {"settings": {"payload": False}},
            {"settings": {"payload": "  "}},
            {"settings": {"backend": "other:fetch"}},
        ):
            with (
                self.subTest(change=change),
                self.assertRaisesRegex(ValueError, "period_json"),
            ):
                SourceAddOn.model_validate({**JSON_SOURCE["addon"], **change}).bind(
                    registry
                )

    def test_recovery_uses_original_format_without_provider(self):
        del os.environ[CONFIG_ENV]
        policy = OutputPolicy(self.root / "output")
        path = policy.file_path("demo", "2026-10", "sources", "feed.json")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"[]")
        store = ArtifactStore(self.root)
        entry = {
            "id": "run",
            "report_id": "demo",
            "report_location": "local",
            "month": "2026-10",
            "end_time": 1,
            "nodes": {"source:feed": "SUCCESS"},
            "configuration": {
                "sources": {
                    "feed": {"addon": {"id": "period_json", "output_format": "json"}}
                },
                "steps": {},
            },
            "output_policy": policy.as_dict(),
        }
        store.reconcile(entry)
        store.reconcile(entry)
        (receipt,) = store.entries()
        self.assertEqual(store.download(receipt["id"]), path)
        self.assertEqual(
            store.source("demo", "2026-10", "local", "feed", "feed.json"), path
        )

    def test_json_only_report_publishes_and_preserves_previous_download(self):
        workspace = Workspace(self.root, seed_examples=True)
        self.addCleanup(workspace.close)
        client = self.enterContext(TestClient(create_app(workspace)))
        public = client.get("/api/workspace").json()["addons"]
        self.assertEqual(
            [(item["id"], item["kind"], item["output_types"]) for item in public],
            [
                ("period_json", "source", ["json"]),
                ("period_book", "source", ["xls", "xlsx"]),
            ],
        )
        types = client.get("/api/workspace").json()["node_types"]
        self.assertEqual(types["excel_table"]["input_types"], ["xls", "xlsx"])
        self.assertEqual(types["period_book"]["output_types"], ["xls", "xlsx"])
        self.assertNotIn("backend", public[0])
        draft = workspace.report(REPORT)
        draft["configuration"].update(sources={"feed": JSON_SOURCE}, steps={})
        draft["sql"] = {}
        workspace.save(REPORT, draft)
        reopened = workspace.report(REPORT)
        self.assertEqual(reopened["configuration"]["sources"]["feed"], JSON_SOURCE)
        run = workspace.launch(REPORT, "2026-10", asset_id="source:feed")
        result = workspace.wait_for_run(run["id"])
        self.assertEqual(result["status"], "SUCCESS", result.get("console"))
        (file,) = workspace.outputs(REPORT, "2026-10")
        self.assertEqual(
            (file["stage"], file["asset_id"], file["name"]),
            ("sources", "source:feed", "feed.json"),
        )
        response = client.get(file["url"])
        self.assertEqual(response.headers["content-type"], "application/json")
        self.assertEqual(response.json(), {"period": "2026-10", "payload": [42]})
        reopened["configuration"]["sources"]["feed"]["addon"]["settings"]["payload"] = (
            "{"
        )
        workspace.save(REPORT, reopened)
        run = workspace.launch(REPORT, "2026-10")
        self.assertEqual(workspace.wait_for_run(run["id"])["status"], "FAILURE")
        self.assertEqual(client.get(file["url"]).content, response.content)
        self.assertEqual(workspace.outputs(REPORT, "2026-10")[0]["url"], file["url"])

    def test_workflow_checks_format_and_missing_dependency(self):
        workspace = Workspace(self.root, seed_examples=True)
        try:
            draft = workspace.report(REPORT)
            config = draft["configuration"]
            config["sources"] = {"feed": JSON_SOURCE, "metrics": BOOK_SOURCE}
            config["steps"] = {
                "raw": {
                    "type": "excel_table",
                    "source": "feed",
                    "sheet": "Sales",
                    "columns": ["region", "period"],
                    "target_table": "inputs.sales",
                }
            }
            draft["sql"] = {}
            with self.assertRaisesRegex(ValueError, "xlsx"):
                workspace.save(REPORT, draft)
            config["steps"]["raw"]["source"] = "metrics"
            workspace.save(REPORT, draft)
            self.assertEqual(
                workspace.report(REPORT)["configuration"]["sources"], config["sources"]
            )
            run = workspace.launch(REPORT, "2026-10")
            result = workspace.wait_for_run(run["id"])
            self.assertEqual(result["status"], "SUCCESS", result.get("console"))
            files = {
                item["name"]: item for item in workspace.outputs(REPORT, "2026-10")
            }
            self.assertEqual(set(files), {"feed.json", "metrics.xlsx", "raw.xlsx"})
            book = load_workbook(files["raw.xlsx"]["path"], read_only=True)
            try:
                self.assertEqual(list(book.active.values)[1], ("South", "2026-10"))
            finally:
                book.close()
        finally:
            workspace.close()

        del os.environ[CONFIG_ENV]
        core = Workspace(self.root)
        self.addCleanup(core.close)
        reopened = core.report(REPORT)
        self.assertEqual(reopened["configuration"]["sources"]["metrics"], BOOK_SOURCE)
        core.save(REPORT, reopened)
        for asset in ("raw", "source:metrics", None):
            with self.assertRaisesRegex(ValueError, "period_.*unavailable"):
                core.launch(REPORT, "2026-10", asset_id=asset)
        config["steps"]["later"] = {"type": "dbt_table", "depends_on": ["raw"]}
        with self.assertRaisesRegex(ValueError, "period_book.*unavailable"):
            load_registry().assert_available(config, "later")
        config["steps"]["independent"] = {"type": "dbt_table"}
        load_registry().assert_available(config, "independent")
