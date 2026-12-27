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


def search_rectangle(value: str) -> Rectangle:
    """Require two ordered A1 addresses within the Excel worksheet grid."""
    cell = r"\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6}"
    if re.fullmatch(f"{cell}:{cell}", value):
        left, top, right, bottom = range_boundaries(value)
        if left <= right <= 16384 and top <= bottom <= 1048576:
            return Rectangle(top, left, bottom, right)
    raise ValueError("within must be an ordered worksheet range such as A3:G500")


def select_value(
    result: AnchorValueMatchSet, occurrence: int | str | None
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
    if occurrence is None:
        try:
            return result.require_one()
        except ExcelDataReaderError as error:
            raise ValueError(
                f"{error}. Narrow Search within or choose a matching occurrence."
            ) from error
    if occurrence == "first":
        return matches[0]
    if occurrence == "last":
        return matches[-1]
    if not isinstance(occurrence, int) or not 1 <= occurrence <= len(matches):
        raise ValueError(
            f"Occurrence {occurrence} is unavailable. Found {len(matches)} matching labels."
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
        raise ValueError(
            f"Occurrence {occurrence} is unavailable. Found {len(matches)} "
            f"matching blocks ({ranges})."
        )
    return matches[occurrence - 1]
