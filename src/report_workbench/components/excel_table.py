"""Ingest a named or header-selected worksheet table into a report partition."""

from dataclasses import replace
from pathlib import Path
from typing import Annotated, Literal, Self
from uuid import uuid4

import dagster as dg
import duckdb
from excel_data_reader import (
    BodyPolicy,
    ExcelReader,
    MatchSource,
    TableQuery,
    normalize_header,
)
from pydantic import Field, model_validator

from report_workbench.inspection_exports import export_table
from report_workbench.period_headers import (
    resolve_header_reference_template,
    resolve_header_templates,
    resolve_path_template,
    resolve_period_header,
    resolve_period_path,
)
from report_workbench.report_sources import ReportSource, copy_source
from report_workbench.report_workspace import (
    PROJECT_ROOT,
    ReportWorkspace,
    identifier,
    project_path,
    table_identifier,
)
from report_workbench.table_frames import ArrowFrame, table_frame


class ExcelTableStep(dg.Model, dg.Resolvable):
    """Load a selected worksheet table into the report month's DuckDB database.

    Attributes:
        type: Selects Excel Table ingestion within a report's steps.
        depends_on: Local names of steps that must finish before ingestion.
        source: Name of a fetched workbook in the containing report's sources mapping.
        source_path: Direct original path; exclusive with source. Direct ingestion
            stages its own copy before reading, relative to the configuration folder.
        sheet: Worksheet containing the selected table.
        table_name: Workbook-authored Excel Table name; exclusive with columns.
        columns: Required header names used to find a table, in output order.
            Headers may be reordered or nonadjacent on the worksheet.
            Reporting-period date placeholders resolve before discovery.
        stop_at: Literal text marker whose row is included in the body.
        stop_before: Literal text marker whose row is excluded from the body.
        marker_header: Selected header whose physical column is searched for the marker.
        blank_rows: Consecutive blank selected rows ending a header-discovered body.
            Defaults to the reader's two-row boundary; exclusive with markers.
        column_types: Optional DuckDB-style type overrides; other columns are inferred.
        target_table: Destination in schema.table form, such as inputs.sales.
    """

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
    sheet: str
    table_name: Annotated[str, Field(min_length=1)] | None = None
    columns: Annotated[
        Annotated[list[str], Field(min_length=1)] | None,
        dg.Resolver(
            resolve_header_templates,
            model_field_type=list[str] | str | None,
            inject_before_resolve=False,
        ),
    ] = None
    stop_at: Annotated[str | None, dg.Resolver.passthrough()] = None
    stop_before: Annotated[str | None, dg.Resolver.passthrough()] = None
    blank_rows: Annotated[int, Field(strict=True, ge=1)] | None = None
    marker_header: Annotated[
        str | None,
        dg.Resolver(resolve_header_reference_template, inject_before_resolve=False),
    ] = None
    column_types: dict[str, str] = Field(default_factory=dict)
    target_table: str

    @model_validator(mode="after")
    def validate_source(self) -> Self:
        """Require one named snapshot or direct original, never both."""
        if (self.source is None) == (self.source_path is None):
            raise ValueError("Configure exactly one of source or source_path")
        if self.source is not None:
            identifier(self.source)
        return self

    @model_validator(mode="after")
    def validate_selector(self) -> Self:
        """Require exactly one named-table or header-column selector."""
        if (self.table_name is None) == (self.columns is None):
            raise ValueError("Configure exactly one of table_name or columns")
        return self

    @model_validator(mode="after")
    def validate_marker_boundary(self) -> Self:
        """Require a single marker mode and an unambiguous selected header."""
        if self.blank_rows is not None:
            if self.table_name is not None:
                raise ValueError("blank_rows requires columns, not table_name")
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
                "Marker boundaries require columns and cannot use table_name"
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
        assert self.columns is not None and self.marker_header is not None
        header = normalize_header(self.marker_header)
        indexes = [
            index
            for index, name in enumerate(self.columns)
            if normalize_header(name) == header
        ]
        if len(indexes) != 1:
            raise ValueError(
                f"marker_header {self.marker_header!r} must match exactly one entry in columns"
            )
        return indexes[0]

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
        destination = table_identifier(self.target_table)
        if self.source is not None:
            filename = (
                source_definition.filename_for(
                    self.source, workspace.partition_start.date()
                )
                if source_definition is not None
                else source_filename
            )
            source = staged = workspace.fetched_source_path(self.source, filename)
            if not staged.is_file():
                raise FileNotFoundError(f"Fetch source {self.source!r} first: {staged}")
        else:
            assert self.source_path is not None  # Enforced by validate_source.
            source = project_path(
                resolve_period_path(self.source_path, workspace.partition_start.date()),
                base_path,
            )
            if source == (workspace.inputs_dir / f"{asset_name}.xlsx").resolve():
                raise ValueError(
                    "The original source and inspection output must be different"
                )
            staged = workspace.source_path(f"{asset_name}_source")
            # Direct-path compatibility keeps the latest complete ingestion attempt.
            copy_source(source, staged)
        columns = self.columns
        try:
            if columns is not None:
                resolved: list[str] = []
                for header in columns:
                    name = resolve_period_header(
                        header, workspace.partition_start.date()
                    )
                    if name in resolved:
                        raise ValueError(f"Duplicate resolved column header: {name!r}")
                    resolved.append(name)
                columns = resolved
            column_types: dict[str, str] = {}
            for header, kind in self.column_types.items():
                name = resolve_period_header(header, workspace.partition_start.date())
                if name in column_types:
                    raise ValueError(f"Duplicate resolved type override: {name!r}")
                column_types[name] = kind
            with ExcelReader.open(staged) as reader:
                if self.table_name is not None:
                    table = reader.get_table(self.table_name, sheet=self.sheet)
                else:
                    # Discovery preserves requested column order and rejects ambiguity.
                    assert columns is not None  # Enforced by validate_selector.
                    if self.marker_header is None:
                        match = reader.find_tables(
                            columns, sheet=self.sheet, max_blank_rows=self.blank_rows
                        ).require_one()
                        if (
                            self.blank_rows is not None
                            and match.source is MatchSource.NATIVE_TABLE
                        ):
                            raise ValueError(
                                f"Blank-row boundary cannot be applied to native Excel Table {match.name!r}"
                            )
                    else:
                        marker_header = columns[self._marker_column_index()]
                        query = TableQuery(
                            required_headers=tuple(columns),
                            sheet=self.sheet,
                            body=self._marker_body_policy(marker_header),
                        )
                        match = reader.query_tables(query).require_one()
                        if match.source is MatchSource.NATIVE_TABLE:
                            raise ValueError(
                                f"Marker boundary cannot be applied to native Excel Table {match.name!r}"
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
            frame = table_frame(table, column_types)
            if dbt_models and workspace.database_path.is_file():
                schema, table_name = self.target_table.split(".")
                with duckdb.connect(
                    str(workspace.database_path), read_only=True
                ) as inspection:
                    row = inspection.execute(
                        "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
                        "WHERE lower(table_schema) = lower(?) "
                        "AND lower(table_name) = lower(?))",
                        [schema, table_name],
                    ).fetchone()
                    assert row is not None  # SELECT EXISTS always returns one row.
                    exists = row[0]
                if exists:
                    from report_workbench.components.dbt_table import (
                        planned_model_relations,
                    )

                    relations = planned_model_relations(
                        workspace,
                        base_path,
                        dbt_models,
                        workspace.directory / "dbt" / uuid4().hex / "excel_preflight",
                    )
                    for sql_name, relation in relations.items():
                        if relation.casefold() == self.target_table.casefold():
                            raise ValueError(
                                f"Excel destination {self.target_table!r} would "
                                f"replace SQL step {sql_name!r} output"
                            )
            with duckdb.connect(str(workspace.database_path)) as connection:
                # Use the generic Arrow stream interface without requiring PyArrow.
                connection.register("_excel_source", ArrowFrame(frame))
                # Validate the frame before replacing the table; roll back SQL failures.
                connection.execute("BEGIN TRANSACTION")
                try:
                    connection.execute(
                        f'CREATE SCHEMA IF NOT EXISTS "{identifier(self.target_table.split(".")[0])}"'
                    )
                    connection.execute(
                        f"CREATE OR REPLACE TABLE {destination} AS SELECT * FROM _excel_source"
                    )
                    connection.execute("COMMIT")
                except Exception:
                    connection.execute("ROLLBACK")
                    raise
                # Export after commit; an export failure requires a rerun of this asset.
                preview = workspace.inputs_dir / f"{asset_name}.xlsx"
                count = export_table(connection, self.target_table, preview)
        except Exception as error:
            selection = (
                f"table {self.table_name}"
                if self.table_name is not None
                else f"columns {self.columns}, resolved to {columns}"
            )
            raise RuntimeError(
                f"Reading {source}, sheet {self.sheet}, {selection}: {error}"
            ) from error
        return {
            "database_path": str(workspace.database_path),
            "table": self.target_table,
            "row_count": count,
            "preview_path": str(preview),
            "source_path": str(staged),
            **(
                {"published_source_path": str(staged)}
                if self.source_path is not None
                else {}
            ),
        }
