"""Fill in this adapter inside the workplace environment."""

from pathlib import Path

from report_workbench.report_workspace import ReportWorkspace


def run(
    *,
    operation: str,
    workspace: ReportWorkspace,
    asset_name: str,
    base_path: Path,
) -> dict[str, str | int]:
    """Call the workplace library and return Workbench materialization metadata."""
    # Import the private library here. Obtain credentials through the workplace
    # runtime. Use workspace for report-period paths and base_path for the bundle.
    raise NotImplementedError("The workplace library adapter needs an implementation.")
