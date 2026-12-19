"""Exercise report-level period selection and isolated native outputs."""

import tempfile
import unittest
from pathlib import Path

import duckdb
from fastapi.testclient import TestClient

from report_workbench.api.app import create_app
from tests.report_helpers import SeededWorkspace


class ReportPeriodsTest(unittest.TestCase):
    def test_historical_periods(self):
        from report_workbench.dagster_backend.execution import validate_run_period

        for kind, first, july, prior in (
            ("daily", "2026-01-01", "2026-07-15", "2025-12-31"),
            ("monthly", "2026-01", "2026-07", "2025-12"),
            ("quarterly", "2026-Q1", "2026-Q3", "2025-Q4"),
            ("annual", "2026", "2026", "2025"),
        ):
            with self.subTest(kind=kind):
                validate_run_period(first, kind)
                validate_run_period(july, kind)
                with self.assertRaises(ValueError):
                    validate_run_period(prior, kind)

    def test_quarter_and_year_render_for_their_calendar_end_dates(self):
        with tempfile.TemporaryDirectory(prefix="wb-period-") as directory:
            root = Path(directory)
            workspace = SeededWorkspace(root)
            try:
                report = "single_row_report"
                model = workspace.report(report)["sql"]["selected_region"]
                for period_type, period, start in (
                    ("quarterly", "2026-Q4", "2026-10-01"),
                    ("annual", "2026", "2026-01-01"),
                ):
                    with self.subTest(period_type=period_type):
                        draft = workspace.report(report)
                        draft["configuration"]["period_type"] = period_type
                        draft["configuration"]["steps"]["report"]["output_filename"] = (
                            "sales_{{ reporting_period.calendar_end:YYYY-MM-DD }}.xlsx"
                        )
                        draft["sql"]["selected_region"] = (
                            "select *, '{{ var(\"partition_start\") }}' as period_start, "
                            "'{{ var(\"partition_end\") }}' as period_end "
                            f"from ({model.strip().rstrip(';')}) as selected"
                        )
                        workspace.save(report, draft)
                        with self.assertRaisesRegex(ValueError, period_type):
                            workspace.launch(report, "2026-10")
                        launch = workspace.launch(report, period)
                        run = workspace.wait_for_run(launch["id"])
                        self.assertEqual(run["status"], "SUCCESS", run.get("console"))
                        database = root / "workspaces" / report / period / "data.duckdb"
                        self.assertTrue(database.is_file())
                        with duckdb.connect(
                            str(database), read_only=True
                        ) as connection:
                            row = connection.execute(
                                "select period_start, period_end from processed.selected_region"
                            ).fetchone()
                        self.assertEqual(row, (start, "2027-01-01"))
                        self.assertIn(
                            "sales_2026-12-31.xlsx",
                            [
                                file["name"]
                                for file in workspace.outputs(report, period)
                            ],
                        )
            finally:
                workspace.close()

    def test_daily_runs_publish_to_separate_databases_and_outputs(self):
        with tempfile.TemporaryDirectory(prefix="wb-period-") as directory:
            root = Path(directory)
            workspace = SeededWorkspace(root)
            self.addCleanup(workspace.close)
            report = "single_row_report"
            draft = workspace.report(report)
            draft["configuration"]["period_type"] = "daily"
            draft["configuration"]["steps"]["report"]["output_filename"] = (
                "sales_{{ reporting_period.calendar_end:YYYY-MM-DD }}.xlsx"
            )
            with TestClient(create_app(workspace)) as client:
                result = client.put(f"/api/report?report={report}", json=draft)
                self.assertEqual(result.status_code, 200, result.text)
                try:
                    for period in ("2026-10-03", "2026-10-02"):
                        result = client.post(
                            "/api/runs", json={"report_id": report, "month": period}
                        )
                        self.assertEqual(result.status_code, 200, result.text)
                        run = workspace.wait_for_run(result.json()["id"])
                        self.assertEqual(run["status"], "SUCCESS", run.get("console"))
                        path = root / "workspaces" / report / period / "data.duckdb"
                        self.assertTrue(path.is_file(), path)
                        self.assertIn(
                            f"sales_{period}.xlsx",
                            [
                                file["name"]
                                for file in workspace.outputs(report, period)
                            ],
                        )
                    self.assertFalse(
                        (
                            root / "workspaces" / report / "2026-10" / "data.duckdb"
                        ).exists()
                    )
                finally:
                    workspace.close()

    def test_create_saves_the_selected_report_period_type(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = SeededWorkspace(Path(directory))
            try:
                with TestClient(create_app(workspace)) as client:
                    for period_type in ("quarterly", "annual"):
                        response = client.post(
                            "/api/reports/create",
                            json={"report_id": period_type, "period_type": period_type},
                        )
                        self.assertEqual(response.status_code, 200, response.text)
                        saved = client.get(f"/api/report?report={period_type}").json()
                        self.assertEqual(
                            saved["configuration"].get("period_type"), period_type
                        )
            finally:
                workspace.close()
