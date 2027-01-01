"""Journal native run submissions without retrying ambiguous network mutations."""

import json
import re
import threading
import time
from _thread import RLock
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from datetime import time as midnight
from pathlib import Path
from uuid import uuid4

from report_workbench.dagster_backend.checks import (
    blocked_by_checks,
    check_inputs,
    plan_checks,
    record_check,
)
from report_workbench.dagster_backend.freshness import (
    SharedInputsChanged,
    input_plan,
    invalid_reason,
    node_revisions,
    require_shared_versions,
    selection_plans,
    shared_selection,
)
from report_workbench.dagster_backend.graphql import DagsterApi
from report_workbench.dagster_backend.history import RunProjection
from report_workbench.dagster_backend.models import (
    EngineOperationError,
    EngineUnavailable,
    PreparedReport,
    UpstreamRebuildRequired,
)
from report_workbench.dagster_backend.monitoring import (
    SUMMARY_WARNING,
    reconcile_summaries,
    summary_ready,
)
from report_workbench.dagster_backend.runtime import DagsterRuntime
from report_workbench.dagster_backend.selection import (
    ResolvedSelection,
    resolve_selection,
)
from report_workbench.dagster_backend.snapshots import SnapshotCatalog
from report_workbench.domain.periods import PeriodType, ReportPeriod
from report_workbench.domain.report_graph import ReportGraph
from report_workbench.domain.sharing import SHARED, shared_ids, validate_sharing
from report_workbench.domain.variants import validate_run_variant
from report_workbench.execution.context import ReportWorkspace
from report_workbench.execution.issues import UNKNOWN_FAILURE
from report_workbench.execution.partitions import (
    PERIOD_PARTITIONS,
    native_partition_tags,
)
from report_workbench.execution.sql_checks import evaluate
from report_workbench.ingestion.http.authentication import authenticator_digest
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.delivery import DeliveryStore, delivery_destinations
from report_workbench.outputs.settings import validate_policy
from report_workbench.reports.library import ReportConflict, ReportLibrary
from report_workbench.reports.publication import blocked_inputs, publication_settings
from report_workbench.runtime.filesystem import write_runtime_state
from report_workbench.runtime.session import read_build

TERMINAL = {"SUCCESS", "FAILURE", "CANCELED", "INTERRUPTED"}
STATUS = {
    "STARTED": "RUNNING",
    "STARTING": "RUNNING",
    "NOT_STARTED": "QUEUED",
    "MANAGED": "QUEUED",
}


class RunSlotBusy(ValueError):
    """An active batch, partition or launch owns the required capacity."""


def _delivery_paths(plans: dict) -> set[Path]:
    return {
        Path(plan[key])
        for plan in plans.values()
        for key in ("path", "partial_path")
        if key in plan
    }


@dataclass(frozen=True)
class BatchReservation:
    batch_id: str
    run_limit: int
    outlook_limit: int = 1


@dataclass(frozen=True)
class RunPartition:
    location: str
    report_id: str
    month: str
    variant: str | None

    def conflicts(self, entry: dict) -> bool:
        # Only distinct account databases of one report and period can overlap.
        return (
            self.location != entry["report_location"]
            or self.report_id != entry["report_id"]
            or self.month != entry["month"]
            or self.variant in (None, SHARED, entry.get("variant"))
            or entry.get("variant") in (None, SHARED)
        )


