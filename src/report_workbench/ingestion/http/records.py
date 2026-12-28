"""Convert one JSON record list to a bounded, ordered input without expanding lists."""

import json
import math
import re
from dataclasses import dataclass
from decimal import Decimal

import polars as pl

from report_workbench.domain.issues import IssueError, WorkbenchIssue
from report_workbench.ingestion.frames import override_type, text_column
from report_workbench.outputs.inspection import XLSX_TEXT_LIMIT

_WRAPPERS = {("data",), ("items",), ("value",), ("results",), ("data", "items")}
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


@dataclass(frozen=True)
class ApiFrame:
    frame: pl.DataFrame
    json_columns: tuple[str, ...]
    oversized_json_cells: int


def _rows_error(message: str) -> IssueError:
    return IssueError.public(
        WorkbenchIssue(
            "api.rows",
            "API rows not found",
            message,
            "Set Rows location to the list of records, or use $ for a single root object.",
            field_path="records_path",
        )
    )


def _fields_error(code: str, message: str) -> IssueError:
    return IssueError.public(
        WorkbenchIssue(
            "api." + code,
            "Check API fields",
            message,
            "Review Fields and types under Advanced. Select only the required fields and use JSON for nested values.",
            field_path="fields",
        )
    )


def select_records(payload: object, records_path: str) -> list[dict]:
    if records_path == "$" and isinstance(payload, dict):
        return [payload]
    if records_path and records_path != "$":
        for key in records_path.split("."):
            if not isinstance(payload, dict) or key not in payload:
                raise _rows_error("Rows location is missing from the API response.")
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


def validate_fields(fields: dict[str, str]) -> None:
    if not fields:
        raise ValueError(
            "Choose at least one field or omit fields for automatic columns."
        )
    _validate_names(fields)
    for kind in fields.values():
        if kind != "JSON":
            override_type(kind)


def _validate_names(names: dict) -> None:
    if any(
        not k.strip() or _INVALID_XML.search(k) or len(k) > XLSX_TEXT_LIMIT
        for k in names
    ) or len({k.casefold() for k in names}) != len(names):
        raise _fields_error(
            "column_names",
            "API column names must be nonblank, valid and unique ignoring case.",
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
            raise ValueError("API integer exceeds BIGINT range.")
        if kinds == {int}:
            return "BIGINT"
        if any(isinstance(v, int) and int(float(v)) != v for v in values):
            raise ValueError("API column cannot represent all integers as DOUBLE.")
        return "DOUBLE"
    raise ValueError("Incompatible API values. Choose an explicit field type.")


def _column(name: str, values: list, kind: str) -> pl.Series:
    if kind == "JSON":
        if any(v is not None and not isinstance(v, (list, dict)) for v in values):
            raise ValueError("A JSON field must contain objects, lists or nulls.")
        encoded = [None if v is None else encode_nested(v) for v in values]
        if any(v is not None and _INVALID_XML.search(v) for v in encoded):
            raise ValueError("Invalid character in nested API data.")
        return pl.Series(name, encoded, dtype=pl.String)
    if any(isinstance(v, (list, dict)) for v in values):
        raise ValueError("Use JSON for nested API fields.")
    strings = [
        None if v is None else str(v).lower() if isinstance(v, bool) else str(v)
        for v in values
    ]
    if kind == "VARCHAR" and any(
        v is not None and (len(v) > XLSX_TEXT_LIMIT or _INVALID_XML.search(v))
        for v in strings
    ):
        raise ValueError("API text cannot be represented in Excel.")
    if kind == "DOUBLE":
        for v in strings:
            if v is not None:
                number = float(v)
                if not math.isfinite(number) or (number == 0 and Decimal(v) != 0):
                    raise ValueError("Invalid API number.")
    return text_column(name, strings, kind, "API")


def api_frame(
    payload: object, records_path: str, fields: dict[str, str] | None
) -> ApiFrame:
    rows = select_records(payload, records_path)
    if not rows and not fields:
        raise _fields_error(
            "empty", "Empty API result. Set explicit fields to import an empty table."
        )
    if fields is not None:
        validate_fields(fields)
    names: dict[str, None] = dict.fromkeys(fields or {})
    limit = min(16384, 1_000_000 // max(len(rows), 1))
    if fields is None:
        for row in rows:
            for key in row:
                names[key] = None
                if len(names) > limit:
                    raise _fields_error(
                        "table_limit",
                        "API table exceeds the column or cell limit. Select fewer fields.",
                    )
    if len(names) > limit:
        raise _fields_error(
            "table_limit", "API table exceeds the column or cell limit."
        )
    if not names:
        raise _fields_error("empty", "API records have no columns.")
    _validate_names(names)
    columns = []
    nested = []
    oversized = 0
    for index, name in enumerate(names, 1):
        if fields and rows and not any(name in row for row in rows):
            raise _fields_error(
                "field_missing", f"Selected field {index} is missing from all records."
            )
        values = [row.get(name) for row in rows]
        try:
            kind = fields[name] if fields else _infer(values)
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
                f"Cannot convert API column {index}. Check field types, Excel text limits and use JSON for nested values.",
            )
        if kind == "JSON":
            nested.append(name)
            oversized += sum(
                1 for v in column if v is not None and len(v) > XLSX_TEXT_LIMIT
            )
        columns.append(column)
    return ApiFrame(pl.DataFrame(columns), tuple(nested), oversized)
