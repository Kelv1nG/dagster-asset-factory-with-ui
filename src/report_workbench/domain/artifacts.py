"""Values and row constraints shared by report steps."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from report_workbench.domain.issues import IssueError, WorkbenchIssue


@dataclass(frozen=True)
class Artifact:
    """A published upstream artifact, scoped to the current period and variant."""

    type: str
    path: Path
    table: str | None = None
    expected_output: Literal["table", "single_row"] = "table"


def validate_single_row(table: str, count: int) -> None:
    if count != 1:
        raise IssueError(
            f"Table {table!r} must return exactly one row, received {count}",
            WorkbenchIssue(
                "sql.row_count",
                "Expected exactly one row",
                f"The query for {table} returned {count} rows.",
                "Check the query filters or change the expected output to a table.",
                field_path="expected_output",
            ),
        )
