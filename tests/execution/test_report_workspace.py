import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from report_workbench.execution.context import ReportWorkspace
from report_workbench.outputs.layout import OutputPolicy
from tests.report_helpers import directory_link


class ReportWorkspaceTest(unittest.TestCase):
    def test_named_source_filename_obeys_managed_output_path_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = ReportWorkspace(
                root / "runtime",
                "sales",
                datetime(2026, 10, 1, tzinfo=UTC),
                datetime(2026, 11, 1, tzinfo=UTC),
                output_policy=OutputPolicy(root / "output"),
            )
            with self.assertRaisesRegex(ValueError, "too long"):
                target.source_path("pack", "x" * 240 + ".xlsx")

    def test_a_month_directory_cannot_redirect_to_another_month(self):
        for stage in ("sources", "inputs", "processed", "reports"):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                storage = root / "published"
                november = storage / stage / "2026-11"
                november.mkdir(parents=True)
                original = november / "previous.xlsx"
                original.write_bytes(b"November result")
                directory_link(storage / stage / "2026-10", november)
                target = ReportWorkspace(
                    root / "runtime",
                    "sales",
                    datetime(2026, 10, 1, tzinfo=UTC),
                    datetime(2026, 11, 1, tzinfo=UTC),
                    storage_path=storage,
                )
                with self.assertRaisesRegex(ValueError, "escapes|redirect"):
                    target.create()
                self.assertEqual(original.read_bytes(), b"November result")

    def test_published_storage_is_separate_from_the_working_database(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = ReportWorkspace(
                root / "runtime",
                "sales",
                datetime(2026, 10, 1, tzinfo=UTC),
                datetime(2026, 11, 1, tzinfo=UTC),
                storage_path=root / "published" / "sales",
            )
            target.create()
            self.assertEqual(
                target.database_path, root / "runtime/sales/2026-10/data.duckdb"
            )
            self.assertEqual(
                target.source_path("pack"),
                root / "published/sales/sources/2026-10/pack.xlsx",
            )
            self.assertEqual(target.inputs_dir, root / "published/sales/inputs/2026-10")
            self.assertEqual(
                target.processed_dir, root / "published/sales/processed/2026-10"
            )
            self.assertEqual(
                target.report_path("sales.xlsx"),
                root / "published/sales/reports/2026-10/sales.xlsx",
            )
            with self.assertRaises(ValueError):
                target.source_path("../escape")

    def test_directory_link_cannot_redirect_published_files_outside_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            storage = root / "published"
            storage.mkdir()
            outside = root / "outside"
            outside.mkdir()
            directory_link(storage / "sources", outside)
            target = ReportWorkspace(
                root / "runtime",
                "sales",
                datetime(2026, 10, 1, tzinfo=UTC),
                datetime(2026, 11, 1, tzinfo=UTC),
                storage_path=storage,
            )
            with self.assertRaisesRegex(ValueError, "escapes"):
                target.create()

    def test_report_and_month_select_separate_databases(self):
        with tempfile.TemporaryDirectory() as directory:
            october = ReportWorkspace(
                Path(directory),
                "monthly_sales",
                datetime(2026, 10, 1, tzinfo=UTC),
                datetime(2026, 11, 1, tzinfo=UTC),
            )
            november = ReportWorkspace(
                Path(directory),
                "monthly_sales",
                datetime(2026, 11, 1, tzinfo=UTC),
                datetime(2026, 12, 1, tzinfo=UTC),
            )
            other = ReportWorkspace(
                Path(directory),
                "other_report",
                datetime(2026, 10, 1, tzinfo=UTC),
                datetime(2026, 11, 1, tzinfo=UTC),
            )
            self.assertEqual(
                october.database_path,
                Path(directory) / "monthly_sales/2026-10/data.duckdb",
            )
            self.assertEqual(
                len(
                    {october.database_path, november.database_path, other.database_path}
                ),
                3,
            )
            october.create()
            self.assertTrue(october.inputs_dir.is_dir())
            self.assertTrue(october.processed_dir.is_dir())
            self.assertTrue(october.reports_dir.is_dir())

    def test_invalid_report_names_and_output_paths_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            for name in ("../other", "/absolute", "a/b", "..", ""):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    ReportWorkspace(
                        Path(directory),
                        name,
                        datetime(2026, 10, 1, tzinfo=UTC),
                        datetime(2026, 11, 1, tzinfo=UTC),
                    )
            workspace = ReportWorkspace(
                Path(directory),
                "sales",
                datetime(2026, 10, 1, tzinfo=UTC),
                datetime(2026, 11, 1, tzinfo=UTC),
            )
            for name in (
                "../outside.xlsx",
                "/outside.xlsx",
                "nested/report.xlsx",
                r"nested\Sales Report.xlsx",
                "Sales Report.xls",
                "Sales: Report.xlsx",
                "~$Sales Report.xlsx",
                "CON.xlsx",
            ):
                with self.subTest(filename=name), self.assertRaises(ValueError):
                    workspace.report_path(name)
