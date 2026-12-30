"""Extract a header-selected table from the Mail revision for this run."""

from collections import Counter
from pathlib import Path
from typing import Annotated, Literal, Self

import dagster as dg
import polars as pl
from bs4 import BeautifulSoup
from email_handler.exceptions import TableExtractionError
from email_handler.extractors import extract_html_tables
from email_handler.schemas import ExtractedTable, TableSelector
from pydantic import Field, field_validator, model_validator

from report_workbench.components.dbt_table import assert_target_does_not_replace_dbt
from report_workbench.domain.identifiers import identifier
from report_workbench.domain.issues import IssueError, WorkbenchIssue
from report_workbench.domain.sharing import Scope
from report_workbench.execution.context import ReportWorkspace
from report_workbench.ingestion.frames import override_type, text_column
from report_workbench.ingestion.tables import publish_input
from report_workbench.reports.period_headers import resolve_period_header
from report_workbench.runtime.filesystem import PROJECT_ROOT

SOURCE_PREVIEW_ROWS = 8


def _key(name: str) -> str:
    return " ".join(name.split()).casefold()


def validate_header_range(start: int | None, end: int | None) -> None:
    if end is not None and (start is None or end < start):
        raise ValueError("Choose a first header row and an end row at or after it.")


def _extract(html: str | bytes, selector: TableSelector) -> list[ExtractedTable]:
    try:
        return extract_html_tables(html, selector)
    except TableExtractionError as error:
        raise ValueError(str(error)) from error


def _header_grids(html: str | bytes, through: int) -> dict[int, list[list[str | None]]]:
    """Retain original row numbers and cell origins through the public span expander."""
    soup = BeautifulSoup(html, "html.parser")
    tables = soup.find_all("table")
    # Keep document order but isolate nested tables before copying their rows.
    for table in reversed(tables):
        table.extract()
    projection = BeautifulSoup("", "html.parser")
    for table in tables:
        copy = projection.new_tag("table")
        projection.append(copy)
        for number, row in enumerate(table.find_all("tr", limit=through), start=1):
            line = projection.new_tag("tr")
            copy.append(line)
            # The extractor discards empty data rows. A temporary leading cell
            # preserves even an empty <tr> in the numbered source preview.
            marker = projection.new_tag("td")
            marker.string = str(number)
            line.append(marker)
            for cell in row.find_all(["td", "th"], recursive=False):
                # A rowspan repeats its origin, unlike two distinct equal labels.
                cell.insert(0, f"{number} ")
                line.append(cell)
    grids = _extract(str(projection), TableSelector(header_row=0))
    results = {}
    for grid in grids:
        first: list[str | None] = [value or None for value in grid.columns[1:]]
        results[grid.source_index] = [first, *(row[1:] for row in grid.rows)]
    return results


def _label(value: str | None) -> str:
    return value.partition(" ")[2] if value else ""


def _flatten(rows: list[list[str | None]], data_width: int) -> list[str]:
    names = []
    for column in zip(*rows, strict=True):
        parts = [_label(value) for value in dict.fromkeys(column)]
        names.append("_".join(part for part in parts if part))
    # The source preview can be wider than the chosen headers and body.
    while len(names) > data_width and not names[-1]:
        names.pop()
    return names + [""] * (data_width - len(names))


def _tables(
    html: bytes,
    start: int | None,
    end: int | None,
    required: list[str],
    *,
    preview: bool = False,
) -> tuple[list[ExtractedTable], dict[int, list[list[str | None]]]]:
    validate_header_range(start, end)
    # Outlook emits UTF-8 even if the embedded charset still says Windows-1252.
    body = _decode_body(html)
    last = end or start
    multiple = start is not None and last is not None and last > start
    selector = TableSelector(
        required_columns=required,
        header_row="auto" if last is None else last - 1,
    )
    through = max(SOURCE_PREVIEW_ROWS if preview else 0, (last or 0) if multiple else 0)
    grids = _header_grids(body, through) if through else {}
    if not multiple:
        return _extract(body, selector), grids
    assert start is not None and last is not None
    # Let the library parse the body after the final header row, with its
    # normal handling of blank data rows, nested tables and merged cells.
    matches = []
    wanted = set(map(_key, selector.required_columns))
    for table in _extract(body, TableSelector(header_row=last - 1)):
        rows = grids[table.source_index][start - 1 : last]
        names = _flatten(rows, len(table.columns))
        if not wanted.issubset(map(_key, names)):
            continue
        matches.append(
            ExtractedTable(
                source_index=table.source_index,
                caption=table.caption,
                columns=names,
                rows=[row + [None] * (len(names) - len(row)) for row in table.rows],
            )
        )
    return matches, grids


