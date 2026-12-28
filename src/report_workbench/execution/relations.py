"""Resolve validated report tables in the current DuckDB catalog."""

import duckdb

from report_workbench.domain.identifiers import table_identifier


def relation_sql(connection: duckdb.DuckDBPyConnection, table: str) -> str:
    """Disambiguate the data schema from the workspace file data.duckdb."""
    quoted = table_identifier(table)
    if table.lower().startswith("data."):
        catalog = connection.execute("SELECT current_database()").fetchone()
        if catalog and catalog[0].lower() == "data":
            return f'"data".{quoted}'
    return quoted
