"""Ingest a worksheet table or anchor-relative value into a report partition."""

from dataclasses import replace
from pathlib import Path
from typing import Annotated, Literal, Self

import dagster as dg
import polars as pl
from excel_data_reader import (
    BodyPolicy,
    Capture,
    ExcelDataReaderError,
    ExcelReader,
    MatchSource,
    SkipBlank,
    TableQuery,
    normalize_header,
)
from pydantic import ConfigDict, Field, model_validator

from report_workbench.components.dbt_table import assert_target_does_not_replace_dbt
from report_workbench.domain.identifiers import identifier, table_identifier
from report_workbench.domain.issues import IssueError
from report_workbench.domain.sharing import Scope
from report_workbench.execution.context import ReportWorkspace
from report_workbench.ingestion.acquisition import copy_source
from report_workbench.ingestion.excel.diagnostics import (
    header_failure,
    reader_issue,
    value_issue,
)
from report_workbench.ingestion.excel.selection import (
    search_rectangle,
    select_table,
    select_value,
)
from report_workbench.ingestion.frames import (
    override_type,
    single_value_series,
    table_frame,
)
from report_workbench.ingestion.sources import ReportSource
from report_workbench.ingestion.tables import publish_input
from report_workbench.reports.period_headers import (
    resolve_header_reference_template,
    resolve_header_templates,
    resolve_path_template,
    resolve_period_header,
    resolve_period_path,
)
from report_workbench.runtime.filesystem import PROJECT_ROOT, project_path


class SingleValue(dg.Model):
    """Select one cell relative to a matching text label."""

    model_config = ConfigDict(strict=True)
    anchor: str
    output: str | None = None
    data_type: str | None = None
    row_offset: int = 0
    column_offset: int = 1
    within: str | None = None
    occurrence: int | Literal["first", "last"] | None = None

    @model_validator(mode="after")
    def validate_lookup(self) -> Self:
        if not normalize_header(self.anchor):
            raise ValueError("Enter a nonblank anchor label")
        if self.output is not None and (
            not self.output.strip() or self.output.strip().startswith("_")
        ):
            raise ValueError(
                "Enter a nonblank alias that does not start with an underscore"
            )
        if self.data_type is not None:
            override_type(self.data_type)
        if isinstance(self.occurrence, int) and self.occurrence < 1:
            raise ValueError("Matching occurrence starts at 1")
        if self.row_offset == self.column_offset == 0:
            raise ValueError("Both offsets cannot be zero")
        if self.within is not None:
            search_rectangle(self.within)
        return self


def _resolve_values(
    context: dg.ResolutionContext, values: list[SingleValue] | None
) -> list[SingleValue] | None:
    if values is None:
        return None
    return [
        SingleValue.model_validate(
            {
                **item.model_dump(),
                "anchor": resolve_header_reference_template(context, item.anchor),
            }
        )
        for item in values
    ]


def _resolve_single_value(
    context: dg.ResolutionContext, value: SingleValue | None
) -> SingleValue | None:
    """Keep the original one-lookup format readable."""
    if value is None:
        return None
    return value.model_copy(
        update={"anchor": resolve_header_reference_template(context, value.anchor)}
    )


def _output_name(lookup: SingleValue, anchor: str, seen: set[str]) -> str:
    output = (lookup.output or anchor).strip()
    if not output or output.startswith("_"):
        raise ValueError(f"Set an output alias for {anchor!r}")
    if output.casefold() in seen:
        raise ValueError(
            f"Duplicate output {output!r}. Give each value a distinct alias."
        )
    seen.add(output.casefold())
    return output


