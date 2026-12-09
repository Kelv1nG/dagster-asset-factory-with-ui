"""Launch worker processes, read progress, and download generated workbooks."""

from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from report_workbench.api.dependencies import WorkspaceDependency
from report_workbench.api.schemas import BatchRunRequest, Location, RunRequest
from report_workbench.batch_runs import BatchConflict
from report_workbench.output_artifacts import ArtifactStore
from report_workbench.output_downloads import workbook_response
from report_workbench.output_layout import exact_path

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


@router.post("/api/runs/{launch_id}/deliveries/{asset_id}/retry")
def retry_delivery(
    launch_id: str, asset_id: str, workspace: WorkspaceDependency
) -> dict[str, Any]:
    return workspace.retry_delivery(launch_id, asset_id)


@router.get("/api/runs", summary="Read recent runs, step statuses, and logs")
def read_runs(workspace: WorkspaceDependency) -> list[dict[str, Any]]:
    return workspace.runs()


@router.get("/api/runs/{launch_id}", summary="Read a run by its application launch ID")
def read_run(launch_id: str, workspace: WorkspaceDependency) -> dict[str, Any]:
    run = workspace.run(launch_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@router.post("/api/run-batches", summary="Queue multiple saved reports for one period")
def start_batch(
    request: BatchRunRequest, workspace: WorkspaceDependency
) -> dict[str, Any]:
    try:
        return workspace.batch_runs.create(
            request.request_id,
            request.month,
            [report.model_dump() for report in request.reports],
        )
    except BatchConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/api/run-batches", summary="List recent report batches and item statuses")
def list_batches(workspace: WorkspaceDependency) -> list[dict[str, Any]]:
    return workspace.batch_runs.recent()


@router.get("/api/run-batches/{batch_id}", summary="Read one report batch")
def read_batch(batch_id: str, workspace: WorkspaceDependency) -> dict[str, Any]:
    batch = workspace.batch_runs.get(batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Report batch not found")
    return batch


@router.post(
    "/api/run-batches/{batch_id}/resume", summary="Resume a paused report batch"
)
def resume_batch(batch_id: str, workspace: WorkspaceDependency) -> dict[str, Any]:
    batch = workspace.batch_runs.resume(batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Report batch not found")
    return batch


@router.get("/api/outputs", summary="List generated Excel files for a report month")
def list_outputs(
    workspace: WorkspaceDependency,
    report: str = "monthly_sales",
    month: str = "",
    location: Location = "local",
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    return workspace.outputs(report, month, location, run_id=run_id)


@router.get(
    "/api/output-files/{artifact_id}", summary="Download a registered output workbook"
)
def download_output(
    artifact_id: str, workspace: WorkspaceDependency
) -> StreamingResponse:
    try:
        path = ArtifactStore(workspace.root).download(artifact_id)
        return workbook_response(path)
    except (OSError, ValueError, KeyError):
        raise HTTPException(status_code=404, detail="File not found") from None


@router.get("/files/{file_path:path}", summary="Download a generated Excel workbook")
def download(file_path: str, workspace: WorkspaceDependency) -> StreamingResponse:
    root = workspace.root / "resources"
    try:
        path = exact_path(root / file_path)
    except ValueError:
        raise HTTPException(status_code=404, detail="File not found") from None
    if not path.is_relative_to(root) or path.suffix != ".xlsx" or not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    try:
        return workbook_response(path)
    except (OSError, ValueError):
        raise HTTPException(status_code=404, detail="File not found") from None
