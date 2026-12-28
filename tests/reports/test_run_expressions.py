"""The same selected period must drive workbook cells and runtime settings."""

import tempfile
import unittest
from datetime import UTC, date, datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook

from report_workbench.components.excel_report import ExcelReportStep
from report_workbench.domain.business_calendar import BusinessCalendar
from report_workbench.domain.periods import ReportPeriod
from report_workbench.execution.context import ReportWorkspace
from report_workbench.reports.period_headers import (
    resolve_period_header,
    resolve_raw_period_path,
    resolve_report_filename,
)


class RunExpressionsTest(unittest.TestCase):
    def setUp(self):
        self.period = ReportPeriod.parse("2026-02-26")

    def test_workbook_and_settings_agree_without_connected_tables(self):
        cases = {
            '{{ run.period.calendar_end | date("MMMM D, YYYY") }}': "February 26, 2026",
            '{{ run.period.calendar_end | date("MMM D, YYYY") }}': "Feb 26, 2026",
            '{{ run.period.calendar_end | date("MM-DD-YYYY") }}': "02-26-2026",
            "{{ run.period.calendar_end | date('DDDD, M/D/YY') }}": "Thursday, 2/26/26",
            "{{ run.period.key }} - {{ run.variant }}": "2026-02-26 - PH",
            "{{ run.quarter.label }} / {{ run.previous_quarter.label }}": "Q1 2026 / Q4 2025",
            "{{ run.quarter.number }}Q{{ run.quarter.year }}": "1Q2026",
            '{{ run.quarter.calendar_start | date("YYYYMMDD") }}': "20260101",
            '{{ run.previous_quarter.calendar_end | date("YYYY-MM-DD") }}': "2025-12-31",
        }
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            workspace = ReportWorkspace(
                root,
                "sales",
                datetime(2026, 2, 26, tzinfo=UTC),
                datetime(2026, 2, 27, tzinfo=UTC),
                period_type="daily",
                variant="PH",
            )
            template = Workbook()
            template.active.append(["{{ run.period.calendar_end }}", *cases])
            template.active["A1"].number_format = "mmmm d, yyyy"
            template.save(root / "template.xlsx")
            template.close()
            step = ExcelReportStep(
                template_path="template.xlsx", output_filename="out.xlsx"
            )
            result = step.run(workspace, "report", root)
            self.assertEqual(result["diagnostic_count"], 0)
            book = load_workbook(Path(str(result["report_path"])))
            try:
                day, *text = next(book.active.values)
                self.assertEqual(day.date(), self.period.last_day)
                self.assertEqual(text, list(cases.values()))
            finally:
                book.close()
        for expression, expected in cases.items():
            with self.subTest(expression=expression):
                self.assertEqual(
                    resolve_period_header(expression, self.period, variant="PH"),
                    expected,
                )

    def test_calendar_and_business_boundaries(self):
        for key, expected in [
            ("2024-02", "2024-02-29 2024-02-29 2024-Q1 2024-03-31"),
            ("2026-02", "2026-02-28 2026-02-26 2026-Q1 2026-03-31"),
            ("2026-Q2", "2026-06-30 2026-06-30 2026-Q2 2026-06-30"),
            ("2026", "2026-12-31 2026-12-31 2026-Q4 2026-12-31"),
            ("0001-01", "0001-01-31 0001-01-31 0001-Q1 0001-03-31"),
        ]:
            with self.subTest(key=key):
                self.assertEqual(
                    resolve_period_header(
                        "{{ run.period.calendar_end }} {{ run.period.business_end }} "
                        "{{ run.quarter.key }} {{ run.quarter.calendar_end }}",
                        ReportPeriod.parse(key),
                        BusinessCalendar([date(2026, 2, 27)]),
                    ),
                    expected,
                )

    def test_paths_keep_scoped_expressions_and_validate_final_name(self):
        filename = 'Exposure_{{ run.variant }}_{{ run.quarter.key }}_{{ run.period.calendar_end | date("YYYYMMDD") }}.xlsx'
        self.assertEqual(
            resolve_report_filename(filename, self.period, variant="PH"),
            "Exposure_PH_2026-Q1_20260226.xlsx",
        )
        self.assertEqual(
            resolve_raw_period_path(
                "{{ root }}/{{ run.previous_quarter.key }}/{{ reporting_period.calendar_end:MMDD }}",
                self.period,
            ),
            "{{ root }}/2025-Q4/0226",
        )
        with self.assertRaisesRegex(ValueError, "Invalid Windows"):
            resolve_report_filename(
                filename.replace("YYYYMMDD", "MM/DD/YYYY"), self.period, variant="PH"
            )

    def test_reject_invalid_fields_and_filters(self):
        for token in [
            "run.quarter.unknown",
            "run.period.label",
            "run.period.__class__",
            'run.quarter.number | date("YYYY")',
            'run.variant | date("MM")',
            'run.period.calendar_end | date("YYY")',
            "run.period.calendar_end | date(other)",
            'run.period.calendar_end | date("MM") | upper',
            "run.period.calendar_end()",
        ]:
            with (
                self.subTest(token=token),
                self.assertRaisesRegex(ValueError, "Invalid header"),
            ):
                resolve_period_header("{{ " + token + " }}", self.period, variant="PH")
