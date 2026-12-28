"""Infer reader tables with Polars and expose typed Arrow streams to DuckDB."""

import re
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

import polars as pl
from excel_data_reader.model import CellData, TableData
from openpyxl.cell.cell import ERROR_CODES

from report_workbench.domain.issues import IssueError, WorkbenchIssue


def override_type(declaration: str) -> pl.DataType | type[pl.DataType]:
    """Resolve a supported DuckDB type declaration to its Polars equivalent.

    Args:
        declaration: A DuckDB-style column type from the report configuration.
    """
    simple = {
        "VARCHAR": pl.String,
        "DATE": pl.Date,
        "INTEGER": pl.Int32,
        "BIGINT": pl.Int64,
        "DOUBLE": pl.Float64,
        "BOOLEAN": pl.Boolean,
    }
    if declaration in simple:
        return simple[declaration]
    match = re.fullmatch(r"DECIMAL\((\d+),(\d+)\)", declaration)
    if match:
        precision, scale = map(int, match.groups())
        if 1 <= precision <= 38 and 0 <= scale <= precision:
            return pl.Decimal(precision, scale)
    raise ValueError(f"Unsupported column type: {declaration!r}")


def _override_value(value: Any, kind: str, row: int, column: str, location: str) -> Any:
    """Normalize explicit date/numeric overrides and reject lossy numeric casts.

    Args:
        value: The typed scalar extracted by the reader.
        kind: A validated DuckDB-style override declaration.
        row: The one-based logical data row for diagnostics.
        column: The original source header.
        location: The physical worksheet and cell address.
    """
    if value is None:
        return None
    try:
        if kind == "VARCHAR":
            if isinstance(value, bool):
                return str(value).lower()
            if isinstance(value, (str, int, float, Decimal, date, time)):
                return str(value)
            raise ValueError("Expected a supported scalar value")
        if kind == "DOUBLE":
            if isinstance(value, (str, int, float, Decimal)):
                return float(value)
            raise ValueError("Expected a numeric scalar or numeric string")
        if kind == "DATE":
            if isinstance(value, datetime):
                return value.date()
            if isinstance(value, date):
                return value
            if isinstance(value, str):
                return date.fromisoformat(value)
            raise ValueError("Expected a date, datetime, or ISO date string")
        if kind == "BOOLEAN":
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float, Decimal)):
                number = Decimal(str(value))
                if number.is_finite():
                    return number != 0
            if isinstance(value, str):
                if value.lower() in {"true", "t", "yes", "y", "1"}:
                    return True
                if value.lower() in {"false", "f", "no", "n", "0"}:
                    return False
            raise ValueError("Expected a boolean, finite number, or boolean string")
        if kind not in {"INTEGER", "BIGINT"} and not kind.startswith("DECIMAL("):
            return value
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError("Expected a finite number")
        if kind in {"INTEGER", "BIGINT"}:
            bits = 32 if kind == "INTEGER" else 64
            boundary = 2 ** (bits - 1)
            if (
                number != number.to_integral_value()
                or not -boundary <= number < boundary
            ):
                raise ValueError("Expected a whole number in the declared range")
            return int(number)
        precision, scale = map(int, kind[8:-1].split(","))
        with localcontext() as context:
            context.prec = 38
            rounded = number.quantize(Decimal(1).scaleb(-scale))
            limit = Decimal(10) ** (precision - scale)
        if rounded != number or number.copy_abs() >= limit:
            raise ValueError("Value exceeds the declared precision or scale")
        return rounded
    except (InvalidOperation, ValueError) as error:
        raise ValueError(
            f"Data row {row}, column {column!r} ({location}): "
            f"{value!r} cannot be stored as {kind}: {error}"
        ) from error


