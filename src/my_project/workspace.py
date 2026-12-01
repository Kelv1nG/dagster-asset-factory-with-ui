"""Sandbox report operations used by API routes and standalone acceptance checks."""

import json
import os
import re
import shutil
import signal
import subprocess
import threading
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import dagster as dg
import yaml

from my_project.app_runtime import (
    RuntimeSession,
    read_build,
    runtime_environment,
    worker_command,
)
from my_project.report_library import ReportConflict, ReportLibrary, copy_bundle
from my_project.report_workspace import REPORT_PARTITIONS, identifier
from my_project.ui_worker import write_json

EXAMPLE = Path(__file__).parent / "defs/monthly_sales"
ACTIVE = {"QUEUED", "RUNNING"}


class Workspace:
    def __init__(self, root: Path, session: RuntimeSession | None = None):
        self.root = root.expanduser().resolve()
        self.session = session
        self.build_id = session.build_id if session else read_build()["build_id"]
        self.instance_id = session.instance_id if session else uuid4().hex
        self.startup_warnings: list[str] = []
        self.lock = threading.RLock()
        self.closed = False
        self.process: subprocess.Popen | None = None
        for name in ("reports", "resources", "workspaces", "state", "runs"):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        config = self.root / "state/dagster.yaml"
        if not config.exists():
            config.write_text("telemetry:\n  enabled: false\n", encoding="utf-8")
        if not list((self.root / "reports").glob("*/defs.yaml")):
            shutil.copytree(
                EXAMPLE,
                self.root / "reports/monthly_sales",
                ignore=shutil.ignore_patterns("__pycache__", "target", "logs"),
            )
        self.library = ReportLibrary(self.root)
        for path in (self.root / "runs").glob("*.json"):
            entry = json.loads(path.read_text(encoding="utf-8"))
            if entry["status"] in ACTIVE:
                entry["status"] = "INTERRUPTED"
                write_json(path, entry)

    def report_path(self, report_id: str, location: str = "local") -> Path:
        return self.library.folder(report_id, location)

    def overview(self) -> dict:
        reports, warnings = self.library.catalog()
        return {
            "path": str(self.root),
            "name": self.root.name,
            "reports": reports,
            "warnings": warnings + self.startup_warnings,
            "build_id": self.build_id,
            "report_settings": self.library.describe(),
        }

    def health(self) -> dict:
        if self.session:
            return self.session.health()
        return {
            "status": "ready",
            "build_id": self.build_id,
            "sandbox": str(self.root),
            "pid": os.getpid(),
            "instance_id": self.instance_id,
        }

    def report(self, report_id: str, location: str = "local") -> dict:
        return self.library.read(report_id, location)

    def configure_reports(self, data: dict) -> dict:
        with self.lock:
            if self.busy():
                raise ValueError(
                    "Wait for the active run to finish before changing report folders"
                )
            return self.library.configure(data)

    def busy(self) -> bool:
        return self.process is not None and self.process.poll() is None

    @staticmethod
    def validate(configuration: dict) -> None:
        document = {
            "type": "my_project.components.report.ReportComponent",
            "attributes": configuration,
        }
        result = subprocess.run(
            worker_command("validate"),
            input=yaml.safe_dump(document, sort_keys=False),
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
            env=runtime_environment(),
        )
        try:
            validation = json.loads(result.stdout)
        except ValueError as error:
            raise ValueError(
                result.stderr[-2000:] or "Could not validate report"
            ) from error
        if not validation["valid"]:
            raise ValueError(validation["error"])

    def save(self, report_id: str, data: dict, location: str = "local") -> dict:
        with self.lock:
            if self.busy():
                raise ValueError("Wait for the active run to finish before saving")
            return self.library.save(report_id, data, location, self.validate)

    def duplicate(
        self,
        report_id: str,
        copy_from: str,
        copy_from_location: str = "local",
        location: str = "local",
        draft: dict | None = None,
    ) -> dict:
        with self.lock:
            if self.busy():
                raise ValueError(
                    "Wait for the active run to finish before saving a copy"
                )
            identifier(report_id)
            source = self.report_path(copy_from, copy_from_location)
            destination = self.library.root(location) / report_id
            if destination.exists():
                raise ValueError(
                    "A report with that ID already exists in the destination folder"
                )
            data = draft or self.report(copy_from, copy_from_location)
            # Copy dictionaries without mutating the caller's unsaved draft.
            data = json.loads(json.dumps(data))
            data["configuration"]["report_id"] = report_id
            data["configuration"]["storage_path"] = None
            self.validate(data["configuration"])
            try:
                copy_bundle(source, destination, data)
            except FileExistsError as error:
                raise ValueError(
                    "A report with that ID already exists in the destination folder"
                ) from error
            return {"id": report_id, "location": location}

    def launch(
        self,
        report_id: str,
        month: str,
        location: str = "local",
        revision: str | None = None,
    ) -> dict:
        with self.lock:
            if self.closed:
                raise ValueError("This workspace is stopping; reopen the application")
            if self.busy():
                raise ValueError("A report is already running in this sandbox")
            source = self.report_path(report_id, location)
            if not re.fullmatch(r"\d{4}-\d{2}", month):
                raise ValueError("Choose a month as YYYY-MM")
            if month + "-01" not in REPORT_PARTITIONS.get_partition_keys():
                raise ValueError("Choose an available month from October 2026 onward")
            report = self.report(report_id, location)
            if revision is not None and report["revision"] != revision:
                raise ReportConflict(
                    "The report changed before the run started. Reload and try again."
                )
            configuration = report["configuration"]
            if configuration.get("storage_path") is not None:
                raise ValueError(
                    "Use the sandbox's default output storage in this prototype"
                )
            self.validate(configuration)
            launch_id = uuid4().hex
            snapshot = self.root / "runs" / launch_id / "report"
            configuration = copy_bundle(source, snapshot, report, report["revision"])
            entry = {
                "id": launch_id,
                "report_id": report_id,
                "report_location": location,
                "report_source": str(source),
                "source_revision": report["revision"],
                "snapshot_path": str(snapshot),
                "month": month,
                "status": "QUEUED",
                "created_at": datetime.now(UTC).isoformat(),
                "configuration": configuration,
                "build_id": self.build_id,
            }
            path = self.root / "runs" / (entry["id"] + ".json")
            write_json(path, entry)
            with path.with_suffix(".log").open("w", encoding="utf-8") as log:
                self.process = subprocess.Popen(
                    worker_command("run", str(self.root), str(path)),
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env=runtime_environment(),
                    start_new_session=os.name != "nt",
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP
                    if os.name == "nt"
                    else 0,
                )
            return entry

    def runs(self) -> list[dict]:
        with self.lock:
            entries = [
                json.loads(path.read_text(encoding="utf-8"))
                for path in (self.root / "runs").glob("*.json")
            ]
            entries.sort(key=lambda entry: entry["created_at"], reverse=True)
            with dg.DagsterInstance.from_config(str(self.root / "state")) as instance:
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
                                    statuses[key.replace("sources__", "source:", 1)] = (
                                        status
                                    )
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
                                - (
                                    record.start_time
                                    or record.create_timestamp.timestamp()
                                ),
                                1,
                            )
                    if entry["status"] == "FAILURE":
                        # Dagster abandons steps blocked by failures without a
                        # STEP_SKIPPED event. Derive those from this run's graph.
                        steps = entry["configuration"]["steps"]
                        for _ in steps:
                            for name, step in steps.items():
                                parents = list(step.get("depends_on", []))
                                if step.get("source"):
                                    parents.append("source:" + step["source"])
                                if name not in statuses and any(
                                    statuses.get(parent) in {"FAILURE", "SKIPPED"}
                                    for parent in parents
                                ):
                                    statuses[name] = "SKIPPED"
                    if entry["status"] in ACTIVE and not self.busy():
                        entry["status"] = "INTERRUPTED"
                    if entry["status"] == "INTERRUPTED":
                        statuses = {
                            key: "INTERRUPTED" if value == "RUNNING" else value
                            for key, value in statuses.items()
                        }
                    entry["nodes"], entry["logs"] = statuses, logs[-100:]
                    log_path = self.root / "runs" / (entry["id"] + ".log")
                    entry["console"] = (
                        log_path.read_text(encoding="utf-8", errors="replace")[-24000:]
                        if log_path.exists()
                        else ""
                    )
                    entry.pop("configuration", None)
            return entries[:30]

    def outputs(
        self, report_id: str, month: str, location: str = "local"
    ) -> list[dict]:
        identifier(report_id)
        if location not in {"local", "shared"}:
            raise ValueError("Choose Shared or Local for the report location")
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            raise ValueError("Invalid month")
        root = self.root / "resources"
        if location == "shared":
            root = root / "shared"
        root = root / report_id
        return [
            {
                "name": path.name,
                "stage": path.parent.parent.name,
                "path": str(path.relative_to(self.root)),
                "url": "/files/"
                + quote(path.relative_to(self.root / "resources").as_posix()),
                "size": path.stat().st_size,
            }
            for path in sorted(root.glob(f"*/{month}/*.xlsx"))
            if path.resolve().is_relative_to(self.root / "resources")
        ]

    def close(self) -> None:
        # A cancelled ASGI request can leave its synchronous launch running in
        # the thread pool. Drain that operation before stopping its worker and
        # releasing sandbox ownership; queued launches must never start later.
        with self.lock:
            self.closed = True
            if self.busy() and self.process is not None:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(self.process.pid), "/T", "/F"],
                        check=False,
                        capture_output=True,
                    )
                else:
                    os.killpg(self.process.pid, signal.SIGTERM)
                try:
                    self.process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
