"""Workbench settings and execution boundary for an optional workplace step."""

from pathlib import Path
from typing import Literal

import dagster as dg
from pydantic import Field

from report_workbench.report_workspace import ReportWorkspace

from . import workplace_adapter


class WorkplaceStep(dg.Model, dg.Resolvable):
    type: Literal["workplace_step"] = "workplace_step"
    depends_on: list[str] = Field(default_factory=list)
    operation: str = Field(min_length=1)

    def run(
        self,
        workspace: ReportWorkspace,
        asset_name: str,
        base_path: Path,
    ) -> dict[str, str | int]:
        return workplace_adapter.run(
            operation=self.operation,
            workspace=workspace,
            asset_name=asset_name,
            base_path=base_path,
        )
