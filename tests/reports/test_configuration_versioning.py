"""Compatibility must be enforced across the library, editor and execution API."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import yaml
from fastapi.testclient import TestClient

from report_workbench.api.app import create_app
from report_workbench.outputs.settings import validate_policy
from tests.report_helpers import SeededWorkspace


class ConfigurationVersionTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "sandbox"
        self.app = SeededWorkspace(self.root)
        self.addCleanup(self.app.close)
        self.client = self.enterContext(TestClient(create_app(self.app)))
        self.local = self.root / "reports"

    def definition(self, name, version="0.1", root=None, **settings):
        folder = (root or self.local) / name
        folder.mkdir(exist_ok=True)
        path = folder / "defs.yaml"
        attributes = {"report_id": name, "steps": {}, **settings}
        if version is not None:
            attributes["schema_version"] = version
        path.write_text(
            yaml.safe_dump(
                {
                    "type": "report_workbench.components.report.ReportComponent",
                    "attributes": attributes,
                }
            )
        )
        return path

    def catalog(self):
        response = self.client.get("/api/workspace")
        self.assertEqual(response.status_code, 200)
        return {r["id"]: r for r in response.json()["reports"]}

    def test_mixed_catalog_remains_readable_and_does_not_rewrite_files(self):
        bad = self.definition("a_broken")
        bad.write_text("attributes: [")
        self.definition("before", "0.0")
        self.definition("future", "0.10")
        self.definition("legacy", None)
        self.definition("wrong_type", 0.1)
        self.definition("invalid_steps", steps=[])
        self.definition("no_type", steps={"bad": {}})
        before = {p: p.read_bytes() for p in self.local.glob("*/defs.yaml")}
        reports = self.catalog()
        for name, state in {
            "a_broken": "invalid",
            "before": "older",
            "future": "newer",
            "legacy": "unversioned",
            "wrong_type": "invalid",
            "invalid_steps": "invalid",
            "no_type": "invalid",
            "monthly_sales": "current",
        }.items():
            with self.subTest(name=name):
                status = reports[name]["compatibility"]
                self.assertEqual(status["status"], state)
                self.assertEqual(status["supported"], "0.1")
                if state != "current":
                    self.assertTrue(status["message"])
        self.assertEqual(reports["future"]["compatibility"]["stored"], "0.10")
        response = self.client.get("/api/report/definition?report=a_broken")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["text"], "attributes: [")
        self.assertEqual(
            self.client.get("/api/report/definition?report=../oops").status_code, 400
        )
        self.assertEqual(
            before, {p: p.read_bytes() for p in self.local.glob("*/defs.yaml")}
        )

    def test_ambiguous_version_and_malformed_neighbor_cannot_block_valid_reports(self):
        path = self.definition("ambiguous")
        path.write_text(
            path.read_text().replace(
                "attributes:", "attributes:\n  schema_version: '9.1'"
            )
        )
        self.definition("bad_storage", "0.2", output_storage={"root": "relative"})
        self.definition(
            "bad_sources",
            "0.2",
            sources={"data": {"path": "{{ reporting_period.unknown }}"}},
        )
        self.definition("bad-name")
        self.assertEqual(
            self.catalog()["ambiguous"]["compatibility"]["status"], "invalid"
        )
        self.app.configure_reports({"default_location": "local"})
        validate_policy(
            self.app.library,
            self.app.library.settings,
            ("2026-10",),
            focus=("monthly_sales", "local"),
        )

    def test_invalid_period_or_path_does_not_block_another_report(self):
        self.definition("a_period", period_type="garbage")
        self.definition("a_storage", output_storage={"root": "relative"})
        self.definition(
            "a_source", sources={"data": {"path": "{{ reporting_period.unknown }}"}}
        )
        self.definition(
            "a_long", "0.2", output_storage={"root": str(self.root / ("x" * 230))}
        )
        reports = self.catalog()
        for name in ("a_period", "a_storage", "a_source"):
            with self.subTest(name=name):
                self.assertEqual(reports[name]["compatibility"]["status"], "invalid")
        self.app.configure_reports({"default_location": "local"})
        validate_policy(
            self.app.library,
            self.app.library.settings,
            focus=("monthly_sales", "local"),
        )

    def test_yaml_tags_and_conflicting_merged_versions_are_isolated(self):
        for name, tag in (
            ("a_bool", "!!bool bad"),
            ("a_timestamp", "!!timestamp nope"),
            ("a_int", "!!int ''"),
        ):
            self.definition(name).write_text(f"attributes: {{foo: {tag}}}")
        path = self.definition("a_merge")
        path.write_text(
            path.read_text().replace(
                "attributes:", "attributes:\n  <<: {schema_version: '9.0'}"
            )
        )
        reports = self.catalog()
        for name in ("a_bool", "a_timestamp", "a_int", "a_merge"):
            self.assertEqual(reports[name]["compatibility"]["status"], "invalid")
        self.assertEqual(reports["monthly_sales"]["compatibility"]["status"], "current")
        self.app.configure_reports({"default_location": "local"})

    def test_bad_folder_name_still_protects_originals_and_allows_inspection(self):
        self.definition(
            "bad-name",
            sources={
                "data": {
                    "path": str(
                        self.root / "output/monthly_sales/2026-10/reports/original.xlsx"
                    )
                }
            },
        )
        with self.assertRaisesRegex(ValueError, "original"):
            validate_policy(
                self.app.library,
                self.app.library.settings,
                ("2026-10",),
                focus=("monthly_sales", "local"),
            )
        response = self.client.get("/api/report/definition?report=bad-name")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["compatibility"]["status"], "invalid")

    def test_folder_must_match_the_configured_report_id(self):
        self.definition("renamed", report_id="monthly_sales")
        self.definition("bad-folder", report_id="other")
        self.app.configure_reports({"default_location": "local"})
        self.assertEqual(
            self.catalog()["renamed"]["compatibility"]["status"], "invalid"
        )
        with self.assertRaisesRegex(ValueError, "report_id"):
            self.app.report("renamed")

    def test_shared_and_local_are_checked_independently(self):
        shared = self.root.parent / "shared"
        shared.mkdir()
        self.definition("monthly_sales", "1.0", shared)
        self.app.configure_reports({"shared_reports_path": str(shared)})
        with self.assertRaisesRegex(ValueError, "newer|Newer"):
            self.app.report("monthly_sales", "shared")
        self.assertEqual(
            self.app.report("monthly_sales")["configuration"]["schema_version"], "0.1"
        )

    def test_disk_check_cannot_be_bypassed_by_draft_copy_run_or_batch(self):
        name = "monthly_sales"
        draft = self.app.report(name)
        draft["configuration"]["schema_version"] = "0.1"
        path = self.definition(name, "1.0")
        original = path.read_bytes()
        request = {"report_id": name, "month": "2026-10"}
        with patch.object(
            self.app.execution,
            "start",
            side_effect=AssertionError("Engine must stay idle"),
        ):
            for response in [
                self.client.get("/api/report?report=monthly_sales"),
                self.client.put("/api/report?report=monthly_sales", json=draft),
                self.client.post(
                    "/api/reports",
                    json={"copy_from": name, "report_id": "forged", "draft": draft},
                ),
                self.client.post("/api/runs", json=request),
                self.client.post("/api/runs", json={**request, "asset_id": "report"}),
                self.client.post(
                    "/api/run-batches",
                    json={
                        "request_id": str(uuid4()),
                        "month": "2026-10",
                        "reports": [{"report_id": name}],
                    },
                ),
            ]:
                self.assertEqual(response.status_code, 400, response.text)
                self.assertIn("1.0", response.json()["error"])
        self.assertFalse((self.local / "forged").exists())
        self.assertEqual(original, path.read_bytes())
        self.assertEqual(self.app.runs(), [])

    def test_reject_draft_downgrade_and_store_quoted_version_on_new_reports(self):
        self.app.create("starter")
        draft = self.app.report("starter")
        self.assertEqual(draft["configuration"].pop("schema_version"), "0.1")
        with self.assertRaisesRegex(ValueError, "schema_version"):
            self.app.save("starter", draft)
        draft["configuration"]["schema_version"] = "0.0"
        with self.assertRaisesRegex(ValueError, "0.0"):
            self.app.duplicate("bad_copy", "starter", draft=draft)
        self.app.duplicate("copied", "starter")
        self.assertEqual(
            self.app.report("copied")["configuration"]["schema_version"], "0.1"
        )

    def test_output_checks_skip_unreadable_yaml_but_protect_known_paths(self):
        path = self.definition("a_bad")
        path.write_text("attributes: [")
        options: dict = {
            "focus": ("monthly_sales", "local"),
            "draft": self.app.report("monthly_sales")["configuration"],
        }
        validate_policy(
            self.app.library, self.app.library.settings, ("2026-10",), **options
        )
        self.definition(
            "future",
            "0.2",
            sources={
                "data": {
                    "path": str(
                        self.root / "output/monthly_sales/2026-10/reports/original.xlsx"
                    )
                }
            },
        )
        with self.assertRaisesRegex(ValueError, "original"):
            validate_policy(
                self.app.library, self.app.library.settings, ("2026-10",), **options
            )
