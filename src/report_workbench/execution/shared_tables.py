"""Bind only declared shared inputs for the lifetime of a consumer."""

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from uuid import uuid4

import duckdb

from report_workbench.domain.identifiers import table_identifier
from report_workbench.execution.relations import relation_sql

attachment: ContextVar[Path | None] = ContextVar("shared_database", default=None)


def attach(db, path: Path, alias: str = "wb_shared") -> None:
    if not path.is_file() or path.resolve() != path:
        raise ValueError("Shared database unavailable. Run the shared inputs again.")
    escaped = str(path).replace("'", "''")
    db.execute(f"ATTACH '{escaped}' AS {alias} (READ_ONLY)")


@contextmanager
def shared_views(workspace):
    tables = [
        item.table
        for name, item in workspace.inputs.items()
        if name in workspace.shared_assets and item.type == "duckdb" and item.table
    ]
    if not tables or workspace.shared:
        yield
        return
    path = workspace.directory.parent / "_shared" / "data.duckdb"
    # Persist only view definitions while dbt opens its separate connection.
    restore = []
    with duckdb.connect(str(workspace.database_path)) as db:
        attach(db, path)
        db.execute("BEGIN")
        for table in tables:
            quoted = table_identifier(table)
            schema = quoted.split(".")[0]
            db.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
            destination = relation_sql(db, table)
            # A previous per-variant materialization can still occupy this name.
            previous = db.execute(
                "SELECT table_type FROM information_schema.tables WHERE table_catalog=current_database() AND lower(table_schema)=lower(?) AND lower(table_name)=lower(?)",
                table.split("."),
            ).fetchone()
            if previous:
                kind = "VIEW" if previous[0] == "VIEW" else "TABLE"
                backup = "_wb_saved_" + uuid4().hex
                db.execute(f"ALTER {kind} {destination} RENAME TO {backup}")
                restore.append((kind, table, backup))
            db.execute(f"CREATE VIEW {destination} AS SELECT * FROM wb_shared.{quoted}")
        db.execute("COMMIT")
    token = attachment.set(path)
    try:
        yield
    finally:
        attachment.reset(token)
        with duckdb.connect(str(workspace.database_path)) as db:
            db.execute("BEGIN")
            for table in tables:
                db.execute(f"DROP VIEW IF EXISTS {relation_sql(db, table)}")
            for kind, table, backup in restore:
                schema, name = table.split(".")
                saved = relation_sql(db, schema + "." + backup)
                db.execute(f'ALTER {kind} {saved} RENAME TO "{name}"')
            db.execute("COMMIT")