def _decode_body(html: bytes) -> str | bytes:
    try:
        return html.decode("utf-8-sig")
    except UnicodeDecodeError:
        # A manual MSG can contain a body in its original Windows encoding.
        return html


def preview_tables(
    html: bytes, header_row: int | None, header_row_end: int | None = None
) -> list[dict]:
    tables, grids = _tables(html, header_row, header_row_end, [], preview=True)
    keys = [Counter(map(_key, table.columns)) for table in tables]
    result = []
    for index, table in enumerate(tables):
        # Never guess which physical column a repeated label means.
        headers = [
            name
            for name in table.columns
            if _key(name) and keys[index][_key(name)] == 1
        ]
        required = set(map(_key, headers))
        matches = (
            [i for i, columns in enumerate(keys) if required.issubset(columns)]
            if required
            else []
        )
        result.append(
            {
                "position": table.source_index + 1,
                "source_rows": [
                    [_label(value) for value in row]
                    for row in grids[table.source_index][:SOURCE_PREVIEW_ROWS]
                ],
                "duplicates": _duplicates(table, header_row, header_row_end),
                "headers": headers,
                "columns": table.columns,
                "row_count": len(table.rows),
                "sample": table.rows[:3],
                "occurrence": matches.index(index) + 1 if len(matches) > 1 else None,
            }
        )
    return result


def _duplicates(table: ExtractedTable, start: int | None, end: int | None) -> list[str]:
    if not start or not end or start == end:
        return []
    counts = Counter(map(_key, table.columns))
    return list(
        dict.fromkeys(name for name in table.columns if name and counts[_key(name)] > 1)
    )


def select_table(
    html: bytes,
    required: list[str],
    header_row: int | None,
    occurrence: int | None,
    header_row_end: int | None = None,
) -> ExtractedTable:
    if not required:
        raise ValueError("Enter at least one required header.")
    matches, _ = _tables(html, header_row, header_row_end, required)
    if not matches:
        raise IssueError(
            f"No email table contains all required headers {required!r}.",
            WorkbenchIssue(
                "email.table_missing",
                "Email table not found",
                "No table in the email contains all required headers.",
                "Preview the email and check the required headers and header rows.",
                field_path="required_headers",
            ),
        )
    if occurrence is None:
        if len(matches) != 1:
            raise IssueError(
                f"{len(matches)} email tables match {required!r}. Choose a matching occurrence.",
                WorkbenchIssue(
                    "email.table_ambiguous",
                    "Multiple email tables matched",
                    f"{len(matches)} tables contain the required headers.",
                    "Choose a matching occurrence, counting from 1, or require more headers.",
                    field_path="occurrence",
                ),
            )
        occurrence = 1
    if not 1 <= occurrence <= len(matches):
        raise IssueError.public(
            WorkbenchIssue(
                "email.occurrence",
                "Email table occurrence unavailable",
                f"Occurrence {occurrence} is unavailable. Found {len(matches)} matching email tables.",
                "Review the table preview and select an available occurrence.",
                field_path="occurrence",
            )
        )
    table = matches[occurrence - 1]
    if duplicates := _duplicates(table, header_row, header_row_end):
        raise IssueError(
            f"Duplicate flattened headers {duplicates!r}. Check the header rows.",
            WorkbenchIssue(
                "email.duplicate_headers",
                "Duplicate email headers",
                "Combining the selected header rows produced duplicate names.",
                "Adjust the start and end header rows to make each column unique.",
                field_path="header_row",
            ),
        )
    return table


