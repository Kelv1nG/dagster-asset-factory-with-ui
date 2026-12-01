"""Launch worker processes, read progress, and download generated workbooks."""

from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from my_project.api.dependencies import WorkspaceDependency
from my_project.api.schemas import Location, RunRequest

router = APIRouter(tags=["Runs"])


@router.post("/api/runs", summary="Validate a report and start its Dagster worker")
def start_run(request: RunRequest, workspace: WorkspaceDependency) -> dict[str, Any]:
    return workspace.launch(
        request.report_id,
        request.month,
        request.location,
        request.revision,
        asset_id=request.asset_id,
    )


@router.post("/api/runs/{launch_id}/cancel", summary="Cancel a running report or asset")
def cancel_run(launch_id: str, workspace: WorkspaceDependency) -> dict[str, Any]:
    return workspace.cancel(launch_id)


@router.get("/api/runs", summary="Read recent runs, step statuses, and logs")
def read_runs(workspace: WorkspaceDependency) -> list[dict[str, Any]]:
    return workspace.runs()


@router.get("/api/outputs", summary="List generated Excel files for a report month")
def list_outputs(
    workspace: WorkspaceDependency,
    report: str = "monthly_sales",
    month: str = "",
    location: Location = "local",
) -> list[dict[str, Any]]:
    return workspace.outputs(report, month, location)


@router.get("/files/{file_path:path}", summary="Download a generated Excel workbook")
def download(file_path: str, workspace: WorkspaceDependency) -> FileResponse:
    root = workspace.root / "resources"
    path = (root / file_path).resolve()
    if not path.is_relative_to(root) or path.suffix != ".xlsx" or not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=path.name,
    )
