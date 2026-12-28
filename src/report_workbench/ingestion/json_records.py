"""Project typed columns and optionally expand one array from each JSON record."""

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

import polars as pl
from pydantic import BaseModel, field_validator

from report_workbench.domain.issues import IssueError, WorkbenchIssue
from report_workbench.ingestion.frames import override_type, text_column
from report_workbench.outputs.inspection import XLSX_TEXT_LIMIT

_WRAPPERS = {("data",), ("items",), ("value",), ("results",), ("data", "items")}
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


@dataclass(frozen=True)
class JsonFrame:
    frame: pl.DataFrame
    json_columns: tuple[str, ...]
    oversized_json_cells: int
    input_rows: int
    repeated_bytes: int


class Projection(BaseModel, extra="forbid"):
    path: list[str]
    type: str | None = None

    @field_validator("path")
    @classmethod
    def keys(cls, value: list[str]) -> list[str]:
        if not value or any(not k.strip() for k in value):
            raise ValueError("Use nonblank JSON keys.")
        return value


Fields = Mapping[str, str | Projection]
MAX_CELLS = 1_000_000
MAX_ROWS = 100_000
MAX_REPEATED_BYTES = 32 * 1024 * 1024


def _rows_error(message: str) -> IssueError:
    return IssueError.public(
        WorkbenchIssue(
            "api.rows",
            "JSON rows not found",
            message,
            "Set Rows location to the list of records, or use $ for a single root object.",
            field_path="records_path",
        )
    )


def _fields_error(code: str, message: str) -> IssueError:
    return IssueError.public(
        WorkbenchIssue(
            "api." + code,
            "Check JSON fields",
            message,
            "Review Fields and types. Select only the required fields and use JSON for nested values.",
            field_path="expand" if code == "expand" else "fields",
        )
    )


def select_records(payload: object, records_path: str) -> list[dict]:
    if records_path == "$" and isinstance(payload, dict):
        return [payload]
    if records_path and records_path != "$":
        for key in records_path.split("."):
            if not isinstance(payload, dict) or key not in payload:
                raise _rows_error("Rows location is missing from the JSON response.")
            payload = payload[key]
    elif isinstance(payload, dict):
        # Never descend into lists. Lists inside an order are values, not row candidates.
        pending: list[tuple[tuple[str, ...], dict]] = [((), payload)]
        candidates = []
        while pending and len(candidates) < 2:
            path, obj = pending.pop()
            for key, value in obj.items():
                if isinstance(value, list):
                    candidates.append(((*path, key), value))
                    if len(candidates) > 1:
                        break
                elif isinstance(value, dict):
                    pending.append(((*path, key), value))
        if len(candidates) != 1 or candidates[0][0] not in _WRAPPERS:
            raise _rows_error("The records could not be selected automatically.")
        payload = candidates[0][1]
    if not isinstance(payload, list) or not all(
        isinstance(row, dict) for row in payload
    ):
        raise _rows_error("Rows location must contain a list of objects.")
    return payload


def encode_nested(value: object) -> str:
    """Keep decimal numbers numeric without routing them through binary floats."""
    if isinstance(value, dict):
        return (
            "{"
            + ",".join(
                json.dumps(k, ensure_ascii=False) + ":" + encode_nested(v)
                for k, v in value.items()
            )
            + "}"
        )
    if isinstance(value, list):
        return "[" + ",".join(map(encode_nested, value)) + "]"
    if isinstance(value, Decimal) and value.is_finite():
        return str(value)
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def validate_fields(fields: Fields) -> None:
    if not fields:
        raise ValueError(
            "Choose at least one field or omit fields for automatic columns."
        )
    _validate_names(fields)
    for field in fields.values():
        kind = field if isinstance(field, str) else field.type
        if kind is not None and kind != "JSON":
            override_type(kind)


