"""Compose the local API, its offline documentation, and the browser UI."""

import subprocess
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException

from report_workbench.api import reports, runs
from report_workbench.api import workspace as workspace_routes
from report_workbench.dagster_backend.models import (
    EngineUnavailable,
    UpstreamRebuildRequired,
)
from report_workbench.reports.library import ReportConflict
from report_workbench.workspace import Workspace

STATIC = Path(__file__).resolve().parents[1] / "ui_static"
MAX_BODY_SIZE = 2_000_000


def create_app(workspace: Workspace, static_root: Path | None = None) -> FastAPI:
    """Build an HTTP app around an already-owned sandbox; the CLI owns cleanup."""
    static = (static_root or STATIC).resolve()
    app = FastAPI(
        title="Report Workbench API",
        description="Local report editing and execution. Workspace delegates runs, asset reruns and cancellation to a private Dagster GraphQL service.",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
    )
    app.state.workspace = workspace

    @app.exception_handler(UpstreamRebuildRequired)
    async def rebuild_required(_request: Request, error: UpstreamRebuildRequired):
        return JSONResponse(
            {
                "error": str(error),
                "code": "upstream_rebuild_required",
                "asset_ids": error.asset_ids,
            },
            status_code=409,
        )

    @app.exception_handler(EngineUnavailable)
    async def engine_unavailable(_request: Request, error: EngineUnavailable):
        return JSONResponse(
            {"error": str(error), "code": "engine_unavailable"}, status_code=503
        )

    @app.middleware("http")
    async def local_requests(request: Request, call_next):
        response = None
        if request.method in {"POST", "PUT"}:
            origin = request.headers.get("origin")
            if origin and origin != "http://" + request.headers.get("host", ""):
                response = JSONResponse(
                    {"error": "Open the application on its local URL"}, status_code=400
                )
            else:
                try:
                    size = int(request.headers.get("content-length", "0"))
                    if size < 0:
                        raise ValueError("Negative request length")
                except ValueError:
                    response = JSONResponse(
                        {"error": "Invalid request length"}, status_code=400
                    )
                else:
                    # Native body limits also count streamed bytes. Handle a
                    # declared excess here to preserve the UI's JSON errors.
                    if size > MAX_BODY_SIZE:
                        response = JSONResponse(
                            {"error": "Configuration is too large"}, status_code=413
                        )
        if response is None:
            response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(ReportConflict)
    async def conflict(_request: Request, error: ReportConflict):
        return JSONResponse(
            {"error": str(error), "code": "report_conflict"}, status_code=409
        )

    async def invalid_operation(_request: Request, error: Exception):
        return JSONResponse({"error": str(error)}, status_code=400)

    for kind in (ValueError, KeyError, OSError, subprocess.TimeoutExpired):
        app.add_exception_handler(kind, invalid_operation)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, error: RequestValidationError):
        messages = [
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
            for item in error.errors()
        ]
        return JSONResponse({"error": "; ".join(messages)}, status_code=422)

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, error: HTTPException):
        return JSONResponse({"error": str(error.detail)}, status_code=error.status_code)

    @app.exception_handler(Exception)
    async def unexpected_error(_request: Request, error: Exception):
        return JSONResponse({"error": str(error)}, status_code=500)

    # Native route limits count actual bytes, including chunked requests that
    # omit Content-Length. The middleware formats declared excesses above.
    app.include_router(workspace_routes.router, max_body_size=MAX_BODY_SIZE)
    app.include_router(reports.router, max_body_size=MAX_BODY_SIZE)
    app.include_router(runs.router, max_body_size=MAX_BODY_SIZE)

    @app.get("/docs", include_in_schema=False)
    def docs():
        return get_swagger_ui_html(
            openapi_url="/openapi.json",
            title="Report Workbench API",
            swagger_js_url="/docs-assets/swagger-ui-bundle.js",
            swagger_css_url="/docs-assets/swagger-ui.css",
            swagger_favicon_url="/docs-assets/favicon-32x32.png",
            swagger_ui_parameters={"validatorUrl": None},
        )

    @app.get("/{asset_path:path}", include_in_schema=False)
    def browser_file(asset_path: str):
        path = (static / (asset_path or "index.html")).resolve()
        web_asset = path.suffix in {".html", ".js", ".css", ".svg", ".ico", ".png"}
        panel_media = path.is_relative_to(
            static / "assets" / "media"
        ) and path.suffix in {
            ".jpg",
            ".jpeg",
            ".gif",
            ".webp",
            ".avif",
            ".woff",
            ".woff2",
            ".ttf",
        }
        if (
            not path.is_relative_to(static)
            or not path.is_file()
            or not (web_asset or panel_media)
        ):
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(path)

    return app
