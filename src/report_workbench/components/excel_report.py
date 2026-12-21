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
    table_identifier,
    validate_single_row,
)


def template_table(table: str) -> tuple[str, str]:
    """Reject inaccessible names and collisions with the built-in context."""
    table_identifier(table)
    schema, name = table.split(".")
    if (
        schema
        in {
            "report_name",
            "partition",
            "run",
            "true",
            "false",
            "none",
            "null",
            "and",
            "or",
            "not",
        }
        or schema.startswith("_")
        or name.startswith("_")
    ):
        raise ValueError(
            f"Table {table!r} uses a reserved or inaccessible template name"
        )
    return schema, name


class ExcelReportStep(dg.Model, dg.Resolvable):
    """Render an authored Excel template from directly connected tables.

    Attributes:
        type: Selects Excel template rendering within a report's steps.
        depends_on: Local names of steps that must finish before rendering.
        template_path: Template path, relative to the configuration folder or absolute.
        output_filename: .xlsx filename in the reports folder, with optional period dates.
        missing_output: Preserve unresolved output tags, blank them, or fail.

    Direct DuckDB inputs appear under their schema and table names. The template
    also receives report_name, partition and, for variant reports, run.variant.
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
    missing_output: Literal["preserve", "blank", "error"] = "preserve"

    def _context(self, workspace: ReportWorkspace) -> dict:
        context: dict = {
            "report_name": workspace.report_name,
            "partition": workspace.period.key,
        }
        if workspace.variant is not None:
            context["run"] = {"variant": workspace.variant}
        if not self.depends_on:
            return context
        if not workspace.database_path.is_file():
            raise FileNotFoundError(
                f"Run upstream assets first: {workspace.database_path}"
            )
        with duckdb.connect(str(workspace.database_path), read_only=True) as connection:
            for name in self.depends_on:
                artifact = workspace.inputs.get(name)
                if not artifact or artifact.type != "duckdb" or not artifact.table:
                    raise ValueError(f"Missing connected DuckDB table for {name!r}")
                table = artifact.table
                schema, relation = template_table(table)
                tables = context.setdefault(schema, {})
                if relation in tables:
                    raise ValueError(f"Duplicate connected table {table!r}")
                result = connection.execute(f"SELECT * FROM {table_identifier(table)}")
                columns = [column[0] for column in result.description]
                if artifact.expected_output == "single_row":
                    rows = result.fetchmany(2)
                    if len(rows) != 1:
                        count = connection.execute(
                            f"SELECT count(*) FROM {table_identifier(table)}"
                        ).fetchone()
                        assert count is not None
                        validate_single_row(table, count[0])
                    tables[relation] = dict(zip(columns, rows[0], strict=True))
                else:
                    tables[relation] = [
                        dict(zip(columns, row, strict=True))
                        for row in result.fetchall()
                    ]
        return context

    def run(
        self,
        workspace: ReportWorkspace,
        asset_name: str,
        base_path: Path = PROJECT_ROOT,
    ) -> dict[str, str | int]:
        """Render the direct inputs and publish the resulting workbook atomically.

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
        context = self._context(workspace)
        # Publish only after a complete render, preserving the last report on failure.
        with atomic_output(output) as temporary:
            result = render_workbook(
                template, temporary, context, missing_output=self.missing_output
            )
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
