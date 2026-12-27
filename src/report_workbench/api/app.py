"""Compose the local API, its offline documentation, and the browser UI."""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException

from report_workbench.api import reports, runs
from report_workbench.api import workspace as workspace_routes
from report_workbench.api.errors import register_error_handlers, request_error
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

    register_error_handlers(app)

    @app.middleware("http")
    async def local_requests(request: Request, call_next):
        response = None
        if request.method in {"POST", "PUT"}:
            origin = request.headers.get("origin")
            if origin and origin != "http://" + request.headers.get("host", ""):
                response = request_error(
                    400, "request.origin", "Open the application on its local URL"
                )
            else:
                try:
                    size = int(request.headers.get("content-length", "0"))
                    if size < 0:
                        raise ValueError("Negative request length")
                except ValueError:
                    response = request_error(
                        400, "request.length", "Invalid request length"
                    )
                else:
                    # Native body limits also count streamed bytes. Handle a
                    # declared excess here to preserve the UI's JSON errors.
                    if size > MAX_BODY_SIZE:
                        response = request_error(
                            413, "request.too_large", "Configuration is too large"
                        )
        if response is None:
            response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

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
