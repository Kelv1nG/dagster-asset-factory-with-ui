"""Keep the persisted launch schema independent of internal execution plans."""

import json
from _thread import RLock
from datetime import UTC, datetime
from pathlib import Path

from report_workbench.dagster_backend.models import (
    TERMINAL,
    LaunchPlan,
)
from report_workbench.execution.partitions import native_partition_tags
from report_workbench.runtime.filesystem import write_runtime_state


def new_entry(
    plan: LaunchPlan, source: Path, build_id: str, generation_id: str
) -> dict:
    request = plan.reserved.request
    part = request.partition
    config = plan.reserved.report["configuration"]
    prepared = plan.prepared
    variant, month, batch_id = part.variant, part.month, request.batch_id
    preparing_shared = request.preparing_shared
    entry = {
        "id": request.launch_id,
        **({"batch_id": batch_id} if batch_id else {}),
        "max_concurrent_outlook": plan.reserved.outlook_limit,
        "snapshot_id": prepared.snapshot_id,
        "node_revisions": plan.revisions,
        "api_authenticator_digest": plan.auth_digest,
        "input_plans": plan.input_plans,
        "backend": "dagster-api",
        "build_id": build_id,
        "service_generation": generation_id,
        "report_id": part.report_id,
        "report_location": part.location,
        "report_source": str(source),
        "source_revision": prepared.revision,
        "snapshot_path": str(prepared.snapshot_path),
        "output_policy": prepared.output_policy,
        "month": month,
        **(
            {
                "variant": variant,
                "partition_key": native_partition_tags(month, variant)[
                    "dagster/partition"
                ],
            }
            if variant is not None
            else {}
        ),
        "asset_id": request.asset_id,
        "refresh_mail": request.refresh_mail,
        "selection": [list(key) for key in plan.keys],
        "status": "QUEUED",
        "submission_state": "preparing",
        "created_at": datetime.now(UTC).isoformat(),
        "configuration": config,
        "nodes": {},
        "logs": [],
        "console": "",
    }

    if plan.shared:
        entry.update(
            shared_assets=sorted(plan.shared),
            reused_shared=sorted(plan.versions),
            refresh_shared=request.refresh_shared,
            shared_versions=plan.versions,
        )
        if preparing_shared:
            entry["shared_preparation"] = True
        elif request.pinned_shared is not None:
            entry["shared_consumer"] = True
    if config.get("checks") or plan.full:
        entry["summary_export"] = {"version": 1}
    if plan.checks:
        entry.update(checks=plan.checks, check_inputs=plan.check_inputs)
    if request.check_name is not None:
        entry["check_name"] = request.check_name
    if plan.selection is not None:
        entry.update(
            selection_mode="full" if plan.full and not preparing_shared else "selected",
            requested_asset_ids=list(request.asset_ids or ()),
            resolved_asset_ids=list(plan.selection.asset_ids),
        )
    if plan.addon_workbooks:
        entry["addon_workbooks"] = plan.addon_workbooks
    if plan.deliveries:
        entry["delivery_plans"] = plan.deliveries
    return entry


class RunJournal:
    def __init__(self, root: Path, lock: RLock):
        self.root = root
        self.lock = lock

    def read(self, launch_id: str) -> dict:
        with self.lock:
            return json.loads(
                (self.root / "runs" / (launch_id + ".json")).read_text(encoding="utf-8")
            )

    def reload(self, entry: dict) -> None:
        current = self.read(entry["id"])
        entry.clear()
        entry.update(current)

    def entries(self) -> list[dict]:
        with self.lock:
            return [
                entry
                for path in (self.root / "runs").glob("*.json")
                if (entry := json.loads(path.read_text(encoding="utf-8"))).get(
                    "backend"
                )
                == "dagster-api"
            ]

    def write(self, entry: dict) -> None:
        with self.lock:
            path = self.root / "runs" / (entry["id"] + ".json")
            if path.exists():
                previous = json.loads(path.read_text(encoding="utf-8"))
                if previous.get("dagster_run_id"):
                    entry["dagster_run_id"] = previous["dagster_run_id"]
                    entry["submission_state"] = "accepted"
                    if (
                        previous["status"] in TERMINAL
                        and entry["status"] not in TERMINAL
                    ):
                        entry["status"] = previous["status"]
                for flag in ("cancel_requested", "cancel_sent"):
                    if previous.get(flag):
                        entry[flag] = True
            write_runtime_state(path, json.dumps(entry, indent=2))
