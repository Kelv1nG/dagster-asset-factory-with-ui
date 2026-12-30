"""Create, load, validate/save, and copy report definitions."""

from datetime import datetime, time
from typing import Any

from fastapi import APIRouter

from report_workbench.api.dependencies import WorkspaceDependency
from report_workbench.api.schemas import (
    CheckDependenciesRequest,
    CopyReportRequest,
    CreateReportRequest,
    EmailTablesRequest,
    JsonPreviewRequest,
    Location,
    ReportDraft,
)
from report_workbench.components.email_table import preview_tables
from report_workbench.domain.periods import ReportPeriod
from report_workbench.execution.context import ReportWorkspace
from report_workbench.execution.sql_checks import (
    check_dependencies_from_sql,
    inferred_check_inputs,
)
from report_workbench.ingestion.outlook.publication import saved_mail_body

router = APIRouter(prefix="/api", tags=["Reports"])


@router.post(
    "/json-preview", summary="Estimate a JSON Table from its last verified source"
)
def json_preview(request: JsonPreviewRequest, workspace: WorkspaceDependency) -> dict:
    return workspace.execution.preview_json(**request.model_dump())


@router.post(
    "/email-tables", summary="Preview tables in the last saved Outlook Mail body"
)
def email_tables(
    request: EmailTablesRequest, workspace: WorkspaceDependency
) -> list[dict]:
    period = ReportPeriod.parse(request.month)
    root = workspace.root / "workspaces"
    if request.location == "shared":
        root = root / "shared"
    from report_workbench.domain.sharing import SHARED

    scope = ReportWorkspace(
        root,
        request.report_id,
        datetime.combine(period.start, time.min),
        datetime.combine(period.end, time.min),
        period_type=period.period_type,
        report_location=request.location,
        variant=None if request.variant == SHARED else request.variant,
        shared=request.variant == SHARED,
    )
    body = saved_mail_body(scope, request.source)
    return preview_tables(body.read_bytes(), request.header_row, request.header_row_end)


@router.post(
    "/checks/dependencies",
    summary="Resolve draft SQL check inputs without executing SQL",
)
def draft_check_dependencies(request: CheckDependenciesRequest) -> dict:
    errors: dict[str, str] = {}
    inputs = check_dependencies_from_sql(request.tables, request.checks, errors=errors)
    return {"inferred_check_inputs": inputs, "check_errors": errors}


def editor_report(data: dict) -> dict:
    config = data["configuration"]
    if config.get("checks"):
        errors: dict[str, str] = {}
        inputs = inferred_check_inputs(config, errors=errors)
        return {**data, "inferred_check_inputs": inputs, "check_errors": errors}
    return data


@router.get("/report", summary="Load a report's configuration, SQL, and layout")
def read_report(
    workspace: WorkspaceDependency,
    report: str = "monthly_sales",
    location: Location = "local",
) -> dict[str, Any]:
    return editor_report(workspace.report(report, location))


@router.get(
    "/report/definition",
    summary="Inspect a report definition without opening the editor",
)
def inspect_report(
    workspace: WorkspaceDependency, report: str, location: Location = "local"
) -> dict[str, Any]:
    return workspace.library.inspect(report, location)


@router.put("/report", summary="Validate and save an edited report")
def save_report(
    draft: ReportDraft,
    workspace: WorkspaceDependency,
    report: str = "monthly_sales",
    location: Location = "local",
) -> dict[str, Any]:
    return editor_report(workspace.save(report, draft.model_dump(), location))


@router.post("/reports/create", summary="Create a report with a starter workflow")
def create_report(
    request: CreateReportRequest, workspace: WorkspaceDependency
) -> dict[str, Any]:
    return workspace.create(
        request.report_id, request.location, period_type=request.period_type
    )


@router.post("/reports", summary="Create an independent copy of a report")
def copy_report(
    request: CopyReportRequest, workspace: WorkspaceDependency
) -> dict[str, Any]:
    return workspace.duplicate(
        request.report_id,
        request.copy_from,
        request.copy_from_location,
        request.location,
        request.draft.model_dump() if request.draft else None,
    )
