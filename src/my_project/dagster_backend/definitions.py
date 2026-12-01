"""Load a pinned report revision in Dagster's isolated code-location process."""

import json
import os
import re
from pathlib import Path

import dagster as dg

from my_project.ui_worker import load_report


def load_definitions(descriptor_path: Path) -> dg.Definitions:
    if not descriptor_path.exists():
        return dg.Definitions()
    descriptor_path = descriptor_path.resolve()
    descriptor = json.loads(descriptor_path.read_text(encoding="utf-8"))
    root = descriptor_path.parent.parent
    snapshot_id = descriptor["snapshot_id"]
    snapshot = Path(descriptor["snapshot_path"]).resolve()
    if (
        not re.fullmatch(r"[a-f0-9]{64}", snapshot_id)
        or snapshot != root / "execution/snapshots" / snapshot_id[:24] / "report"
        or not (snapshot / "defs.yaml").is_file()
        or descriptor["location"] not in {"local", "shared"}
    ):
        raise ValueError("Invalid report snapshot descriptor")
    scope = "shared" if descriptor["location"] == "shared" else ""
    os.environ["REPORT_WORKSPACE_ROOT"] = str(root / "workspaces" / scope)
    os.environ["REPORT_STORAGE_ROOT"] = str(root / "resources" / scope)
    loaded = load_report(snapshot)
    job = dg.define_asset_job(
        "workbench_report",
        executor_def=dg.in_process_executor,
        tags={"workbench/snapshot_id": snapshot_id},
    )
    return dg.Definitions.merge(loaded, dg.Definitions(jobs=[job]))
