"""Evaluate discrepancy queries in an isolated DuckDB catalog."""

import hashlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from threading import Timer

import duckdb

from report_workbench.domain.identifiers import table_identifier
from report_workbench.execution.relations import relation_sql


def table_signature(connection, table: str) -> tuple[list[str], str]:
    """Fingerprint ordered, typed rows without keeping a second table in memory."""
    result = connection.execute(f"SELECT * FROM {relation_sql(connection, table)}")
    columns = [column[0] for column in result.description]
    digest = hashlib.sha256(
        repr([(c[0], str(c[1])) for c in result.description]).encode()
    )
    while rows := result.fetchmany(2048):
        digest.update(repr(rows).encode())
    return columns, digest.hexdigest()


@dataclass(frozen=True)
class CheckResult:
    count: int
    columns: list[str]
    rows: list[list[str | None]]


def validate_sql(sql: str) -> set[str]:
    try:
        statements = duckdb.extract_statements(sql)
    except duckdb.Error as error:
        raise ValueError(f"Invalid check SQL: {error}") from error
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise ValueError("Use exactly one SELECT query for an asset check")
    params = statements[0].named_parameters
    if params - {"partition_start", "partition_end"}:
        raise ValueError("Only $partition_start and $partition_end are supported")
    return params


def evaluate(
    path: Path, inputs: dict[str, str | None], sql: str, start: date, end: date
) -> CheckResult:
    """Expose only declared tables. Keep a bounded sample and count all rows."""
    params = validate_sql(sql)
    bounds = {"partition_start": start, "partition_end": end}
    with duckdb.connect(":memory:") as db:
        source = str(path).replace("'", "''")
        db.execute(f"ATTACH '{source}' AS check_source (READ_ONLY)")
        for name, fingerprint in inputs.items():
            table = table_identifier(name)
            schema = table.split(".")[0]
            db.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
            db.execute(f"CREATE TABLE {table} AS SELECT * FROM check_source.{table}")
            if fingerprint and table_signature(db, name)[1] != fingerprint:
                raise ValueError(f"Table {name} changed. Rerun its producer.")
        db.execute("DETACH check_source")
        db.execute("SET enable_external_access = false")
        db.execute("SET lock_configuration = true")
        timer = Timer(30, db.interrupt)
        timer.start()
        try:
            result = db.execute(sql, {key: bounds[key] for key in params})
            columns = [field[0][:128] for field in result.description[:32]]
            rows = [
                [None if cell is None else str(cell)[:256] for cell in row[:32]]
                for row in result.fetchmany(20)
            ]
            count = len(rows)
            while batch := result.fetchmany(2048):
                count += len(batch)
            return CheckResult(count, columns, rows)
        finally:
            timer.cancel()
            timer.join()
