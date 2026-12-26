"""Validate report, asset and SQL identifiers."""

import re

IDENTIFIER = r"^[A-Za-z_][A-Za-z0-9_]*$"


def identifier(value: str) -> str:
    """Validate a simple SQL, report, or asset identifier."""
    if not re.fullmatch(IDENTIFIER, value):
        raise ValueError(f"Invalid identifier: {value!r}")
    return value


def table_identifier(value: str) -> str:
    """Validate and quote a schema-qualified destination table."""
    parts = value.split(".")
    if len(parts) != 2:
        raise ValueError(f"Expected schema.table, got {value!r}")
    return ".".join(f'"{identifier(part)}"' for part in parts)
