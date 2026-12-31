"""Sandbox report operations used by API routes and standalone acceptance checks."""

import json
import os
import re
import subprocess
import threading
from pathlib import Path
from uuid import uuid4

from report_workbench.addons import load_registry
from report_workbench.dagster_backend import legacy
from report_workbench.dagster_backend.execution import ExecutionService
from report_workbench.domain.issues import IssueError, WorkbenchIssue
from report_workbench.domain.periods import PeriodType
from report_workbench.execution.batches import BatchRuns
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.reports.configuration import configuration_yaml
from report_workbench.reports.library import ReportLibrary
from report_workbench.runtime.sandbox import (
    EXAMPLE,
    SINGLE_ROW_EXAMPLE,
    initialize_sandbox,
)
from report_workbench.runtime.session import (
    RuntimeSession,
    read_build,
    runtime_environment,
    worker_command,
)

__all__ = ["EXAMPLE", "SINGLE_ROW_EXAMPLE", "Workspace"]


class Workspace:
    """Expose one sandbox to API routes. Construction leaves the engine stopped."""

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
        initialize_sandbox(self.root, seed_examples=seed_examples)
        self._build_services()
        legacy.recover_interrupted_runs(self.root)

    def _build_services(self) -> None:
        """Share the same library, mutation lock and execution service across runs."""
        self.library = ReportLibrary(self.root, addons=self.addons)
        self.execution = ExecutionService(
            self.root, self.library, build_id=self.build_id, mutation_lock=self.lock
        )
        self.batch_runs = BatchRuns(self.root, self.execution)

    def start_engine(self):
        """Start the private Dagster service before watching the batch queue."""
        service = self.execution.start()
        self.batch_runs.start(watch_manual=True)
        return service

    def close(self) -> None:
        with self.lock:
            if self.closed:
                return
            self.closed = True
        self.batch_runs.close()
        self.execution.close()

    def report_path(self, report_id: str, location: str = "local") -> Path:
        return self.library.folder(report_id, location)

    def overview(self) -> dict:
        reports, warnings = self.library.catalog()
        if self.batch_runs.settings_warning:
            warnings = [*warnings, self.batch_runs.settings_warning]
        return {
            "path": str(self.root),
            "name": self.root.name,
            "reports": reports,
            "warnings": warnings + self.startup_warnings,
            "build_id": self.build_id,
            "report_settings": self.library.describe(),
            "execution_settings": self.batch_runs.settings.model_dump(),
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
            raise IssueError(
                result.stderr[-2000:] or "Could not validate report",
                WorkbenchIssue(
                    "configuration.validation_unavailable",
                    "Report validation unavailable",
                    "The validation process did not return a result.",
                    "Try saving again. If the problem continues, contact support.",
                    retryable=True,
                ),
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
            return self.library.duplicate(
                report_id,
                copy_from,
                copy_from_location,
                location,
                self.validate,
                draft=draft,
            )

    def launch(
        self,
        report_id: str,
        month: str,
        location: str = "local",
        revision: str | None = None,
        *,
        asset_id: str | None = None,
        asset_ids: tuple[str, ...] | None = None,
        check_name: str | None = None,
        refresh_mail: bool = False,
        refresh_shared: bool = False,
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
                **({"check_name": check_name} if check_name is not None else {}),
                variant=variant,
                refresh_mail=refresh_mail,
                **({"refresh_shared": True} if refresh_shared else {}),
            )
        finally:
            # An ambiguous submission must also be reconciled.
            self.batch_runs.wake.set()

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
            return legacy.read_runs(self.root, launch_id, busy=self.busy)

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
        if variant and variant != "_shared":
            from report_workbench.domain.sharing import shared_ids

            if run_id:
                shared = set((run or {}).get("shared_assets", []))
            else:
                from report_workbench.reports.configuration import inspect_definition

                _, config = inspect_definition(self.library.folder(report_id, location))
                shared = shared_ids(config)
            if shared:
                files = [item for item in files if item["asset_id"] not in shared]
                common = self.outputs(report_id, month, location, variant="_shared")
                files.extend(
                    item
                    for item in common
                    if item["asset_id"] in shared
                    and (run_id is None or item["run_id"] == run_id)
                )
        return files