def text_column(
    name: str, values: list[str | None], kind: str, location: str
) -> pl.Series:
    """Apply the workbook conversion rules to a column of HTML cell text."""
    dtype = override_type(kind)
    return pl.Series(
        name,
        [
            _override_value(value, kind, row, name, location)
            for row, value in enumerate(values, start=1)
        ],
        dtype=dtype,
    )


def single_value_series(cell: CellData, output: str, kind: str | None) -> pl.Series:
    """Keep the typed cached value and its worksheet address for conversion errors."""
    location = f"{cell.sheet}!{cell.address}"
    value = cell.value
    if cell.data_type == "e" or (cell.formula is not None and value in ERROR_CODES):
        raise ValueError(f"{location} contains an Excel error: {value}")
    if value is None or (isinstance(value, str) and not value.strip()):
        if cell.formula is not None:
            raise ValueError(
                f"{location} has no cached result. Recalculate and save in Excel."
            )
        raise ValueError(f"{location} is blank")
    if kind is None:
        return pl.Series(output, [value])
    dtype = override_type(kind)
    converted = _override_value(value, kind, 1, output, location)
    return pl.Series(output, [converted], dtype=dtype)


def table_frame(table: TableData, column_types: dict[str, str]) -> pl.DataFrame:
    """Infer every extracted column while enforcing optional type overrides.

    Args:
        table: A reader table carrying typed values, headers, and source cells.
        column_types: Optional DuckDB-style declarations for selected columns.
    """
    names = [column.name for column in table.columns]
    missing = column_types.keys() - set(names)
    if missing:
        raise IssueError(
            f"Missing configured columns: {', '.join(sorted(missing))}",
            WorkbenchIssue(
                "excel.override_missing",
                "Column type override does not match",
                "A type override refers to a column outside the extracted table.",
                "Check column names in Advanced settings against the selected headers.",
                field_path="column_types",
            ),
        )
    overrides = {name: override_type(kind) for name, kind in column_types.items()}
    records = [dict(record) for record in table.records()]
    indices = {name: index for index, name in enumerate(names)}
    for row_number, (record, source) in enumerate(
        zip(records, table.rows, strict=True), start=1
    ):
        for name, kind in column_types.items():
            cell = source.cells[indices[name]]
            location = f"{cell.sheet}!{cell.address}"
            try:
                record[name] = _override_value(
                    record[name], kind, row_number, name, location
                )
            except ValueError as error:
                raise IssueError(
                    str(error),
                    WorkbenchIssue(
                        "excel.conversion",
                        "Excel column type mismatch",
                        f"The value at {location} cannot be stored as {kind}.",
                        "Check the cell in Excel or adjust the column type override in Advanced settings.",
                        field_path="column_types",
                    ),
                ) from error
    if not records:
        return pl.DataFrame(
            schema={name: overrides.get(name, pl.String) for name in names}
        )
    try:
        frame = pl.from_dicts(
            records,
            schema=names,
            schema_overrides=overrides,
            infer_schema_length=None,
            strict=True,
        )
        return frame.with_columns(
            frame[name].cast(pl.String)
            for name, dtype in frame.schema.items()
            if dtype == pl.Null
        )
    except pl.exceptions.PolarsError as error:
        raise IssueError(
            f"Cannot construct typed table at {table.match.sheet}!{table.match.range}: {error}",
            WorkbenchIssue(
                "excel.column_types",
                "Inconsistent Excel values",
                "The extracted rows could not be combined into typed columns.",
                "Check for mixed types in each column and set type overrides in Advanced settings.",
                field_path="column_types",
            ),
        ) from error


@dataclass(frozen=True)
class ArrowFrame:
    """Expose a frame through DuckDB's generic Arrow stream ingestion path."""

    frame: pl.DataFrame

    def __arrow_c_stream__(self, requested_schema: object | None = None) -> object:
        """Export the frame's public Arrow stream without a PyArrow dependency.

        Args:
            requested_schema: An optional Arrow schema capsule supplied by the consumer.
        """
        return self.frame.__arrow_c_stream__(requested_schema)
