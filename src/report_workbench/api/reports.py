"""Create, load, validate/save, and copy report definitions."""

from typing import Any

from fastapi import APIRouter

from report_workbench.api.dependencies import WorkspaceDependency
from report_workbench.api.schemas import (
    CopyReportRequest,
    CreateReportRequest,
    Location,
    ReportDraft,
)

router = APIRouter(prefix="/api", tags=["Reports"])


@router.get("/report", summary="Load a report's configuration, SQL, and layout")
def read_report(
    workspace: WorkspaceDependency,
    report: str = "monthly_sales",
    location: Location = "local",
) -> dict[str, Any]:
    return workspace.report(report, location)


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
    return workspace.save(report, draft.model_dump(), location)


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
