import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from report_workbench.reports.period_headers import resolve_period_path
from tools.infer_path import infer_path, main


class InferPathTest(unittest.TestCase):
    def test_month_range_preserves_unrelated_folder(self):
        path = "2018/assdsfsdfsdf/file_20261001_20261031.xlsx"
        template, notes = infer_path(path)
        self.assertEqual(
            template,
            "2018/assdsfsdfsdf/file_{{ reporting_period.calendar_start:YYYYMMDD }}"
            "_{{ reporting_period.calendar_end:YYYYMMDD }}.xlsx",
        )
        self.assertIn("2018", " ".join(notes))
        self.assertEqual(infer_path(template)[0], template)
        self.assertEqual(resolve_period_path(template, date(2026, 10, 1)), path)
        self.assertEqual(
            resolve_period_path(template, date(2024, 2, 1)),
            "2018/assdsfsdfsdf/file_20240201_20240229.xlsx",
        )

    def test_network_folders_and_weekday_end(self):
        path = r"\\server\Shared Reports\2026\10\sales_2026-10-30.xlsx"
        template, _ = infer_path(path)
        self.assertIn("{{ reporting_period.business_end:YYYY-MM-DD }}", template)
        self.assertEqual(resolve_period_path(template, date(2026, 10, 1)), path)
        self.assertEqual(
            resolve_period_path(template, date(2026, 11, 1)),
            r"\\server\Shared Reports\2026\11\sales_2026-11-30.xlsx",
        )

    def test_year_and_month_formats(self):
        for path, expected in (
            ("2026/sales.xlsx", "2027/sales.xlsx"),
            ("2026/sales_202610.xlsx", "2027/sales_202702.xlsx"),
            ("2026-10/sales.xlsx", "2027-02/sales.xlsx"),
            ("sales_10.01.2026_10.31.2026", "sales_02.01.2027_02.28.2027"),
            ("sales_01-10-2026_31-10-2026", "sales_01-02-2027_28-02-2027"),
        ):
            with self.subTest(path=path):
                template, _ = infer_path(path)
                self.assertEqual(resolve_period_path(template, date(2026, 10, 1)), path)
                self.assertEqual(
                    resolve_period_path(template, date(2027, 2, 1)), expected
                )

    def test_ambiguous_date_needs_context(self):
        path = "file_01-10-2026.xlsx"
        self.assertEqual(infer_path(path)[0], path)
        template, _ = infer_path(path, period=date(2026, 10, 1))
        self.assertIn("{{ reporting_period.calendar_start:DD-MM-YYYY }}", template)

    def test_end_date_establishes_order_for_january_first(self):
        template, _ = infer_path("file_01012026_31012026.xlsx")
        self.assertEqual(
            resolve_period_path(template, date(2026, 4, 1)),
            "file_01042026_30042026.xlsx",
        )

    def test_offsets_and_business_start(self):
        path = "file_20251231_20260101.xlsx"
        template, _ = infer_path(path)
        self.assertIn("{{ (reporting_period - 1M).calendar_end:YYYYMMDD }}", template)
        self.assertEqual(resolve_period_path(template, date(2026, 1, 1)), path)
        template, _ = infer_path("file_2026_02_02.xlsx", period=date(2026, 1, 1))
        self.assertIn(
            "{{ (reporting_period + 1M).business_start:YYYY_MM_DD }}", template
        )

    def test_unsupported_dates_and_existing_expressions_are_untouched(self):
        for path in (
            "sales_20260229_2026-13-01.xlsx",
            "sales_20261015.xlsx",
            "account_1202610319.xlsx",
            "{{ run.variant }}/{{ reporting_period.calendar_end:YYYYMMDD }}",
            "sales_{{ something_20261031 }}.xlsx",
        ):
            with self.subTest(path=path):
                self.assertEqual(infer_path(path)[0], path)

    def test_standalone_clipboard_input_and_clean_stdout(self):
        script = Path(__file__).resolve().parents[2] / "tools" / "infer_path.py"
        result = subprocess.run(
            [sys.executable, "-IS", str(script)],
            input='"2018/My Reports/file_20261031.xlsx"\n',
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(
            result.stdout,
            "2018/My Reports/file_{{ reporting_period.calendar_end:YYYYMMDD }}.xlsx\n",
        )
        self.assertIn("2018", result.stderr)


class InteractivePathTest(unittest.TestCase):
    def session(self, lines, *args, copy_error=None):
        out, err = StringIO(), StringIO()
        with (
            patch.object(sys, "argv", ["infer_path.py", *args]),
            patch.object(sys, "platform", "win32"),
            patch.object(sys.stdin, "isatty", return_value=True),
            redirect_stdout(out),
            redirect_stderr(err),
            patch.object(out, "isatty", return_value=True),
            patch("builtins.input", side_effect=lines),
            patch("tools.infer_path.copy_template", side_effect=copy_error) as copy,
        ):
            main()
        return (
            out.getvalue(),
            err.getvalue(),
            [call.args[0] for call in copy.call_args_list],
        )

    def test_repeat_until_exit_with_independent_months(self):
        out, _, copied = self.session(
            [
                "",
                '"C:\\Shared Reports\\file_20261031.xlsx"',
                "file_20240201.xlsx",
                "exit",
            ]
        )
        self.assertEqual(
            copied,
            [
                r"C:\Shared Reports\file_{{ reporting_period.calendar_end:YYYYMMDD }}.xlsx",
                "file_{{ reporting_period.calendar_start:YYYYMMDD }}.xlsx",
            ],
        )
        for result in copied:
            self.assertIn(result, out)

    def test_fixed_period_with_copy_disabled(self):
        out, _, copied = self.session(
            ["01-10-2026", "20260930", EOFError], "--period", "2026-10", "--no-copy"
        )
        self.assertIn("{{ reporting_period.calendar_start:DD-MM-YYYY }}", out)
        self.assertIn("{{ (reporting_period - 1M).calendar_end:YYYYMMDD }}", out)
        self.assertFalse(copied)

    def test_clipboard_failure_does_not_interrupt_session(self):
        out, err, copied = self.session(
            ["20261031", "plain.xlsx", KeyboardInterrupt], copy_error=OSError("busy")
        )
        self.assertEqual(copied, ["{{ reporting_period.calendar_end:YYYYMMDD }}"])
        self.assertIn("clipboard", err.lower())
        self.assertIn("plain.xlsx", out)

    def test_argument_stays_one_shot(self):
        out, _, copied = self.session([], "20261031")
        self.assertEqual(out, "{{ reporting_period.calendar_end:YYYYMMDD }}\n")
        self.assertFalse(copied)
