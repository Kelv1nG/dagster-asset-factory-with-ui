"""Select worksheet blocks and anchor-relative values from complete scans."""

import re
from itertools import combinations

from excel_data_reader import (
    AnchorValueMatch,
    AnchorValueMatchSet,
    DiagnosticCode,
    ExcelDataReaderError,
    ExcelReader,
    MatchSet,
    MatchSource,
    Rectangle,
    TableMatch,
    TableQuery,
)
from openpyxl.utils.cell import range_boundaries

from report_workbench.domain.issues import IssueError, WorkbenchIssue


def search_rectangle(value: str) -> Rectangle:
    """Require two ordered A1 addresses within the Excel worksheet grid."""
    cell = r"\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6}"
    if re.fullmatch(f"{cell}:{cell}", value):
        left, top, right, bottom = range_boundaries(value)
        if left <= right <= 16384 and top <= bottom <= 1048576:
            return Rectangle(top, left, bottom, right)
    raise IssueError(
        "within must be an ordered worksheet range such as A3:G500",
        WorkbenchIssue(
            "excel.invalid_range",
            "Invalid search range",
            "Search within needs two worksheet cell addresses in order.",
            "Enter the top left cell first, for example A3:G500.",
            field_path="within",
        ),
    )


def select_value(
    result: AnchorValueMatchSet, occurrence: int | str | None, *, anchor: str = ""
) -> AnchorValueMatch:
    """Count eligible anchors in reader order, including those with blank targets."""
    incomplete = tuple(
        issue
        for issue in result.diagnostics
        if issue.code == DiagnosticCode.SCAN_LIMIT_EXCEEDED
    )
    if incomplete:
        raise ExcelDataReaderError(incomplete)
    matches = result.matches
    if not matches:
        return result.require_one()
    sheet = matches[0].anchor_cell.sheet
    if occurrence is None:
        try:
            return result.require_one()
        except ExcelDataReaderError as error:
            addresses = [m.anchor_cell.address for m in matches[:5]]
            cells = ", ".join(addresses)
            if len(matches) > 5:
                cells += ", ..."
            raise IssueError(
                f"{error}. Narrow Search within or choose a matching occurrence.",
                WorkbenchIssue(
                    "excel.anchor_ambiguous",
                    "Multiple matching labels",
                    f"Found {len(matches)} matches for {anchor!r} on {sheet!r} ({cells}).",
                    "Narrow Search within or choose an occurrence under Match selection.",
                    field_path="occurrence",
                    context={
                        "sheet": sheet,
                        "anchor": anchor,
                        "matches": addresses,
                        "count": len(matches),
                    },
                ),
            ) from error
    if occurrence == "first":
        return matches[0]
    if occurrence == "last":
        return matches[-1]
    if not isinstance(occurrence, int) or not 1 <= occurrence <= len(matches):
        raise IssueError(
            f"Occurrence {occurrence} is unavailable. Found {len(matches)} matching labels.",
            WorkbenchIssue(
                "excel.occurrence_unavailable",
                "Matching occurrence unavailable",
                f"Requested occurrence {occurrence} of {anchor!r} on {sheet!r}. Found {len(matches)}.",
                "Change the matching occurrence or expand the search range.",
                field_path="occurrence",
            ),
        )
    return matches[occurrence - 1]


def _check_native_bounds(
    reader: ExcelReader, query: TableQuery, result: MatchSet
) -> None:
    """Do not count a clipped Excel Table rediscovered as ordinary header cells."""
    if not isinstance(query.within, Rectangle):
        return
    for native in reader.find_native_tables(sheet=query.sheet).matches:
        if query.within.contains_rectangle(native.bounds):
            continue
        for match in result.matches:
            if (
                match.source is MatchSource.HEADER
                and match.header_row == native.header_row
                and any(
                    native.bounds.left <= column.source_column <= native.bounds.right
                    for column in match.columns
                )
            ):
                raise ValueError(
                    f"Search within cuts through Excel Table {native.name!r}. "
                    f"Include its full range {native.range}."
                )


def select_table(
    reader: ExcelReader, query: TableQuery, occurrence: int | None
) -> TableMatch:
    """Count complete, non-overlapping matches in row then column order."""
    result = reader.query_tables(query)
    if not result.matches or any(
        issue.code == DiagnosticCode.SCAN_LIMIT_EXCEEDED for issue in result.diagnostics
    ):
        return result.require_one()
    _check_native_bounds(reader, query, result)
    if occurrence is None:
        return result.require_one()

    matches = sorted(result.matches, key=lambda m: (m.bounds.top, m.bounds.left))
    for first, second in combinations(matches, 2):
        a, b = first.bounds, second.bounds
        if b.top <= a.bottom and a.left <= b.right and b.left <= a.right:
            raise ValueError(
                f"Matches {first.range} and {second.range} overlap. "
                "Use Exact column layout or narrow Search within for side-by-side "
                "tables. Check Body rules for stacked tables."
            )
    if not 1 <= occurrence <= len(matches):
        ranges = ", ".join(match.range for match in matches[:5])
        if len(matches) > 5:
            ranges += ", ..."
        raise IssueError(
            f"Occurrence {occurrence} is unavailable. Found {len(matches)} "
            f"matching blocks ({ranges}).",
            WorkbenchIssue(
                "excel.occurrence_unavailable",
                "Matching occurrence unavailable",
                f"Requested block {occurrence} on {query.sheet!r}. Found {len(matches)} ({ranges}).",
                "Change the matching occurrence or expand the search range.",
                field_path="occurrence",
            ),
        )
    return matches[occurrence - 1]
