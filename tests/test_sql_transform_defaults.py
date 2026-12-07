"""Default dbt projects and model names for newly added SQL transforms."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import duckdb
import yaml

from report_workbench.dbt_cli import run_model
from report_workbench.report_library import ReportLibrary, atomic_text, copy_bundle


class SqlTransformDefaultsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.library = ReportLibrary(self.root)
        self.library.local.mkdir(parents=True)
        self.library.create("new_report", "local", lambda configuration: None)
        self.folder = self.library.folder("new_report", "local")

    def draft_with_sql(self, name="summary", model="summary"):
        draft = self.library.read("new_report", "local")
        draft["configuration"]["steps"][name] = {
            "type": "dbt_table",
            "depends_on": ["raw"],
            "dbt_model": model,
        }
        draft["sql"][name] = "select 1 as value\n"
        return draft

    def save(self, draft):
        return self.library.save(
            "new_report", draft, "local", lambda configuration: None
        )

    def test_first_sql_transform_creates_a_runnable_report_local_project(self):
        saved = self.save(self.draft_with_sql())
        project = self.folder / "dbt"
        config = yaml.safe_load((project / "dbt_project.yml").read_text())
        profile = yaml.safe_load((project / "profiles.yml").read_text())
        self.assertEqual(config["name"], "new_report")
        self.assertEqual(config["profile"], "report")
        self.assertEqual(config["models"]["new_report"]["+materialized"], "table")
        self.assertEqual(profile["report"]["outputs"]["local"]["schema"], "processed")
        self.assertEqual(
            (project / "models/summary.sql").read_text(), "select 1 as value\n"
        )
        self.assertEqual(
            saved["configuration"]["steps"]["summary"]["dbt_model"], "summary"
        )

        database = self.root / "data.duckdb"
        with duckdb.connect(str(database)):
            pass
        manifest, results = run_model(
            project,
            self.root / "dbt_artifacts",
            "summary",
            {"duckdb_path": str(database)},
        )
        self.assertIn("model.new_report.summary", manifest["nodes"])
        self.assertEqual(results["results"][0]["status"], "success")
        with duckdb.connect(str(database), read_only=True) as connection:
            self.assertEqual(
                connection.execute("SELECT value FROM processed.summary").fetchall(),
                [(1,)],
            )

    def test_unsaved_sql_transform_copied_to_new_report_gets_project_files(self):
        destination = self.root / "copy"
        copy_bundle(self.folder, destination, self.draft_with_sql())
        self.assertTrue((destination / "dbt/dbt_project.yml").is_file())
        self.assertTrue((destination / "dbt/profiles.yml").is_file())
        self.assertEqual(
            (destination / "dbt/models/summary.sql").read_text(),
            "select 1 as value\n",
        )

    def test_new_model_does_not_replace_an_unreferenced_nested_sql_file(self):
        existing = self.folder / "dbt/models/archive/SUMMARY.sql"
        existing.parent.mkdir(parents=True)
        existing.write_text("select 'keep' as value\n")
        with self.assertRaisesRegex(ValueError, "(?i)model.*already exists"):
            self.save(self.draft_with_sql())
        self.assertEqual(existing.read_text(), "select 'keep' as value\n")
        self.assertFalse((self.folder / "dbt/models/summary.sql").exists())
        self.assertNotIn(
            "summary",
            self.library.read("new_report", "local")["configuration"]["steps"],
        )

    def test_two_sql_assets_cannot_target_the_same_model_file(self):
        draft = self.draft_with_sql()
        draft["configuration"]["steps"]["totals"] = {
            "type": "dbt_table",
            "depends_on": ["raw"],
            "dbt_model": "SUMMARY",
        }
        draft["sql"]["totals"] = "select 2 as value\n"
        with self.assertRaisesRegex(ValueError, "(?i)model.*(collision|already)"):
            self.save(draft)
        self.assertFalse((self.folder / "dbt/models/summary.sql").exists())

        destination = self.root / "copy"
        with self.assertRaisesRegex(ValueError, "(?i)model.*(collision|already)"):
            copy_bundle(self.folder, destination, draft)
        self.assertFalse(destination.exists())

    def test_renamed_asset_keeps_its_existing_model_file(self):
        saved = self.save(self.draft_with_sql())
        saved["configuration"]["steps"]["regional_summary"] = saved["configuration"][
            "steps"
        ].pop("summary")
        saved["sql"]["regional_summary"] = saved["sql"].pop("summary")
        renamed = self.save(saved)
        self.assertEqual(
            renamed["configuration"]["steps"]["regional_summary"]["dbt_model"],
            "summary",
        )
        self.assertTrue((self.folder / "dbt/models/summary.sql").is_file())

    def test_failed_first_sql_write_leaves_no_partial_project_scaffold(self):
        def fail_model(path, content, **kwargs):
            if path.name == "summary.sql":
                raise OSError("model write failed")
            return atomic_text(path, content, **kwargs)

        with (
            patch(
                "report_workbench.report_library.atomic_text", side_effect=fail_model
            ),
            self.assertRaisesRegex(OSError, "model write failed"),
        ):
            self.save(self.draft_with_sql())
        self.assertFalse((self.folder / "dbt/dbt_project.yml").exists())
        self.assertFalse((self.folder / "dbt/profiles.yml").exists())
        self.assertNotIn(
            "summary",
            self.library.read("new_report", "local")["configuration"]["steps"],
        )

    def test_templated_model_reference_without_editor_sql_remains_savable(self):
        draft = self.library.read("new_report", "local")
        draft["configuration"]["steps"]["summary"] = {
            "type": "dbt_table",
            "depends_on": ["raw"],
            "dbt_model": "{{ model }}",
        }
        saved = self.save(draft)
        self.assertEqual(
            saved["configuration"]["steps"]["summary"]["dbt_model"],
            "{{ model }}",
        )
        destination = self.root / "templated_copy"
        copy_bundle(self.folder, destination, saved)
        self.assertEqual(
            yaml.safe_load((destination / "defs.yaml").read_text())["attributes"][
                "steps"
            ]["summary"]["dbt_model"],
            "{{ model }}",
        )


if __name__ == "__main__":
    unittest.main()
