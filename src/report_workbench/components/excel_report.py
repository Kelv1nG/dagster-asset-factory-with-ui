"""Render an authored workbook from this report partition's DuckDB results."""

import hashlib
from pathlib import Path
from typing import Annotated, Literal

import dagster as dg
import duckdb
from excel_template_writer.xlsx import render_workbook
from pydantic import Field

from report_workbench.inspection_exports import atomic_output
from report_workbench.period_headers import (
    resolve_path_template,
    resolve_report_filename,
)
from report_workbench.report_workspace import (
    PROJECT_ROOT,
    ReportWorkspace,
    identifier,
    project_path,
)
from report_workbench.sql_queries import select_query


class ExcelReportStep(dg.Model, dg.Resolvable):
    """Render an authored Excel template using the report month's query results.

    Attributes:
        type: Selects Excel template rendering within a report's steps.
        depends_on: Local names of steps that must finish before rendering.
        template_path: Template path, relative to the configuration folder or absolute.
        output_filename: .xlsx filename in the reports folder, with optional period dates.
        table_bindings: Template context names mapped to SELECT queries returning rows.
        row_bindings: Context names mapped to SELECTs returning one row as a mapping.
        scalar_bindings: Context names mapped to SELECTs returning one row and column.

    The template also receives report_name and the period key as partition.
    Queries can bind $partition_start and $partition_end for the period bounds.
    """

    type: Literal["excel_report"] = "excel_report"
    depends_on: list[str] = Field(default_factory=list)
    template_path: str
    output_filename: Annotated[
        str,
        dg.Resolver(
            resolve_path_template, model_field_type=str, inject_before_resolve=False
        ),
    ]
    delivery_folder: str | None = None
    table_bindings: dict[str, str]
    row_bindings: dict[str, str] = Field(default_factory=dict)
    scalar_bindings: dict[str, str]

    def run(
        self,
        workspace: ReportWorkspace,
        asset_name: str,
        base_path: Path = PROJECT_ROOT,
    ) -> dict[str, str | int]:
        """Resolve read-only bindings and publish a complete rendered report.

        Args:
            workspace: The selected report period's database and output directories.
            asset_name: Step name supplied by the containing report.
            base_path: Report configuration folder for resolving the template path.

        Returns:
            Dagster metadata with database, template, and rendered report paths,
            plus the renderer's diagnostic count.
        """
        workspace.create()
        identifier(asset_name)
        template = project_path(self.template_path, base_path)
        output = workspace.report_path(
            resolve_report_filename(
                self.output_filename, workspace.period, variant=workspace.variant
            )
        )
        if template == output.resolve():
            raise ValueError("The report output must be different from its template")
        if not template.is_file():
            raise FileNotFoundError(f"Report template does not exist: {template}")
        if not workspace.database_path.is_file():
            raise FileNotFoundError(
                f"Run upstream assets first: {workspace.database_path}"
            )
        # All binding groups share one context and must preserve the built-in values.
        reserved = {"report_name", "partition"}
        if workspace.variant is not None:
            reserved.add("run")
        names = [*self.table_bindings, *self.row_bindings, *self.scalar_bindings]
        if len(set(names)) != len(names) or reserved.intersection(names):
            raise ValueError(
                "Template binding names must be unique and cannot replace "
                + ", ".join(sorted(reserved))
            )
        context = {
            "report_name": workspace.report_name,
            "partition": workspace.period.key,
            **(
                {"run": {"variant": workspace.variant}}
                if workspace.variant is not None
                else {}
            ),
        }
        with duckdb.connect(str(workspace.database_path), read_only=True) as connection:
            for name, sql in self.table_bindings.items():
                identifier(name)
                query, parameters = select_query(connection, sql, workspace)
                result = connection.execute(query, parameters)
                columns = [column[0] for column in result.description]
                if len(set(columns)) != len(columns):
                    raise ValueError(
                        f"Table binding {name!r} has duplicate column names"
                    )
                context[name] = [
                    dict(zip(columns, row, strict=True)) for row in result.fetchall()
                ]
            for name, sql in self.row_bindings.items():
                identifier(name)
                if name.startswith("_") or name in {
                    "true",
                    "false",
                    "none",
                    "null",
                    "and",
                    "or",
                    "not",
                }:
                    raise ValueError(
                        f"Row binding {name!r} cannot be referenced in a template. "
                        "Choose a name that starts with a letter and is not a template keyword."
                    )
                query, parameters = select_query(connection, sql, workspace)
                result = connection.execute(query, parameters)
                columns = [column[0] for column in result.description]
                rows = result.fetchmany(2)
                if len(rows) != 1 or not columns:
                    raise ValueError(
                        f"Row binding {name!r} must return exactly one row and at least one column"
                    )
                if len(set(columns)) != len(columns):
                    raise ValueError(f"Row binding {name!r} has duplicate column names")
                context[name] = dict(zip(columns, rows[0], strict=True))
            for name, sql in self.scalar_bindings.items():
                identifier(name)
                query, parameters = select_query(connection, sql, workspace)
                result = connection.execute(query, parameters)
                rows = result.fetchall()
                if len(result.description) != 1 or len(rows) != 1:
                    raise ValueError(
                        f"Scalar binding {name!r} must return exactly one row and one column"
                    )
                context[name] = rows[0][0]
        # Publish only after a complete render, preserving the last report on failure.
        with atomic_output(output) as temporary:
            result = render_workbook(template, temporary, context)
            fingerprint = None
            if self.delivery_folder and self.delivery_folder.strip():
                with temporary.open("rb") as workbook:
                    fingerprint = hashlib.file_digest(workbook, "sha256").hexdigest()
        return {
            "database_path": str(workspace.database_path),
            "report_path": str(output),
            "template_path": str(template),
            "diagnostic_count": len(result.diagnostics),
            **({"report_fingerprint": fingerprint} if fingerprint else {}),
        }
