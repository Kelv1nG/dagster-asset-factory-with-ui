"""Validate one SELECT and bind the current reporting period."""

import duckdb

from report_workbench.report_workspace import ReportWorkspace


def select_query(
    connection: duckdb.DuckDBPyConnection, sql: str, workspace: ReportWorkspace
):
    """Return one SELECT plus only the partition parameters it references."""
    statements = connection.extract_statements(sql)
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise ValueError("Configure exactly one SELECT query")
    statement = statements[0]
    available = {
        "partition_start": workspace.partition_start.date(),
        "partition_end": workspace.partition_end.date(),
    }
    if workspace.variant is not None:
        available["variant"] = workspace.variant
    unknown = statement.named_parameters - available.keys()
    if unknown:
        raise ValueError(f"Unknown SQL parameters: {', '.join(sorted(unknown))}")
    return statement.query.rstrip().removesuffix(";"), {
        name: available[name] for name in statement.named_parameters
    }