def _validate_names(names: Mapping) -> None:
    if any(
        not k.strip() or _INVALID_XML.search(k) or len(k) > XLSX_TEXT_LIMIT
        for k in names
    ) or len({k.casefold() for k in names}) != len(names):
        raise _fields_error(
            "column_names",
            "JSON column names must be nonblank, valid and unique ignoring case.",
        )


def _infer(values: list) -> str:
    kinds = {type(v) for v in values if v is not None}
    if kinds <= {str}:
        return "VARCHAR"
    if kinds <= {bool}:
        return "BOOLEAN"
    if kinds <= {dict, list}:
        return "JSON"
    if kinds <= {int, float, Decimal}:
        if any(isinstance(v, int) and not -(2**63) <= v < 2**63 for v in values):
            raise ValueError("JSON integer exceeds BIGINT range.")
        if kinds == {int}:
            return "BIGINT"
        if any(isinstance(v, int) and int(float(v)) != v for v in values):
            raise ValueError("JSON column cannot represent all integers as DOUBLE.")
        return "DOUBLE"
    raise ValueError("Incompatible JSON values. Choose an explicit field type.")


def _column(name: str, values: list, kind: str) -> pl.Series:
    if kind == "JSON":
        if any(v is not None and not isinstance(v, (list, dict)) for v in values):
            raise ValueError("A JSON field must contain objects, lists or nulls.")
        encoded = [None if v is None else encode_nested(v) for v in values]
        if any(v is not None and _INVALID_XML.search(v) for v in encoded):
            raise ValueError("Invalid character in nested JSON data.")
        return pl.Series(name, encoded, dtype=pl.String)
    if any(isinstance(v, (list, dict)) for v in values):
        raise ValueError("Use JSON for nested JSON fields.")
    strings = [
        None if v is None else str(v).lower() if isinstance(v, bool) else str(v)
        for v in values
    ]
    if kind == "VARCHAR" and any(
        v is not None and (len(v) > XLSX_TEXT_LIMIT or _INVALID_XML.search(v))
        for v in strings
    ):
        raise ValueError("JSON text cannot be represented in Excel.")
    if kind == "DOUBLE":
        for v in strings:
            if v is not None:
                number = float(v)
                if not math.isfinite(number) or (number == 0 and Decimal(v) != 0):
                    raise ValueError("Invalid JSON number.")
    return text_column(name, strings, kind, "JSON")


def _lookup(value: object, path: list[str]) -> object:
    for key in path:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise _fields_error(
                "path",
                "A field path crosses a non-object. Check the selected array and field paths.",
            )
        value = value.get(key)
    return value


def _project(
    rows: list[dict],
    fields: Fields,
    expand: list[str],
    keep_empty: bool,
    row_limit: int,
) -> tuple[list[dict], int]:
    """Check the output size before duplicating any parent values."""
    paths = {
        key: ([key] if isinstance(v, str) else v.path) for key, v in fields.items()
    }
    children = {
        key: path[len(expand) :]
        for key, path in paths.items()
        if expand and path[: len(expand)] == expand
    }
    parents = {key: path for key, path in paths.items() if key not in children}
    if expand and not children:
        raise _fields_error(
            "expand", "Select at least one field from the expanded array."
        )
    total = repeated = 0
    for row in rows:
        items = _lookup(row, expand) if expand else None
        if items is not None and not isinstance(items, list):
            raise _fields_error("expand", "The expansion path must select an array.")
        count = len(items) if items else int(keep_empty or not expand)
        total += count
        if (expand and total > row_limit) or total * len(fields) > MAX_CELLS:
            raise _fields_error(
                "table_limit",
                "JSON output exceeds the row or cell limit. Select fewer fields or keep arrays nested.",
            )
        if count > 1:
            for path in parents.values():
                try:
                    size = len(encode_nested(_lookup(row, path)).encode())
                except (ValueError, ArithmeticError, RecursionError):
                    raise _fields_error(
                        "conversion", "Cannot encode repeated parent data."
                    ) from None
                repeated += (count - 1) * size
                if repeated > MAX_REPEATED_BYTES:
                    raise _fields_error(
                        "table_limit",
                        "Repeated parent values exceed 32 MiB. Keep fewer parent fields.",
                    )
    if expand and rows and not any(_has_path(row, expand) for row in rows):
        raise _fields_error("expand", "Expansion path is missing from all records.")
    projected = []
    for row in rows:
        items = _lookup(row, expand) if expand else None
        if not items and expand and not keep_empty:
            continue
        parent = {key: _lookup(row, path) for key, path in parents.items()}
        if not items:
            items = [None]
        assert isinstance(items, list)
        for item in items:
            projected.append(
                {
                    **parent,
                    **{key: _lookup(item, path) for key, path in children.items()},
                }
            )
    return projected, repeated


