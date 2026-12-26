"""Header dates are relative to the selected report month, never execution time."""

import unittest
from datetime import date

from report_workbench.domain.business_calendar import BusinessCalendar
from report_workbench.reports import period_headers
from report_workbench.reports.period_headers import resolve_period_header


class PeriodHeaderTest(unittest.TestCase):
    def test_workbook_path_uses_the_same_month_rules_as_headers(self):
        self.assertEqual(
            period_headers.resolve_period_path(
                r"\\server\share\{{ reporting_period.calendar_end:MMDD }}"
                r"\sales_{{ (reporting_period - 1M).business_end:MMDDYYYY }}.xlsx",
                date(2026, 10, 1),
            ),
            r"\\server\share\1031\sales_09302026.xlsx",
        )

    def test_workbook_path_errors_name_the_path_and_reject_bare_period(self):
        path = "incoming/{{ reporting_period:MMDD }}/sales.xlsx"
        with self.assertRaises(ValueError) as caught:
            period_headers.resolve_period_path(path, date(2026, 10, 1))
        self.assertIn("workbook path", str(caught.exception))
        self.assertIn(path, str(caught.exception))

    def test_literal_headers_are_unchanged(self):
        for header in ("Amount", "HEADER {notes}", "=Sales", "", "123"):
            self.assertEqual(resolve_period_header(header, date(2026, 10, 1)), header)

    def test_two_dates_are_injected_into_surrounding_text(self):
        self.assertEqual(
            resolve_period_header(
                "my HEADER {{ (reporting_period - 1M).business_end:MMDDYYYY }}"
                " - {{ reporting_period.business_end:MMDDYYYY }}",
                date(2026, 10, 1),
            ),
            "my HEADER 09302026 - 10302026",
        )

    def test_calendar_end_and_supported_format_tokens(self):
        for pattern, expected in (
            ("MMDDYYYY", "10312026"),
            ("DD/MM/YYYY", "31/10/2026"),
            ("YYYY-MM-DD", "2026-10-31"),
            ("DD.MM.YY", "31.10.26"),
            ("YYYY_MM", "2026_10"),
            ("MM YYYY", "10 2026"),
        ):
            with self.subTest(pattern=pattern):
                self.assertEqual(
                    resolve_period_header(
                        "{{ reporting_period.calendar_end:" + pattern + " }}",
                        date(2026, 10, 15),
                    ),
                    expected,
                )

    def test_offsets_cross_years_and_respect_leap_years(self):
        for reference, expression, expected in (
            (date(2026, 1, 1), "(reporting_period - 1M)", "2025-12-31"),
            (date(2026, 10, 1), "(reporting_period + 4M)", "2027-02-28"),
            (date(2024, 3, 31), "(reporting_period - 1M)", "2024-02-29"),
            (date(2026, 10, 1), "(reporting_period - 5M)", "2026-05-31"),
            (date(2026, 10, 1), "( reporting_period+0M )", "2026-10-31"),
        ):
            with self.subTest(reference=reference, expression=expression):
                self.assertEqual(
                    resolve_period_header(
                        "{{ " + expression + ".calendar_end:YYYY-MM-DD }}", reference
                    ),
                    expected,
                )

    def test_period_start_and_shifted_business_start(self):
        from report_workbench.domain.periods import ReportPeriod

        self.assertEqual(
            resolve_period_header(
                "{{ reporting_period.calendar_start:YYYY-MM-DD }} / "
                "{{ (reporting_period + 1M).business_start:YYYY-MM-DD }}",
                ReportPeriod.parse("2026-Q4"),
                BusinessCalendar(holidays=[date(2027, 1, 1)]),
            ),
            "2026-10-01 / 2027-01-04",
        )

    def test_month_shift_precedes_business_adjustment(self):
        self.assertEqual(
            resolve_period_header(
                "{{ (reporting_period - 1M).business_end:YYYY-MM-DD }}",
                date(2026, 11, 1),
            ),
            "2026-10-30",
        )

    def test_injected_calendar_skips_holidays_only_for_business_end(self):
        self.assertEqual(
            resolve_period_header(
                "{{ reporting_period.business_end:YYYY-MM-DD }} / "
                "{{ reporting_period.calendar_end:YYYY-MM-DD }}",
                date(2026, 10, 1),
                BusinessCalendar(holidays=[date(2026, 10, 30)]),
            ),
            "2026-10-29 / 2026-10-31",
        )

    def test_invalid_expressions_and_formats_fail_with_header_context(self):
        for expression in (
            "reporting_period.business_end:asdfasdf",
            "reporting_period.business_end:mmddyyy",
            "reporting_period.business_end:MMDDYYY",
            "reporting_period.business_end:",
            "reporting_period.business_end:---",
            "reporting_period.business_end:%Y%m%d",
            "reporting_period.business_end",
            "reporting_period.month_end:MMDDYYYY",
            "current_month.business_end:MMDDYYYY",
            "(reporting_period - 1D).business_end:MMDDYYYY",
            "(reporting_period - 1.5M).business_end:MMDDYYYY",
            "reporting_period - 1M.business_end:MMDDYYYY",
            "(reporting_period - 1M - 1M).business_end:MMDDYYYY",
            "reporting_period.__class__:MMDDYYYY",
            "__import__('os').getcwd()",
        ):
            with self.subTest(expression=expression):
                header = "Sales {{ " + expression + " }}"
                with self.assertRaises(ValueError) as caught:
                    resolve_period_header(header, date(2026, 10, 1))
                self.assertIn(header, str(caught.exception))

    def test_unbalanced_and_nested_delimiters_are_rejected(self):
        for header in (
            "Sales {{ reporting_period.business_end:MMDDYYYY",
            "Sales reporting_period.business_end:MMDDYYYY }}",
            "Sales {{ {{ reporting_period.business_end:MMDDYYYY }} }}",
            "{{ reporting_period.business_end:MMDDYYYY }} {{",
        ):
            with self.subTest(header=header), self.assertRaises(ValueError):
                resolve_period_header(header, date(2026, 10, 1))

    def test_offsets_outside_supported_date_range_are_rejected(self):
        for expression in (
            "(reporting_period - 999999M)",
            "(reporting_period + 999999M)",
            "(reporting_period + " + "9" * 5000 + "M)",
        ):
            with (
                self.subTest(expression=expression[:60]),
                self.assertRaisesRegex(ValueError, "[Hh]eader"),
            ):
                resolve_period_header(
                    "{{ " + expression + ".calendar_end:YYYY-MM-DD }}",
                    date(2026, 10, 1),
                )
