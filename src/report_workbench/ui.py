"""Compatibility entry point for existing launchers using python -m report_workbench.ui."""

from report_workbench.application import (
    WorkbenchServer,
    apply_deployment_defaults,
    packaged_ui_root,
    serve_workspace,
)
from report_workbench.cli import main
from report_workbench.workspace import Workspace

__all__ = [
    "WorkbenchServer",
    "Workspace",
    "apply_deployment_defaults",
    "main",
    "packaged_ui_root",
    "serve_workspace",
]


if __name__ == "__main__":
    main()
