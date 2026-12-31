"""Evaluate discrepancy queries in an isolated DuckDB catalog."""

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from threading import Timer

import duckdb

from report_workbench.domain.identifiers import table_identifier
from report_workbench.execution.relations import relation_sql


def _references(sql: str) -> set[str]:
    """Read physical references without binding or executing the user's query."""
    # get_table_names binds the statement and rejects partition parameters.
    # Walk DuckDB's parsed SELECT instead, including CTEs and scalar subqueries.
    try:
        with duckdb.connect(":memory:") as db:
            row = db.execute(
                "SELECT json_serialize_sql(?, skip_null := true, skip_empty := true)",
                [sql],
            ).fetchone()
        parsed = json.loads(row[0]) if row else {}
    except (duckdb.Error, RecursionError, json.JSONDecodeError) as error:
        raise ValueError(
            "Could not resolve SQL check inputs. Use a simpler SELECT."
        ) from error
    if parsed.get("error") or len(parsed.get("statements", [])) != 1:
        raise ValueError(
            "Use a single supported SELECT with explicit schema.table references."
        )

    pending = [(parsed["statements"][0]["node"], frozenset())]
    referenced: set[str] = set()
    while pending:
        node, scope = pending.pop()
        if isinstance(node, list):
            pending.extend((child, scope) for child in node)
            continue
        if not isinstance(node, dict):
            continue
        # Each CTE sees earlier siblings. Never leak a nested alias to an outer query.
        for cte in node.get("cte_map", {}).get("map", []):
            query = cte["value"]["query"]["node"]
            extended = scope | {cte["key"].lower()}
            pending.append(
                (query, extended if query["type"] == "RECURSIVE_CTE_NODE" else scope)
            )
            scope = extended
        if node.get("type") == "SHOW_REF":
            raise ValueError(
                "Use a SELECT query instead of SHOW, DESCRIBE or SUMMARIZE."
            )
        if node.get("type") == "TABLE_FUNCTION":
            function = node.get("function", {}).get("function_name", "unknown")
            raise ValueError(
                f"Table function {function} is unsupported. Use a report table or CTE."
            )
        if node.get("type") == "BASE_TABLE":
            schema, table = node.get("schema_name"), node.get("table_name")
            if not schema and table and table.lower() in scope:
                continue
            if (
                not schema
                or not table
                or node.get("catalog_name")
                or "." in schema
                or "." in table
            ):
                raise ValueError(
                    f"Use schema.table for {table!r} or define a CTE in this query."
                )
            referenced.add(f"{schema}.{table}".lower())
        pending.extend(
            (child, scope) for key, child in node.items() if key != "cte_map"
        )
    return referenced


def _resolve(sql: str, tables: dict[str, str]) -> list[str]:
    names = _references(sql)
    unknown = names.difference(table.lower() for table in tables.values())
    if unknown:
        raise ValueError(
            f"Unknown report table {', '.join(sorted(unknown))}. "
            "Check for a renamed or removed destination and update the SQL."
        )
    return [key for key, table in tables.items() if table.lower() in names]


def check_dependencies_from_sql(
    tables: dict[str, str],
    checks: dict[str, str],
    *,
    errors: dict[str, str] | None = None,
) -> dict[str, list[str]]:
    """Resolve additional inputs. Only the editor may collect errors for incomplete drafts."""
    result = {}
    for key, sql in checks.items():
        target, _, name = key.partition(":")
        try:
            if target not in tables:
                raise ValueError("The target needs a declared DuckDB table.")
            validate_sql(sql)
            result[key] = [item for item in _resolve(sql, tables) if item != target]
        except ValueError as error:
            message = f"Check {target}.{name} — {error}"
            if errors is None:
                # The validation worker reports the innermost cause. Keep the check name.
                raise ValueError(message) from None
            errors[key] = message
    return result


def inferred_check_inputs(
    config: dict, *, errors: dict[str, str] | None = None
) -> dict[str, list[str]]:
    tables = {
        key: step["target_table"]
        for key, step in config["steps"].items()
        if step.get("target_table")
    }
    checks = {
        f"{target}:{name}": rule["sql"]
        for target, rules in config.get("checks", {}).items()
        for name, rule in rules.items()
    }
    return check_dependencies_from_sql(tables, checks, errors=errors)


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
    path: Path,
    inputs: dict[str, str | None],
    sql: str,
    start: date,
    end: date,
    *,
    shared_tables: set[str] | None = None,
) -> CheckResult:
    """Expose only declared tables. Keep a bounded sample and count all rows."""
    params = validate_sql(sql)
    _resolve(sql, {table: table for table in inputs})
    bounds = {"partition_start": start, "partition_end": end}
    with duckdb.connect(":memory:") as db:
        from report_workbench.execution.shared_tables import attach

        shared_tables = shared_tables or set()
        for shared in (True, False):
            names = [name for name in inputs if (name in shared_tables) == shared]
            if not names:
                continue
            source = path.parent.parent / "_shared" / "data.duckdb" if shared else path
            attach(db, source, "check_source")
            physical = {
                f"{schema}.{table}".lower()
                for schema, table in db.execute(
                    "SELECT table_schema, table_name FROM information_schema.tables "
                    "WHERE table_catalog = 'check_source' AND table_type = 'BASE TABLE'"
                ).fetchall()
            }
            for name in names:
                if name.lower() not in physical:
                    raise ValueError(
                        f"Expected a materialized table at {name}. Rerun its producer."
                    )
                table = table_identifier(name)
                schema = table.split(".")[0]
                db.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
                db.execute(
                    f"CREATE TABLE {table} AS SELECT * FROM check_source.{table}"
                )
                if inputs[name] and table_signature(db, name)[1] != inputs[name]:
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
