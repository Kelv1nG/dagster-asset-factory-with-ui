"""Build small report graphs from real Dagster component definitions."""

from contextlib import chdir
from pathlib import Path

import dagster as dg
import yaml

from tests.report_helpers import COLUMN_TYPES


def source_step(**overrides):
    """A definition-only source fixture; loading must not open its workbook."""
    return {
        "type": "excel_table",
        "source_path": "source.xlsx",
        "sheet": "Sales",
        "columns": list(COLUMN_TYPES),
        "target_table": "inputs.sales",
        **overrides,
    }


def load_report(directory, **attributes):
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    attributes.setdefault("storage_path", str(path / "storage"))
    (path / "defs.yaml").write_text(
        yaml.safe_dump(
            {
                "type": "report_workbench.components.report.ReportComponent",
                "attributes": attributes,
            },
            sort_keys=False,
        )
    )
    with chdir(path):
        return dg.ComponentTree.for_test().build_defs_at_path(path)


def asset_definitions(loaded):
    return [
        asset for asset in loaded.assets or [] if isinstance(asset, dg.AssetsDefinition)
    ]
