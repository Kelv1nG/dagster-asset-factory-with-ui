"""Share the active sandbox service between route groups."""

from typing import Annotated

from fastapi import Depends, Request

from report_workbench.workspace import Workspace


def get_workspace(request: Request) -> Workspace:
    return request.app.state.workspace


WorkspaceDependency = Annotated[Workspace, Depends(get_workspace)]
