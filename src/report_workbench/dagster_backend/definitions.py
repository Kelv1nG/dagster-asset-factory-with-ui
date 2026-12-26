"""Load a pinned report revision in Dagster's isolated code-location process."""

import json
import os
import re
from pathlib import Path

import dagster as dg

from report_workbench.addons import load_registry
from report_workbench.dagster_backend.loader import load_report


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
    if descriptor.get("addons_digest") != load_registry().digest:
        # A previous session may have activated a different registry. Start
        # empty until the current session activates its own verified snapshot.
        return dg.Definitions()
    scope = "shared" if descriptor["location"] == "shared" else ""
    os.environ["REPORT_WORKSPACE_ROOT"] = str(root / "workspaces" / scope)
    if descriptor.get("output_policy"):
        # Loading the service must not depend on an older destination still
        # being reachable. Launch validation and the asset workspace check it
        # again before writing; a new policy can then replace an offline one.
        policy = descriptor["output_policy"]
        if not Path(policy["root"]).is_absolute() or not isinstance(
            policy["template"], str
        ):
            raise ValueError("Invalid output policy in report snapshot")
        os.environ["REPORT_OUTPUT_POLICY"] = json.dumps(policy)
        os.environ["REPORT_SANDBOX_ROOT"] = str(root)
        os.environ["REPORT_LOCATION"] = descriptor["location"]
        os.environ["REPORT_STORAGE_ROOT"] = str(Path(policy["root"]) / scope)
    else:
        for name in ("REPORT_OUTPUT_POLICY", "REPORT_SANDBOX_ROOT", "REPORT_LOCATION"):
            os.environ.pop(name, None)
        os.environ["REPORT_STORAGE_ROOT"] = str(root / "resources" / scope)
    loaded = load_report(snapshot, allow_unavailable=True)
    job = dg.define_asset_job(
        "workbench_report",
        executor_def=dg.in_process_executor,
        tags={"workbench/snapshot_id": snapshot_id},
    )
    return dg.Definitions.merge(loaded, dg.Definitions(jobs=[job]))