def _read_values(
    reader: ExcelReader,
    sheet: str,
    workspace: ReportWorkspace,
    lookups: list[SingleValue],
) -> tuple[pl.DataFrame, dict[str, str]]:
    """Resolve all cells and conversions before publishing the row."""
    columns = []
    coordinates = {}
    seen: set[str] = set()
    for index, lookup in enumerate(lookups, start=1):
        anchor = resolve_period_header(
            lookup.anchor, workspace.period, variant=workspace.variant
        )
        output = _output_name(lookup, anchor, seen)
        selected = None
        try:
            matches = reader.find_values_from_anchor(
                anchor,
                sheet=sheet,
                row_offset=lookup.row_offset,
                column_offset=lookup.column_offset,
                within=search_rectangle(lookup.within) if lookup.within else None,
            )
            selected = select_value(matches, lookup.occurrence, anchor=anchor)
            columns.append(
                single_value_series(selected.value_cell, output, lookup.data_type)
            )
        except (ExcelDataReaderError, ValueError) as error:
            diagnostic = f"Value {index} ({output!r}), anchor {anchor!r}: {error}"
            issue = value_issue(
                error,
                sheet,
                anchor,
                index,
                selected.value_cell.address if selected else None,
            )
            if issue is None:
                raise ValueError(diagnostic) from error
            raise IssueError(diagnostic, issue) from error
        prefix = f"{output} " if len(lookups) > 1 else ""
        coordinates[prefix + "anchor_cell"] = f"{sheet}!{selected.anchor_cell.address}"
        coordinates[prefix + "value_cell"] = f"{sheet}!{selected.value_cell.address}"
    return pl.DataFrame(columns), coordinates


class ColumnPatternEntry(dg.Model, dg.Resolvable):
    """Declare one physical column in an exact worksheet layout."""

    type: Literal["header", "capture", "skip_blank"]
    name: Annotated[
        str | None,
        dg.Resolver(resolve_header_reference_template, inject_before_resolve=False),
    ] = None

    @model_validator(mode="after")
    def validate_name(self) -> Self:
        if self.type == "skip_blank":
            if "name" in self.model_fields_set:
                raise ValueError("A skipped blank header cannot have a name")
        elif self.name is None or not normalize_header(self.name):
            raise ValueError("Matched and captured headers require a nonempty name")
        return self


def _validate_pattern_names(names: list[str]) -> None:
    normalized: set[str] = set()
    for name in names:
        key = normalize_header(name)
        if not key:
            raise ValueError(f"Column pattern output name {name!r} is empty")
        if key in normalized:
            raise ValueError(f"Duplicate column pattern output name: {name!r}")
        normalized.add(key)


