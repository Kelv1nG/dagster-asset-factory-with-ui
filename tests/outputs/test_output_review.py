"""Regression cases from the configurable-output-layout final review."""

import json
import shutil
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

import dagster as dg

from report_workbench.dagster_backend.graphql import DagsterApi
from report_workbench.dagster_backend.models import NativeRun
from report_workbench.execution.context import ReportWorkspace
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.layout import OutputPolicy
from report_workbench.reports.library import write_configuration
from tests.report_helpers import SeededWorkspace as Workspace


class OutputReviewTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = Workspace(Path(directory.name) / "sandbox")
        self.addCleanup(self.app.close)

    def test_managed_extraction_requires_a_registered_fetched_source(self):
        policy = OutputPolicy.from_settings(self.app.root, {})
        path = policy.file_path(
            "monthly_sales", "2026-10", "sources", "sales_pack.xlsx"
        )
        path.parent.mkdir(parents=True)
        path.write_bytes(b"Another analyst owns this unregistered workbook")
        workspace = ReportWorkspace(
            self.app.root / "workspaces",
            "monthly_sales",
            datetime(2026, 10, 1, tzinfo=UTC),
            datetime(2026, 11, 1, tzinfo=UTC),
            output_policy=policy,
            sandbox_path=self.app.root,
        )
        with self.assertRaisesRegex(FileNotFoundError, "[Ff]etch.*first"):
            workspace.fetched_source_path("sales_pack")

    def test_launch_waits_for_an_in_progress_save_before_scanning_originals(self):
        folder = self.app.root / "reports/other_sales"
        shutil.copytree(self.app.root / "reports/monthly_sales", folder)
        config = self.app.report("monthly_sales")["configuration"]
        config["report_id"] = "other_sales"
        write_configuration(folder, config)
        exports = self.app.root.parent / "exports"
        self.app.configure_reports({"output_root": str(exports)})
        original = exports / "monthly_sales/2026-10/sources/sales_pack.xlsx"
        original.parent.mkdir(parents=True)
        original.write_bytes(b"Protected workbook")
        draft = self.app.report("other_sales")
        draft["configuration"]["sources"]["sales_pack"]["path"] = str(original)
        entered, release = threading.Event(), threading.Event()

        def validate(_configuration):
            entered.set()
            if not release.wait(timeout=10):
                raise TimeoutError("Test did not release the report save")

        api = Mock(spec=DagsterApi)
        api.launch.return_value = "native-id"
        now = time.time()
        api.get_run.return_value = NativeRun(
            "native-id", "SUCCESS", {}, now, now, now, ()
        )
        self.app.execution.api = api
        with (
            patch.object(self.app, "validate", validate),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            saved = pool.submit(self.app.save, "other_sales", draft)
            self.assertTrue(entered.wait(timeout=5))
            launched = pool.submit(self.app.launch, "monthly_sales", "2026-10")
            try:
                with self.assertRaises(TimeoutError):
                    launched.result(timeout=0.3)
            finally:
                release.set()
            saved.result(timeout=5)
            with self.assertRaisesRegex(ValueError, "original|overlap"):
                launched.result(timeout=5)
        api.launch.assert_not_called()
        self.assertEqual(original.read_bytes(), b"Protected workbook")

    def test_history_poll_reads_receipts_once_for_all_completed_runs(self):
        store = ArtifactStore(self.app.root)
        policy = OutputPolicy.from_settings(self.app.root, {})
        output = policy.file_path(
            "monthly_sales", "2026-10", "processed", "summary.xlsx"
        )
        output.parent.mkdir(parents=True)
        output.write_bytes(b"Latest complete output")
        for number in range(10):
            launch_id = f"{number:032x}"
            store.publish(
                policy,
                "monthly_sales",
                "2026-10",
                "local",
                "summary",
                launch_id,
                [("processed", output)],
            )
            entry = {
                "id": launch_id,
                "backend": "dagster-api",
                "output_policy": policy.as_dict(),
                "report_id": "monthly_sales",
                "report_location": "local",
                "month": "2026-10",
                "created_at": "2026-12-01T00:00:00+00:00",
                "status": "SUCCESS",
                "submission_state": "accepted",
                "events_complete": True,
                "nodes": {"summary": "SUCCESS"},
                "logs": [],
                "configuration": {"steps": {"summary": {"type": "dbt_table"}}},
            }
            (self.app.root / "runs" / (launch_id + ".json")).write_text(
                json.dumps(entry)
            )
        original_read = Path.read_text
        reads = []

        def read(path, *args, **kwargs):
            if path.parent == store.folder and path.suffix == ".json":
                reads.append(path)
            return original_read(path, *args, **kwargs)

        with patch.object(Path, "read_text", read):
            runs = self.app.runs()
        self.assertEqual(len(runs), 10)
        self.assertLessEqual(
            len(reads),
            10,
            "Receipt reads must grow with publications, not runs times publications",
        )

    def workspace(self, sandbox=None, policy=None):
        sandbox = sandbox or self.app.root
        return ReportWorkspace(
            sandbox / "workspaces",
            "monthly_sales",
            datetime(2026, 12, 1, tzinfo=UTC),
            datetime(2027, 1, 1, tzinfo=UTC),
            output_policy=policy or OutputPolicy.from_settings(sandbox, {}),
            sandbox_path=sandbox,
        )

    def test_a_named_source_cannot_reuse_a_direct_extraction_snapshot(self):
        workspace = self.workspace()
        path = workspace.source_path("raw_source")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"Direct-path extraction snapshot")
        ArtifactStore(self.app.root).publish(
            workspace.output_policy,
            "monthly_sales",
            "2026-12",
            "local",
            "raw",
            "a" * 32,
            [("sources", path)],
        )
        with self.assertRaisesRegex(FileNotFoundError, "[Ff]etch.*first"):
            workspace.fetched_source_path("raw_source")

    def test_a_source_read_is_not_registered_as_an_extraction_publication(self):
        workspace = self.workspace()
        source = workspace.source_path("raw_source")
        preview = workspace.inputs_dir / "raw.xlsx"
        source.parent.mkdir(parents=True)
        preview.parent.mkdir(parents=True)
        source.write_bytes(b"Fetched named source")
        preview.write_bytes(b"Extracted table")
        workspace.record_publications(
            {"source_path": str(source), "preview_path": str(preview)},
            dg.AssetKey(["monthly_sales", "raw"]),
            "a" * 32,
        )
        self.assertEqual(
            [
                item["stage"]
                for item in ArtifactStore(self.app.root).outputs(
                    "monthly_sales", "2026-12", run_id="a" * 32
                )
            ],
            ["inputs"],
        )

    def test_stage_directory_occupied_by_a_file_is_rejected_before_launch(self):
        directory = self.app.root / "output/monthly_sales/2026-12/reports"
        directory.parent.mkdir(parents=True)
        directory.write_bytes(b"An existing regular file")
        with self.assertRaisesRegex(ValueError, "directory|folder"):
            self.app.configure_reports({})

    def test_workbook_destination_occupied_by_a_directory_is_rejected(self):
        destination = (
            self.app.root / "output/monthly_sales/2026-12/reports/monthly_sales.xlsx"
        )
        destination.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "workbook|file|directory"):
            self.app.configure_reports({})

    def test_another_sandbox_cannot_claim_published_output_directories(self):
        workspace = self.workspace()
        path = workspace.processed_dir / "summary.xlsx"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"First analyst output")
        ArtifactStore(self.app.root).publish(
            workspace.output_policy,
            "monthly_sales",
            "2026-12",
            "local",
            "summary",
            "a" * 32,
            [("processed", path)],
        )
        other = Workspace(self.app.root.parent / "other-sandbox")
        self.addCleanup(other.close)
        with self.assertRaisesRegex(ValueError, "owned|another sandbox|belongs"):
            other.configure_reports({"output_root": str(self.app.root / "output")})
        self.assertEqual(path.read_bytes(), b"First analyst output")

    def test_first_publication_claim_is_exclusive_between_sandboxes(self):
        other = Workspace(self.app.root.parent / "other-sandbox")
        self.addCleanup(other.close)
        policy = OutputPolicy(self.app.root.parent / "exports")
        barrier = threading.Barrier(2)

        def claim(sandbox):
            barrier.wait(timeout=5)
            try:
                self.workspace(sandbox, policy).create()
            except ValueError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(claim, [self.app.root, other.root]))
        self.assertEqual(outcomes.count(True), 1)

    def test_an_unregistered_existing_workbook_is_not_adopted_by_preflight(self):
        workspace = self.workspace()
        destination = workspace.report_path("monthly_sales.xlsx")
        destination.parent.mkdir(parents=True)
        destination.write_bytes(b"Unrelated existing workbook")
        with self.assertRaisesRegex(ValueError, "owned|unregistered|existing"):
            self.app.configure_reports({})

    def test_legal_windows_root_with_literal_braces_can_be_used(self):
        policy = OutputPolicy(self.app.root.parent / "Team {Finance}")
        self.assertEqual(
            policy.directory("monthly_sales", "2026-12", "reports"),
            self.app.root.parent / "Team {Finance}/monthly_sales/2026-12/reports",
        )
