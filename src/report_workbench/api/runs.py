"""Launch worker processes, read progress, and access generated workbooks."""

import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from report_workbench.api.dependencies import WorkspaceDependency, require_local_page
from report_workbench.api.schemas import (
    BatchRunRequest,
    CheckPreviewRequest,
    Location,
    RunRequest,
    SelectionRequest,
)
from report_workbench.execution.batches import BatchConflict, batch_progress
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.delivery import DeliveryStore
from report_workbench.outputs.downloads import workbook_response
from report_workbench.outputs.layout import (
    ATTACHMENT_TYPES,
    STAGES,
    exact_path,
    validate_identity,
    validate_workbook_filename,
)

router = APIRouter(tags=["Runs"])


def _require_local_workbook_open(request: Request) -> None:
    # A native launch must come from the Workbench page on this computer.
    require_local_page(request)
    if not hasattr(os, "startfile"):
        raise HTTPException(status_code=501, detail="Direct opening requires Windows.")


def _can_open(file: dict) -> bool:
    suffix = Path(file["name"]).suffix.casefold()
    return suffix in ATTACHMENT_TYPES or (
        suffix == ".msg"
        and file.get("artifact_type") == "mail"
        and file["stage"] == "sources"
    )


def _open_workbook(path: Path) -> dict[str, bool]:
    try:
        if not path.is_file():
            raise FileNotFoundError(path)
    except OSError:
        raise HTTPException(
            status_code=404, detail="The file is unavailable."
        ) from None
    try:
        os.startfile(str(path))
    except OSError:
        raise HTTPException(
            status_code=409,
            detail=f"Windows could not open the file. Check file access and the default app for {path.suffix} files.",
        ) from None
    return {"opened": True}


@router.post("/api/runs", summary="Validate a report and start its Dagster worker")
def start_run(request: RunRequest, workspace: WorkspaceDependency) -> dict[str, Any]:
    return workspace.launch(
        request.report_id,
        request.month,
        request.location,
        request.revision,
        asset_id=request.asset_id,
        **({"check_name": request.check_name} if request.check_name else {}),
        refresh_mail=request.refresh_mail,
        **({"refresh_shared": True} if request.refresh_shared else {}),
        variant=request.variant,
    )


@router.post(
    "/api/checks/preview",
    summary="Preview current discrepancies without recording a run",
)
def preview_check(request: CheckPreviewRequest, workspace: WorkspaceDependency) -> dict:
    return workspace.execution.preview_check(**request.model_dump())


@router.post("/api/runs/selection", summary="Run exactly the chosen assets together")
def start_selection(
    request: SelectionRequest, workspace: WorkspaceDependency
) -> dict[str, Any]:
    return workspace.launch(
        request.report_id,
        request.month,
        request.location,
        request.revision,
        asset_ids=tuple(request.asset_ids),
        variant=request.variant,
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
        batch = workspace.batch_runs.create(
            request.request_id,
            request.month,
            [report.model_dump() for report in request.reports],
        )
        return batch_progress(workspace.root, batch)
    except BatchConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/api/run-batches", summary="List recent report batches and item statuses")
def list_batches(workspace: WorkspaceDependency) -> list[dict[str, Any]]:
    return [
        batch_progress(workspace.root, batch) for batch in workspace.batch_runs.recent()
    ]


@router.get("/api/run-batches/{batch_id}", summary="Read one report batch")
def read_batch(batch_id: str, workspace: WorkspaceDependency) -> dict[str, Any]:
    batch = workspace.batch_runs.get(batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Report batch not found")
    return batch_progress(workspace.root, batch)


@router.post(
    "/api/run-batches/{batch_id}/resume", summary="Resume a paused report batch"
)
def resume_batch(batch_id: str, workspace: WorkspaceDependency) -> dict[str, Any]:
    batch = workspace.batch_runs.resume(batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Report batch not found")
    return batch_progress(workspace.root, batch)


@router.get("/api/outputs", summary="List published files for a report period")
def list_outputs(
    workspace: WorkspaceDependency,
    report: str = "monthly_sales",
    month: str = "",
    location: Location = "local",
    run_id: str | None = None,
    variant: str | None = None,
) -> list[dict[str, Any]]:
    files = workspace.outputs(report, month, location, run_id=run_id, variant=variant)
    if hasattr(os, "startfile"):
        deliveries = DeliveryStore(workspace.root)
        for file in files:
            legacy = file.get("legacy", False)
            delivered = None
            if file["stage"] == "reports" and not legacy:
                try:
                    delivered = deliveries.delivered_path(file)
                except (OSError, ValueError, KeyError, TypeError):
                    pass
                if delivered is not None:
                    file["open_path"] = str(delivered)
            if (file["available"] or delivered is not None) and _can_open(file):
                file["open_url"] = file["url"] if legacy else file["url"] + "/open"
    return files


@router.get(
    "/api/output-files/{artifact_id}", summary="Download a registered report output"
)
def download_output(
    artifact_id: str, workspace: WorkspaceDependency
) -> StreamingResponse:
    try:
        path, digest = ArtifactStore(workspace.root).download_target(artifact_id)
        return workbook_response(path, expected_digest=digest)
    except (OSError, ValueError, KeyError):
        raise HTTPException(status_code=404, detail="File not found") from None


@router.post(
    "/api/output-files/{artifact_id}/open",
    summary="Open a registered report output in Windows",
    dependencies=[Depends(_require_local_workbook_open)],
)
def open_output(artifact_id: str, workspace: WorkspaceDependency) -> dict[str, bool]:
    store = ArtifactStore(workspace.root)
    try:
        artifact = store.registration(artifact_id)
        path = DeliveryStore(workspace.root).delivered_path(artifact)
        if path is None:
            path = store.download(artifact_id)
        if path.suffix.casefold() != Path(
            artifact["name"]
        ).suffix.casefold() or not _can_open(artifact):
            raise ValueError("This file type is download-only")
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(
            status_code=404, detail="The file is unavailable."
        ) from None
    return _open_workbook(path)


def _legacy_path(root: Path, file_path: str) -> Path:
    try:
        path = exact_path(root / file_path)
    except ValueError:
        raise HTTPException(status_code=404, detail="File not found") from None
    if (
        not path.is_relative_to(root)
        or path.suffix.lower() != ".xlsx"
        or not path.is_file()
    ):
        raise HTTPException(status_code=404, detail="File not found")
    return path


@router.post(
    "/files/{file_path:path}",
    summary="Open a legacy output workbook in Windows",
    dependencies=[Depends(_require_local_workbook_open)],
)
def open_legacy_output(
    file_path: str, workspace: WorkspaceDependency
) -> dict[str, bool]:
    parts = file_path.split("/")
    location = "local"
    if len(parts) == 5 and parts[0] == "shared":
        location = parts.pop(0)
    try:
        report, stage, period, name = parts
        validate_identity(report, period, location)
        validate_workbook_filename(name)
        if stage not in STAGES:
            raise ValueError("Invalid output stage")
        path = _legacy_path(workspace.root / "resources", file_path)
    except (OSError, ValueError, HTTPException):
        raise HTTPException(
            status_code=404, detail="The file is unavailable."
        ) from None
    return _open_workbook(path)


@router.get("/files/{file_path:path}", summary="Download a generated Excel workbook")
def download(file_path: str, workspace: WorkspaceDependency) -> StreamingResponse:
    path = _legacy_path(workspace.root / "resources", file_path)
    try:
        return workbook_response(path)
    except (OSError, ValueError):
        raise HTTPException(status_code=404, detail="File not found") from None
