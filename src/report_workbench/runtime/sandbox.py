"""Prepare sandbox storage before starting report services."""

import shutil
from pathlib import Path

from report_workbench.outputs.ownership import sandbox_owner

EXAMPLE = Path(__file__).parents[1] / "examples/monthly_sales"
SINGLE_ROW_EXAMPLE = Path(__file__).parents[1] / "examples/single_row_report"


def initialize_sandbox(root: Path, *, seed_examples: bool = False) -> None:
    """Create missing workspace files while preserving existing reports and settings."""
    for name in ("reports", "output", "workspaces", "state", "runs"):
        (root / name).mkdir(parents=True, exist_ok=True)
    config = root / "state/dagster.yaml"
    if not config.exists():
        config.write_text("telemetry:\n  enabled: false\n", encoding="utf-8")
    if seed_examples and not list((root / "reports").glob("*/defs.yaml")):
        shutil.copytree(
            EXAMPLE,
            root / "reports/monthly_sales",
            ignore=shutil.ignore_patterns("__pycache__", "target", "logs"),
        )
    single_row = root / "reports/single_row_report"
    if seed_examples and not single_row.exists():
        shutil.copytree(
            SINGLE_ROW_EXAMPLE,
            single_row,
            ignore=shutil.ignore_patterns("__pycache__", "target", "logs"),
        )
    sandbox_owner(root)
