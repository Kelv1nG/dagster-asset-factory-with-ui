"""Default dbt projects and model names for newly added SQL transforms."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import duckdb
import yaml

from report_workbench.dbt_cli import run_model
from report_workbench.reports.library import ReportLibrary, copy_bundle
from report_workbench.runtime.filesystem import atomic_text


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

    def test_explicit_targets_allow_the_same_table_name_in_two_schemas(self):
        draft = self.draft_with_sql()
        draft["configuration"]["steps"]["summary"]["target_table"] = (
            "somePreheader.same"
        )
        draft["configuration"]["steps"]["totals"] = {
            "type": "dbt_table",
            "depends_on": ["raw"],
            "dbt_model": "totals",
            "target_table": "reporting.same",
        }
        draft["sql"]["totals"] = "select value + 1 as value from {{ ref('summary') }}\n"
        self.save(draft)

        project = self.folder / "dbt"
        self.assertTrue((project / "models/workbench_targets.yml").is_file())
        targets = yaml.safe_load((project / "models/workbench_targets.yml").read_text())
        self.assertEqual(
            {
                model["name"]: (
                    model["config"]["schema"],
                    model["config"]["alias"],
                )
                for model in targets["models"]
            },
            {"summary": ("somePreheader", "same"), "totals": ("reporting", "same")},
        )
        self.assertTrue((project / "macros/generate_schema_name.sql").is_file())

        database = self.root / "two_targets.duckdb"
        with duckdb.connect(str(database)):
            pass
        for model, schema in (("summary", "somePreheader"), ("totals", "reporting")):
            manifest, results = run_model(
                project,
                self.root / f"artifacts_{model}",
                model,
                {"duckdb_path": str(database)},
            )
            self.assertEqual(results["results"][0]["status"], "success")
            node = manifest["nodes"][f"model.new_report.{model}"]
            self.assertEqual((node["schema"], node["alias"]), (schema, "same"))
        with duckdb.connect(str(database), read_only=True) as connection:
            self.assertEqual(
                connection.execute('SELECT value FROM "somePreheader".same').fetchall(),
                [(1,)],
            )
            self.assertEqual(
                connection.execute("SELECT value FROM reporting.same").fetchall(),
                [(2,)],
            )

    def test_existing_project_yaml_stays_intact_and_legacy_alias_returns(self):
        self.save(self.draft_with_sql())
        project = self.folder / "dbt"
        project_file = project / "dbt_project.yml"
        original = project_file.read_text()
        original = "# Analyst's dbt project\n" + original.replace(
            "    +materialized: table\n",
            "    +materialized: table\n    summary:\n      +alias: legacy_summary\n",
        )
        project_file.write_text(original)

        draft = self.library.read("new_report", "local")
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.total"
        targeted = self.save(draft)
        self.assertEqual(project_file.read_text(), original)
        self.assertTrue((project / "models/workbench_targets.yml").is_file())

        database = self.root / "legacy_alias.duckdb"
        with duckdb.connect(str(database)):
            pass
        manifest, results = run_model(
            project,
            self.root / "targeted_artifacts",
            "summary",
            {"duckdb_path": str(database)},
        )
        self.assertEqual(results["results"][0]["status"], "success")
        self.assertEqual(
            (
                manifest["nodes"]["model.new_report.summary"]["schema"],
                manifest["nodes"]["model.new_report.summary"]["alias"],
            ),
            ("finance", "total"),
        )

        targeted["configuration"]["steps"]["summary"].pop("target_table")
        self.save(targeted)
        self.assertFalse((project / "models/workbench_targets.yml").exists())
        self.assertEqual(project_file.read_text(), original)
        manifest, results = run_model(
            project,
            self.root / "legacy_artifacts",
            "summary",
            {"duckdb_path": str(database)},
        )
        self.assertEqual(results["results"][0]["status"], "success")
        self.assertEqual(
            (
                manifest["nodes"]["model.new_report.summary"]["schema"],
                manifest["nodes"]["model.new_report.summary"]["alias"],
            ),
            ("processed", "legacy_summary"),
        )

    def test_custom_schema_macro_is_preserved_without_app_model_config(self):
        self.save(self.draft_with_sql())
        project = self.folder / "dbt"
        macro = project / "macros/generate_schema_name.sql"
        macro.parent.mkdir()
        custom = "{% macro generate_schema_name(custom_schema_name, node) %}{{ target.schema }}{% endmacro %}\n"
        macro.write_text(custom)
        draft = self.library.read("new_report", "local")
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.total"
        self.save(draft)
        self.assertEqual(macro.read_text(), custom)
        self.assertFalse((project / "models/workbench_targets.yml").exists())

    def test_custom_local_project_is_left_author_controlled(self):
        project = self.folder / "custom_dbt"
        project.mkdir()
        project_text = "# Custom dbt project\nname: custom\nversion: '1.0'\nconfig-version: 2\nprofile: custom\n"
        (project / "dbt_project.yml").write_text(project_text)
        (project / "profiles.yml").write_text(
            "custom:\n  target: local\n  outputs:\n    local:\n      type: duckdb\n      path: data.duckdb\n"
        )
        draft = self.draft_with_sql()
        draft["configuration"]["steps"]["summary"].update(
            {"project_dir": "custom_dbt", "target_table": "finance.total"}
        )
        self.save(draft)
        self.assertEqual((project / "dbt_project.yml").read_text(), project_text)
        self.assertFalse((project / "models/workbench_targets.yml").exists())
        self.assertFalse((project / "macros/generate_schema_name.sql").exists())

    def test_schema_macro_in_another_file_is_not_shadowed(self):
        self.save(self.draft_with_sql())
        project = self.folder / "dbt"
        macros = project / "macros"
        macros.mkdir()
        custom = "{% macro generate_schema_name(custom_schema_name, node) %}{{ target.schema }}{% endmacro %}\n"
        (macros / "naming.sql").write_text(custom)
        draft = self.library.read("new_report", "local")
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.total"
        self.save(draft)
        self.assertEqual((macros / "naming.sql").read_text(), custom)
        self.assertFalse((project / "models/workbench_targets.yml").exists())
        self.assertFalse((macros / "generate_schema_name.sql").exists())

    def test_new_custom_macro_retires_the_app_macro_and_properties(self):
        draft = self.draft_with_sql()
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.total"
        self.save(draft)
        project = self.folder / "dbt"
        macro = project / "macros/generate_schema_name.sql"
        properties = project / "models/workbench_targets.yml"
        self.assertTrue(macro.exists())
        self.assertTrue(properties.exists())
        custom = project / "macros/naming.sql"
        custom.write_text(
            "{% macro generate_schema_name(custom_schema_name, node) %}{{ target.schema }}{% endmacro %}\n"
        )
        draft = self.library.read("new_report", "local")
        self.save(draft)
        self.assertTrue(custom.exists())
        self.assertFalse(macro.exists())
        self.assertFalse(properties.exists())

    def test_custom_macro_keeps_authored_fields_in_managed_model_entry(self):
        draft = self.draft_with_sql()
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.total"
        self.save(draft)
        project = self.folder / "dbt"
        properties = project / "models/workbench_targets.yml"
        document = yaml.safe_load(properties.read_text())
        document["models"][0]["description"] = "Keep this explanation"
        document["models"][0]["config"]["tags"] = ["analyst"]
        properties.write_text(
            "# Report Workbench owns the SQL destinations below.\n"
            + yaml.safe_dump(document, sort_keys=False)
        )
        (project / "macros/naming.sql").write_text(
            "{% macro generate_schema_name(custom_schema_name, node) %}{{ target.schema }}{% endmacro %}\n"
        )

        self.save(self.library.read("new_report", "local"))
        entry = yaml.safe_load(properties.read_text())["models"][0]
        self.assertEqual(entry["description"], "Keep this explanation")
        self.assertEqual(entry["config"]["tags"], ["analyst"])
        self.assertNotIn("schema", entry["config"])
        self.assertNotIn("alias", entry["config"])
        self.assertNotIn(
            "report_workbench_exact_schema", entry["config"].get("meta", {})
        )
        self.assertFalse((project / "macros/generate_schema_name.sql").exists())

    def test_existing_model_properties_in_another_file_are_not_duplicated(self):
        self.save(self.draft_with_sql())
        project = self.folder / "dbt"
        properties = project / "models/schema.yml"
        custom = (
            "version: 2\nmodels:\n  - name: summary\n    description: Analyst model\n"
        )
        properties.write_text(custom)
        draft = self.library.read("new_report", "local")
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.total"
        self.save(draft)
        self.assertEqual(properties.read_text(), custom)
        self.assertFalse((project / "models/workbench_targets.yml").exists())
        self.assertFalse((project / "macros/generate_schema_name.sql").exists())

    def test_new_model_properties_retires_conflicting_app_entry(self):
        draft = self.draft_with_sql()
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.total"
        self.save(draft)
        project = self.folder / "dbt"
        custom = project / "models/schema.yml"
        custom.write_text(
            "version: 2\nmodels:\n  - name: summary\n    description: Analyst model\n"
        )
        draft = self.library.read("new_report", "local")
        self.save(draft)
        self.assertTrue(custom.exists())
        self.assertFalse((project / "models/workbench_targets.yml").exists())

    def test_conflicting_authored_model_entry_is_not_discarded(self):
        draft = self.draft_with_sql()
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.total"
        self.save(draft)
        project = self.folder / "dbt"
        properties = project / "models/workbench_targets.yml"
        document = yaml.safe_load(properties.read_text())
        document["models"][0]["description"] = "Keep this explanation"
        properties.write_text(
            "# Report Workbench owns the SQL destinations below.\n"
            + yaml.safe_dump(document, sort_keys=False)
        )
        original = properties.read_bytes()
        (project / "models/schema.yml").write_text(
            "version: 2\nmodels:\n  - name: summary\n    description: Analyst model\n"
        )

        with self.assertRaisesRegex(ValueError, "(?i)model.*properties.*summary"):
            self.save(self.library.read("new_report", "local"))
        self.assertEqual(properties.read_bytes(), original)

    def test_deleting_last_sql_transform_removes_its_managed_target(self):
        draft = self.draft_with_sql()
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.total"
        self.save(draft)
        properties = self.folder / "dbt/models/workbench_targets.yml"
        self.assertTrue(properties.exists())
        draft = self.library.read("new_report", "local")
        del draft["configuration"]["steps"]["summary"]
        del draft["sql"]["summary"]
        self.save(draft)
        self.assertFalse(properties.exists())

    def test_deleted_sql_transform_name_can_be_reused_after_save(self):
        name = "some_transformation"
        saved = self.save(self.draft_with_sql(name, name))
        del saved["configuration"]["steps"][name]
        del saved["sql"][name]
        self.save(saved)

        replacement = self.draft_with_sql(name, name)
        replacement["sql"][name] = "select 2 as value\n"
        self.assertEqual(self.save(replacement)["sql"][name], "select 2 as value\n")

    def test_removing_one_model_from_a_draft_copy_only_cleans_the_copy(self):
        saved = self.save(self.draft_with_sql("first", "FirstModel"))
        saved["sql"]["first"] = "select 3 as value\n"
        self.save(saved)
        draft = self.save(self.draft_with_sql())
        del draft["configuration"]["steps"]["first"]
        del draft["sql"]["first"]
        destination = self.root / "copy"
        copy_bundle(self.folder, destination, draft)
        self.assertFalse((destination / "dbt/models/FirstModel.sql").exists())
        self.assertTrue((destination / "dbt/models/summary.sql").is_file())
        self.assertTrue((self.folder / "dbt/models/FirstModel.sql").is_file())

    def test_deleting_transform_preserves_sql_edited_outside_the_editor(self):
        self.save(self.draft_with_sql())
        path = self.folder / "dbt/models/summary.sql"
        path.write_text("select 'keep' as value\n")
        draft = self.library.read("new_report", "local")
        del draft["configuration"]["steps"]["summary"]
        del draft["sql"]["summary"]
        self.save(draft)
        self.assertEqual(path.read_text(), "select 'keep' as value\n")
        with self.assertRaisesRegex(ValueError, "already exists.*summary.sql"):
            self.save(self.draft_with_sql())

    def test_saving_a_reference_does_not_claim_preexisting_sql(self):
        path = self.folder / "dbt/models/summary.sql"
        path.parent.mkdir(parents=True)
        path.write_text("select 'authored' as value\n")
        draft = self.draft_with_sql()
        del draft["sql"]["summary"]
        saved = self.save(draft)
        saved = self.save(saved)
        del saved["configuration"]["steps"]["summary"]
        del saved["sql"]["summary"]
        self.save(saved)
        self.assertEqual(path.read_text(), "select 'authored' as value\n")

    def test_failed_deletion_restores_model_and_allows_retry(self):
        saved = self.save(self.draft_with_sql())
        del saved["configuration"]["steps"]["summary"]
        del saved["sql"]["summary"]
        path = self.folder / "dbt/models/summary.sql"
        original = path.read_bytes()

        def fail_definition(target, content):
            if target.name == "defs.yaml":
                self.assertFalse(path.exists())
                raise OSError("definition write failed")
            atomic_text(target, content)

        with (
            patch("report_workbench.reports.transactions.atomic_text", fail_definition),
            self.assertRaisesRegex(OSError, "definition write failed"),
        ):
            self.save(saved)
        self.assertEqual(path.read_bytes(), original)
        self.save(saved)
        self.assertFalse(path.exists())

    def test_repointing_sql_transform_removes_old_managed_target(self):
        draft = self.draft_with_sql()
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.total"
        self.save(draft)
        properties = self.folder / "dbt/models/workbench_targets.yml"
        self.assertTrue(properties.exists())
        draft = self.library.read("new_report", "local")
        draft["configuration"]["steps"]["summary"]["project_dir"] = str(
            self.root / "external_dbt"
        )
        del draft["sql"]["summary"]
        self.save(draft)
        self.assertFalse(properties.exists())

    def test_unowned_model_properties_file_is_preserved(self):
        self.save(self.draft_with_sql())
        project = self.folder / "dbt"
        properties = project / "models/workbench_targets.yml"
        custom = "# Analyst owned\nversion: 2\nmodels: []\n"
        properties.write_text(custom)
        draft = self.library.read("new_report", "local")
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.total"
        self.save(draft)
        self.assertEqual(properties.read_text(), custom)
        self.assertFalse((project / "macros/generate_schema_name.sql").exists())

    def test_updating_target_preserves_other_properties_in_owned_file(self):
        draft = self.draft_with_sql()
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.total"
        self.save(draft)
        properties = self.folder / "dbt/models/workbench_targets.yml"
        document = yaml.safe_load(properties.read_text())
        document["models"][0]["description"] = "Keep this explanation"
        document["models"][0]["config"]["tags"] = ["analyst"]
        document["models"].append(
            {"name": "another_model", "description": "Keep this model"}
        )
        properties.write_text(
            "# Report Workbench owns the SQL destinations below.\n"
            + yaml.safe_dump(document, sort_keys=False)
        )

        draft = self.library.read("new_report", "local")
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.renamed"
        self.save(draft)
        updated = yaml.safe_load(properties.read_text())["models"]
        self.assertEqual(updated[0]["description"], "Keep this explanation")
        self.assertEqual(updated[0]["config"]["tags"], ["analyst"])
        self.assertEqual(updated[0]["config"]["alias"], "renamed")
        self.assertEqual(
            updated[1],
            {"name": "another_model", "description": "Keep this model"},
        )

    def test_failed_update_restores_workbench_model_properties_exactly(self):
        draft = self.draft_with_sql()
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.total"
        self.save(draft)
        properties = self.folder / "dbt/models/workbench_targets.yml"
        original = properties.read_bytes()
        draft = self.library.read("new_report", "local")
        draft["configuration"]["steps"]["summary"]["target_table"] = "other.total"

        def fail_model(path, content, **kwargs):
            if path.name == "summary.sql":
                raise OSError("model write failed")
            return atomic_text(path, content, **kwargs)

        with (
            patch(
                "report_workbench.reports.transactions.atomic_text",
                side_effect=fail_model,
            ),
            self.assertRaisesRegex(OSError, "model write failed"),
        ):
            self.save(draft)
        self.assertEqual(properties.read_bytes(), original)
        self.assertEqual(
            self.library.read("new_report", "local")["configuration"]["steps"][
                "summary"
            ]["target_table"],
            "finance.total",
        )

    def test_failed_definition_replacement_restores_entire_bundle(self):
        draft = self.draft_with_sql()
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.total"
        draft["layout"] = {"summary": {"x": 40, "y": 0}}
        saved = self.save(draft)

        def bundle_bytes():
            return {
                path.relative_to(self.folder): path.read_bytes()
                for path in self.folder.rglob("*")
                if path.is_file()
            }

        before = bundle_bytes()
        saved["configuration"]["steps"]["summary"].pop("target_table")
        saved["sql"]["summary"] = "select 2 as value"
        saved["layout"] = {}
        replace = Path.replace

        def fail_definition(path, target):
            if target == self.folder / "defs.yaml":
                self.assertFalse(
                    (self.folder / "dbt/models/workbench_targets.yml").exists()
                )
                self.assertEqual(
                    (self.folder / "dbt/models/summary.sql").read_text(),
                    "select 2 as value",
                )
                self.assertEqual((self.folder / ".ui-layout.json").read_text(), "{}")
                raise OSError("definition write failed")
            return replace(path, target)

        with (
            patch.object(Path, "replace", fail_definition),
            self.assertRaisesRegex(OSError, "definition write failed"),
        ):
            self.save(saved)
        self.assertEqual(bundle_bytes(), before)

    def test_copied_explicit_target_materializes_with_original_project_name(self):
        draft = self.draft_with_sql()
        draft["configuration"]["steps"]["summary"]["target_table"] = "finance.total"
        saved = self.save(draft)
        saved["configuration"]["report_id"] = "copied_report"
        destination = self.root / "copy"
        copied = copy_bundle(self.folder, destination, saved)
        self.assertEqual(copied["report_id"], "copied_report")
        self.assertEqual(copied["steps"]["summary"]["target_table"], "finance.total")
        self.assertEqual(
            yaml.safe_load((destination / "dbt/dbt_project.yml").read_text())["name"],
            "new_report",
        )
        database = self.root / "copy_target.duckdb"
        with duckdb.connect(str(database)):
            pass
        manifest, results = run_model(
            destination / "dbt",
            self.root / "copied_artifacts",
            "summary",
            {"duckdb_path": str(database)},
        )
        self.assertEqual(results["results"][0]["status"], "success")
        self.assertEqual(
            (
                manifest["nodes"]["model.new_report.summary"]["schema"],
                manifest["nodes"]["model.new_report.summary"]["alias"],
            ),
            ("finance", "total"),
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
                "report_workbench.reports.transactions.atomic_text",
                side_effect=fail_model,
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
