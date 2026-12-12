"""Fetch complete source workbooks before table extraction begins."""

import shutil
from datetime import date
from pathlib import Path
from typing import Annotated, Literal, Self

import dagster as dg
from pydantic import Field, model_validator

from report_workbench.inspection_exports import atomic_output
from report_workbench.output_layout import validate_workbook_filename
from report_workbench.period_headers import resolve_path_template, resolve_period_path
from report_workbench.periods import ReportPeriod
from report_workbench.report_workspace import (
    PROJECT_ROOT,
    ReportWorkspace,
    project_path,
)


def copy_source(source: Path, destination: Path) -> None:
    """Publish a complete workbook snapshot while preserving an existing copy on failure.

    Args:
        source: Original workbook, which remains unchanged.
        destination: Report-owned snapshot path.
    """
    if not source.is_file():
        raise FileNotFoundError(f"Excel source does not exist: {source}")
    if source.suffix.lower() != ".xlsx":
        raise ValueError("The POC supports .xlsx sources")
    if source.resolve() == destination.resolve():
        raise ValueError(
            "The source original and snapshot destination must be different"
        )
    with atomic_output(destination) as temporary:
        shutil.copyfile(source, temporary)


class ReportSource(dg.Model, dg.Resolvable):
    """Configure one original workbook shared by the report's table selections.

    Attributes:
        path: Original workbook path, relative to the report folder or absolute.
        filename_mode: Original basename or a custom replacement. Omitted settings
            keep the legacy source-asset filename.
        output_filename: Replacement basename when filename_mode is custom.
    """

    path: Annotated[
        str, dg.Resolver(resolve_path_template, inject_before_resolve=False)
    ] = Field(min_length=1)
    filename_mode: Literal["original", "custom"] | None = None
    output_filename: Annotated[str, Field(min_length=1)] | None = None

    @model_validator(mode="after")
    def validate_filename_settings(self) -> Self:
        if self.filename_mode == "custom" and self.output_filename is None:
            raise ValueError(
                "Set an output filename when replacing the source filename"
            )
        if self.filename_mode != "custom" and self.output_filename is not None:
            raise ValueError("Output filename requires custom filename mode")
        if self.filename_mode == "custom":
            self.filename_for("source")
        return self

    def filename_for(
        self, source_name: str, reporting_period: date | ReportPeriod | None = None
    ) -> str:
        """Resolve the published name without changing the source asset identity."""
        if self.filename_mode == "original":
            path = (
                resolve_period_path(self.path, reporting_period)
                if reporting_period is not None
                else self.path
            )
            filename = Path(path).name
        elif self.filename_mode == "custom":
            assert self.output_filename is not None
            filename = self.output_filename
        else:
            filename = source_name + ".xlsx"
        return validate_workbook_filename(filename)

    def fetch(
        self,
        workspace: ReportWorkspace,
        source_name: str,
        base_path: Path = PROJECT_ROOT,
    ) -> dict[str, str | int]:
        """Refresh the report month's snapshot without reading its tables.

        Args:
            workspace: Working and published paths for the selected report month.
            source_name: Name of this workbook in the report's sources mapping.
            base_path: Report configuration folder for relative original paths.

        Returns:
            Original and snapshot paths plus the copied file size for inspection.
        """
        workspace.create()
        reporting_period = workspace.period
        original = project_path(
            resolve_period_path(self.path, reporting_period), base_path
        )
        snapshot = workspace.source_path(
            source_name, self.filename_for(source_name, reporting_period)
        )
        copy_source(original, snapshot)
        return {
            "original_path": str(original),
            "source_path": str(snapshot),
            "size_bytes": snapshot.stat().st_size,
        }
