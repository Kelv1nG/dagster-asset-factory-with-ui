"""Read sandbox identity/catalog and change report-folder preferences."""

from typing import Any

from fastapi import APIRouter

from report_workbench.api.dependencies import WorkspaceDependency
from report_workbench.api.schemas import FolderSettings, OutputPreview
from report_workbench.output_settings import preview

router = APIRouter(prefix="/api", tags=["Workspace"])


@router.get("/health", summary="Check app readiness and sandbox identity")
def health(workspace: WorkspaceDependency) -> dict[str, Any]:
    return workspace.health()


@router.get("/workspace", summary="List reports and sandbox settings")
def overview(workspace: WorkspaceDependency) -> dict[str, Any]:
    return workspace.overview()


@router.put("/settings", summary="Set local/shared report-folder preferences")
def configure(
    settings: FolderSettings, workspace: WorkspaceDependency
) -> dict[str, Any]:
    return workspace.configure_reports(settings.model_dump(exclude_unset=True))


@router.post("/output-preview", summary="Preview output paths without saving settings")
def output_preview(
    request: OutputPreview, workspace: WorkspaceDependency
) -> dict[str, Any]:
    settings = request.model_dump(
        exclude_unset=True,
        exclude={"report_id", "month", "location", "output_filename"},
    )
    return preview(
        workspace.library,
        settings,
        request.report_id,
        request.month,
        request.location,
        request.output_filename,
    )
