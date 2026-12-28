"""Persist imports with the same DuckDB and inspection layout."""

from pathlib import Path

import duckdb
import polars as pl

from report_workbench.domain.identifiers import identifier
from report_workbench.execution.context import ReportWorkspace
from report_workbench.execution.relations import relation_sql
from report_workbench.ingestion.frames import ArrowFrame
from report_workbench.outputs.inspection import export_table


def publish_input(
    workspace: ReportWorkspace,
    asset_name: str,
    target_table: str,
    frame: pl.DataFrame,
    *,
    json_columns: tuple[str, ...] = (),
) -> tuple[Path, int]:
    projection = "*"
    if json_columns:
        if not set(json_columns).issubset(frame.columns):
            raise ValueError("Missing JSON input column.")
        quoted = ['"' + name.replace('"', '""') + '"' for name in json_columns]
        casts = ", ".join(f"{name}::JSON AS {name}" for name in quoted)
        projection = f"* REPLACE ({casts})"
    with duckdb.connect(str(workspace.database_path)) as connection:
        destination = relation_sql(connection, target_table)
        # Use the generic Arrow stream interface without requiring PyArrow.
        connection.register("_import_source", ArrowFrame(frame))
        # Validate the frame before replacing the table; roll back SQL failures.
        connection.execute("BEGIN TRANSACTION")
        try:
            connection.execute(
                f'CREATE SCHEMA IF NOT EXISTS "{identifier(target_table.split(".")[0])}"'
            )
            connection.execute(
                f"CREATE OR REPLACE TABLE {destination} AS SELECT {projection} FROM _import_source"
            )
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise
        # Export after commit; an export failure requires a rerun of this asset.
        preview = workspace.inputs_dir / f"{asset_name}.xlsx"
        count = export_table(connection, target_table, preview)
    return preview, count
