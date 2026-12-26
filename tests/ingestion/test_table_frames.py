"""Contract tests at the reader → Polars boundary, using generated native tables."""

# Excel cells require timezone-naive datetimes; these fixtures test that contract.
# ruff: noqa: DTZ001

import tempfile
import unittest
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

import duckdb
from excel_data_reader import ExcelReader
from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table


def extracted_table(headers, rows):
    """Extract a narrow workbook fixture with the supplied headers and rows."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "input.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Data"
        sheet.append(headers)
        for row in rows:
            sheet.append(row)
        sheet.add_table(
            Table(
                displayName="Example",
                ref=f"A1:{get_column_letter(len(headers))}{len(rows) + 1}",
            )
        )
        workbook.save(path)
        workbook.close()
        with ExcelReader.open(path) as reader:
            return reader.get_table("Example", sheet="Data")


class TableFramesTest(unittest.TestCase):
    def test_inference_scans_later_rows_and_preserves_values(self):
        import polars as pl

        from report_workbench.ingestion.frames import table_frame

        table = extracted_table(
            ["amount", "active", "recorded"],
            [(1, True, datetime(2026, 10, 1, tzinfo=None))] * 101
            + [(1.5, False, datetime(2026, 10, 2, tzinfo=None))],
        )
        frame = table_frame(table, {})
        self.assertEqual(frame.schema["amount"], pl.Float64)
        self.assertEqual(frame.schema["active"], pl.Boolean)
        self.assertEqual(frame.schema["recorded"], pl.Datetime("us"))
        self.assertEqual(
            frame.row(101), (1.5, False, datetime(2026, 10, 2, tzinfo=None))
        )

    def test_partial_overrides_preserve_column_order_and_original_names(self):
        import polars as pl

        from report_workbench.ingestion.frames import table_frame

        table = extracted_table(
            ["Order ID", 'a"b', "amount"], [("001", "=literal", 12.5)]
        )
        frame = table_frame(table, {"amount": "DECIMAL(18,2)"})
        self.assertEqual(frame.columns, ["Order ID", 'a"b', "amount"])
        self.assertEqual(frame.schema["amount"], pl.Decimal(18, 2))
        self.assertEqual(frame.row(0), ("001", "=literal", Decimal("12.50")))

    def test_empty_and_null_columns_have_documented_fallbacks(self):
        import polars as pl

        from report_workbench.ingestion.frames import ArrowFrame, table_frame

        for rows in ([], [(None, None)]):
            with self.subTest(rows=rows):
                frame = table_frame(
                    extracted_table(["unknown", "amount"], rows),
                    {"amount": "DECIMAL(18,2)"},
                )
                self.assertEqual(
                    frame.schema, {"unknown": pl.String, "amount": pl.Decimal(18, 2)}
                )
                self.assertEqual(frame.height, len(rows))
                with duckdb.connect() as connection:
                    connection.register("source", ArrowFrame(frame))
                    connection.execute("CREATE TABLE stored AS SELECT * FROM source")
                    self.assertEqual(
                        [
                            (row[0], row[1])
                            for row in connection.execute("DESCRIBE stored").fetchall()
                        ],
                        [("unknown", "VARCHAR"), ("amount", "DECIMAL(18,2)")],
                    )
                    self.assertEqual(
                        connection.execute("SELECT * FROM stored").fetchall(), rows
                    )

    def test_null_fallback_treats_special_headers_as_literal_names(self):
        import polars as pl

        from report_workbench.ingestion.frames import ArrowFrame, table_frame

        for header in ("*", "^price$"):
            with self.subTest(header=header):
                frame = table_frame(
                    extracted_table([header, "price"], [(None, 1.25)]),
                    {"price": "DECIMAL(18,2)"},
                )
                self.assertEqual(
                    frame.schema, {header: pl.String, "price": pl.Decimal(18, 2)}
                )
                with duckdb.connect() as connection:
                    connection.register("source", ArrowFrame(frame))
                    self.assertEqual(
                        connection.execute("SELECT * FROM source").fetchall(),
                        [(None, Decimal("1.25"))],
                    )

    def test_mixed_text_is_inferred_without_parsing_strings(self):
        import polars as pl

        from report_workbench.ingestion.frames import table_frame

        frame = table_frame(
            extracted_table(
                ["identifier", "date_text"], [(1, "2026-10-01"), ("X", "2026-10-02")]
            ),
            {},
        )
        self.assertEqual(
            frame.schema, {"identifier": pl.String, "date_text": pl.String}
        )
        self.assertEqual(
            frame.to_dicts(),
            [
                {"identifier": "1", "date_text": "2026-10-01"},
                {"identifier": "X", "date_text": "2026-10-02"},
            ],
        )

    def test_declared_types_map_to_expected_polars_schema(self):
        import polars as pl

        from report_workbench.ingestion.frames import ArrowFrame, table_frame

        frame = table_frame(
            extracted_table(
                ["text", "date", "integer", "big", "double", "flag", "money"],
                [
                    (
                        "001",
                        datetime(2026, 10, 1, tzinfo=None),
                        "2",
                        3,
                        1.25,
                        True,
                        "12.50",
                    )
                ],
            ),
            dict(
                zip(
                    ["text", "date", "integer", "big", "double", "flag", "money"],
                    [
                        "VARCHAR",
                        "DATE",
                        "INTEGER",
                        "BIGINT",
                        "DOUBLE",
                        "BOOLEAN",
                        "DECIMAL(18,2)",
                    ],
                )
            ),
        )
        self.assertEqual(
            frame.schema,
            {
                "text": pl.String,
                "date": pl.Date,
                "integer": pl.Int32,
                "big": pl.Int64,
                "double": pl.Float64,
                "flag": pl.Boolean,
                "money": pl.Decimal(18, 2),
            },
        )
        self.assertEqual(frame["money"].item(), Decimal("12.50"))
        with duckdb.connect() as connection:
            connection.register("source", ArrowFrame(frame))
            connection.execute("CREATE TABLE stored AS SELECT * FROM source")
            self.assertEqual(
                [row[1] for row in connection.execute("DESCRIBE stored").fetchall()],
                [
                    "VARCHAR",
                    "DATE",
                    "INTEGER",
                    "BIGINT",
                    "DOUBLE",
                    "BOOLEAN",
                    "DECIMAL(18,2)",
                ],
            )
            self.assertEqual(
                connection.execute("SELECT * FROM stored").fetchall(),
                [("001", date(2026, 10, 1), 2, 3, 1.25, True, Decimal("12.50"))],
            )

    def test_unknown_columns_and_invalid_declarations_fail(self):
        from report_workbench.ingestion.frames import table_frame

        table = extracted_table(["amount"], [(1,)])
        for override in (
            {"absent": "INTEGER"},
            {"amount": "BOGUS"},
            {"amount": "DECIMAL(0,0)"},
            {"amount": "DECIMAL(39,2)"},
            {"amount": "DECIMAL(2,3)"},
        ):
            with self.subTest(override=override), self.assertRaises(ValueError):
                table_frame(table, override)

    def test_date_and_boolean_overrides_normalize_supported_values(self):
        from report_workbench.ingestion.frames import ArrowFrame, table_frame

        frame = table_frame(
            extracted_table(
                ["date", "flag"],
                [
                    ("2026-11-25", 2),
                    (datetime(2026, 11, 26), 0.5),
                    (None, "true"),
                    (None, "FALSE"),
                    (None, "yes"),
                    (None, "n"),
                    (None, 0),
                    (None, None),
                ],
            ),
            {"date": "DATE", "flag": "BOOLEAN"},
        )
        with duckdb.connect() as connection:
            connection.register("source", ArrowFrame(frame))
            connection.execute("CREATE TABLE stored AS SELECT * FROM source")
            self.assertEqual(
                connection.execute("SELECT * FROM stored").fetchall(),
                [
                    (date(2026, 11, 25), True),
                    (date(2026, 11, 26), True),
                    (None, True),
                    (None, False),
                    (None, True),
                    (None, False),
                    (None, False),
                    (None, None),
                ],
            )

    def test_invalid_date_and_boolean_values_fail_at_the_source_cell(self):
        from report_workbench.ingestion.frames import table_frame

        for value, kind in (
            (1, "DATE"),
            ("not a date", "DATE"),
            ("unknown", "BOOLEAN"),
        ):
            with (
                self.subTest(value=value, kind=kind),
                self.assertRaisesRegex(ValueError, "Data!A2"),
            ):
                table_frame(extracted_table(["value"], [(value,)]), {"value": kind})

    def test_temporal_values_cannot_be_reinterpreted_as_double(self):
        from report_workbench.ingestion.frames import table_frame

        for value in (datetime(2026, 11, 25), time(12, 45)):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, "Data!A2"),
            ):
                table_frame(extracted_table(["value"], [(value,)]), {"value": "DOUBLE"})

    def test_varchar_override_formats_temporal_and_boolean_scalars(self):
        from report_workbench.ingestion.frames import ArrowFrame, table_frame

        frame = table_frame(
            extracted_table(
                ["value"], [(datetime(2026, 11, 25),), (time(12, 45),), (True,)]
            ),
            {"value": "VARCHAR"},
        )
        with duckdb.connect() as connection:
            connection.register("source", ArrowFrame(frame))
            self.assertEqual(
                connection.execute("SELECT * FROM source").fetchall(),
                [("2026-11-25 00:00:00",), ("12:45:00",), ("true",)],
            )

    def test_decimal_trailing_zeros_do_not_use_extra_precision(self):
        from report_workbench.ingestion.frames import ArrowFrame, table_frame

        value = "99999999999999999999999999999999999999.0"
        frame = table_frame(
            extracted_table(["amount"], [(value,)]), {"amount": "DECIMAL(38,0)"}
        )
        self.assertEqual(frame.item(), Decimal(99999999999999999999999999999999999999))
        with duckdb.connect() as connection:
            connection.register("source", ArrowFrame(frame))
            self.assertEqual(
                connection.execute("SELECT amount FROM source").fetchone(),
                (Decimal(99999999999999999999999999999999999999),),
            )

    def test_lossy_and_overflowing_numeric_overrides_fail_with_source_location(self):
        from report_workbench.ingestion.frames import table_frame

        for value, kind in (
            (1.5, "INTEGER"),
            ("1.5", "BIGINT"),
            (2147483648, "INTEGER"),
            (12.501, "DECIMAL(18,2)"),
            (123.45, "DECIMAL(4,2)"),
        ):
            with (
                self.subTest(value=value, kind=kind),
                self.assertRaisesRegex(ValueError, "Data!A2"),
            ):
                table_frame(extracted_table(["amount"], [(value,)]), {"amount": kind})
