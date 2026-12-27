"""Explain failed Excel header searches without logging worksheet data."""

from dataclasses import replace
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

from report_workbench.domain.issues import IssueError, WorkbenchIssue


def value_issue(
    error: Exception,
    sheet: str,
    anchor: str,
    index: int,
    address: str | None,
) -> WorkbenchIssue | None:
    """Show configured labels and coordinates without disclosing cell values."""
    if isinstance(error, IssueError):
        issue = error.issue
    elif address:
        issue = WorkbenchIssue(
            "excel.value_invalid",
            "Could not read the selected value",
            f"Value {index} ({anchor!r}) points to {sheet}!{address}.",
            "Check for a blank or error, verify the data type and offsets, and recalculate formulas in Excel before saving.",
        )
    elif isinstance(error, ExcelDataReaderError):
        codes = {item.code for item in error.diagnostics}
        if DiagnosticCode.ANCHOR_NOT_FOUND in codes:
            issue = WorkbenchIssue(
                "excel.anchor_missing",
                "Label not found",
                f"Could not find {anchor!r} on {sheet!r} for value {index}.",
                "Check Anchor text and Search within for this value.",
                field_path="anchor",
            )
        elif DiagnosticCode.ANCHOR_TARGET_OUT_OF_BOUNDS in codes:
            issue = WorkbenchIssue(
                "excel.target_outside_range",
                "Value outside the search range",
                f"The offsets for {anchor!r} on {sheet!r} point outside the allowed range.",
                "Adjust the offsets or include both cells in Search within.",
                field_path="within",
            )
        else:
            return reader_issue(error, sheet)
    else:
        return None
    path = f"individual_values.{index - 1}"
    return replace(
        issue,
        field_path=f"{path}.{issue.field_path}" if issue.field_path else path,
        context={"sheet": sheet, "anchor": anchor, **issue.context},
    )


def reader_issue(
    error: ExcelDataReaderError, sheet: str, *, table: str | None = None
) -> WorkbenchIssue:
    codes = {item.code for item in error.diagnostics}
    if DiagnosticCode.SHEET_NOT_FOUND in codes:
        return WorkbenchIssue(
            "excel.sheet_missing",
            "Worksheet not found",
            f"The workbook has no worksheet named {sheet!r}.",
            "Check the worksheet name and the workbook for this period.",
            field_path="sheet",
        )
    if DiagnosticCode.SCAN_LIMIT_EXCEEDED in codes:
        return WorkbenchIssue(
            "excel.scan_incomplete",
            "Search limit reached",
            f"The search on {sheet!r} stopped before it could verify all matches.",
            "Narrow Search within to the relevant cells.",
        )
    if DiagnosticCode.AMBIGUOUS_TABLE in codes:
        return WorkbenchIssue(
            "excel.table_ambiguous",
            "Multiple tables matched",
            f"More than one block on {sheet!r} fits the configured headers.",
            "Narrow Search within or choose a matching occurrence.",
            field_path="occurrence",
        )
    if table and codes.intersection(
        {DiagnosticCode.TABLE_NOT_FOUND, DiagnosticCode.NATIVE_TABLE_NOT_FOUND}
    ):
        return WorkbenchIssue(
            "excel.table_missing",
            "Excel table not found",
            f"Could not find the named table {table!r} on {sheet!r}.",
            "Check the table name in Excel and the selected worksheet.",
            field_path="table_name",
        )
    if DiagnosticCode.ENCRYPTED_WORKBOOK in codes:
        return WorkbenchIssue(
            "excel.encrypted",
            "Workbook is encrypted",
            "Workbench cannot open this protected workbook.",
            "Choose a readable workbook that you have permission to use.",
        )
    return WorkbenchIssue(
        "excel.read_failed",
        "Could not read the workbook",
        f"Workbench could not extract the requested data from {sheet!r}.",
        "Check the workbook format, worksheet and extraction settings.",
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


def _ranked_candidates(report: DiscoveryReport) -> list[DiscoveryCandidate]:
    return sorted(
        report.candidates,
        key=lambda c: (c.selected, sum(item.matched for item in c.evidence)),
        reverse=True,
    )


def _format_report(report: DiscoveryReport) -> str:
    query = report.query
    lines = [f"Header search on worksheet {query.sheet!r}"]
    if query.column_pattern is not None:
        lines.append("Extraction method: Exact column layout")
    else:
        consecutive = "No" if query.allow_non_adjacent_columns else "Yes"
        lines.append(f"Require consecutive columns: {consecutive}")

    # Prefer actual competing matches, then rows with the most requested headers.
    candidates = _ranked_candidates(report)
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


def header_failure(
    reader: ExcelReader, query: TableQuery, error: ExcelDataReaderError
) -> tuple[str, WorkbenchIssue]:
    """Only rescan failed searches, preserving the initial diagnostic on failure."""
    issue = reader_issue(error, str(query.sheet))
    codes = {item.code for item in error.diagnostics}
    if not codes.intersection(
        {DiagnosticCode.TABLE_NOT_FOUND, DiagnosticCode.AMBIGUOUS_TABLE}
    ):
        return "", issue
    if DiagnosticCode.TABLE_NOT_FOUND in codes and issue.code == "excel.read_failed":
        issue = WorkbenchIssue(
            "excel.table_missing",
            "No matching table",
            f"No matching table found on {query.sheet!r}.",
            "Check the headers, search range and table layout in the import settings.",
            field_path="column_pattern"
            if query.column_pattern is not None
            else "columns",
            context={"sheet": str(query.sheet)},
        )
    try:
        report = reader.explain(query)
        if issue.code == "excel.table_missing":
            message = issue.message
            context = issue.context.copy()
            candidates = _ranked_candidates(report)
            if candidates:
                best = candidates[0]
                missing = [e.requested_header for e in best.evidence if not e.matched]
                if missing and best.header_row:
                    context.update(
                        header_row=best.header_row, missing_headers=missing[:5]
                    )
                    message += f" Row {best.header_row} is missing: " + ", ".join(
                        missing[:5]
                    )
                else:
                    message += " " + " ".join(_reasons(best, query)[:2])
            elif query.required_headers:
                message += (
                    " Requested headers include "
                    + ", ".join(query.required_headers[:5])
                    + "."
                )
            issue = replace(issue, message=message, context=context)
        return "\n" + _format_report(report), issue
    except Exception:  # noqa: BLE001 - A secondary error must not mask the import failure.
        return "\nHeader search details unavailable.", issue


def header_failure_details(
    reader: ExcelReader, query: TableQuery, error: ExcelDataReaderError
) -> str:
    """Preserve the original diagnostics helper for existing callers."""
    return header_failure(reader, query, error)[0]