def _has_path(row: dict, path: list[str]) -> bool:
    parent = _lookup(row, path[:-1])
    return isinstance(parent, dict) and path[-1] in parent


def json_frame(
    payload: object,
    records_path: str,
    fields: Fields | None,
    *,
    expand: list[str] | None = None,
    keep_empty: bool = True,
    row_limit: int = MAX_ROWS,
) -> JsonFrame:
    rows = select_records(payload, records_path)
    input_rows = len(rows)
    repeated = 0
    if expand and not fields:
        raise _fields_error(
            "expand", "Choose the parent and array fields to include before expanding."
        )
    if fields is not None:
        validate_fields(fields)
        if len(fields) > 16384 or (not expand and input_rows * len(fields) > MAX_CELLS):
            raise _fields_error(
                "table_limit", "JSON table exceeds the column or cell limit."
            )
        # A single pass avoids rescanning a sparse response for every field.
        remaining = {name for name, field in fields.items() if isinstance(field, str)}
        for row in rows:
            remaining.difference_update(row)
            if not remaining:
                break
        for index, name in enumerate(fields, 1):
            if rows and name in remaining:
                raise _fields_error(
                    "field_missing",
                    f"Selected field {index} is missing from all records.",
                )
        if expand or any(isinstance(f, Projection) for f in fields.values()):
            rows, repeated = _project(rows, fields, expand or [], keep_empty, row_limit)
    if not rows and not fields:
        raise _fields_error(
            "empty", "Empty JSON result. Set explicit fields to import an empty table."
        )
    names: dict[str, None] = dict.fromkeys(fields or {})
    limit = min(16384, MAX_CELLS // max(len(rows), 1))
    if fields is None:
        for row in rows:
            for key in row:
                names[key] = None
                if len(names) > limit:
                    raise _fields_error(
                        "table_limit",
                        "JSON table exceeds the column or cell limit. Select fewer fields.",
                    )
    if len(names) > limit:
        raise _fields_error(
            "table_limit", "JSON table exceeds the column or cell limit."
        )
    if not names:
        raise _fields_error("empty", "JSON records have no columns.")
    _validate_names(names)
    columns = []
    nested = []
    oversized = 0
    for index, name in enumerate(names, 1):
        values = [row.get(name) for row in rows]
        try:
            field = fields[name] if fields else None
            kind = (field.type if isinstance(field, Projection) else field) or _infer(
                values
            )
            column = _column(name, values, kind)
        except (
            ValueError,
            ArithmeticError,
            TypeError,
            RecursionError,
            pl.exceptions.PolarsError,
        ):
            # Shared spreadsheet conversion errors include original cell values.
            column = None
        if column is None:
            raise _fields_error(
                "conversion",
                f"Cannot convert JSON column {index}. Check field types, Excel text limits and use JSON for nested values.",
            )
        if kind == "JSON":
            nested.append(name)
            oversized += sum(
                1 for v in column if v is not None and len(v) > XLSX_TEXT_LIMIT
            )
        columns.append(column)
    return JsonFrame(
        pl.DataFrame(columns), tuple(nested), oversized, input_rows, repeated
    )
