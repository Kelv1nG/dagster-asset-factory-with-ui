import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from report_workbench.execution.context import ReportWorkspace
from report_workbench.runtime.filesystem import PROJECT_ROOT
from report_workbench.workspace import Workspace


class SeededWorkspace(Workspace):
    """Load archived examples explicitly for tests that exercise their reports."""

    def __init__(self, root: Path):
        super().__init__(root, seed_examples=True)


BUNDLE = PROJECT_ROOT / "src/report_workbench/examples/monthly_sales"
SOURCE = BUNDLE / "source.xlsx"
COLUMN_TYPES = {
    "transaction_id": "VARCHAR",
    "transaction_date": "DATE",
    "region": "VARCHAR",
    "product": "VARCHAR",
    "quantity": "INTEGER",
    "unit_price": "DECIMAL(18,2)",
    "status": "VARCHAR",
}


def directory_link(link: Path, target: Path) -> None:
    """Require a real redirect, even when Windows restricts junction creation."""
    if os.name != "nt":
        link.symlink_to(target, target_is_directory=True)
        return

    import _winapi

    # CreateJunction can leave an empty directory behind on access denied.
    with tempfile.TemporaryDirectory(dir=link.parent) as staging:
        junction = Path(staging) / "junction"
        try:
            _winapi.CreateJunction(str(target), str(junction))
        except PermissionError as error:
            if error.winerror != 5:
                raise
        else:
            junction.rename(link)
            return
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError as error:
        if error.winerror != 1314:
            raise
        raise unittest.SkipTest(
            "Windows denied junction creation and lacks symlink privilege"
        ) from error


def workspace(root, month=10, report_name="monthly_sales"):
    result = ReportWorkspace(
        Path(root),
        report_name,
        datetime(2026, month, 1, tzinfo=UTC),
        datetime(2026 + month // 12, month % 12 + 1, 1, tzinfo=UTC),
    )
    result.create()
    return result


def raw_component(**overrides):
    from report_workbench.components.excel_table import ExcelTableStep

    fields = {
        "source_path": str(SOURCE),
        "sheet": "Sales",
        "columns": list(COLUMN_TYPES),
        "column_types": COLUMN_TYPES,
        "target_table": "inputs.sales",
    }
    fields.update(overrides)
    return ExcelTableStep.model_validate(fields)


def dbt_component(**overrides):
    from report_workbench.components.dbt_table import DbtTableStep

    fields = {
        "depends_on": ["raw"],
        "dbt_model": "summary",
        "project_dir": str(BUNDLE / "dbt"),
    }
    fields.update(overrides)
    return DbtTableStep.model_validate(fields)
