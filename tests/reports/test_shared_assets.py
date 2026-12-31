import unittest

from report_workbench.domain.sharing import shared_ids, validate_sharing
from report_workbench.domain.variants import variant_segment


def example():
    return {
        "variants": ["A", "B"],
        "sources": {"api": {"scope": "shared", "api": {"params": {}}}},
        "steps": {
            "sales": {
                "type": "json_table",
                "scope": "shared",
                "depends_on": ["source:api"],
                "target_table": "inputs.sales",
            },
            "account": {
                "type": "dbt_table",
                "depends_on": ["sales"],
                "dbt_model": "account",
            },
        },
    }


class SharingTest(unittest.TestCase):
    def test_scope(self):
        config = example()
        validate_sharing(config)
        self.assertEqual(shared_ids(config), {"source:api", "sales"})
        self.assertEqual(variant_segment("A"), "A")
        config["sources"]["api"].pop("scope")
        with self.assertRaisesRegex(ValueError, "source:api"):
            validate_sharing(config)

    def test_incompatible_settings(self):
        config = example()
        config["variants"] = ["A"]
        with self.assertRaisesRegex(ValueError, "two variants"):
            validate_sharing(config)
        config = example()
        config["sources"]["api"]["api"]["params"]["account"] = "{{ run.variant }}"
        with self.assertRaisesRegex(ValueError, "run.variant"):
            validate_sharing(config)

    def test_shared_extraction_and_variant_workbooks(self):
        import os
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        import dagster as dg
        from openpyxl import Workbook, load_workbook

        from tests.support.definitions import load_report

        with TemporaryDirectory() as folder:
            root = Path(folder)
            book = Workbook()
            book.active.append(["quantity"])
            book.active.append([25])
            book.save(root / "source.xlsx")
            book = Workbook()
            book.active.append(["{{ run.variant }}", "{{ inputs.sales[0].quantity }}"])
            book.save(root / "template.xlsx")
            defs = load_report(
                root,
                report_id="sales",
                variants=["A", "B"],
                sources={"pack": {"path": "source.xlsx", "scope": "shared"}},
                steps={
                    "raw": {
                        "type": "excel_table",
                        "scope": "shared",
                        "source": "pack",
                        "sheet": "Sheet",
                        "columns": ["quantity"],
                        "target_table": "inputs.sales",
                    },
                    "report": {
                        "type": "excel_report",
                        "depends_on": ["raw"],
                        "template_path": "template.xlsx",
                        "output_filename": "sales.xlsx",
                    },
                },
            )
            with patch.dict(
                os.environ, {"REPORT_WORKSPACE_ROOT": str(root / "workspaces")}
            ):
                for key in ("A", "B"):
                    dg.materialize(
                        defs.assets,
                        selection=None if key == "A" else ["sales/report"],
                        partition_key=dg.MultiPartitionKey(
                            {"period": "2026-10-01", "variant": key}
                        ),
                    )
                    book = load_workbook(
                        root / "storage" / key / "reports/2026-10/sales.xlsx"
                    )
                    self.assertEqual([cell.value for cell in book.active[1]], [key, 25])
                    book.close()
            self.assertTrue(
                (root / "workspaces/sales/2026-10/_shared/data.duckdb").exists()
            )

    def test_projection_reuses_only_shared_success_and_propagates_failure(self):
        import tempfile
        from pathlib import Path

        from report_workbench.dagster_backend.history import RunProjection

        config = example()
        with tempfile.TemporaryDirectory() as tmp:
            projection = RunProjection(Path(tmp))
            a = {
                "id": "one",
                "report_id": "report",
                "report_location": "local",
                "month": "2026-10",
                "variant": "A",
                "configuration": config,
                "status": "SUCCESS",
                "node_revisions": {
                    key: "v1" for key in ["source:api", "sales", "account"]
                },
            }
            b = {**a, "variant": "B"}
            projection.record(
                a,
                [
                    {
                        "step_key": "report__" + name,
                        "event_type": "STEP_SUCCESS",
                        "time": 1,
                    }
                    for name in ("sources__api", "sales", "account")
                ],
            )
            self.assertEqual(
                projection.nodes(b), {"source:api": "SUCCESS", "sales": "SUCCESS"}
            )
            projection.record(
                b,
                [
                    {
                        "step_key": "report__sales",
                        "event_type": "STEP_FAILURE",
                        "time": 2,
                    }
                ],
            )
            self.assertEqual(projection.nodes(a)["sales"], "FAILURE")
            # Raw history retains the original success. Current availability is stale.
            self.assertEqual(
                projection.nodes({**a, "shared_assets": ["sales", "source:api"]})[
                    "account"
                ],
                "STALE",
            )
            self.assertEqual(projection.nodes(a)["account"], "SUCCESS")

    def test_native_reuse_refresh_and_dbt(self):
        import tempfile
        from pathlib import Path

        from tests.report_helpers import SeededWorkspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = SeededWorkspace(root)
            try:
                report = "monthly_sales"
                draft = workspace.report(report)
                config = draft["configuration"]
                config["variants"] = ["A", "B"]
                config["sources"]["sales_pack"]["scope"] = "shared"
                config["steps"] = {
                    key: config["steps"][key] for key in ("raw", "summary")
                }
                config["steps"]["raw"]["scope"] = "shared"
                draft["sql"] = {"summary": draft["sql"]["summary"]}
                workspace.save(report, draft)

                def run(**kwargs):
                    entry = workspace.launch(report, "2026-10", **kwargs)
                    result = workspace.wait_for_run(entry["id"])
                    self.assertEqual(
                        result["status"],
                        "SUCCESS",
                        result.get("console") or result.get("error"),
                    )
                    return result

                run(asset_id="source:sales_pack")
                a = run(variant="A")
                self.assertEqual(a["reused_shared"], ["source:sales_pack"])
                b = run(variant="B")
                self.assertEqual(b["reused_shared"], ["raw", "source:sales_pack"])
                self.assertEqual(set(b["nodes"]), {"summary"})
                c = run(variant="B", refresh_shared=True)
                self.assertEqual(c["reused_shared"], [])
                self.assertEqual(
                    set(c["nodes"]), {"summary", "raw", "source:sales_pack"}
                )
            finally:
                workspace.close()

    def test_batch_refresh_once_and_shared_files_visible(self):
        import tempfile
        import time
        import uuid
        from pathlib import Path

        from tests.report_helpers import SeededWorkspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = SeededWorkspace(root)
            try:
                report = "monthly_sales"
                draft = workspace.report(report)
                config = draft["configuration"]
                config["variants"] = ["A", "B"]
                config["sources"]["sales_pack"]["scope"] = "shared"
                config["steps"] = {"raw": config["steps"]["raw"]}
                draft["sql"] = {}
                workspace.save(report, draft)
                batches = workspace.batch_runs
                batch = batches.create(
                    uuid.uuid4(),
                    "2026-10",
                    [
                        {
                            "report_id": report,
                            "location": "local",
                            "refresh_shared": True,
                        }
                    ],
                )
                deadline = time.monotonic() + 210
                while batch["status"] != "COMPLETE" and time.monotonic() < deadline:
                    time.sleep(0.3)
                    batch = batches.get(batch["id"])
                    assert batch is not None
                first, second = batch["items"]
                self.assertEqual(
                    [first["status"], second["status"]], ["SUCCESS", "SUCCESS"], batch
                )
                self.assertEqual(first["reused_shared"], [])
                self.assertEqual(second["reused_shared"], ["source:sales_pack"])
                self.assertEqual(first["shared_versions"], second["shared_versions"])
                files = workspace.outputs(report, "2026-10", variant="B")
                self.assertEqual({item["variant"] for item in files}, {"_shared", "B"})
            finally:
                workspace.close()

    def test_mixed_scope_check(self):
        import tempfile
        from datetime import date
        from pathlib import Path

        import duckdb

        from report_workbench.execution.sql_checks import evaluate

        with tempfile.TemporaryDirectory() as tmp:
            for key, table in [("_shared", "expected"), ("A", "actual")]:
                path = Path(tmp) / key / "data.duckdb"
                path.parent.mkdir()
                with duckdb.connect(str(path)) as db:
                    db.execute(
                        f"CREATE SCHEMA inputs; CREATE TABLE inputs.{table} AS SELECT 1 AS amount"
                    )
            result = evaluate(
                path,
                {"inputs.expected": None, "inputs.actual": None},
                "select * from inputs.actual except select * from inputs.expected",
                date(2026, 10, 1),
                date(2026, 11, 1),
                shared_tables={"inputs.expected"},
            )
            self.assertEqual(result.count, 0)

    def test_shared_views_restore_existing_variant_relations(self):
        import tempfile
        from dataclasses import replace

        import duckdb

        from report_workbench.domain.artifacts import Artifact
        from report_workbench.execution.shared_tables import attach, shared_views
        from tests.report_helpers import workspace

        with tempfile.TemporaryDirectory() as tmp:
            local = replace(
                workspace(tmp), variant="A", shared_assets=frozenset({"raw", "other"})
            )
            common = local.for_asset("raw")
            common.create()
            local.create()
            with duckdb.connect(str(local.database_path)) as db:
                db.execute(
                    "create schema inputs; create table inputs.sales as select 1; create view inputs.other as select 2"
                )
            with duckdb.connect(str(common.database_path)) as db:
                db.execute(
                    "create schema inputs; create table inputs.sales as select 3; create table inputs.other as select 4"
                )
            local = replace(
                local,
                inputs={
                    "raw": Artifact("duckdb", common.database_path, "inputs.sales"),
                    "other": Artifact("duckdb", common.database_path, "inputs.other"),
                },
            )
            query = "select * from inputs.sales cross join inputs.other"
            with (
                self.assertRaisesRegex(ValueError, "failed consumer"),
                shared_views(local),
            ):
                with duckdb.connect(str(local.database_path)) as db:
                    attach(db, common.database_path)
                    self.assertEqual(db.execute(query).fetchone(), (3, 4))
                    with self.assertRaises(duckdb.Error):
                        db.execute("delete from wb_shared.inputs.sales")
                raise ValueError("failed consumer")
            with duckdb.connect(str(local.database_path)) as db:
                self.assertEqual(db.execute(query).fetchone(), (1, 2))

    def test_incompatible_report_shows_fix_without_modifying_yaml(self):
        import tempfile
        from pathlib import Path

        from report_workbench.reports.configuration import (
            inspect_definition,
            write_configuration,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = {
                "report_id": "sales",
                "schema_version": "0.1",
                "variants": ["A", "B"],
                "sources": {"pack": {"path": "source.xlsx", "scope": "shared"}},
            }
            write_configuration(root, config)
            self.assertEqual(
                inspect_definition(root, report_id="sales")[0].status, "current"
            )
            config["variants"] = ["A"]
            write_configuration(root, config)
            before = (root / "defs.yaml").read_bytes()
            status, _ = inspect_definition(root, report_id="sales")
            self.assertEqual(status.status, "invalid")
            self.assertIn("remove scope: shared", status.message)
            self.assertEqual((root / "defs.yaml").read_bytes(), before)

    def test_dbt_profile_is_temporary_and_read_only(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        import yaml

        from report_workbench import dbt_cli
        from report_workbench.execution.shared_tables import attachment

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            template = "report:\n  outputs:\n    local:\n      type: duckdb\n"
            (root / "profiles.yml").write_text(template)
            database = root / "shared.duckdb"
            token = attachment.set(database)

            def check_profile(*args):
                profile = yaml.safe_load((args[-1] / "profiles.yml").read_text())
                self.assertEqual(
                    profile["report"]["outputs"]["local"]["attach"],
                    [{"path": str(database), "alias": "wb_shared", "read_only": True}],
                )
                raise ValueError("dbt failure")

            try:
                with (
                    patch.object(dbt_cli, "_execute", side_effect=check_profile),
                    self.assertRaisesRegex(ValueError, "dbt failure"),
                ):
                    dbt_cli._invoke(root, root / "output", "run", {})
                self.assertEqual(list((root / "output").iterdir()), [])
                self.assertEqual((root / "profiles.yml").read_text(), template)
            finally:
                attachment.reset(token)
