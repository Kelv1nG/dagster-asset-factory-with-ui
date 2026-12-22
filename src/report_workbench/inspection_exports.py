"""Publish Excel inspection copies without exposing incomplete files."""

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

import duckdb
from openpyxl import Workbook

from report_workbench.publication import protect_output
from report_workbench.report_workspace import table_identifier


@contextmanager
def atomic_output(path: Path, *, staging_dir: Path | None = None):
    """Replace the destination only after its temporary file is complete."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, filename = tempfile.mkstemp(
        prefix="." if staging_dir else f".{path.stem}-",
        suffix=path.suffix,
        dir=staging_dir or path.parent,
    )
    os.close(descriptor)
    temporary = Path(filename)
    try:
        yield temporary
        protect_output(path, staged=temporary)
    finally:
        temporary.unlink(missing_ok=True)


def export_table(
    connection: duckdb.DuckDBPyConnection, table_name: str, output_path: Path
) -> int:
    """Export the current table as a viewing artifact, preserving native cell types."""
    result = connection.execute(f"SELECT * FROM {table_identifier(table_name)}")
    columns = [column[0] for column in result.description]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Data"
    sheet.append(columns)
    for cell in sheet[1]:
        cell.data_type = "s"
    count = 0
    for row in result.fetchall():
        sheet.append(list(row))
        for cell, value in zip(sheet[sheet.max_row], row, strict=True):
            if isinstance(value, str):
                cell.data_type = "s"
        count += 1
    sheet.freeze_panes = "A2"
    try:
        with atomic_output(output_path) as temporary:
            workbook.save(temporary)
    finally:
        workbook.close()
    return count