class EmailColumn(dg.Model, dg.Resolvable):
    source: Annotated[str, dg.Resolver.passthrough()]
    output: str | None = None
    data_type: str = "VARCHAR"

    @field_validator("data_type")
    @classmethod
    def validate_type(cls, value: str) -> str:
        kind = value.strip().upper()
        override_type(kind)
        return kind


class EmailTableStep(dg.Model, dg.Resolvable):
    """Import one email table. Header rows and matching occurrences start at one."""

    scope: Scope = "variant"

    type: Literal["email_table"] = "email_table"
    depends_on: Annotated[list[str], Field(min_length=1, max_length=1)]
    # Picker values come from email. Only the restricted runtime date grammar applies.
    required_headers: Annotated[list[str], dg.Resolver.passthrough()]
    header_row: Annotated[int, Field(strict=True, ge=1)] | None = None
    header_row_end: Annotated[int, Field(strict=True, ge=1)] | None = None
    occurrence: Annotated[int, Field(strict=True, ge=1)] | None = None
    mappings: Annotated[list[EmailColumn], Field(min_length=1)] | None = None
    target_table: str

    @model_validator(mode="after")
    def validate_columns(self) -> Self:
        validate_header_range(self.header_row, self.header_row_end)
        if not self.required_headers:
            raise ValueError("Enter at least one required header.")
        TableSelector(required_columns=self.required_headers)
        if self.mappings:
            names = set()
            for mapping in self.mappings:
                output = mapping.source if mapping.output is None else mapping.output
                if (
                    not _key(mapping.source)
                    or not _key(output)
                    or _key(output) in names
                ):
                    raise ValueError(
                        "Use nonblank email headers and unique output column names."
                    )
                names.add(_key(output))
        return self

    def run(
        self,
        workspace: ReportWorkspace,
        asset_name: str,
        base_path: Path = PROJECT_ROOT,
        dbt_models: dict[str, tuple[str, str, str | None]] | None = None,
    ) -> dict[str, str | int]:
        identifier(asset_name)
        body = workspace.inputs[self.depends_on[0]].path

        def resolve(header: str) -> str:
            return resolve_period_header(
                header, workspace.period, variant=workspace.variant
            ).strip()

        required = [resolve(header) for header in self.required_headers]
        table = select_table(
            body.read_bytes(),
            required,
            self.header_row,
            self.occurrence,
            self.header_row_end,
        )
        keys = list(map(_key, table.columns))
        mappings = self.mappings or [
            EmailColumn(source=name) for name in self.required_headers
        ]
        columns = []
        outputs = set()
        for position, mapping in enumerate(mappings, 1):
            name = resolve(mapping.source)
            output = mapping.output.strip() if mapping.output else name
            if not name or keys.count(_key(name)) != 1:
                raise IssueError(
                    f"Expected exactly one column named {name!r} in email table {table.source_index + 1}.",
                    WorkbenchIssue(
                        "email.mapping",
                        "Email column not found",
                        f"Mapping {position} did not match exactly one source column.",
                        "Check the source header against the selected email table.",
                        field_path=f"mappings.{position - 1}.source",
                    ),
                )
            if _key(output) in outputs:
                raise ValueError(f"Duplicate email output column {output!r}.")
            outputs.add(_key(output))
            index = keys.index(_key(name))
            try:
                column = text_column(
                    output,
                    [row[index] or None for row in table.rows],
                    mapping.data_type,
                    f"email table {table.source_index + 1}, header {name!r}",
                )
            except (ValueError, pl.exceptions.PolarsError) as error:
                raise IssueError(
                    str(error),
                    WorkbenchIssue(
                        "email.conversion",
                        "Email column type mismatch",
                        f"Column {position} could not be converted to the selected type.",
                        "Review the column mapping and choose a type that fits every row.",
                        field_path=f"mappings.{position - 1}.data_type",
                    ),
                ) from error
            columns.append(column)
        frame = pl.DataFrame(columns)
        assert_target_does_not_replace_dbt(
            workspace,
            base_path,
            dbt_models or {},
            self.target_table,
            destination_label="Email",
        )
        preview, count = publish_input(workspace, asset_name, self.target_table, frame)
        return {
            "database_path": str(workspace.database_path),
            "table": self.target_table,
            "row_count": count,
            "preview_path": str(preview),
            "mail_revision": body.parent.name,
        }
