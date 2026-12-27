"""Compatibility for pre-GraphQL run records and the original materialization worker."""

import json
import os
import sys
import traceback
from collections.abc import Callable
from pathlib import Path

import dagster as dg

from report_workbench.dagster_backend.loader import load_report
from report_workbench.domain.periods import ReportPeriod

ACTIVE = {"QUEUED", "RUNNING"}


def write_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    temporary.replace(path)


def recover_interrupted_runs(root: Path) -> None:
    """Mark abandoned legacy launches without touching native Dagster journals."""
    for path in (root / "runs").glob("*.json"):
        entry = json.loads(path.read_text(encoding="utf-8"))
        if entry.get("backend") != "dagster-api" and entry["status"] in ACTIVE:
            entry["status"] = "INTERRUPTED"
            write_json(path, entry)


def read_runs(
    root: Path, launch_id: str | None, *, busy: Callable[[], bool]
) -> list[dict]:
    """Project old run records and local Dagster events into the history view."""
    folder = root / "runs"
    paths = (
        [folder / (launch_id + ".json")]
        if launch_id is not None
        else folder.glob("*.json")
    )
    entries = [
        json.loads(path.read_text(encoding="utf-8")) for path in paths if path.is_file()
    ]
    entries = [entry for entry in entries if entry.get("backend") != "dagster-api"]
    if not entries:
        return []
    entries.sort(key=lambda entry: entry["created_at"], reverse=True)
    with dg.DagsterInstance.from_config(str(root / "state")) as instance:
        records = {
            record.dagster_run.tags.get("analyst_launch"): record
            for record in instance.get_run_records(limit=100)
        }
        for entry in entries[:30]:
            record = records.get(entry["id"])
            statuses, logs = {}, []
            if record:
                entry["dagster_run_id"] = record.dagster_run.run_id
                if entry["status"] != "INTERRUPTED":
                    status = record.dagster_run.status.value
                    entry["status"] = {
                        "STARTED": "RUNNING",
                        "STARTING": "RUNNING",
                        "NOT_STARTED": "QUEUED",
                        "CANCELED": "INTERRUPTED",
                    }.get(status, status)
                events = instance.all_logs(record.dagster_run.run_id)
                for event in events:
                    dagster_event = event.dagster_event
                    if dagster_event and dagster_event.step_key:
                        status = {
                            "STEP_START": "RUNNING",
                            "STEP_SUCCESS": "SUCCESS",
                            "STEP_FAILURE": "FAILURE",
                            "STEP_SKIPPED": "SKIPPED",
                        }.get(dagster_event.event_type_value)
                        if status:
                            key = dagster_event.step_key.removeprefix(
                                entry["report_id"] + "__"
                            )
                            statuses[key.replace("sources__", "source:", 1)] = status
                    logs.append(
                        {
                            "message": event.message,
                            "time": event.timestamp,
                            "level": event.level,
                        }
                    )
                if record.end_time:
                    entry["duration"] = round(
                        record.end_time
                        - (record.start_time or record.create_timestamp.timestamp()),
                        1,
                    )
            if entry["status"] == "FAILURE":
                # Dagster abandons steps blocked by failures without a
                # STEP_SKIPPED event. Derive those from this run's graph.
                steps = entry["configuration"]["steps"]
                for _ in steps:
                    for name, step in steps.items():
                        parents = list(step.get("depends_on", []))
                        if step["type"] == "excel_table" and step.get("source"):
                            parents.append("source:" + step["source"])
                        if name not in statuses and any(
                            statuses.get(parent) in {"FAILURE", "SKIPPED"}
                            for parent in parents
                        ):
                            statuses[name] = "SKIPPED"
            if entry["status"] in ACTIVE and not busy():
                entry["status"] = "INTERRUPTED"
            if entry["status"] == "INTERRUPTED":
                statuses = {
                    key: "INTERRUPTED" if value == "RUNNING" else value
                    for key, value in statuses.items()
                }
            entry["nodes"], entry["logs"] = statuses, logs[-100:]
            entry.setdefault("issues", [])
            log_path = root / "runs" / (entry["id"] + ".log")
            entry["console"] = (
                log_path.read_text(encoding="utf-8", errors="replace")[-24000:]
                if log_path.exists()
                else ""
            )
            entry.pop("configuration", None)
    return entries[:30]


def run_request(root: Path, request_path: Path) -> None:
    """Execute an explicitly requested legacy run in its own process."""
    request = json.loads(request_path.read_text(encoding="utf-8"))
    request["status"] = "RUNNING"
    write_json(request_path, request)
    scope = "shared" if request.get("report_location") == "shared" else ""
    os.environ["REPORT_WORKSPACE_ROOT"] = str(root / "workspaces" / scope)
    os.environ["REPORT_STORAGE_ROOT"] = str(root / "resources" / scope)
    os.environ["DAGSTER_HOME"] = str(root / "state")
    os.environ["PATH"] = (
        str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")
    )
    try:
        loaded = load_report(
            Path(request.get("snapshot_path", root / "reports" / request["report_id"]))
        )
        assets = [a for a in loaded.assets or [] if isinstance(a, dg.AssetsDefinition)]
        with dg.DagsterInstance.from_config(str(root / "state")) as instance:
            result = dg.materialize(
                assets,
                partition_key=ReportPeriod.parse(request["month"]).start.isoformat(),
                instance=instance,
                tags={"analyst_launch": request["id"]},
                raise_on_error=False,
            )
        request["dagster_run_id"] = result.run_id
        request["status"] = "SUCCESS" if result.success else "FAILURE"
    except Exception as error:  # noqa: BLE001 - persist worker failures for the UI
        traceback.print_exc()
        request["status"] = "FAILURE"
        request["error"] = str(error)
    write_json(request_path, request)
    sys.exit(0 if request["status"] == "SUCCESS" else 1)
