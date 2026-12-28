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

from report_workbench import addons
from report_workbench.addons import CONFIG_ENV, HASH_ENV, load_registry
from report_workbench.api.app import create_app
from report_workbench.dagster_backend.models import UpstreamRebuildRequired
from report_workbench.domain.periods import ReportPeriod
from report_workbench.ingestion import sources as report_sources
from report_workbench.ingestion.sources import SourceAddOn
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.layout import OutputPolicy
from report_workbench.workspace import Workspace
from tests.named_provider import NAMED_BOOK
from tests.report_helpers import workspace as make_workspace
from tests.support.source_addons import BOOK_SOURCE, EXAMPLES, JSON_SOURCE, REPORT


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

    def test_json_table_reads_registered_source_without_an_http_request(self):
        import dagster as dg

        from tests.support.definitions import asset_definitions, load_report

        source = {
            "addon": {"id": "period_json", "settings": {"payload": '[{"a":{"b":42}}]'}}
        }
        table = {
            "type": "json_table",
            "depends_on": ["source:feed"],
            "records_path": "payload",
            "fields": {"answer": {"path": ["a", "b"]}},
            "target_table": "inputs.answers",
        }
        with (
            patch.dict(os.environ, REPORT_WORKSPACE_ROOT=str(self.root / "workspaces")),
            patch("requests.adapters.HTTPAdapter.send") as send,
        ):
            loaded = load_report(
                self.root,
                report_id="demo",
                sources={"feed": source},
                steps={"answers": table},
            )
            self.assertTrue(
                dg.materialize(
                    asset_definitions(loaded), partition_key="2026-10-01"
                ).success
            )
            send.assert_not_called()
        book = load_workbook(self.root / "storage/inputs/2026-10/answers.xlsx")
        self.assertEqual(list(book.active.values), [("answer",), (42,)])
        book.close()

    def test_fetch_uses_resolved_source_name_once(self):
        registry = load_registry()
        entry = registry.get("period_json")
        assert entry is not None
        seen = []

        def fetch(*, settings, staging_path, **kwargs):
            seen.append(settings["object_ref"])
            staging_path.write_text("{}")
            return "json"

        field = addons.Setting(key="object_ref", label="Object", kind="text")
        descriptor = entry.descriptor.model_copy(update={"settings": (field,)})
        registry = replace(
            registry, entries=(replace(entry, descriptor=descriptor, provider=fetch),)
        )
        template = "incoming/{{ (reporting_period - 1M).calendar_start:MM }}/sales_{{ reporting_period.calendar_end:YYYYMMDD }}.json"
        source = SourceAddOn(id="period_json", settings={"object_ref": template})
        for month in (10, 11):
            source.fetch(make_workspace(self.root, month), "feed", registry)
        self.assertEqual(
            seen, ["incoming/09/sales_20261031.json", "incoming/10/sales_20261130.json"]
        )
        self.assertEqual(source.settings["object_ref"], template)
        source.settings["object_ref"] = "{{ reporting_period.invalid:MM }}"
        with self.assertRaises(ValueError):
            source.fetch(make_workspace(self.root), "feed", registry)
        self.assertEqual(len(seen), 2)

    def test_source_result_contract(self):
        entry = load_registry().get("period_book")
        assert entry is not None

        def resolve(value):
            return report_sources.normalize_source_result(
                value, "book", entry.descriptor, period=ReportPeriod.parse("2026-10")
            )

        self.assertEqual(resolve("xls"), ("xls", "book.xls"))
        self.assertEqual(resolve({"artifact_type": "xls"}), ("xls", "book.xls"))
        self.assertEqual(
            resolve(addons.source_file_result("Sales Q4.XLS")), ("xls", "Sales Q4.XLS")
        )
        self.assertEqual(
            resolve(
                {
                    "artifact_type": "xls",
                    "filename": "Sales_{{ reporting_period.calendar_end:YYYYMMDD }}.xls",
                }
            ),
            ("xls", "Sales_20261031.xls"),
        )
        for invalid in (
            {},
            {"artifact_type": "json"},
            {"artifact_type": "xls", "source_path": "fake.xls"},
            None,
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                resolve(invalid)
        for name in (
            None,
            "",
            1,
            "../bad.xls",
            r"folder\book.xls",
            "C:book.xls",
            "NUL.xls",
            "~$book.xls",
            "book.xls.",
            "book",
            "book.xlsx",
            "{{ reporting_period.calendar_end:YYYY/MM/DD }}.xls",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                resolve({"artifact_type": "xls", "filename": name})

    def test_excel_payload_must_match_type(self):
        entry = load_registry().get("period_book")
        assert entry is not None and entry.provider is not None
        fetch = entry.provider

        for kind, other in (("xls", "xlsx"), ("xlsx", "xls")):
            path = self.root.parent / f"book.{kind}"
            fetch(
                settings={"key": f"sales.{other}", "region": "North"},
                period=ReportPeriod.parse("2026-10"),
                variant=None,
                staging_path=path,
            )
            with self.assertRaisesRegex(ValueError, kind):
                report_sources.validate_source_payload(path, kind)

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

    def test_generated_source_keeps_safe_non_excel_basename(self):
        target = make_workspace(self.root)
        policy = OutputPolicy(self.root / "output")
        target = replace(
            target, output_policy=policy, sandbox_path=self.root, launch_id="named"
        )
        target.create()
        registry = load_registry()
        entry = registry.get("period_json")
        assert entry
        name = "2026-10 Sales.v2.JSON"

        def fetch(*, staging_path, **kwargs):
            staging_path.write_text("[]")
            return addons.source_file_result(name)

        registry = replace(registry, entries=(replace(entry, provider=fetch),))
        metadata = SourceAddOn(id="period_json").fetch(target, "feed", registry)
        path = target.sources_dir / name
        self.assertEqual(Path(str(metadata["source_path"])), path)
        store = ArtifactStore(self.root)
        (receipt,) = store.publish(
            policy,
            target.report_name,
            target.period.key,
            "local",
            "source:feed",
            "named",
            [("sources", path)],
        )
        self.assertEqual(store.download(receipt["id"]), path)
        for unsafe in (
            "../feed.json",
            ".hidden.json",
            "bad:feed.json",
            "AUX.JSON",
            "~$temp.json",
            "feed.json ",
        ):
            with self.subTest(unsafe=unsafe), self.assertRaises(ValueError):
                addons.source_file_result(unsafe)

    def test_refresh_does_not_replace_file_changed_during_staging(self):
        from report_workbench.outputs.transactions import Publication

        target = make_workspace(self.root)
        source = SourceAddOn(id="period_json")
        source.fetch(target, "feed", load_registry())
        path = target.source_path("feed", "feed.json")
        record = report_sources.type_record(target, "feed", True)
        before = record.read_bytes()
        protect = Publication.protect

        def competing_writer(transaction, destination, **kwargs):
            if destination == path:
                path.write_bytes(b"externally changed")
            return protect(transaction, destination, **kwargs)

        with (
            patch.object(Publication, "protect", competing_writer),
            self.assertRaisesRegex(ValueError, "changed"),
        ):
            source.fetch(target, "feed", load_registry())
        self.assertEqual(path.read_bytes(), b"externally changed")
        self.assertEqual(record.read_bytes(), before)

    def test_destination_claim_race(self):
        from report_workbench.outputs.transactions import Publication

        target = make_workspace(self.root)
        path = target.source_path("feed", "feed.json")
        protect = Publication.protect

        def competing_writer(transaction, destination, **kwargs):
            if destination == path:
                path.write_bytes(b"theirs")
            return protect(transaction, destination, **kwargs)

        with (
            patch.object(Publication, "protect", competing_writer),
            self.assertRaises((FileExistsError, ValueError)),
        ):
            SourceAddOn(id="period_json").fetch(target, "feed", load_registry())
        self.assertEqual(path.read_bytes(), b"theirs")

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

    def test_dynamic_download_and_failed_refresh(self):
        manifest = self.root.parent / "named.json"
        manifest.write_text(json.dumps({"version": 1, "addons": [NAMED_BOOK]}))
        os.environ[CONFIG_ENV] = str(manifest)
        os.environ["PYTHONPATH"] = os.pathsep.join(
            [str(EXAMPLES.parents[1]), os.environ["PYTHONPATH"]]
        )
        workspace = Workspace(self.root, seed_examples=True)
        self.addCleanup(workspace.close)
        client = self.enterContext(TestClient(create_app(workspace)))

        def refresh(key):
            draft = workspace.report(REPORT)
            draft["configuration"].update(
                sources={
                    "book": {
                        "addon": {"id": "named_book", "settings": {"object_ref": key}}
                    }
                },
                steps={
                    "raw": {
                        "type": "excel_table",
                        "sheet": "Sales",
                        "source": "book",
                        "columns": ["region", "period"],
                        "target_table": "inputs.sales",
                    }
                },
            )
            draft["sql"] = {}
            workspace.save(REPORT, draft)
            run = workspace.launch(REPORT, "2026-10", asset_id="source:book")
            result = workspace.wait_for_run(run["id"])
            self.assertEqual(
                workspace.report(REPORT)["configuration"]["sources"]["book"]["addon"][
                    "settings"
                ]["object_ref"],
                key,
            )
            return result["status"]

        self.assertEqual(refresh("incoming/some_file.xls"), "SUCCESS")
        (old,) = workspace.outputs(REPORT, "2026-10")
        self.assertEqual(
            client.get(old["url"]).headers["content-type"], "application/vnd.ms-excel"
        )
        self.assertEqual(
            refresh(
                "incoming/some_file12345_{{ reporting_period.calendar_end:YYYYMMDD }}.xlsx"
            ),
            "SUCCESS",
        )
        (file,) = workspace.outputs(REPORT, "2026-10")
        self.assertEqual(
            (file["asset_id"], file["name"]),
            ("source:book", "some_file12345_20261031.xlsx"),
        )
        self.assertEqual(client.get(old["url"]).status_code, 404)
        response = client.get(file["url"])
        self.assertIn(file["name"], response.headers["content-disposition"])
        self.assertEqual(response.content, Path(file["path"]).read_bytes())
        self.assertEqual(refresh("failed/new.xls"), "FAILURE")
        self.assertEqual(client.get(file["url"]).content, response.content)
        self.assertEqual(workspace.outputs(REPORT, "2026-10")[0]["url"], file["url"])
        with self.assertRaises(UpstreamRebuildRequired):
            workspace.launch(REPORT, "2026-10", asset_id="raw")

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
