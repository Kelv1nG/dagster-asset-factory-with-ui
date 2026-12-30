"""Render an authored workbook from this report partition's DuckDB results."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

import dagster as dg
import duckdb
from excel_template_writer.xlsx import render_workbook
from pydantic import Field

from report_workbench.domain.artifacts import validate_single_row
from report_workbench.domain.identifiers import identifier, table_identifier
from report_workbench.domain.issues import (
    IssueError,
    MissingFileIssue,
    WorkbenchIssue,
)
from report_workbench.execution.context import ReportWorkspace
from report_workbench.execution.relations import relation_sql
from report_workbench.outputs.transactions import protect_output
from report_workbench.reports.period_headers import (
    resolve_path_template,
    resolve_report_filename,
)
from report_workbench.reports.publication import (
    PublicationSettings,
    available,
    blocked_inputs,
    partial_filename,
)
from report_workbench.reports.run_values import run_values
from report_workbench.runtime.filesystem import PROJECT_ROOT, project_path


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


def validate_template_input(asset_name: str, table: str) -> tuple[str, str]:
    """Keep legacy data.* paths from silently resolving to another producer."""
    schema, relation = template_table(table)
    if schema == "data" and relation != asset_name:
        raise ValueError(
            f"Asset {asset_name!r} writes {table!r}, but Excel reserves 'data' "
            f"for asset names. Use a destination outside 'data' or change it "
            f"to 'data.{asset_name}' and update dependent SQL and templates."
        )
    return schema, relation


class ExcelReportStep(dg.Model, dg.Resolvable):
    """Render an authored Excel template from directly connected tables.

    Attributes:
        type: Selects Excel template rendering within a report's steps.
        depends_on: Local names of steps that must finish before rendering.
        template_path: Template path, relative to the configuration folder or absolute.
        output_filename: .xlsx filename in the reports folder, with optional period dates.
        missing_output: Preserve unresolved output tags, blank them, or fail.

    Direct inputs appear under data.<asset_name> and their legacy schema.table
    paths. Templates also receive report_name, partition and run values
    for the selected period, current and previous quarters and optional variant.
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
    missing_output: Literal["preserve", "blank", "error"] | None = None
    publication_mode: Literal["strict", "partial"] | None = None
    delivery_policy: Literal["complete_only", "include_partial"] | None = None

    def _context(self, workspace: ReportWorkspace) -> dict:
        data: dict = {}
        context: dict = {
            "data": data,
            "report_name": workspace.report_name,
            "partition": workspace.period.key,
            "run": run_values(workspace.period, workspace.variant),
        }
        names = []
        for name in self.depends_on:
            if workspace.input_plan is not None:
                item = workspace.input_plan[name]
                if item.get("table"):
                    validate_template_input(name, item["table"])
                if not available(item):
                    continue
            names.append(name)
        if not names:
            return context
        if not workspace.database_path.is_file():
            raise FileNotFoundError(
                f"Run upstream assets first: {workspace.database_path}"
            )
        with duckdb.connect(str(workspace.database_path), read_only=True) as connection:
            from report_workbench.execution.shared_tables import attach, attachment

            if path := attachment.get():
                attach(connection, path)
            for name in names:
                artifact = workspace.inputs.get(name)
                if not artifact or artifact.type != "duckdb" or not artifact.table:
                    raise ValueError(f"Missing connected DuckDB table for {name!r}")
                table = artifact.table
                schema, relation = validate_template_input(name, table)
                tables = context.setdefault(schema, {})
                if relation in tables:
                    raise ValueError(f"Duplicate connected table {table!r}")
                source = relation_sql(connection, table)
                result = connection.execute(f"SELECT * FROM {source}")
                columns = [column[0] for column in result.description]
                if artifact.expected_output == "single_row":
                    rows = result.fetchmany(2)
                    if len(rows) != 1:
                        count = connection.execute(
                            f"SELECT count(*) FROM {source}"
                        ).fetchone()
                        assert count is not None
                        validate_single_row(table, count[0])
                    tables[relation] = dict(zip(columns, rows[0], strict=True))
                else:
                    tables[relation] = [
                        dict(zip(columns, row, strict=True))
                        for row in result.fetchall()
                    ]
                if schema != "data" and not name.startswith("_"):
                    data[name] = tables[relation]
        return context

    def run(
        self,
        workspace: ReportWorkspace,
        asset_name: str,
        base_path: Path = PROJECT_ROOT,
        defaults: PublicationSettings | None = None,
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
            raise MissingFileIssue(
                f"Report template does not exist: {template}",
                WorkbenchIssue(
                    "template.missing",
                    "Template workbook not found",
                    "Workbench could not find the configured report template.",
                    "Check the template path and confirm the workbook is available from this computer.",
                    field_path="template_path",
                ),
            )
        policy = defaults or PublicationSettings()
        plan = workspace.input_plan
        if plan is None:
            plan = {
                name: {"status": "success", "table": item.table}
                for name, item in workspace.inputs.items()
                if name in self.depends_on
            }
        blocked = blocked_inputs(self.publication_mode or policy.mode, plan)
        if blocked:
            raise IssueError(
                "Unavailable report inputs: " + ", ".join(blocked),
                WorkbenchIssue(
                    "template.inputs_unavailable",
                    "Report inputs unavailable",
                    "Required inputs are unavailable for this workbook.",
                    "Review the connected inputs in Run Activity and rerun missing or failed steps for this period.",
                ),
            )
        missing = [name for name, item in plan.items() if not available(item)]
        context = self._context(workspace)
        output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=output.parent, prefix=".render-") as directory:
            temporary = Path(directory) / "render.xlsx"
            result = render_workbook(
                template,
                temporary,
                context,
                missing_output=self.missing_output or policy.missing_output,
            )
            # Unbound workbook expressions are incomplete even when every connected
            # producer succeeded. Standalone writer calls retain their original path.
            partial = bool(missing) or (
                workspace.sandbox_path is not None
                and any(
                    issue.code in {"W1301", "W1302"} for issue in result.diagnostics
                )
            )
            if partial:
                output = workspace.report_path(partial_filename(output.name))
                if template == output.resolve():
                    raise ValueError(
                        "The report output must be different from its template"
                    )
            fingerprint = None
            if self.delivery_folder and self.delivery_folder.strip():
                with temporary.open("rb") as workbook:
                    fingerprint = hashlib.file_digest(workbook, "sha256").hexdigest()
            protect_output(output, staged=temporary)
        publication = {
            "partial": partial,
            "filename": output.name,
            "missing_inputs": missing,
            "inputs": {
                name: {
                    k: v
                    for k, v in info.items()
                    if k in {"table", "status", "reason", "run_id"}
                }
                for name, info in plan.items()
            },
            "diagnostic_count": len(result.diagnostics),
            "diagnostics": [str(issue) for issue in result.diagnostics[:30]],
        }
        return {
            "database_path": str(workspace.database_path),
            "partial": int(partial),
            "publication": json.dumps(publication),
            "report_path": str(output),
            "template_path": str(template),
            "diagnostic_count": len(result.diagnostics),
            **({"report_fingerprint": fingerprint} if fingerprint else {}),
        }
