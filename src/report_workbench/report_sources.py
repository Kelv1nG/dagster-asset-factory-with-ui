"""Fetch complete source workbooks before table extraction begins."""

import shutil
from pathlib import Path

import dagster as dg
from pydantic import Field

from report_workbench.inspection_exports import atomic_output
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
    """

    path: str = Field(min_length=1)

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
        original = project_path(self.path, base_path)
        snapshot = workspace.source_path(source_name)
        copy_source(original, snapshot)
        return {
            "original_path": str(original),
            "source_path": str(snapshot),
            "size_bytes": snapshot.stat().st_size,
        }
