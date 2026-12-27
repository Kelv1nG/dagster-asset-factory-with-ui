"""Explain failed Excel header searches without logging worksheet data."""

from itertools import pairwise

from excel_data_reader import (
    CandidateReason,
    Coordinate,
    DiagnosticCode,
    DiscoveryCandidate,
    DiscoveryReport,
    ExcelDataReaderError,
    ExcelReader,
    TableQuery,
)


def _header_gaps(candidate: DiscoveryCandidate) -> list[str]:
    """Show breaks in the row without guessing which header belongs in a gap."""
    cells = sorted(
        {cell for item in candidate.evidence for cell in item.coordinates},
        key=lambda cell: cell.column,
    )
    gaps = []
    for left, right in pairwise(cells):
        if right.column > left.column + 1:
            start = Coordinate(left.row, left.column + 1).a1
            end = Coordinate(right.row, right.column - 1).a1
            gaps.append(start if start == end else f"{start}:{end}")
    return gaps


def _reasons(candidate: DiscoveryCandidate, query: TableQuery) -> list[str]:
    if candidate.selected:
        return ["More than one table matched the search."]
    reasons = []
    for reason in candidate.reasons:
        if reason == CandidateReason.NON_ADJACENT_COLUMNS:
            reasons.append(
                f"No consecutive block of {len(query.required_headers)} columns "
                "contains all requested headers."
            )
            if gaps := _header_gaps(candidate):
                reasons.append("Gaps between matched headers: " + ", ".join(gaps[:8]))
        elif reason == CandidateReason.COLUMN_PATTERN_MISMATCH:
            cell = candidate.pattern_mismatch
            where = f" at {cell.a1}" if cell else ""
            reasons.append(f"The exact column layout did not match{where}.")
        elif reason == CandidateReason.MISSING_REQUIRED_HEADERS:
            reasons.append("One or more required headers are missing.")
        elif reason == CandidateReason.MISSING_STOP_MARKER:
            reasons.append(f"No stop marker found under {query.body.marker_header!r}.")
        elif reason == CandidateReason.AMBIGUOUS_STOP_MARKER:
            reasons.append(f"Multiple stop markers under {query.body.marker_header!r}.")
        else:
            reasons.append(reason.value.replace("_", " ").capitalize() + ".")
    return reasons


def _format_report(report: DiscoveryReport) -> str:
    query = report.query
    lines = [f"Header search on worksheet {query.sheet!r}"]
    if query.column_pattern is not None:
        lines.append("Extraction method: Exact column layout")
    else:
        consecutive = "No" if query.allow_non_adjacent_columns else "Yes"
        lines.append(f"Require consecutive columns: {consecutive}")

    # Prefer actual competing matches, then rows with the most requested headers.
    candidates = sorted(
        report.candidates,
        key=lambda c: (c.selected, sum(item.matched for item in c.evidence)),
        reverse=True,
    )
    if not candidates:
        lines.append("No matching header cells found.")
    if len(report.result.matches) > 1 and all(scan.completed for scan in report.scans):
        lines.append(
            "Use Table selection to narrow Search within or choose a Matching "
            "occurrence for distinct blocks."
        )
    for candidate in candidates[:3]:
        location = f"row {candidate.header_row}" if candidate.header_row else "table"
        if candidate.name:
            location += f" ({candidate.name!r})"
        lines.append(f"Header matches on {location}")
        lines.extend(_reasons(candidate, query))
        for item in candidate.evidence:
            cells = ", ".join(cell.a1 for cell in item.coordinates[:8])
            if len(item.coordinates) > 8:
                cells += f" (+{len(item.coordinates) - 8} more)"
            lines.append(f"  {item.requested_header}: {cells or 'missing'}")
    if len(candidates) > 3:
        lines.append(f"Showing 3 of {len(candidates)} candidates.")
    if any(not scan.completed for scan in report.scans):
        lines.append("The reader stopped before completing the explanation.")
    # Run diagnostics retain only the last 24,000 characters, including tracebacks.
    text = "\n".join(lines)
    return text if len(text) <= 4000 else text[:4000] + "\n[Header details truncated]"


def header_failure_details(
    reader: ExcelReader, query: TableQuery, error: ExcelDataReaderError
) -> str:
    """Only rescan failed searches, preserving the initial diagnostic on failure."""
    if not any(
        issue.code in {DiagnosticCode.TABLE_NOT_FOUND, DiagnosticCode.AMBIGUOUS_TABLE}
        for issue in error.diagnostics
    ):
        return ""
    try:
        return "\n" + _format_report(reader.explain(query))
    except Exception:  # noqa: BLE001 - A secondary error must not mask the import failure.
        return "\nHeader search details unavailable."
