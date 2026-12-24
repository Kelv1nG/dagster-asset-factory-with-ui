"""Share the active sandbox service between route groups."""

from typing import Annotated

from fastapi import Depends, HTTPException, Request

from report_workbench.workspace import Workspace


def get_workspace(request: Request) -> Workspace:
    return request.app.state.workspace


WorkspaceDependency = Annotated[Workspace, Depends(get_workspace)]


def require_local_page(request: Request) -> None:
    if (
        request.url.hostname not in {"127.0.0.1", "localhost", "::1"}
        or request.headers.get("origin") != f"http://{request.url.netloc}"
    ):
        raise HTTPException(status_code=403, detail="Open Workbench on its local URL.")
