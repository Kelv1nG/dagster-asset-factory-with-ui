"""Sandbox report operations used by API routes and standalone acceptance checks."""

import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from uuid import uuid4

import dagster as dg

from report_workbench.addons import load_registry
from report_workbench.dagster_backend.execution import ExecutionService
from report_workbench.domain.identifiers import identifier
from report_workbench.domain.periods import PeriodType
from report_workbench.execution.batches import BatchRuns
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.ownership import sandbox_owner
from report_workbench.reports.configuration import compatibility, read_configuration
from report_workbench.reports.library import (
    ReportLibrary,
    configuration_yaml,
    copy_bundle,
)
from report_workbench.runtime.session import (
    RuntimeSession,
    read_build,
    runtime_environment,
    worker_command,
)
from report_workbench.ui_worker import write_json

EXAMPLE = Path(__file__).parent / "examples/monthly_sales"
SINGLE_ROW_EXAMPLE = Path(__file__).parent / "examples/single_row_report"
ACTIVE = {"QUEUED", "RUNNING"}


class Workspace:
    def __init__(
        self,
        root: Path,
        session: RuntimeSession | None = None,
        *,
        seed_examples: bool = False,
    ):
        self.root = root.expanduser().resolve()
        self.session = session
        self.addons = load_registry()
        self.build_id = session.build_id if session else read_build()["build_id"]
        self.instance_id = session.instance_id if session else uuid4().hex
        self.startup_warnings: list[str] = []
        self.lock = threading.RLock()
        self.closed = False
        for name in ("reports", "output", "workspaces", "state", "runs"):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        config = self.root / "state/dagster.yaml"
        if not config.exists():
            config.write_text("telemetry:\n  enabled: false\n", encoding="utf-8")
        if seed_examples and not list((self.root / "reports").glob("*/defs.yaml")):
            shutil.copytree(
                EXAMPLE,
                self.root / "reports/monthly_sales",
                ignore=shutil.ignore_patterns("__pycache__", "target", "logs"),
            )
        single_row = self.root / "reports/single_row_report"
        if seed_examples and not single_row.exists():
            shutil.copytree(
                SINGLE_ROW_EXAMPLE,
                single_row,
                ignore=shutil.ignore_patterns("__pycache__", "target", "logs"),
            )
        self.library = ReportLibrary(self.root, addons=self.addons)
        sandbox_owner(self.root)
        self.execution = ExecutionService(
            self.root, self.library, build_id=self.build_id, mutation_lock=self.lock
        )
        self.batch_runs = BatchRuns(self.root, self.execution)
        for path in (self.root / "runs").glob("*.json"):
            entry = json.loads(path.read_text(encoding="utf-8"))
            if entry.get("backend") != "dagster-api" and entry["status"] in ACTIVE:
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
            "addons": self.addons.public(),
            "node_types": self.addons.node_types(),
            "addons_digest": self.addons.digest,
        }

    def health(self) -> dict:
        health = (
            self.session.health()
            if self.session
            else {
                "status": "ready",
                "build_id": self.build_id,
                "sandbox": str(self.root),
                "pid": os.getpid(),
                "instance_id": self.instance_id,
            }
        )
        return {
            **health,
            "engine": {
                "status": "ready" if self.execution.runtime.alive() else "unavailable"
            },
        }

    def report(self, report_id: str, location: str = "local") -> dict:
        return self.library.read(report_id, location)

    def configure_reports(self, data: dict) -> dict:
        with self.lock, self.execution.refresh_lock, self.execution.lock:
            if self.busy():
                raise ValueError(
                    "Wait for the active run to finish before changing folder settings"
                )
            return self.library.configure(data)

    def busy(self) -> bool:
        return self.execution.busy()

    def validate(self, configuration: dict) -> None:
        result = subprocess.run(
            worker_command("validate"),
            input=configuration_yaml(configuration),
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
            env=runtime_environment(addons=self.addons),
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

    def create(
        self,
        report_id: str,
        location: str = "local",
        *,
        period_type: PeriodType = "monthly",
    ) -> dict:
        with self.lock:
            if self.busy():
                raise ValueError(
                    "Wait for the active run to finish before creating a report"
                )
            return self.library.create(
                report_id, location, self.validate, period_type=period_type
            )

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
            if draft is not None:
                read_configuration(source)
                compatibility(draft["configuration"]).require_current()
            data = draft or self.report(copy_from, copy_from_location)
            # Copy dictionaries without mutating the caller's unsaved draft.
            data = json.loads(json.dumps(data))
            data["configuration"]["report_id"] = report_id
            data["configuration"]["storage_path"] = None
            for step in data["configuration"]["steps"].values():
                if step["type"] == "excel_report":
                    step.pop("delivery_folder", None)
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
        *,
        asset_id: str | None = None,
        asset_ids: tuple[str, ...] | None = None,
        refresh_mail: bool = False,
        variant: str | None = None,
    ) -> dict:
        try:
            return self.execution.launch(
                report_id,
                month,
                location,
                revision,
                asset_id=asset_id,
                asset_ids=asset_ids,
                variant=variant,
                refresh_mail=refresh_mail,
            )
        finally:
            # An ambiguous submission must also be reconciled.
            self.batch_runs.wake.set()

    def start_engine(self):
        service = self.execution.start()
        self.batch_runs.start(watch_manual=True)
        return service

    def cancel(self, launch_id: str) -> dict:
        if re.fullmatch(r"[a-f0-9]{32}", launch_id):
            historical = self._legacy_runs(launch_id)
            if historical:
                return historical[0]
        return self.execution.cancel(launch_id)

    def retry_delivery(self, launch_id: str, asset_id: str) -> dict:
        from report_workbench.outputs.delivery import DeliveryStore

        with self.lock, self.execution.refresh_lock, self.execution.lock:
            if self.busy():
                raise ValueError(
                    "Wait for the active run to finish before retrying delivery"
                )
            return DeliveryStore(self.root).retry(launch_id, asset_id)

    def wait_for_run(self, launch_id: str, timeout: float = 180) -> dict:
        return self.execution.wait(launch_id, timeout)

    def runs(self) -> list[dict]:
        entries = self.execution.runs() + self._legacy_runs()
        entries.sort(key=lambda entry: entry["created_at"], reverse=True)
        return entries[:30]

    def run(self, launch_id: str) -> dict | None:
        if not re.fullmatch(r"[a-f0-9]{32}", launch_id):
            return None
        return self.execution.run(launch_id) or next(
            iter(self._legacy_runs(launch_id)), None
        )

    def _legacy_runs(self, launch_id: str | None = None) -> list[dict]:
        with self.lock:
            folder = self.root / "runs"
            paths = (
                [folder / (launch_id + ".json")]
                if launch_id is not None
                else folder.glob("*.json")
            )
            entries = [
                json.loads(path.read_text(encoding="utf-8"))
                for path in paths
                if path.is_file()
            ]
            entries = [
                entry for entry in entries if entry.get("backend") != "dagster-api"
            ]
            if not entries:
                return []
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
                                if step["type"] == "excel_table" and step.get("source"):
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
        self,
        report_id: str,
        month: str,
        location: str = "local",
        *,
        run_id: str | None = None,
        variant: str | None = None,
    ) -> list[dict]:
        if run_id is not None:
            run = self.execution.run(run_id, refresh=False)
            if run is not None:
                if (report_id, month, location) != (
                    run["report_id"],
                    run["month"],
                    run["report_location"],
                ) or (variant is not None and variant != run.get("variant")):
                    raise ValueError(
                        "The requested outputs do not match the selected run"
                    )
                variant = run.get("variant")
        files = ArtifactStore(self.root).outputs(
            report_id, month, location, run_id, variant=variant
        )
        if run_id is None and any(
            file.get("mail_source") or file.get("artifact_type") == "mail"
            for file in files
        ):
            from report_workbench.domain.variants import variant_segment
            from report_workbench.ingestion.outlook.publication import (
                annotate_mail_outputs,
            )

            root = self.root / "workspaces"
            if location == "shared":
                root = root / "shared"
            directory = root / report_id / month
            if variant:
                directory = directory / variant_segment(variant)
            annotate_mail_outputs(directory, files)
        return files

    def close(self) -> None:
        with self.lock:
            if self.closed:
                return
            self.closed = True
        self.batch_runs.close()
        self.execution.close()
