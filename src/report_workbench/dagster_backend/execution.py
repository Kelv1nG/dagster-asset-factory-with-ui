"""Journal native run submissions without retrying ambiguous network mutations."""

import re
import threading
import time
from _thread import RLock
from dataclasses import asdict
from datetime import datetime
from datetime import time as midnight
from pathlib import Path
from uuid import uuid4

from report_workbench.dagster_backend.checks import (
    check_inputs,
    plan_checks,
)
from report_workbench.dagster_backend.events import refresh_events
from report_workbench.dagster_backend.freshness import (
    SharedInputsChanged,
    invalid_reason,
    node_revisions,
    require_shared_versions,
    shared_selection,
)
from report_workbench.dagster_backend.graphql import DagsterApi
from report_workbench.dagster_backend.history import RunProjection
from report_workbench.dagster_backend.journal import RunJournal, new_entry
from report_workbench.dagster_backend.models import (
    STATUS,
    TERMINAL,
    BatchReservation,
    EngineOperationError,
    EngineUnavailable,
    LaunchRequest,
    ReservedRun,
    RunPartition,
    SharedCacheHit,
    occupies_slot,
)
from report_workbench.dagster_backend.monitoring import (
    SUMMARY_WARNING,
    reconcile_summaries,
    summary_ready,
)
from report_workbench.dagster_backend.planning import (
    plan_launch,
    prepare_snapshot,
    resolve_request,
    validate_run_period,
)
from report_workbench.dagster_backend.recovery import reconcile_status, recover_attempt
from report_workbench.dagster_backend.render import finish_failed_graph
from report_workbench.dagster_backend.runtime import DagsterRuntime
from report_workbench.dagster_backend.snapshots import SnapshotCatalog
from report_workbench.dagster_backend.submission import activate_snapshot, submit_once
from report_workbench.domain.periods import ReportPeriod
from report_workbench.domain.sharing import SHARED, shared_ids
from report_workbench.domain.variants import validate_run_variant
from report_workbench.execution.context import ReportWorkspace
from report_workbench.execution.sql_checks import evaluate
from report_workbench.ingestion.http.authentication import authenticator_digest
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.delivery import DeliveryStore, delivery_destinations
from report_workbench.reports.library import ReportConflict, ReportLibrary
from report_workbench.reports.publication import publication_settings
from report_workbench.runtime.session import read_build


class RunSlotBusy(ValueError):
    """An active batch, partition or launch owns the required capacity."""


def _delivery_paths(plans: dict) -> set[Path]:
    return {
        Path(plan[key])
        for plan in plans.values()
        for key in ("path", "partial_path")
        if key in plan
    }


