"""Ingest a named or header-selected worksheet table into a report partition."""

from dataclasses import replace
from pathlib import Path
from typing import Annotated, Literal, Self

import dagster as dg
import duckdb
from excel_data_reader import ExcelReader
from pydantic import Field, model_validator

from report_workbench.inspection_exports import export_table
from report_workbench.period_headers import (
    resolve_header_templates,
    resolve_period_header,
)
from report_workbench.report_sources import copy_source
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
        column_types: Optional DuckDB-style type overrides; other columns are inferred.
        target_table: Destination in schema.table form, such as inputs.sales.
    """

    type: Literal["excel_table"] = "excel_table"
    depends_on: list[str] = Field(default_factory=list)
    source: Annotated[str, Field(min_length=1)] | None = None
    source_path: Annotated[str, Field(min_length=1)] | None = None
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

    def run(
        self,
        workspace: ReportWorkspace,
        asset_name: str,
        base_path: Path = PROJECT_ROOT,
    ) -> dict[str, str | int]:
        """Stage and extract a workbook, replacing only this asset's destination.

        Args:
            workspace: The selected report/month's database and output directories.
            asset_name: Step name supplied by the containing report.
            base_path: Report configuration folder for resolving relative input paths.

        Returns:
            Dagster metadata with database, staged source, and preview paths,
            the destination table name, and its row count.
        """
        workspace.create()
        identifier(asset_name)
        destination = table_identifier(self.target_table)
        if self.source is not None:
            source = staged = workspace.fetched_source_path(self.source)
            if not staged.is_file():
                raise FileNotFoundError(f"Fetch source {self.source!r} first: {staged}")
        else:
            assert self.source_path is not None  # Enforced by validate_source.
            source = project_path(self.source_path, base_path)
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
                    match = reader.find_tables(columns, sheet=self.sheet).require_one()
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
