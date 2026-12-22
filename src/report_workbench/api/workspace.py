"""Read sandbox identity/catalog and change report-folder preferences."""

from typing import Any

from fastapi import APIRouter, Depends

from report_workbench.api.dependencies import WorkspaceDependency, require_local_page
from report_workbench.api.schemas import FolderSettings, OutputPreview, TrustedOrigin
from report_workbench.api_auth import trust_origin
from report_workbench.output_settings import preview
from report_workbench.report_delivery import resolve_delivery_path

router = APIRouter(prefix="/api", tags=["Workspace"])


@router.get("/health", summary="Check app readiness and sandbox identity")
def health(workspace: WorkspaceDependency) -> dict[str, Any]:
    return workspace.health()


@router.get("/workspace", summary="List reports and sandbox settings")
def overview(workspace: WorkspaceDependency) -> dict[str, Any]:
    return workspace.overview()


@router.post(
    "/trusted-origins",
    summary="Trust an HTTPS destination for API imports",
    dependencies=[Depends(require_local_page)],
)
def approve_origin(request: TrustedOrigin) -> dict[str, str]:
    trust_origin(request.origin)
    return {"origin": request.origin}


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
        exclude={
            "report_id",
            "month",
            "location",
            "output_filename",
            "report_storage",
            "delivery_folder",
            "variant",
        },
    )
    result = preview(
        workspace.library,
        settings,
        request.report_id,
        request.month,
        request.location,
        request.output_filename,
        request.report_storage,
        variant=request.variant,
    )
    if request.delivery_folder and request.delivery_folder.strip():
        result["delivery_path"] = str(
            resolve_delivery_path(
                request.delivery_folder,
                request.month,
                request.output_filename,
                variant=request.variant,
            )
        )
    return result
