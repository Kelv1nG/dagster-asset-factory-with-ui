"""Downloads follow recorded publications, never arbitrary paths or glob order."""

import json
import tempfile
import unittest
from pathlib import Path

from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.layout import OutputPolicy
from report_workbench.outputs.transactions import checksum
from tests.report_helpers import SeededWorkspace as Workspace
from tests.report_helpers import directory_link
from tests.support.api import http


class OutputArtifactsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.app = Workspace(self.root / "sandbox")
        self.addCleanup(self.app.close)
        self.store = ArtifactStore(self.app.root)

    def publish(
        self,
        root="external",
        template="{period}/{report}/{stage}",
        launch="a" * 32,
        asset="summary",
        stage="processed",
        filename="summary.xlsx",
        content=b"complete",
    ):
        policy = OutputPolicy(self.root / root, template)
        path = policy.file_path("monthly_sales", "2026-12", stage, filename)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        records = self.store.publish(
            policy, "monthly_sales", "2026-12", "local", asset, launch, [(stage, path)]
        )
        return path, records[0]

    def test_reconciliation_rejects_changed_shared_api_snapshot(self):
        policy = OutputPolicy(self.root / "exports")
        path = policy.file_path(
            "demo", "2026-12", "sources", "data.json", variant="_shared"
        )
        path.parent.mkdir(parents=True)
        path.write_bytes(b'{"data": [1]}')
        entry = {
            "id": "preparation",
            "report_id": "demo",
            "report_location": "local",
            "month": "2026-12",
            "end_time": 10,
            "variant": "A",
            "shared_assets": ["source:data"],
            "output_policy": policy.as_dict(),
            "configuration": {
                "sources": {
                    "data": {"scope": "shared", "api": {"url": "https://example.org"}}
                }
            },
            "nodes": {"source:data": "SUCCESS"},
            "fingerprints": {"source:data": checksum(path)},
        }
        path.write_bytes(b'{"data": [2]}')
        self.store.reconcile(entry)
        self.assertEqual(self.store.entries(), [])
        path.write_bytes(b'{"data": [1]}')
        self.store.reconcile(entry)
        (record,) = self.store.entries()
        self.assertEqual(record["variant"], "_shared")
        self.assertEqual(self.store.download(record["id"]), path)

    def test_reconcile_exact_addon_filename_without_registry(self):
        policy = OutputPolicy(self.root / "sources")
        path = policy.file_path("demo", "2026-12", "sources", "Sälés.xls")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"published")
        (initial,) = self.store.publish(
            policy,
            "demo",
            "2026-12",
            "local",
            "source:book",
            "run",
            [("sources", path)],
        )
        (self.store.folder / (initial["id"] + ".json")).unlink()
        path.with_name("book.xls").write_bytes(b"decoy")
        entry = {
            "id": "run",
            "report_id": "demo",
            "report_location": "local",
            "month": "2026-12",
            "end_time": 10,
            "output_policy": policy.as_dict(),
            "configuration": {"sources": {"book": {"addon": {"id": "absent"}}}},
            "nodes": {"source:book": "SUCCESS"},
        }
        record = self.store.type_record("run", "sources", "book")
        record.parent.mkdir(parents=True)
        values = {
            "artifact_type": "xls",
            "filename": path.name,
            "sha256": checksum(path),
        }
        for invalid in (
            "{",
            "[]",
            *[
                json.dumps({**values, **change})
                for change in (
                    {"filename": "../book.xls"},
                    {"artifact_type": "xlsx"},
                    {"sha256": "a" * 64},
                )
            ],
        ):
            record.write_text(invalid)
            self.store.reconcile(entry)
            self.assertEqual(self.store.entries(), [])
        record.write_text(json.dumps(values, ensure_ascii=False), encoding="utf-8")
        self.store.reconcile({**entry, "nodes": {"source:book": "FAILURE"}})
        self.assertEqual(self.store.entries(), [])
        self.store.reconcile(entry)
        self.store.reconcile(entry)
        (receipt,) = self.store.entries()
        self.assertEqual(self.store.download(receipt["id"]), path)
        self.assertEqual(receipt["asset_id"], "source:book")

    def test_replaced_run_cannot_download_identical_republication(self):
        _, old = self.publish()
        _, new = self.publish(launch="b" * 32)
        history = self.store.outputs("monthly_sales", "2026-12", run_id=old["run_id"])
        self.assertFalse(history[0]["available"])
        with self.assertRaises(FileNotFoundError):
            self.store.download(old["id"])
        self.assertTrue(self.store.download(new["id"]).is_file())

    def test_tampered_source_is_unavailable_for_listing_download_and_reuse(self):
        path, record = self.publish(
            asset="source:sales", stage="sources", filename="sales.xlsx"
        )
        path.write_bytes(b"modified")
        self.assertFalse(self.store.outputs("monthly_sales", "2026-12")[0]["available"])
        with self.assertRaises(FileNotFoundError):
            self.store.download(record["id"])
        with self.assertRaises(FileNotFoundError):
            self.store.source("monthly_sales", "2026-12", "local", "sales")

    def test_failed_rename_does_not_try_to_restore_an_unchanged_locked_file(self):
        from unittest.mock import patch

        from report_workbench.outputs.inspection import atomic_output
        from report_workbench.outputs.transactions import publication_transaction

        path, old = self.publish()
        with (
            patch("os.replace", side_effect=PermissionError("locked")) as replace_file,
            self.assertRaisesRegex(PermissionError, "locked"),
            publication_transaction(),
            atomic_output(path) as staged,
        ):
            staged.write_bytes(b"new")
        self.assertEqual(replace_file.call_count, 1)
        self.assertEqual(self.store.download(old["id"]).read_bytes(), b"complete")

    def test_july_dagster_asset_restores_previous_file_on_registration_failure(self):
        import json
        import os
        from unittest.mock import patch

        import dagster as dg

        from report_workbench.execution.context import component_definitions
        from report_workbench.outputs.inspection import atomic_output

        policy = OutputPolicy(self.root / "managed")
        environment = {
            "REPORT_WORKSPACE_ROOT": str(self.app.root / "workspaces"),
            "REPORT_OUTPUT_POLICY": json.dumps(policy.as_dict()),
            "REPORT_SANDBOX_ROOT": str(self.app.root),
            "REPORT_LOCATION": "local",
        }

        def write(workspace):
            destination = workspace.processed_dir / "summary.xlsx"
            with atomic_output(destination) as staged:
                staged.write_bytes(workspace.launch_id.encode())
            return {"preview_path": str(destination)}

        definitions = component_definitions(
            "sales", dg.AssetKey(["sales", "summary"]), [], write
        )
        assets = [
            asset
            for asset in definitions.assets or []
            if isinstance(asset, dg.AssetsDefinition)
        ]

        def launch(key):
            return dg.materialize(
                assets,
                partition_key="2026-07-01",
                tags={"analyst_launch": key},
                raise_on_error=False,
            )

        with patch.dict(os.environ, environment):
            self.assertTrue(launch("first").success)
            with patch.object(
                ArtifactStore, "publish", side_effect=OSError("disk full")
            ):
                self.assertFalse(launch("second").success)
        [current] = self.store.outputs("sales", "2026-07")
        self.assertEqual(current["run_id"], "first")
        self.assertTrue(current["available"])
        self.assertEqual(self.store.download(current["id"]).read_bytes(), b"first")
        self.assertEqual(self.store.outputs("sales", "2026-10"), [])

    def test_multi_file_registration_rolls_back_files_and_receipts(self):
        from unittest.mock import patch

        from report_workbench.outputs.inspection import atomic_output
        from report_workbench.outputs.transactions import publication_transaction
        from report_workbench.runtime.filesystem import atomic_text

        path, old = self.publish()
        policy = OutputPolicy.from_dict(old["policy"])
        other = policy.file_path("monthly_sales", "2026-12", "inputs", "summary.xlsx")
        files = [("processed", path), ("inputs", other)]

        def fail_second(file, data):
            if file.parent == self.store.folder and '"inputs"' in data:
                raise OSError("disk full")
            atomic_text(file, data)

        with (
            self.assertRaisesRegex(OSError, "disk full"),
            patch(
                "report_workbench.outputs.registration.atomic_text",
                side_effect=fail_second,
            ),
            publication_transaction(),
        ):
            for _, target in files:
                with atomic_output(target) as staged:
                    staged.write_bytes(b"new")
            self.store.publish(
                policy, "monthly_sales", "2026-12", "local", "summary", "new", files
            )
        self.assertFalse(other.exists())
        self.assertEqual(self.store.entries(), [old])
        self.assertEqual(self.store.download(old["id"]).read_bytes(), b"complete")

    def test_external_files_download_by_registered_id_and_survive_restart(self):
        path, record = self.publish()
        files = self.app.outputs("monthly_sales", "2026-12")
        self.assertEqual(
            [(file["stage"], file["path"]) for file in files],
            [("processed", str(path))],
        )
        self.assertEqual(http(self.app, files[0]["url"]), (200, b"complete"))
        self.assertEqual(ArtifactStore(self.app.root).download(record["id"]), path)
        self.assertEqual(http(self.app, "/api/output-files/" + "f" * 32)[0], 404)
        self.assertEqual(http(self.app, "/api/output-files/C:%5Cprivate.xlsx")[0], 404)

    def test_output_listing_exposes_publication_time_for_latest_source_selection(self):
        _path, record = self.publish(
            asset="source:sales_pack", stage="sources", filename="sales_1031.xlsx"
        )
        files = self.store.outputs("monthly_sales", "2026-12")
        self.assertEqual(files[0]["published_at"], record["published_at"])

    def test_latest_publication_wins_and_history_can_filter_by_run(self):
        old, _ = self.publish(root="z-old", launch="a" * 32, content=b"old")
        new, _ = self.publish(root="a-new", launch="b" * 32, content=b"new")
        self.assertEqual(
            self.app.outputs("monthly_sales", "2026-12")[0]["path"], str(new)
        )
        self.assertEqual(
            self.app.outputs("monthly_sales", "2026-12", run_id="a" * 32)[0]["path"],
            str(old),
        )
        # An unrelated legacy file must not hide a known newer publication.
        legacy = (
            self.app.root / "resources/monthly_sales/processed/2026-12/summary.xlsx"
        )
        legacy.parent.mkdir(parents=True)
        legacy.write_bytes(b"legacy")
        files = self.app.outputs("monthly_sales", "2026-12")
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["path"], str(new))

    def test_missing_newest_file_does_not_silently_revert_to_an_older_result(self):
        self.publish(root="old")
        path, record = self.publish(root="new")
        path.unlink()
        files = self.app.outputs("monthly_sales", "2026-12")
        self.assertEqual(len(files), 1)
        self.assertFalse(files[0]["available"])
        with self.assertRaises(FileNotFoundError):
            self.store.download(record["id"])

    def test_redirected_source_cannot_be_downloaded_or_reused(self):
        from unittest.mock import patch

        path, record = self.publish(
            asset="source:sales", stage="sources", filename="sales.xlsx"
        )
        resolve = Path.resolve

        def redirected(candidate, *args, **kwargs):
            # Exercise the path check even on hosts that cannot create real links.
            if candidate == path:
                return path.with_name("other.xlsx")
            return resolve(candidate, *args, **kwargs)

        with patch.object(Path, "resolve", redirected):
            with self.assertRaisesRegex(ValueError, "redirect"):
                self.store.download(record["id"])
            with self.assertRaisesRegex(ValueError, "redirect"):
                self.store.source("monthly_sales", "2026-12", "local", "sales")
            self.assertFalse(
                self.store.outputs("monthly_sales", "2026-12")[0]["available"]
            )

    def test_duplicate_receipt_id_cannot_replace_prior_registration(self):
        from unittest.mock import patch

        path, record = self.publish()
        policy = OutputPolicy.from_dict(record["policy"])
        with patch("report_workbench.outputs.registration.uuid4") as generate:
            generate.return_value.hex = record["id"]
            with self.assertRaises(FileExistsError):
                self.store.publish(
                    policy,
                    "monthly_sales",
                    "2026-12",
                    "local",
                    "summary",
                    "second",
                    [("processed", path)],
                )
        self.assertEqual(self.store.entries(), [record])
        self.assertEqual(self.store.download(record["id"]), path)

    def test_directory_redirect_after_publication_is_not_a_download(self):
        path, record = self.publish()
        moved = path.parent.with_name("moved")
        path.parent.rename(moved)
        directory_link(path.parent, moved)
        with self.assertRaises((ValueError, FileNotFoundError)):
            self.store.download(record["id"])
        self.assertEqual(http(self.app, "/api/output-files/" + record["id"])[0], 404)

    def test_failed_publication_preserves_previous_valid_source(self):
        path, _ = self.publish(
            asset="source:sales_pack", stage="sources", filename="sales_pack.xlsx"
        )
        policy = OutputPolicy(self.root / "new")
        missing = policy.file_path(
            "monthly_sales", "2026-12", "sources", "sales_pack.xlsx"
        )
        with self.assertRaises(FileNotFoundError):
            self.store.publish(
                policy,
                "monthly_sales",
                "2026-12",
                "local",
                "source:sales_pack",
                "b" * 32,
                [("sources", missing)],
            )
        self.assertEqual(
            self.store.source("monthly_sales", "2026-12", "local", "sales_pack"), path
        )

    def test_named_source_reuse_requires_the_configured_filename(self):
        old, _ = self.publish(
            asset="source:sales_pack", stage="sources", filename="sales_pack.xlsx"
        )
        self.assertIsNone(
            self.store.source(
                "monthly_sales", "2026-12", "local", "sales_pack", "Incoming Sales.xlsx"
            )
        )
        new, _ = self.publish(
            root="new",
            asset="source:sales_pack",
            stage="sources",
            filename="Incoming Sales.xlsx",
            content=b"new fetch",
        )
        self.assertEqual(
            self.store.source(
                "monthly_sales", "2026-12", "local", "sales_pack", "Incoming Sales.xlsx"
            ),
            new,
        )
        self.assertEqual(old.read_bytes(), b"complete")

    def test_reconciliation_does_not_attribute_a_newer_file_to_an_old_run(self):
        _, current = self.publish(launch="new")
        self.store.reconcile(
            {
                "id": "older",
                "output_policy": current["policy"],
                "report_id": "monthly_sales",
                "report_location": "local",
                "month": "2026-12",
                "created_at": "2026-12-01T00:00:00+00:00",
                "nodes": {"summary": "SUCCESS"},
                "configuration": {"steps": {"summary": {"type": "dbt_table"}}},
            }
        )
        self.assertEqual(self.store.entries(), [current])

    def test_download_rechecks_the_open_file_after_lookup(self):
        from unittest.mock import patch

        from report_workbench.outputs.downloads import _opened_path

        path, record = self.publish()

        def replace_contents(stream):
            path.write_bytes(b"unexpected")
            return _opened_path(stream)

        with patch(
            "report_workbench.outputs.downloads._opened_path",
            side_effect=replace_contents,
        ):
            self.assertEqual(
                http(self.app, "/api/output-files/" + record["id"])[0], 404
            )

    def test_reconcile_recovers_a_source_with_a_custom_filename(self):
        policy = OutputPolicy(self.root / "new")
        path = policy.file_path(
            "monthly_sales", "2026-12", "sources", "Incoming Sales.xlsx"
        )
        path.parent.mkdir(parents=True)
        path.write_bytes(b"fetched")
        self.store.reconcile(
            {
                "id": "a" * 32,
                "output_policy": policy.as_dict(),
                "report_id": "monthly_sales",
                "report_location": "local",
                "month": "2026-12",
                "created_at": "2026-12-01T00:00:00+00:00",
                "nodes": {"source:sales_pack": "SUCCESS"},
                "configuration": {
                    "sources": {
                        "sales_pack": {
                            "path": "Original.xlsx",
                            "filename_mode": "custom",
                            "output_filename": "Incoming Sales.xlsx",
                        }
                    },
                    "steps": {},
                },
            }
        )
        self.assertEqual(
            self.store.source(
                "monthly_sales", "2026-12", "local", "sales_pack", "Incoming Sales.xlsx"
            ),
            path,
        )

    def test_reconcile_recovers_a_dated_report_using_its_run_month(self):
        policy = OutputPolicy(self.root / "exports")
        path = policy.file_path(
            "monthly_sales", "2026-12", "reports", "Sales_2026-11-30.xlsx"
        )
        path.parent.mkdir(parents=True)
        path.write_bytes(b"published workbook")
        self.store.reconcile(
            {
                "id": "a" * 32,
                "output_policy": policy.as_dict(),
                "report_id": "monthly_sales",
                "report_location": "local",
                "month": "2026-12",
                "created_at": "2027-01-05T00:00:00+00:00",
                "nodes": {"report": "SUCCESS"},
                "configuration": {
                    "steps": {
                        "report": {
                            "type": "excel_report",
                            "output_filename": "Sales_{{ (reporting_period - 1M).business_end:YYYY-MM-DD }}.xlsx",
                        }
                    }
                },
            }
        )
        (receipt,) = self.store.entries()
        self.assertEqual(receipt["name"], "Sales_2026-11-30.xlsx")
        self.assertEqual(self.store.download(receipt["id"]), path)

    def test_reconcile_uses_selected_month_for_original_mode_date_filename(self):
        policy = OutputPolicy(self.root / "new")
        path = policy.file_path(
            "monthly_sales", "2026-10", "sources", "sales_1031.xlsx"
        )
        path.parent.mkdir(parents=True)
        path.write_bytes(b"fetched")
        self.store.reconcile(
            {
                "id": "a" * 32,
                "output_policy": policy.as_dict(),
                "report_id": "monthly_sales",
                "report_location": "local",
                "month": "2026-10",
                "created_at": "2027-01-01T00:00:00+00:00",
                "nodes": {"source:sales_pack": "SUCCESS"},
                "configuration": {
                    "sources": {
                        "sales_pack": {
                            "path": "incoming/sales_{{ reporting_period.calendar_end:MMDD }}.xlsx",
                            "filename_mode": "original",
                        }
                    },
                    "steps": {},
                },
            }
        )
        self.assertEqual(
            self.store.source(
                "monthly_sales", "2026-10", "local", "sales_pack", "sales_1031.xlsx"
            ),
            path,
        )

    def test_reconcile_keeps_scoped_directory_when_resolving_date_filename(self):
        policy = OutputPolicy(self.root / "new")
        path = policy.file_path(
            "monthly_sales", "2026-10", "sources", "sales_1031.xlsx"
        )
        path.parent.mkdir(parents=True)
        path.write_bytes(b"fetched")
        self.store.reconcile(
            {
                "id": "b" * 32,
                "output_policy": policy.as_dict(),
                "report_id": "monthly_sales",
                "report_location": "local",
                "month": "2026-10",
                "created_at": "2027-01-01T00:00:00+00:00",
                "nodes": {"source:sales_pack": "SUCCESS"},
                "configuration": {
                    "sources": {
                        "sales_pack": {
                            "path": "{{ folder }}/sales_{{ reporting_period.calendar_end:MMDD }}.xlsx",
                            "filename_mode": "original",
                        }
                    },
                    "steps": {},
                },
            }
        )
        self.assertEqual(
            self.store.source(
                "monthly_sales", "2026-10", "local", "sales_pack", "sales_1031.xlsx"
            ),
            path,
        )

    def test_legacy_sources_are_reusable_without_a_new_run(self):
        path = self.app.root / "resources/monthly_sales/sources/2026-12/sales_pack.xlsx"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"legacy source")
        self.assertEqual(
            self.store.source("monthly_sales", "2026-12", "local", "sales_pack"), path
        )
        self.assertTrue(
            self.app.outputs("monthly_sales", "2026-12")[0]["url"].startswith("/files/")
        )

    def test_native_adapter_launch_tags_need_not_be_uuid_file_names(self):
        path, _record = self.publish(launch="whole-report")
        self.assertEqual(
            self.store.outputs("monthly_sales", "2026-12", run_id="whole-report")[0][
                "path"
            ],
            str(path),
        )

    def test_unavailable_previous_output_root_does_not_break_run_history(self):
        _path, record = self.publish()
        old_root = self.root / "external"
        moved = self.root / "moved-root"
        old_root.rename(moved)
        directory_link(old_root, moved)
        entry = {
            "id": "a" * 32,
            "output_policy": record["policy"],
            "report_id": "monthly_sales",
            "report_location": "local",
            "month": "2026-12",
            "created_at": "2026-12-01T00:00:00+00:00",
            "nodes": {"summary": "SUCCESS"},
            "configuration": {"steps": {"summary": {"type": "dbt_table"}}},
        }
        self.store.reconcile(entry)
        self.assertFalse(self.store.outputs("monthly_sales", "2026-12")[0]["available"])
