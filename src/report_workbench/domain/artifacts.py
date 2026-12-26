"""Values and row constraints shared by report steps."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class Artifact:
    """A published upstream artifact, scoped to the current period and variant."""

    type: str
    path: Path
    table: str | None = None
    expected_output: Literal["table", "single_row"] = "table"


def validate_single_row(table: str, count: int) -> None:
    if count != 1:
        raise ValueError(
            f"Table {table!r} must return exactly one row, received {count}"
        )