class ExecutionService:
    def __init__(
        self,
        root: Path,
        library: ReportLibrary,
        *,
        api: DagsterApi | None = None,
        build_id: str | None = None,
        mutation_lock: RLock | None = None,
    ):
        self.root = root.resolve()
        self.library = library
        self.build_id = build_id if build_id is not None else read_build()["build_id"]
        self.api = api
        self.runtime = DagsterRuntime(self.root, addons=library.addons)
        self.catalog = SnapshotCatalog(self.root, library)
        self.projection = RunProjection(self.root)
        self.lock = threading.RLock()
        self.journal = RunJournal(self.root, self.lock)
        self.condition = threading.Condition(self.lock)
        self.start_lock = threading.Lock()
        self.refresh_lock = threading.RLock()
        self.mutation_lock = mutation_lock or threading.RLock()
        self._preparing: RunPartition | None = None
        self.active_batch: BatchReservation | None = None
        self.outlook_limit = 1
        self.closed = False
        self.loaded_snapshot: str | None = None

    def start(self) -> DagsterApi:
        with self.start_lock:
            if self.closed:
                raise ValueError("This workspace is stopping; reopen the application")
            if self.api is None:
                self.api = self.runtime.start()
            return self.api

    def entries(self) -> list[dict]:
        return self.journal.entries()

    def write(self, entry: dict) -> None:
        self.journal.write(entry)

    def busy(self) -> bool:
        with self.lock:
            return self.active_batch is not None or self.has_active_runs()

    def has_active_runs(self) -> bool:
        with self.lock:
            return self._preparing is not None or any(
                occupies_slot(entry) for entry in self.entries()
            )

    def _has_capacity(
        self,
        partition: RunPartition,
        batch_id: str | None,
        pinned_shared: dict[str, str] | None = None,
    ) -> bool:
        # Snapshot activation and submission are serialized. Once submitted,
        # the launch journal owns the reservation through the final event page.
        owner = self.active_batch
        if self._preparing is not None or batch_id != (
            owner.batch_id if owner else None
        ):
            return False
        active = [entry for entry in self.entries() if occupies_slot(entry)]
        if not active:
            return True
        return (
            owner is not None
            and len(active) < owner.run_limit
            and all(
                entry.get("batch_id") == batch_id
                and (
                    not entry.get("shared_assets")
                    or (
                        entry.get("shared_consumer")
                        and entry["shared_versions"] == pinned_shared
                    )
                )
                and not partition.conflicts(entry)
                for entry in active
            )
        )

    def _check_batch_snapshot(self, snapshot_id: str, deliveries: dict) -> None:
        destinations = _delivery_paths(deliveries)
        for active in self.entries():
            if not occupies_slot(active):
                continue
            if (
                active.get("snapshot_id") != snapshot_id
                or self.loaded_snapshot != snapshot_id
            ):
                raise RunSlotBusy(
                    "Wait for active runs before switching report snapshots"
                )
            if destinations & _delivery_paths(active.get("delivery_plans", {})):
                raise ValueError("Another active variant owns this delivery path.")

    def preview_json(
        self,
        report_id: str,
        location: str,
        month: str,
        variant: str | None,
        settings: dict,
        source: dict,
    ) -> dict:
        """Use only a current, registered snapshot. Never fetch during preview."""
        from report_workbench.components.json_table import JsonTableStep
        from report_workbench.outputs.transactions import checksum

        with self.mutation_lock:
            if self.busy():
                raise RunSlotBusy("Wait for the active run before previewing JSON")
            report = self.library.read(report_id, location)
            config = report["configuration"]
            validate_run_period(month, config.get("period_type", "monthly"))
            step = JsonTableStep.model_validate(settings)
            parent = step.depends_on[0]
            if parent in shared_ids(config):
                variant = SHARED
            else:
                validate_run_variant(config.get("variants", []), variant)
            if (
                not parent.startswith("source:")
                or config.get("sources", {}).get(parent[7:]) != source
            ):
                raise ValueError("Save and run the selected JSON source first.")
            state = self.projection.read(
                {
                    "report_id": report_id,
                    "report_location": location,
                    "month": month,
                    "variant": variant,
                }
            )
            revisions = node_revisions(
                report,
                self.library.addons.digest,
                api_authenticator_digest=authenticator_digest()
                if source.get("api")
                else None,
            )
            if invalid_reason(state, {"node_revisions": revisions}, False)(parent):
                raise ValueError(
                    "Run the JSON source for this period and variant before previewing."
                )
            period = ReportPeriod.parse(month)
            scope = ReportWorkspace(
                self.root / "workspaces",
                report_id,
                datetime.combine(period.start, midnight.min),
                datetime.combine(period.end, midnight.min),
                period_type=period.period_type,
                report_location=location,
                variant=variant,
            )
            artifact = ArtifactStore(self.root).published_file(scope, parent, "sources")
            fingerprint = state["validated"][parent].get("fingerprint")
            if (
                artifact.type != "json"
                or not fingerprint
                or checksum(artifact.path) != fingerprint
            ):
                raise ValueError("Refresh the JSON source before previewing.")
            result = step.extract(artifact.path)
            return {
                "revision": fingerprint[:12],
                "input_rows": result.input_rows,
                "output_rows": result.frame.height,
                "cells": result.frame.height * result.frame.width,
                "repeated_bytes": result.repeated_bytes,
                "columns": result.frame.columns,
            }

    def preview_check(
        self,
        report_id: str,
        location: str,
        revision: str,
        month: str,
        asset_id: str,
        check_name: str,
        variant: str | None = None,
    ) -> dict:
        """Re-evaluate a saved query on verified inputs without persisting its rows."""
        import duckdb

        with self.mutation_lock:
            if self.busy():
                raise RunSlotBusy("Wait for the active run before previewing a check")
            report = self.library.read(report_id, location)
            if report["revision"] != revision:
                raise ReportConflict(
                    "Reload the changed report before previewing checks"
                )
            config = report["configuration"]
            validate_run_period(month, config.get("period_type", "monthly"))
            if asset_id in shared_ids(config):
                variant = SHARED
            else:
                validate_run_variant(config.get("variants", []), variant)
            rule = config.get("checks", {}).get(asset_id, {}).get(check_name)
            if not rule:
                raise ValueError("Choose an existing check on the selected asset")
            scope = {
                "report_id": report_id,
                "report_location": location,
                "month": month,
                "variant": variant,
            }
            state = self.projection.read({**scope, "configuration": config})
            revisions = node_revisions(
                report,
                self.library.addons.digest,
                api_authenticator_digest=authenticator_digest()
                if any(s.get("api") for s in config.get("sources", {}).values())
                else None,
            )
            checks = plan_checks(config, set(), (asset_id, check_name))
            inputs = check_inputs(
                state,
                {"configuration": config, "node_revisions": revisions},
                set(),
                checks,
            )
            period = ReportPeriod.parse(month)
            workspace = ReportWorkspace(
                self.root / "workspaces" / ("shared" if location == "shared" else ""),
                report_id,
                datetime.combine(period.start, midnight.min),
                datetime.combine(period.end, midnight.min),
                period_type=period.period_type,
                variant=variant,
            )
            tables = {
                config["steps"][key]["target_table"]: value
                for key, value in inputs.items()
            }
            try:
                return asdict(
                    evaluate(
                        workspace.database_path,
                        tables,
                        rule["sql"],
                        period.start,
                        period.end,
                        shared_tables={
                            config["steps"][key]["target_table"]
                            for key in inputs
                            if key in shared_ids(config)
                        },
                    )
                )
            except duckdb.Error as error:
                raise ValueError(f"Cannot preview check: {error}") from error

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
        launch_id: str | None = None,
        batch_id: str | None = None,
        pinned_snapshot: str | None = None,
        refresh_shared: bool = False,
        pinned_shared: dict[str, str] | None = None,
        refresh_mail: bool = False,
        variant: str | None = None,
    ) -> dict:
        if check_name is not None and (
            not asset_id or refresh_mail or asset_ids is not None
        ):
            raise ValueError("Choose one target asset for a check")

        request = LaunchRequest(
            partition=RunPartition(location, report_id, month, variant),
            launch_id=launch_id or uuid4().hex,
            batch_id=batch_id,
            asset_id=asset_id,
            asset_ids=asset_ids,
            check_name=check_name,
            pinned_shared=pinned_shared,
            pinned_snapshot=pinned_snapshot,
            refresh_shared=refresh_shared,
            refresh_mail=refresh_mail,
        )
        with self.mutation_lock:
            run = self.reserve(request, revision)
        try:
            return self.submit(run)
        finally:
            with self.condition:
                self._preparing = None
                self.condition.notify_all()

    def reserve(self, request: LaunchRequest, revision: str | None) -> ReservedRun:
        batch_id = request.batch_id
        outlook_limit = (
            self.active_batch.outlook_limit
            if batch_id and self.active_batch
            else self.outlook_limit
        )
        run = resolve_request(self.library, request, revision, outlook_limit)
        partition = run.request.partition
        report_id, location, month, variant = (
            partition.report_id,
            partition.location,
            partition.month,
            partition.variant,
        )
        asset_id, selection = request.asset_id, run.selection
        config = run.report["configuration"]
        with self.refresh_lock:
            # Restore missing projections on first admission. The scheduler
            # already polls occupied slots before filling the remaining ones.
            if self._preparing is None and (
                batch_id is None or not self.has_active_runs()
            ):
                self.runs()
            with self.lock:
                if self.closed:
                    raise ValueError(
                        "This workspace is stopping; reopen the application"
                    )
                if (asset_id is not None or selection is not None) and any(
                    entry["status"] in TERMINAL
                    and entry.get("dagster_run_id")
                    and entry["report_id"] == report_id
                    and entry["report_location"] == location
                    and entry["month"] == month
                    and entry.get("variant") == variant
                    and not entry.get("events_complete")
                    for entry in self.entries()
                ):
                    raise EngineUnavailable(
                        "Confirming previous run results. Wait for run activity to finish updating, then try again."
                    )
                if not self._has_capacity(partition, batch_id, request.pinned_shared):
                    raise RunSlotBusy(
                        "A report is already running or its submission is still being confirmed"
                    )

                if asset_id is not None and not (
                    config["steps"].get(asset_id, {}).get("type") == "excel_report"
                    and publication_settings(config, asset_id).mode == "partial"
                ):
                    self.projection.assert_reusable(
                        report_id,
                        location,
                        month,
                        config,
                        asset_id,
                        variant=variant,
                    )
                self._preparing = partition

        return run

    def submit(self, run: ReservedRun) -> dict:
        request = run.request
        part = request.partition
        deliveries = (
            {}
            if request.preparing_shared
            else delivery_destinations(
                run.report["configuration"],
                part.month,
                request.asset_id,
                variant=part.variant,
                asset_ids=request.asset_ids,
            )
        )
        prepared = prepare_snapshot(self.library, self.catalog, run)
        if request.batch_id:
            self._check_batch_snapshot(prepared.snapshot_id, deliveries)
        plan = plan_launch(self.library, self.projection, run, prepared, deliveries)
        if isinstance(plan, SharedCacheHit):
            return plan.response()
        entry = new_entry(
            plan,
            self.library.folder(part.report_id, part.location),
            self.build_id,
            self.runtime.generation_id,
        )
        if plan.full and plan.shared and not plan.keys:
            entry.update(
                status="SUCCESS",
                submission_state="accepted",
                events_complete=True,
                end_time=time.time(),
            )
            self.write(entry)
            return {**self.public(entry), "configuration": entry["configuration"]}

        self.write(entry)
        try:
            api = self.start()
            if self.loaded_snapshot != prepared.snapshot_id:
                self.loaded_snapshot = None
                self.loaded_snapshot = activate_snapshot(self.catalog, api, prepared)
            with self.lock:
                if self.closed:
                    raise ValueError(
                        "This workspace is stopping; reopen the application"
                    )
                # A durable pending entry is the boundary before the only mutation.
                entry["submission_state"] = "pending"
                self.write(entry)
        except (ValueError, RuntimeError, OSError, KeyError) as error:
            entry.update(
                status="FAILURE", submission_state="rejected", error=str(error)
            )
            self.write(entry)
            raise

        result = submit_once(
            api,
            prepared,
            entry["id"],
            part.month,
            plan.keys,
            variant=part.variant,
            checks=plan.checks,
        )
        with self.refresh_lock:
            self.journal.reload(entry)
            result.apply(entry)
            if entry["submission_state"] == "rejected":
                entry.update(status="FAILURE", error=str(result.error))
            self.write(entry)
        if result.error:
            raise result.error
        return {**self.public(entry), "configuration": entry["configuration"]}

    def verify_preparation(self, run: dict) -> None:
        """Reconcile the completed launch against physical outputs before pinning."""
        entry = self.journal.read(run["id"])
        if not entry.get("shared_preparation") or not entry.get("events_complete"):
            raise SharedInputsChanged("Shared preparation results are incomplete.")
        if any(
            check["blocking"] and check["status"] != "PASSED"
            for check in entry.get("checks", {}).values()
        ):
            raise SharedInputsChanged("A blocking shared check did not pass.")
        _, verified = shared_selection(
            self.root,
            entry,
            self.projection.read(entry),
            entry,
            refresh=False,
            prepare_only=True,
        )
        require_shared_versions(
            set(entry["shared_assets"]), verified, run["shared_versions"]
        )

    def public(self, entry: dict) -> dict:
        result = {
            key: value
            for key, value in entry.items()
            if key
            not in {
                "configuration",
                "delivery_plans",
                "node_revisions",
                "api_authenticator_digest",
                "check_inputs",
                "input_plans",
                "fingerprints",
                "validated",
                "step_issues",
                "summary_export",
            }
        }
        if entry.get("shared_assets"):
            result["shared_versions"] = {
                **entry.get("shared_versions", {}),
                **{
                    key: record["version"]
                    for key, record in entry.get("validated", {}).items()
                    if key in entry["shared_assets"]
                    and entry["nodes"].get(key) == "SUCCESS"
                },
            }
        result["issues"] = [
            {**issue, "asset_id": name}
            for name, issue in entry.get("step_issues", {}).items()
            if entry["nodes"].get(name) == "FAILURE"
        ]
        if entry.get("resolved_asset_ids"):
            result["selection_inputs"] = []
            for name, plan in entry["input_plans"].items():
                publication = entry.get("publications", {}).get(name, {})
                actual = publication.get("inputs", {})
                for parent, planned in plan.items():
                    if parent in entry["resolved_asset_ids"]:
                        continue
                    item = actual.get(parent, planned)
                    result["selection_inputs"].append(
                        {
                            "consumer": name,
                            "asset_id": parent,
                            "status": item["status"],
                            "reason": item.get("reason"),
                            "planned": parent not in actual
                            and entry["nodes"].get(name) != "SUCCESS",
                        }
                    )
        if entry.get("delivery_plans"):
            result["deliveries"] = DeliveryStore(self.root).statuses(
                entry["id"],
                entry["delivery_plans"],
                terminal=entry["status"] in TERMINAL,
            )
        if entry.get("cancel_error"):
            result["engine_warning"] = entry["cancel_error"]
        if entry.get("summary_export", {}).get("retry_after"):
            result["engine_warning"] = " ".join(
                filter(None, (result.get("engine_warning"), SUMMARY_WARNING))
            )
        result["asset_nodes"] = self.projection.nodes(entry) or entry.get("nodes", {})
        return result

    def cancel(self, launch_id: str) -> dict:
        if not re.fullmatch(r"[a-f0-9]{32}", launch_id):
            raise ValueError("Report run was not found in this sandbox")
        with self.refresh_lock:
            with self.lock:
                entry = next(
                    (item for item in self.entries() if item["id"] == launch_id), None
                )
                if entry is None:
                    raise ValueError("Report run was not found in this sandbox")
                if entry["status"] in TERMINAL:
                    return self.public(entry)
                entry["cancel_requested"] = True
                entry.pop("cancel_uncertain", None)
                entry.pop("cancel_error", None)
                self.write(entry)
            self.refresh(entry)
            return self.public(entry)

    def refresh(self, entry: dict) -> None:
        with self.refresh_lock:
            # Polls and cancel requests may have read an earlier journal. Reload
            # only after owning reconciliation so cursors and nodes never regress.
            self.journal.reload(entry)
            api = self.api
            if api is None:
                return
            native = recover_attempt(entry, api, self.runtime, self.journal)
            if native is None:
                return
            reconcile_status(entry, native, api, self.journal)
            refresh_events(entry, api, self.projection, self.journal)
            if entry.get("collecting_failure") and entry.get("events_complete"):
                finish_failed_graph(
                    entry,
                    api,
                    self.projection,
                    self.journal,
                    closed=self.closed,
                    loaded_snapshot=self.loaded_snapshot,
                    addons_digest=self.library.addons.digest,
                    generation_id=self.runtime.generation_id,
                )

    def runs(self) -> list[dict]:
        with self.refresh_lock:
            entries = self.entries()
            self.projection.restore_missing(entries)
            ArtifactStore(self.root).reconcile_all(entries)
            for entry in entries:
                if (
                    entry["status"] not in TERMINAL
                    or not entry.get("events_complete")
                    or (entry.get("dagster_run_id") and not entry.get("logs_complete"))
                ):
                    try:
                        self.refresh(entry)
                        entry.pop("engine_warning", None)
                    except (EngineUnavailable, EngineOperationError) as error:
                        entry["engine_warning"] = str(error)
            reconcile_summaries(self.root, entries, self.write)
            entries.sort(key=lambda entry: entry["created_at"], reverse=True)
            return [self.public(entry) for entry in entries[:30]]

    def run(self, launch_id: str, *, refresh: bool = True) -> dict | None:
        """Read a native launch directly, including those outside recent history."""
        if not re.fullmatch(r"[a-f0-9]{32}", launch_id):
            return None
        with self.refresh_lock:
            try:
                entry = self.journal.read(launch_id)
            except FileNotFoundError:
                return None
            if entry.get("backend") != "dagster-api":
                return None
            if refresh:
                try:
                    self.refresh(entry)
                except (EngineUnavailable, EngineOperationError) as error:
                    entry["engine_warning"] = str(error)
                if summary_ready(entry):
                    reconcile_summaries(
                        self.root, self.entries(), self.write, only=entry
                    )
            return self.public(entry)

    def close(self) -> None:
        with self.condition:
            self.closed = True
            while self._preparing is not None:
                self.condition.wait(timeout=1)
        try:
            deadline = time.monotonic() + 20
            for entry in self.entries():
                if (
                    entry["status"] not in TERMINAL
                    and self.api is not None
                    and entry.get("render_attempt", entry).get("dagster_run_id")
                ):
                    try:
                        active_id = entry.get("render_attempt", entry)["dagster_run_id"]
                        self.api.terminate(active_id)
                        while time.monotonic() < deadline:
                            native = self.api.get_run(active_id)
                            entry["status"] = STATUS.get(native.status, native.status)
                            entry["events_complete"] = False
                            if native.end_time is not None:
                                entry["end_time"] = native.end_time
                            self.projection.record(entry, [])
                            self.write(entry)
                            if entry["status"] in TERMINAL:
                                break
                            time.sleep(0.1)
                    except (EngineUnavailable, EngineOperationError):
                        pass
        finally:
            self.runtime.close()

    def wait(self, launch_id: str, timeout: float = 180) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            entry = next(
                (item for item in self.runs() if item["id"] == launch_id), None
            )
            if (
                entry is not None
                and entry["status"] in TERMINAL
                and (
                    not entry.get("dagster_run_id")
                    or (entry.get("events_complete") and entry.get("logs_complete"))
                )
            ):
                return entry
            time.sleep(0.2)
        raise TimeoutError("The report has not finished; its run history is preserved")
