"""Publish Excel inspection copies without exposing incomplete files."""

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

import duckdb
from openpyxl import Workbook

from report_workbench.execution.relations import relation_sql
from report_workbench.outputs.transactions import protect_output

XLSX_TEXT_LIMIT = 32_767


@contextmanager
def staged_output(path: Path, *, staging_dir: Path | None = None):
    """Provide a disposable file on the destination filesystem."""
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
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def atomic_output(path: Path, *, staging_dir: Path | None = None):
    """Replace the destination only after its temporary file is complete."""
    with staged_output(path, staging_dir=staging_dir) as temporary:
        yield temporary
        protect_output(path, staged=temporary)


def export_table(
    connection: duckdb.DuckDBPyConnection, table_name: str, output_path: Path
) -> int:
    """Export the current table as a viewing artifact, preserving native cell types."""
    result = connection.execute(f"SELECT * FROM {relation_sql(connection, table_name)}")
    columns = [column[0] for column in result.description]
    nested = {
        i for i, column in enumerate(result.description) if str(column[1]) == "JSON"
    }
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Data"
    sheet.append(columns)
    for cell in sheet[1]:
        cell.data_type = "s"
    count = 0
    while batch := result.fetchmany(1024):
        for row in batch:
            values = list(row)
            for i in nested:
                if values[i] is not None and len(values[i]) > XLSX_TEXT_LIMIT:
                    values[i] = "[JSON too long for Excel — full value in DuckDB]"
            sheet.append(values)
            count += 1
            for i, value in enumerate(values, 1):
                if isinstance(value, str):
                    sheet.cell(count + 1, i).data_type = "s"
    sheet.freeze_panes = "A2"
    try:
        with atomic_output(output_path) as temporary:
            workbook.save(temporary)
    finally:
        workbook.close()
    return count