class ExcelTableStep(dg.Model, dg.Resolvable):
    """Load a selected worksheet table into the report month's DuckDB database.

    Attributes:
        type: Selects Excel Table ingestion within a report's steps.
        depends_on: One upstream workbook producer when no source or path is set.
        source: Name of a fetched workbook in the containing report's sources mapping.
        source_path: Direct original path; exclusive with source. Direct ingestion
            stages its own copy before reading, relative to the configuration folder.
        sheet: Worksheet containing the selected table.
        table_name: Workbook-authored Excel Table name.
        individual_values: Ordered anchor lookups published as one row.
        single_value: Legacy one-cell selector.
        columns: Required header names used to find a table, in output order.
            Headers may be reordered or nonadjacent on the worksheet.
            Reporting-period date placeholders resolve before discovery.
        require_consecutive_columns: Require columns to form one gap-free block
            on the worksheet, in any order.
        column_pattern: Consecutive named, captured, and skipped worksheet columns.
        within: Inclusive A1 rectangle limiting discovery and body rows.
        occurrence: One-based matching block in row then column order.
        stop_at: Literal text marker whose row is included in the body.
        stop_before: Literal text marker whose row is excluded from the body.
        marker_header: Selected header whose physical column is searched for the marker.
        blank_rows: Consecutive blank selected rows ending a header-discovered body.
            Defaults to the reader's two-row boundary; exclusive with markers.
        column_types: Optional DuckDB-style type overrides; other columns are inferred.
        target_table: Destination in schema.table form, such as inputs.data.
    """

    scope: Scope = "variant"

    type: Literal["excel_table"] = "excel_table"
    depends_on: list[str] = Field(default_factory=list)
    source: Annotated[str, Field(min_length=1)] | None = None
    source_path: Annotated[
        Annotated[str, Field(min_length=1)] | None,
        dg.Resolver(
            resolve_path_template,
            model_field_type=str | None,
            inject_before_resolve=False,
        ),
    ] = None
    sheet: Annotated[
        str, dg.Resolver(resolve_header_reference_template, inject_before_resolve=False)
    ]
    table_name: Annotated[
        Annotated[str, Field(min_length=1)] | None,
        dg.Resolver(
            resolve_header_reference_template,
            model_field_type=str | None,
            inject_before_resolve=False,
        ),
    ] = None
    columns: Annotated[
        Annotated[list[str], Field(min_length=1)] | None,
        dg.Resolver(
            resolve_header_templates,
            model_field_type=list[str] | str | None,
            inject_before_resolve=False,
        ),
    ] = None
    require_consecutive_columns: bool = False
    column_pattern: Annotated[list[ColumnPatternEntry], Field(min_length=1)] | None = (
        None
    )
    individual_values: Annotated[
        list[SingleValue] | None,
        dg.Resolver(
            _resolve_values,
            model_field_type=list[SingleValue] | None,
            inject_before_resolve=False,
        ),
    ] = None
    single_value: Annotated[
        SingleValue | None,
        dg.Resolver(
            _resolve_single_value,
            model_field_type=SingleValue | None,
            inject_before_resolve=False,
        ),
    ] = None
    within: str | None = None
    occurrence: Annotated[int, Field(strict=True, ge=1)] | None = None
    stop_at: Annotated[str | None, dg.Resolver.passthrough()] = None
    stop_before: Annotated[str | None, dg.Resolver.passthrough()] = None
    blank_rows: Annotated[int, Field(strict=True, ge=1)] | None = None
    marker_header: Annotated[
        str | None,
        dg.Resolver(resolve_header_reference_template, inject_before_resolve=False),
    ] = None
    column_types: dict[str, str] = Field(default_factory=dict)
    target_table: str

    @property
    def value_lookups(self) -> list[SingleValue] | None:
        if self.single_value is None:
            return self.individual_values
        output = self.single_value.output or "value"
        return [
            self.single_value.model_copy(
                update={
                    "output": output,
                    "data_type": self.column_types.get(
                        output, self.single_value.data_type
                    ),
                }
            )
        ]

    @model_validator(mode="after")
    def validate_source(self) -> Self:
        """Require a named snapshot, a direct original, or one upstream artifact."""
        if (
            self.source is None
            and self.source_path is None
            and len(self.depends_on) == 1
        ):
            return self
        if (self.source is None) == (self.source_path is None):
            raise ValueError("Configure exactly one of source or source_path")
        if self.source is not None:
            identifier(self.source)
        return self

    @model_validator(mode="after")
    def validate_selector(self) -> Self:
        """Require one selector and a named anchor for exact layouts."""
        if (
            sum(
                value is not None
                for value in (
                    self.table_name,
                    self.columns,
                    self.column_pattern,
                    self.single_value,
                    self.individual_values,
                )
            )
            != 1
        ):
            raise ValueError(
                "Configure exactly one of table_name, columns, column_pattern or individual_values"
            )
        lookups = self.value_lookups
        if lookups is not None:
            if not lookups:
                raise ValueError("Add at least one value")
            if self.within is not None or self.occurrence is not None:
                raise ValueError("Set within and occurrence on each value")
            if any(
                value is not None
                for value in (
                    self.blank_rows,
                    self.stop_at,
                    self.stop_before,
                    self.marker_header,
                )
            ):
                raise ValueError("Body rules cannot be used with individual values")
            if self.individual_values is not None and self.column_types:
                raise ValueError("Set data_type on each individual value")
            seen: set[str] = set()
            for lookup in lookups:
                _output_name(lookup, lookup.anchor, seen)
            if self.single_value and self.column_types.keys() - {
                self.single_value.output or "value"
            }:
                raise ValueError("Type override must match the selected output")
        if self.require_consecutive_columns and self.columns is None:
            raise ValueError("require_consecutive_columns requires columns")
        if self.table_name is not None and (
            self.within is not None or self.occurrence is not None
        ):
            raise ValueError("within and occurrence require columns or column_pattern")
        if self.within is not None:
            search_rectangle(self.within)
        if self.column_pattern is not None:
            if not any(entry.type == "header" for entry in self.column_pattern):
                raise ValueError("Column pattern requires at least one matched header")
            _validate_pattern_names(self._configured_output_names())
        return self

    @model_validator(mode="after")
    def validate_marker_boundary(self) -> Self:
        """Require a single marker mode and an unambiguous selected header."""
        if self.blank_rows is not None:
            if self.table_name is not None:
                raise ValueError("blank_rows requires columns or column_pattern")
            if self.stop_at is not None or self.stop_before is not None:
                raise ValueError("blank_rows cannot be combined with a marker boundary")
        if self.stop_at is not None and self.stop_before is not None:
            raise ValueError("Configure only one of stop_at or stop_before")
        if self.stop_at is None and self.stop_before is None:
            if self.marker_header is not None:
                raise ValueError("marker_header requires stop_at or stop_before")
            return self
        if self.table_name is not None:
            raise ValueError(
                "Marker boundaries require columns or column_pattern and cannot use table_name"
            )
        if self.marker_header is None:
            raise ValueError("marker_header is required with stop_at or stop_before")

        self._marker_body_policy(self.marker_header)
        self._marker_column_index()
        return self

    def _marker_body_policy(self, header: str) -> BodyPolicy:
        if self.stop_at is not None:
            return BodyPolicy.stop_at(self.stop_at, header=header)
        assert self.stop_before is not None  # A marker mode is configured.
        return BodyPolicy.stop_before(self.stop_before, header=header)

    def _marker_column_index(self) -> int:
        assert self.marker_header is not None
        header = normalize_header(self.marker_header)
        indexes = [
            index
            for index, name in enumerate(self._configured_output_names())
            if normalize_header(name) == header
        ]
        if len(indexes) != 1:
            selector = (
                "column_pattern" if self.column_pattern is not None else "columns"
            )
            raise ValueError(
                f"marker_header {self.marker_header!r} must match exactly one entry in {selector}"
            )
        return indexes[0]

    def _configured_output_names(self) -> list[str]:
        if self.column_pattern is not None:
            return [
                entry.name for entry in self.column_pattern if entry.name is not None
            ]
        assert self.columns is not None
        return self.columns

    def run(
        self,
        workspace: ReportWorkspace,
        asset_name: str,
        base_path: Path = PROJECT_ROOT,
        source_filename: str | None = None,
        source_definition: ReportSource | None = None,
        dbt_models: dict[str, tuple[str, str, str | None]] | None = None,
    ) -> dict[str, str | int]:
        """Stage and extract a workbook, replacing only this asset's destination.

        Args:
            workspace: The selected report/month's database and output directories.
            asset_name: Step name supplied by the containing report.
            base_path: Report configuration folder for resolving relative input paths.
            source_filename: Published name of a referenced named source workbook.
            source_definition: Named source settings for a period-dependent filename.
            dbt_models: SQL models whose existing output must not be replaced.

        Returns:
            Dagster metadata with database, staged source, and preview paths,
            the destination table name, and its row count.
        """
        workspace.create()
        identifier(asset_name)
        table_identifier(self.target_table)
        if workspace.inputs:
            (artifact,) = workspace.inputs.values()
            source = staged = artifact.path
        elif (
            self.source is not None
            and source_definition is not None
            and source_definition.attachment
        ):
            source = staged = workspace.fetched_attachment_path(
                self.source,
                source_definition.filename_for(
                    self.source, workspace.period, variant=workspace.variant
                ),
            )
        elif self.source is not None:
            filename = (
                source_definition.filename_for(
                    self.source, workspace.period, variant=workspace.variant
                )
                if source_definition is not None
                else source_filename
            )
            source = staged = workspace.fetched_source_path(self.source, filename)
            if not staged.is_file():
                raise FileNotFoundError(f"Fetch source {self.source!r} first: {staged}")
        else:
            if self.source_path is None:
                raise ValueError(f"Missing published workbook input for {asset_name!r}")
            source = project_path(
                resolve_period_path(
                    self.source_path, workspace.period, variant=workspace.variant
                ),
                base_path,
            )
            if source == (workspace.inputs_dir / f"{asset_name}.xlsx").resolve():
                raise ValueError(
                    "The original source and inspection output must be different"
                )
            staged = workspace.source_path(
                f"{asset_name}_source", f"{asset_name}_source{source.suffix.lower()}"
            )
            # Direct-path compatibility keeps the latest complete ingestion attempt.
            copy_source(source, staged, workspace, asset_name)
        if staged.suffix.lower() == ".xls" and self.table_name is not None:
            raise ValueError(
                "Native Excel Table names require xlsx. Select headers for xls files."
            )
        columns = self.columns
        pattern: list[str | Capture | SkipBlank] | None = None
        sheet = self.sheet
        table_name = self.table_name
        try:
            sheet = resolve_period_header(
                self.sheet, workspace.period, variant=workspace.variant
            )
            if columns is not None:
                resolved: list[str] = []
                for header in columns:
                    name = resolve_period_header(
                        header, workspace.period, variant=workspace.variant
                    )
                    if name in resolved:
                        raise ValueError(f"Duplicate resolved column header: {name!r}")
                    resolved.append(name)
                columns = resolved
            if self.column_pattern is not None:
                pattern = []
                columns = []
                for entry in self.column_pattern:
                    if entry.name is None:
                        pattern.append(SkipBlank())
                    else:
                        name = resolve_period_header(
                            entry.name, workspace.period, variant=workspace.variant
                        )
                        pattern.append(
                            Capture(name) if entry.type == "capture" else name
                        )
                        columns.append(name)
                _validate_pattern_names(columns)
            column_types: dict[str, str] = {}
            for header, kind in self.column_types.items():
                name = resolve_period_header(
                    header, workspace.period, variant=workspace.variant
                )
                if name in column_types:
                    raise ValueError(f"Duplicate resolved type override: {name!r}")
                column_types[name] = kind
            lookups = self.value_lookups
            workbook = (
                ExcelReader.open(staged, value_mode="cached")
                if lookups is not None
                else ExcelReader.open(staged)
            )
            with workbook as reader:
                if lookups is not None:
                    frame, coordinates = _read_values(reader, sheet, workspace, lookups)
                elif self.table_name is not None:
                    table_name = resolve_period_header(
                        self.table_name, workspace.period, variant=workspace.variant
                    )
                    table = reader.get_table(table_name, sheet=sheet)
                else:
                    # Discovery preserves requested column order and rejects ambiguity.
                    assert columns is not None  # Enforced by validate_selector.
                    body = (
                        self._marker_body_policy(columns[self._marker_column_index()])
                        if self.marker_header is not None
                        else BodyPolicy.until_blank_rows(self.blank_rows or 2)
                    )
                    query = TableQuery(
                        required_headers=tuple(columns) if pattern is None else (),
                        allow_non_adjacent_columns=not self.require_consecutive_columns,
                        column_pattern=pattern,
                        sheet=sheet,
                        within=search_rectangle(self.within) if self.within else None,
                        body=body,
                    )
                    try:
                        match = select_table(reader, query, self.occurrence)
                    except ExcelDataReaderError as error:
                        details, issue = header_failure(reader, query, error)
                        raise IssueError(f"{error}{details}", issue) from error
                    if match.source is MatchSource.NATIVE_TABLE:
                        if self.marker_header is not None:
                            raise ValueError(
                                f"Marker boundary cannot be applied to native Excel Table {match.name!r}"
                            )
                        if self.blank_rows is not None:
                            raise ValueError(
                                f"Blank-row boundary cannot be applied to native Excel Table {match.name!r}"
                            )
                    # Keep configured names stable across normalized source spellings.
                    # Replacing only names retains raw labels and physical coordinates.
                    match = replace(
                        match,
                        columns=tuple(
                            replace(column, name=name)
                            for name, column in zip(columns, match.columns, strict=True)
                        ),
                    )
                    table = reader.extract(match)
                if lookups is None:
                    frame = table_frame(table, column_types)
                    coordinates = {
                        "source_range": f"{table.match.sheet}!{table.match.range}"
                    }
            assert_target_does_not_replace_dbt(
                workspace,
                base_path,
                dbt_models or {},
                self.target_table,
                destination_label="Excel",
            )
            preview, count = publish_input(
                workspace, asset_name, self.target_table, frame
            )
        except Exception as error:
            if self.value_lookups is not None:
                selection = "individual values"
            elif self.table_name is not None:
                selection = f"table {self.table_name}"
            elif self.column_pattern is not None:
                selection = (
                    f"column pattern {self.column_pattern}, resolved to {pattern}"
                )
            else:
                selection = f"columns {self.columns}, resolved to {columns}"
            if self.within is not None:
                selection += f", within {self.within}"
            if self.occurrence is not None:
                selection += f", occurrence {self.occurrence}"
            failure = RuntimeError(
                f"Reading {source}, sheet {self.sheet}, {selection}: {error}"
            )
            if isinstance(error, ExcelDataReaderError):
                detail = IssueError(
                    str(error), reader_issue(error, sheet, table=table_name)
                )
                detail.__cause__ = error
                raise failure from detail
            raise failure from error
        return {
            "database_path": str(workspace.database_path),
            "table": self.target_table,
            "row_count": count,
            "preview_path": str(preview),
            "source_path": str(staged),
            **coordinates,
            **(
                {"published_source_path": str(staged)}
                if self.source_path is not None
                else {}
            ),
        }