def validate_run_period(key: str, period_type: PeriodType) -> None:
    period = ReportPeriod.parse(key)
    if period.period_type != period_type or not PERIOD_PARTITIONS[
        period_type
    ].has_partition_key(period.start.isoformat()):
        raise ValueError(f"Choose an available {period_type} report period")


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

    def busy(self) -> bool:
        with self.lock:
            return self.active_batch is not None or self.has_active_runs()

    def has_active_runs(self) -> bool:
        with self.lock:
            return self._preparing is not None or any(
                entry["status"] not in TERMINAL for entry in self.entries()
            )

    def _has_capacity(
        self,
        partition: RunPartition,
        batch_id: str | None,
        pinned_shared: dict[str, str] | None = None,
    ) -> bool:
        # Snapshot activation and submission are serialized. Once submitted,
        # the launch journal owns the reservation until the run is terminal.
        owner = self.active_batch
        if self._preparing is not None or batch_id != (
            owner.batch_id if owner else None
        ):
            return False
        active = [entry for entry in self.entries() if entry["status"] not in TERMINAL]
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
            if active["status"] in TERMINAL:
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
        with self.mutation_lock:
            report, config, available, selection, partition = self.reserve(
                report_id,
                month,
                location,
                revision,
                asset_id,
                batch_id=batch_id,
                pinned_shared=pinned_shared,
                asset_ids=asset_ids,
                variant=variant,
                refresh_mail=refresh_mail,
            )
        return self.submit(
            report_id,
            month,
            location,
            report,
            config,
            available,
            asset_id,
            launch_id,
            batch_id=batch_id,
            pinned_snapshot=pinned_snapshot,
            asset_ids=asset_ids,
            selection=selection,
            refresh_shared=refresh_shared,
            pinned_shared=pinned_shared,
            check_name=check_name,
            refresh_mail=refresh_mail,
            variant=partition.variant,
        )

    def reserve(
        self,
        report_id: str,
        month: str,
        location: str,
        revision: str | None,
        asset_id: str | None,
        *,
        batch_id: str | None = None,
        pinned_shared: dict[str, str] | None = None,
        variant: str | None = None,
        refresh_mail: bool = False,
        asset_ids: tuple[str, ...] | None = None,
    ) -> tuple[dict, dict, dict, ResolvedSelection | None, RunPartition]:
        report = self.library.read(report_id, location)
        if revision is not None and report["revision"] != revision:
            raise ReportConflict(
                "The report changed before the run started. Reload and try again."
            )
        config = report["configuration"]
        validate_run_period(month, config.get("period_type", "monthly"))
        validate_sharing(config, report.get("sql"))
        requested = set(asset_ids or ([asset_id] if asset_id else ()))
        if batch_id and variant == SHARED:
            if requested or not shared_ids(config):
                raise ValueError(
                    "Shared preparation requires a report with shared assets"
                )
        elif requested and requested <= shared_ids(config):
            variant = SHARED
        else:
            validate_run_variant(config.get("variants", []), variant)
        if (
            config.get("storage_path") is not None
            and config.get("output_storage") is None
        ):
            raise ValueError(
                "Use Report settings to replace the legacy storage_path before running in Workbench"
            )
        available = {name: (report_id, name) for name in config["steps"]}
        available.update(
            {
                "source:" + name: (report_id, "sources", name)
                for name in config.get("sources", {})
            }
        )
        if asset_id is not None and asset_id not in available:
            raise ValueError("Choose an existing asset to run")
        self.library.addons.assert_current()
        if refresh_mail and (
            not asset_id
            or not asset_id.startswith("source:")
            or not config.get("sources", {}).get(asset_id[7:], {}).get("outlook")
        ):
            raise ValueError("Select one Outlook Mail node to refresh")
        selection = None
        if asset_ids is not None:
            if asset_id is not None or refresh_mail:
                raise ValueError(
                    "Asset selection cannot include a separate single-asset action"
                )
            selection = resolve_selection(config, asset_ids)
            self.library.addons.assert_available(config, selection.asset_ids)
        else:
            self.library.addons.assert_available(config, asset_id)
        partition = RunPartition(location, report_id, month, variant)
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
                if not self._has_capacity(partition, batch_id, pinned_shared):
                    raise RunSlotBusy(
                        "A report is already running or its submission is still being confirmed"
                    )
                if asset_id is not None or selection is not None:
                    if any(
                        entry.get("dagster_run_id")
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
        return report, config, available, selection, partition

    def submit(
        self,
        report_id: str,
        month: str,
        location: str,
        report: dict,
        config: dict,
        available: dict,
        asset_id: str | None,
        launch_id: str | None = None,
        *,
        batch_id: str | None = None,
        pinned_snapshot: str | None = None,
        variant: str | None = None,
        refresh_mail: bool = False,
        selection: ResolvedSelection | None = None,
        refresh_shared: bool = False,
        pinned_shared: dict[str, str] | None = None,
        check_name: str | None = None,
        asset_ids: tuple[str, ...] | None = None,
    ) -> dict:
        entry = None
        try:
            preparing_shared = batch_id is not None and variant == SHARED
            deliveries = (
                {}
                if preparing_shared
                else delivery_destinations(
                    config, month, asset_id, variant=variant, asset_ids=asset_ids
                )
            )
            policy = validate_policy(
                self.library,
                self.library.settings,
                (month,),
                focus=(report_id, location),
                draft=config,
                variant=None if variant == SHARED else variant,
            )
            prepared = self.catalog.prepare(
                report_id, location, report["revision"], output_policy=policy
            )
            if pinned_snapshot is not None and pinned_snapshot != prepared.snapshot_id:
                raise SharedInputsChanged(
                    "The prepared report snapshot changed. Review and retry the affected variants together."
                )
            if batch_id:
                self._check_batch_snapshot(prepared.snapshot_id, deliveries)
            only = None
            if check_name is not None:
                if not asset_id or check_name not in config.get("checks", {}).get(
                    asset_id, {}
                ):
                    raise ValueError("Choose an existing check on the selected asset")
                only = (asset_id, check_name)
                keys = ()
            elif selection is not None:
                keys = tuple(available[name] for name in selection.asset_ids)
            elif asset_id is not None:
                keys = (available[asset_id],)
            else:
                keys = prepared.asset_keys
            auth_digest = (
                authenticator_digest()
                if any(s.get("api") for s in config.get("sources", {}).values())
                else None
            )
            revisions = node_revisions(
                report,
                prepared.addons_digest,
                prepared.snapshot_path,
                api_authenticator_digest=auth_digest,
            )
            plans = {}
            selected = config["steps"].get(asset_id, {})
            scope = {
                "report_id": report_id,
                "report_location": location,
                "month": month,
                "variant": variant,
            }
            scope["configuration"] = config
            context = {
                "configuration": config,
                "node_revisions": revisions,
                "output_policy": policy.as_dict(),
            }
            shared = shared_ids(config)
            reused = []
            full = selection is None and asset_id is None
            versions = {}
            if shared and full:
                state = self.projection.read(scope)
                selection, versions = shared_selection(
                    self.root,
                    scope,
                    state,
                    context,
                    refresh=refresh_shared,
                    prepare_only=preparing_shared,
                )
                reused = sorted(versions)
                if pinned_shared is not None:
                    require_shared_versions(shared, versions, pinned_shared)
                if preparing_shared and not selection.asset_ids:
                    # The batch record itself is the receipt for a cache hit.
                    require_shared_versions(shared, versions)
                    return {
                        "status": "SUCCESS",
                        "events_complete": True,
                        "snapshot_id": prepared.snapshot_id,
                        "shared_versions": versions,
                        "reused_shared": reused,
                        "shared_assets": sorted(shared),
                    }
                keys = tuple(available[name] for name in selection.asset_ids)
            if selection is not None:
                plans = selection_plans(self.projection.read(scope), context, selection)
            elif (
                not only
                and asset_id
                and (shared or selected.get("type") == "json_table")
            ):
                plans = selection_plans(
                    self.projection.read(scope),
                    context,
                    resolve_selection(config, (asset_id,)),
                )
            elif not only and asset_id and selected.get("depends_on"):
                plan = input_plan(
                    self.projection.read(scope),
                    context,
                    asset_id,
                    current_run=False,
                )
                if selected["type"] == "excel_report":
                    missing = blocked_inputs(
                        publication_settings(config, asset_id).mode, plan
                    )
                    if missing:
                        raise UpstreamRebuildRequired(missing)
                plans[asset_id] = plan
            entry = {
                "id": launch_id or uuid4().hex,
                **({"batch_id": batch_id} if batch_id else {}),
                "max_concurrent_outlook": (
                    self.active_batch.outlook_limit
                    if batch_id and self.active_batch
                    else self.outlook_limit
                ),
                "snapshot_id": prepared.snapshot_id,
                "node_revisions": revisions,
                "api_authenticator_digest": auth_digest,
                "input_plans": plans,
                "backend": "dagster-api",
                "build_id": self.build_id,
                "service_generation": self.runtime.generation_id,
                "report_id": report_id,
                "report_location": location,
                "report_source": str(self.library.folder(report_id, location)),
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
                "asset_id": asset_id,
                "refresh_mail": refresh_mail,
                "selection": [list(key) for key in keys],
                "status": "QUEUED",
                "submission_state": "preparing",
                "created_at": datetime.now(UTC).isoformat(),
                "configuration": config,
                "nodes": {},
                "logs": [],
                "console": "",
            }
            # A full run without checks can retire a previously generated summary.
            if shared:
                entry.update(
                    shared_assets=sorted(shared),
                    reused_shared=reused,
                    refresh_shared=refresh_shared,
                    shared_versions=versions,
                )
                if preparing_shared:
                    entry["shared_preparation"] = True
                elif pinned_shared is not None:
                    entry["shared_consumer"] = True
            if config.get("checks") or full:
                entry["summary_export"] = {"version": 1}
            if config.get("checks"):
                chosen = {
                    ("source:" if len(key) == 3 else "") + key[-1] for key in keys
                }
                checks = plan_checks(config, chosen, only)
                if checks:
                    entry["check_inputs"] = check_inputs(
                        self.projection.read(scope), context, chosen, checks
                    )
                    entry["checks"] = checks
                if only:
                    entry["check_name"] = check_name
            if selection is not None:
                entry.update(
                    selection_mode="full"
                    if full and not preparing_shared
                    else "selected",
                    requested_asset_ids=list(asset_ids or ()),
                    resolved_asset_ids=list(selection.asset_ids),
                )
            addon_workbooks = [
                name
                for name, step in config["steps"].items()
                if (addon := self.library.addons.get(step["type"]))
                and addon.descriptor.output == "processed_workbook"
            ]
            if addon_workbooks:
                entry["addon_workbooks"] = addon_workbooks
            if deliveries:
                entry["delivery_plans"] = deliveries
            if full and shared and not keys:
                entry.update(
                    status="SUCCESS",
                    submission_state="accepted",
                    events_complete=True,
                    end_time=time.time(),
                )
                self.write(entry)
                return {**self.public(entry), "configuration": config}
            self.write(entry)
            api = self.start()
            if self.loaded_snapshot != prepared.snapshot_id:
                # A failed reload can leave the code location empty.
                self.loaded_snapshot = None
                self.catalog.activate(prepared)
                api.reload_location(prepared.snapshot_id)
                self.loaded_snapshot = prepared.snapshot_id
            with self.lock:
                if self.closed:
                    raise ValueError(
                        "This workspace is stopping; reopen the application"
                    )
                entry["submission_state"] = "pending"
                self.write(entry)
            try:
                native_id = api.launch(
                    prepared,
                    entry["id"],
                    month,
                    keys,
                    **({"variant": variant} if variant is not None else {}),
                    **({"checks": entry["checks"]} if "checks" in entry else {}),
                )
            except EngineUnavailable:
                self.submission_result(entry)
                raise
            self.submission_result(entry, native_id)
            # Preserve the original launch-response field. History stays small
            # and omits configuration, as it did before native execution.
            return {**self.public(entry), "configuration": entry["configuration"]}
        except (ValueError, RuntimeError) as error:
            if entry is not None and entry["submission_state"] not in {
                "unknown",
                "accepted",
            }:
                entry.update(
                    status="FAILURE", submission_state="rejected", error=str(error)
                )
                self.write(entry)
            raise
        finally:
            with self.condition:
                self._preparing = None
                self.condition.notify_all()

    def verify_preparation(self, run: dict) -> None:
        """Reconcile the completed launch against physical outputs before pinning."""
        path = self.root / "runs" / (run["id"] + ".json")
        entry = json.loads(path.read_text(encoding="utf-8"))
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

    def submission_result(self, entry: dict, native_id: str | None = None) -> None:
        with self.refresh_lock:
            path = self.root / "runs" / (entry["id"] + ".json")
            entry.clear()
            entry.update(json.loads(path.read_text(encoding="utf-8")))
            if native_id is not None:
                entry.update(dagster_run_id=native_id, submission_state="accepted")
            elif not entry.get("dagster_run_id"):
                entry["submission_state"] = "unknown"
            self.write(entry)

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
            path = self.root / "runs" / (entry["id"] + ".json")
            entry.clear()
            entry.update(json.loads(path.read_text(encoding="utf-8")))
            self._refresh(entry)

    @staticmethod
    def _partial_reports(entry: dict) -> list[str]:
        config = entry["configuration"]
        selected = entry.get("resolved_asset_ids")
        return [
            name
            for name, step in config["steps"].items()
            if step["type"] == "excel_report"
            and (selected is None or name in selected)
            and publication_settings(config, name).mode == "partial"
        ]

    def _finish_failed_graph(self, entry: dict, api: DagsterApi) -> None:
        """Submit one render-only selection after all primary results have arrived."""
        entry.pop("collecting_failure", None)
        entry["status"] = "FAILURE"
        if (
            self.closed
            or entry.get("cancel_requested")
            or entry.get("interrupted_session")
        ):
            self.write(entry)
            return
        reports = [
            name
            for name in self._partial_reports(entry)
            if entry["nodes"].get(name) == "SKIPPED"
            and not blocked_by_checks(entry, name)
        ]
        if not reports:
            self.write(entry)
            return
        state = self.projection.read(entry)
        for name in reports:
            entry["input_plans"][name] = input_plan(
                state, entry, name, current_run=True
            )
        prepared = PreparedReport(
            entry["snapshot_id"],
            Path(entry["snapshot_path"]),
            entry["report_id"],
            entry["report_location"],
            entry["source_revision"],
            tuple(tuple(key) for key in entry["selection"]),
            entry["output_policy"],
            self.library.addons.digest,
        )
        # A fresh engine has no report job. Finish reconciling the old run
        # without launching new work against a different session's snapshot.
        if self.loaded_snapshot != prepared.snapshot_id:
            entry["error"] = (
                "The original report is no longer loaded. Run the report again "
                "to generate a partial workbook."
            )
            self.write(entry)
            return
        attempt = {
            "id": uuid4().hex,
            "reports": reports,
            "submission_state": "pending",
            "service_generation": self.runtime.generation_id,
        }
        entry.update(
            render_attempt=attempt,
            status="RUNNING",
            events_complete=False,
            logs_complete=False,
        )
        entry.pop("event_cursor", None)
        self.write(entry)
        try:
            attempt["dagster_run_id"] = api.launch(
                prepared,
                attempt["id"],
                entry["month"],
                tuple((entry["report_id"], name) for name in reports),
                variant=entry.get("variant"),
                parent_launch=entry["id"],
            )
            attempt["submission_state"] = "accepted"
        except EngineOperationError as error:
            attempt["submission_state"] = "rejected"
            entry.update(
                status="FAILURE",
                error=str(error),
                events_complete=True,
                logs_complete=True,
            )
        except EngineUnavailable:
            # Resolve an ambiguous reply by its unique tag, never by resubmitting.
            attempt["submission_state"] = "unknown"
            raise
        finally:
            self.write(entry)

    def _refresh(self, entry: dict) -> None:
        api = self.api
        if api is None:
            return
        attempt = entry.get("render_attempt", entry)
        previous = attempt.get("service_generation")
        if (
            entry.get("reused_shared")
            and not entry.get("selection")
            and not entry.get("checks")
        ):
            return
        if attempt.get("submission_state") == "rejected":
            return
        # The pending journal is durable before the first launch request. An
        # earlier session's preparing entry therefore never submitted a run,
        # including crashes before that session could start the native service.
        if (
            previous
            and previous != self.runtime.generation_id
            and entry.get("submission_state") == "preparing"
            and "dagster_run_id" not in entry
        ):
            entry.update(
                status="FAILURE",
                submission_state="rejected",
                error="The application stopped while preparing this run. Run it again.",
            )
            self.write(entry)
            return
        stopped = (
            previous
            and previous != self.runtime.generation_id
            and self.runtime.generation_stopped(previous)
        )
        if "dagster_run_id" not in attempt and attempt["submission_state"] in {
            "pending",
            "unknown",
        }:
            attempt["submission_state"] = "unknown"
            matches = api.find_launch(attempt["id"])
            if len(matches) > 1:
                raise EngineUnavailable(
                    "The engine returned multiple runs for one submission; another run cannot start"
                )
            if matches:
                attempt.update(
                    dagster_run_id=matches[0].run_id, submission_state="accepted"
                )
            elif stopped:
                attempt.update(submission_state="rejected")
                entry.update(
                    status="FAILURE",
                    events_complete=True,
                    logs_complete=True,
                    error="The application stopped before submission completed. No native run was found.",
                )
                self.write(entry)
                return
        if "dagster_run_id" not in attempt:
            if entry.get("cancel_requested"):
                entry["status"] = "CANCELING"
            self.write(entry)
            return
        native = api.get_run(attempt["dagster_run_id"])
        if (
            stopped
            and native.status not in TERMINAL
            and native.tags.get("workbench/service_generation") == previous
        ):
            api.recover_stopped_run(native.run_id)
            native = api.get_run(native.run_id)
            entry["interrupted_session"] = True
        previous_status = entry["status"]
        entry["status"] = STATUS.get(native.status, native.status)
        if native.end_time is not None:
            entry["end_time"] = native.end_time
            started = entry.setdefault(
                "start_time", native.start_time or native.created_time
            )
            entry["duration"] = round(native.end_time - started, 1)
        if entry.get("cancel_requested") and entry["status"] not in TERMINAL:
            if native.status == "CANCELING":
                entry["cancel_sent"] = True
                entry.pop("cancel_error", None)
            elif not entry.get("cancel_sent") and not entry.get("cancel_uncertain"):
                try:
                    api.terminate(native.run_id)
                    entry["cancel_sent"] = True
                    entry.pop("cancel_error", None)
                except (EngineOperationError, EngineUnavailable) as error:
                    entry["cancel_uncertain"] = True
                    entry["cancel_error"] = (
                        "Cancellation is not confirmed: "
                        + str(error)
                        + ". Status checks continue; you can retry cancel."
                    )
                    # Persist intent before another request that may also fail.
                    self.write(entry)
                    if isinstance(error, EngineOperationError):
                        completed = api.get_run(native.run_id)
                        if completed.status in TERMINAL:
                            entry["status"] = STATUS.get(
                                completed.status, completed.status
                            )
            if entry["status"] not in TERMINAL:
                entry["status"] = "CANCELING"
        if attempt is not entry and entry["status"] in TERMINAL:
            attempt["status"] = entry["status"]
            if entry["status"] == "SUCCESS":
                # The upstream failure remains part of this run.
                entry["status"] = "FAILURE"
        elif (
            entry["status"] == "FAILURE"
            and not entry.get("asset_id")
            and entry.get("snapshot_id")
            and previous_status not in TERMINAL
            and self._partial_reports(entry)
        ):
            entry["collecting_failure"] = True
            entry["status"] = "RUNNING"
        if entry["status"] in TERMINAL:
            entry.pop("cancel_error", None)
            if previous_status not in TERMINAL:
                entry["events_complete"] = False
                entry["logs_complete"] = False
        self.write(entry)
        self.refresh_events(entry, api)
        if entry.get("collecting_failure") and entry.get("events_complete"):
            self._finish_failed_graph(entry, api)

    def refresh_events(self, entry: dict, api: DagsterApi) -> None:
        cursor = entry.get("event_cursor")
        for _ in range(10):
            page = api.events(
                entry.get("render_attempt", entry)["dagster_run_id"], cursor
            )
            scoped_events = []
            for event in page.events:
                entry["logs"] = [*entry.get("logs", []), event][-100:]
                if record_check(entry, event):
                    continue
                key = event.get("step_key")
                if key:
                    name = key.removeprefix(entry["report_id"] + "__").replace(
                        "sources__", "source:", 1
                    )
                    if (
                        entry.get("resolved_asset_ids")
                        and name not in entry["resolved_asset_ids"]
                    ):
                        continue
                    scoped_events.append(event)
                    if event.get("output_version"):
                        entry.setdefault("fingerprints", {})[name] = event[
                            "output_version"
                        ]
                    if event.get("publication"):
                        entry.setdefault("publications", {})[name] = event[
                            "publication"
                        ]
                    if event.get("table_schema"):
                        entry.setdefault("table_schemas", {})[name] = event[
                            "table_schema"
                        ]
                    if event.get("oversized_json_cells"):
                        entry.setdefault("oversized_json_cells", {})[name] = event[
                            "oversized_json_cells"
                        ]
                    if (
                        event.get("mail_outcome")
                        and name.startswith("source:")
                        and entry["configuration"]
                        .get("sources", {})
                        .get(name.removeprefix("source:"), {})
                        .get("outlook")
                    ):
                        entry.setdefault("mail_outcomes", {})[name] = event[
                            "mail_outcome"
                        ]
                    status = {
                        "STEP_START": "RUNNING",
                        "STEP_SUCCESS": "SUCCESS",
                        "STEP_FAILURE": "FAILURE",
                        "STEP_SKIPPED": "SKIPPED",
                    }.get(event.get("event_type"))
                    if status:
                        entry["nodes"][name] = status
                        if status == "FAILURE":
                            # A worker can stop before our asset wrapper emits metadata.
                            issues = entry.setdefault("step_issues", {})
                            if issue := event.get("issue"):
                                issues[name] = issue
                            if (
                                name not in issues
                                or issues[name]["code"] == UNKNOWN_FAILURE.code
                            ):
                                issues[name] = {
                                    **asdict(UNKNOWN_FAILURE),
                                    "diagnostic_id": entry["id"],
                                }
                        else:
                            entry.get("step_issues", {}).pop(name, None)
                if event.get("log_key"):
                    keys = entry.setdefault("log_keys", [])
                    if list(event["log_key"]) not in keys:
                        keys.append(list(event["log_key"]))
            cursor = page.cursor
            entry["event_cursor"] = cursor
            self.projection.record(entry, scoped_events)
            ArtifactStore(self.root).reconcile(entry)
            entry["events_complete"] = not page.has_more
            if not page.has_more:
                break
        if (
            entry["status"] == "FAILURE" or entry.get("collecting_failure")
        ) and entry.get("events_complete"):
            skipped = []
            selected = {
                ("source:" if len(key) == 3 else "") + key[-1]
                for key in entry["selection"]
            }
            graph = ReportGraph.from_config(entry["configuration"])
            for name in graph.asset_ids:
                if name not in selected or name in entry["nodes"]:
                    continue
                if any(
                    entry["nodes"].get(parent) in {"FAILURE", "SKIPPED"}
                    for parent in graph.parents[name]
                ):
                    entry["nodes"][name] = "SKIPPED"
                    skipped.append(
                        {
                            "step_key": entry["report_id"]
                            + "__"
                            + name.replace("source:", "sources__", 1),
                            "event_type": "STEP_SKIPPED",
                            "time": entry.get("end_time") or 0,
                        }
                    )
            if skipped:
                self.projection.record(entry, skipped)
        if entry["status"] in TERMINAL and entry.get("events_complete"):
            for item in entry.get("checks", {}).values():
                if item["status"] in {"QUEUED", "RUNNING"}:
                    item["status"] = "SKIPPED"
        self.write(entry)
        logs_drained = True
        for key in entry.get("log_keys", []):
            token = "/".join(key)
            cursors = entry.setdefault("log_cursors", {})
            drained = False
            for _ in range(10):
                previous_cursor = cursors.get(token)
                page = api.logs(tuple(key), previous_cursor)
                entry["console"] = (
                    entry.get("console", "") + page.stdout + page.stderr
                )[-24000:]
                cursors[token] = page.cursor
                if (
                    not page.stdout
                    and not page.stderr
                    and page.cursor == previous_cursor
                ):
                    drained = True
                    break
            logs_drained = logs_drained and drained
        entry["logs_complete"] = (
            entry["status"] in TERMINAL
            and entry.get("events_complete", False)
            and logs_drained
        )
        self.write(entry)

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
        path = self.root / "runs" / f"{launch_id}.json"
        with self.refresh_lock:
            try:
                entry = json.loads(path.read_text(encoding="utf-8"))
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
