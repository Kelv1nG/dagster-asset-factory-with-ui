"""Persist and advance one batch per workspace through the native run service."""

import json
import logging
import threading
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from report_workbench.dagster_backend.execution import (
    TERMINAL,
    BatchReservation,
    ExecutionService,
    RunSlotBusy,
    validate_run_period,
)
from report_workbench.dagster_backend.freshness import SharedInputsChanged
from report_workbench.domain.sharing import SHARED, shared_ids
from report_workbench.domain.variants import validate_run_variant, validate_variants
from report_workbench.execution.settings import ExecutionSettings
from report_workbench.ingestion.outlook.mailbox import outlook_waiting
from report_workbench.runtime.filesystem import atomic_text

logger = logging.getLogger(__name__)
ACTIVE_ITEMS = {"STARTING", "RUNNING"}


def _same_report(left: dict, right: dict) -> bool:
    return (left["report_id"], left["location"]) == (
        right["report_id"],
        right["location"],
    )


def _active(batch: dict) -> list[dict]:
    return [
        row
        for group in ("preparations", "items")
        for row in batch.get(group, ())
        if row["status"] in ACTIVE_ITEMS
    ]


def batch_progress(root: Path, batch: dict) -> dict:
    """Add live observations to a response without changing the scheduler journal."""
    occupied = len(_active(batch))
    current = next(
        (item for item in batch["items"] if item["status"] not in TERMINAL), None
    )
    limit = (current or batch["items"][0]).get("run_limit", 1)
    preparations = batch.get("preparations", [])
    preparing = current and any(
        _same_report(prep, current) and prep["status"] != "SUCCESS"
        for prep in preparations
    )

    def reason(row: dict) -> str | None:
        if row["status"] in ACTIVE_ITEMS:
            if (
                row.get("launch_id")
                and not row.get("cancel_requested")
                and outlook_waiting(root, row["launch_id"])
            ):
                return "outlook"
        elif row["status"] == "WAITING" and current:
            if batch["status"] == "PAUSED":
                return "paused"
            if not _same_report(row, current):
                return "earlier_report"
            if preparing and row.get("variant") != SHARED:
                return "preparation"
            if occupied >= limit:
                return "capacity"
        return None

    return {
        **batch,
        "run_slots": {"occupied": occupied, "limit": limit},
        **{
            group: [{**row, "wait_reason": reason(row)} for row in batch.get(group, ())]
            for group in ("preparations", "items")
        },
    }


class BatchConflict(ValueError):
    """A request conflicts with persisted batch state."""


class BatchRuns:
    def __init__(self, root: Path, execution: ExecutionService):
        self.directory = root / "state" / "run-batches"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.execution = execution
        self.lock = threading.RLock()
        self.settings_path = root / "state" / "execution-settings.json"
        self.settings_warning: str | None = None
        try:
            self.settings = ExecutionSettings.load(self.settings_path)
        except (OSError, ValueError):
            self.settings = ExecutionSettings(
                max_concurrent_runs=1, max_concurrent_outlook=1
            )
            self.settings_warning = "Could not read execution settings. Using limits of 1 until you save them again."
        self.execution.outlook_limit = self.settings.max_concurrent_outlook
        self.wake = threading.Event()
        self.stopped = threading.Event()
        self.watch_manual = False
        self.thread: threading.Thread | None = None
        # Reloading the workspace requires a fresh decision to run waiting items.
        for batch in self.recent():
            if batch["status"] != "COMPLETE":
                batch["status"] = "PAUSED"
                self._write(batch)

    def configure(self, settings: ExecutionSettings) -> ExecutionSettings:
        with self.lock:
            settings.save(self.settings_path)
            self.settings = settings
            self.execution.outlook_limit = settings.max_concurrent_outlook
            self.settings_warning = None
            return settings

    def recent(self) -> list[dict]:
        with self.lock:
            records = [
                json.loads(path.read_text(encoding="utf-8"))
                for path in self.directory.glob("*.json")
            ]
        records.sort(key=lambda record: record["created_at"], reverse=True)
        return records[:30]

    def get(self, batch_id: str) -> dict | None:
        try:
            name = str(UUID(batch_id))
        except ValueError:
            return None
        with self.lock:
            try:
                return json.loads(
                    (self.directory / f"{name}.json").read_text(encoding="utf-8")
                )
            except FileNotFoundError:
                return None

    def _write(self, batch: dict) -> None:
        # Reserve the workspace across gaps between child launches. A paused
        # batch still has journal reservations for any outstanding workers.
        with self.execution.lock:
            atomic_text(
                self.directory / f"{batch['id']}.json", json.dumps(batch, indent=2)
            )
            owner = self.execution.active_batch
            if batch["status"] in {"RUNNING", "QUEUED"} or _active(batch):
                # Older journals have no per-report limit and stay sequential.
                first = next(
                    row for row in batch["items"] if row["status"] not in TERMINAL
                )
                self.execution.active_batch = BatchReservation(
                    batch["id"],
                    first.get("run_limit", 1),
                    batch.get("execution_settings", {}).get(
                        "max_concurrent_outlook", 1
                    ),
                )
            elif owner and owner.batch_id == batch["id"]:
                self.execution.active_batch = None

    def _unfinished(self) -> dict | None:
        return next(
            (batch for batch in self.recent() if batch["status"] != "COMPLETE"), None
        )

    def create(self, request_id: UUID, month: str, reports: list[dict]) -> dict:
        batch_id = str(request_id)
        identities = [(report["report_id"], report["location"]) for report in reports]
        requests = [
            {
                "report_id": report_id,
                "location": location,
                "variants": report.get("variants"),
                **({"refresh_shared": True} if report.get("refresh_shared") else {}),
            }
            for (report_id, location), report in zip(identities, reports, strict=True)
        ]
        with self.lock:
            if self.stopped.is_set():
                raise BatchConflict(
                    "The workspace is stopping. Reopen the application."
                )
            existing = self.get(batch_id)
            if existing:
                old = existing.get("requests")
                if old is None:
                    old = [
                        {
                            "report_id": item["report_id"],
                            "location": item["location"],
                            "variants": None,
                        }
                        for item in existing["items"]
                    ]
                if existing["month"] != month or old != requests:
                    raise BatchConflict(
                        "This request ID already belongs to a different batch."
                    )
                return existing
            if len(identities) != len(set(identities)):
                raise ValueError("Remove duplicate reports before starting the batch.")
            if self._unfinished():
                raise BatchConflict(
                    "Finish the current report batch before starting another."
                )
            items = []
            preparations = []
            for (report_id, location), request in zip(
                identities, requests, strict=True
            ):
                try:
                    saved = self.execution.library.read(report_id, location)
                    config = saved["configuration"]
                    validate_run_period(month, config.get("period_type", "monthly"))
                    configured = validate_variants(config.get("variants", []))
                    selected = request["variants"]
                    if selected is not None:
                        if not selected:
                            raise ValueError("Select at least one variant")
                        variants = (
                            (None,)
                            if selected == [None]
                            else validate_variants(selected)
                        )
                        for variant in variants:
                            validate_run_variant(configured, variant)
                    else:
                        variants = configured or (None,)
                except (ValueError, OSError) as error:
                    raise ValueError(f"{report_id} ({location}): {error}") from error
                row = {
                    "report_id": report_id,
                    "location": location,
                    "revision": saved["revision"],
                    "status": "WAITING",
                    "launch_id": None,
                    "error": None,
                }
                if shared_ids(config):
                    preparations.append(
                        {
                            **row,
                            "variant": SHARED,
                            "snapshot_id": None,
                            "refresh_shared": bool(request.get("refresh_shared")),
                            "shared_versions": {},
                            "reused_shared": [],
                        }
                    )
                items.extend(
                    {
                        **row,
                        "run_limit": self.settings.max_concurrent_runs,
                        **({"variant": variant} if variant is not None else {}),
                    }
                    for variant in variants
                )
            batch = {
                "id": batch_id,
                "month": month,
                "created_at": datetime.now(UTC).isoformat(),
                "execution_settings": self.settings.model_dump(),
                "status": "QUEUED",
                "items": items,
                "preparations": preparations,
                "requests": requests,
                "error": None,
            }
            self._write(batch)
            self.start()
            return batch

    def resume(self, batch_id: str) -> dict | None:
        with self.lock:
            batch = self.get(batch_id)
            if batch and batch["status"] == "PAUSED" and not self.stopped.is_set():
                active = _active(batch)
                batch.update(status="RUNNING" if active else "QUEUED", error=None)
                self._write(batch)
                self.start()
            return batch

    def start(self, *, watch_manual: bool = False) -> None:
        with self.lock:
            self.watch_manual |= watch_manual
            if self.stopped.is_set():
                return
            if self.thread is None and (self.watch_manual or self._unfinished()):
                self.thread = threading.Thread(
                    target=self._work, name="report-batch", daemon=True
                )
                self.thread.start()
            self.wake.set()

    def close(self) -> None:
        with self.lock:
            self.stopped.set()
            self.wake.set()
            thread = self.thread
        if thread is not None:
            thread.join()

    def _work(self) -> None:
        while not self.stopped.is_set():
            batch = None
            watching = False
            try:
                with self.lock:
                    batch = self._unfinished()
                if batch:
                    self._advance(batch)
                # A manual full run may need a render-only follow-up. The server
                # must observe its terminal events even with no browser polling.
                if self.watch_manual and (
                    not batch or (batch["status"] == "PAUSED" and not _active(batch))
                ):
                    watching = self.execution.busy()
                    if watching:
                        self.execution.runs()
            except Exception:
                logger.exception("Could not advance the report batch")
                if batch:
                    self._pause(
                        batch["id"],
                        "Batch progress could not be confirmed. Review and resume the batch.",
                    )
            advancing = batch and (batch["status"] != "PAUSED" or _active(batch))
            self.wake.wait(timeout=0.25 if advancing else 1 if watching else None)
            self.wake.clear()

    def _pause(self, batch_id: str, error: str) -> None:
        with self.lock:
            batch = self.get(batch_id)
            if batch and batch["status"] != "COMPLETE" and batch["error"] != error:
                batch.update(status="PAUSED", error=error)
                self._write(batch)

    def _advance(self, batch: dict) -> None:
        # Reconcile every reservation even when new admissions are paused.
        for item in _active(batch):
            try:
                run = self.execution.run(item["launch_id"])
                if run is not None:
                    self._apply_run(batch["id"], item, run)
                elif item["status"] == "STARTING" and not item.get("snapshot_id"):
                    # A crash can precede the first durable launch receipt.
                    self._update_item(
                        batch["id"], item, status="WAITING", launch_id=None
                    )
                else:
                    raise RuntimeError("Missing journal for an accepted launch")
            except Exception:
                logger.exception("Could not reconcile launch %s", item["launch_id"])
                self._pause(
                    batch["id"],
                    "Could not confirm a run. Review the batch before resuming.",
                )

        current = self.get(batch["id"])
        if not current or current["status"] not in {"RUNNING", "QUEUED"}:
            return
        if not _active(current) and self.execution.has_active_runs():
            # A manual launch may still own the workspace when a batch is queued.
            self.execution.runs()
            if self.execution.has_active_runs():
                return
        while current and not self.stopped.is_set():
            if current["status"] not in {"RUNNING", "QUEUED"}:
                return
            active = _active(current)
            waiting = next(
                (row for row in current["items"] if row["status"] == "WAITING"), None
            )
            if waiting is None or len(active) >= waiting.get("run_limit", 1):
                return
            if active and self.execution.loaded_snapshot is None:
                # A fresh engine must let previous-session launches drain
                # before it can activate a code location.
                return
            if any(
                row.get("variant") == SHARED or not _same_report(row, waiting)
                for row in active
            ):
                return
            if not self._submit(current, waiting):
                return
            # Each reservation and launch result is durable before filling another slot.
            current = self.get(batch["id"])

    def _submit(self, batch: dict, waiting: dict) -> bool:
        """Return whether another variant can be admitted on this pass."""
        preparation = next(
            (
                row
                for row in batch.get("preparations", ())
                if _same_report(row, waiting)
            ),
            None,
        )
        pinned = {}
        if preparation:
            if preparation["status"] == "SUCCESS":
                pinned = {
                    "pinned_shared": preparation["shared_versions"],
                    "pinned_snapshot": preparation["snapshot_id"],
                }
            else:
                waiting = preparation
        elif waiting.get("variant") is not None:
            snapshot = next(
                (
                    row["snapshot_id"]
                    for row in batch["items"]
                    if _same_report(row, waiting) and row.get("snapshot_id")
                ),
                None,
            )
            if snapshot:
                pinned["pinned_snapshot"] = snapshot
        launch_id = uuid4().hex
        if not self._update_item(
            batch["id"], waiting, status="STARTING", launch_id=launch_id
        ):
            return False
        waiting = {**waiting, "status": "STARTING", "launch_id": launch_id}
        # Batches saved before dedicated preparation retain first-variant pins.
        if waiting.get("has_shared_assets"):
            first = next(
                item
                for item in batch["items"]
                if (item["report_id"], item["location"])
                == (waiting["report_id"], waiting["location"])
            )
            if first["variant"] != waiting["variant"]:
                pinned = {"pinned_shared": first.get("shared_versions", {})}
        try:
            run = self.execution.launch(
                waiting["report_id"],
                batch["month"],
                waiting["location"],
                waiting["revision"],
                launch_id=launch_id,
                batch_id=batch["id"],
                **pinned,
                **({"refresh_shared": True} if waiting.get("refresh_shared") else {}),
                **(
                    {"variant": waiting["variant"]}
                    if waiting.get("variant") is not None
                    else {}
                ),
            )
        except RunSlotBusy:
            self._update_item(batch["id"], waiting, status="WAITING", launch_id=None)
            return False
        except SharedInputsChanged as error:
            if preparation is None:
                self._update_item(
                    batch["id"],
                    waiting,
                    status="FAILURE",
                    launch_id=None,
                    error=str(error),
                )
            else:
                self._update_item(
                    batch["id"],
                    preparation,
                    status="FAILURE",
                    error=str(error),
                    blocked_launch=launch_id,
                )
        except (ValueError, RuntimeError, OSError, KeyError) as error:
            run = self.execution.run(launch_id, refresh=False)
            if run is not None:
                self._apply_run(batch["id"], waiting, run)
            else:
                self._update_item(
                    batch["id"],
                    waiting,
                    status="FAILURE",
                    launch_id=None,
                    error=str(error),
                )
        else:
            self._apply_run(batch["id"], waiting, run)
        return waiting.get("variant") != SHARED

    def _apply_run(self, batch_id: str, item: dict, run: dict) -> None:
        status = run["status"]
        preparation = item.get("variant") == SHARED
        if (
            run.get("dagster_run_id")
            and status in TERMINAL
            and not run.get("events_complete")
        ):
            status = "RUNNING"
        if status not in TERMINAL:
            status = "STARTING" if status == "QUEUED" else "RUNNING"
        error = run.get("error") or run.get("engine_warning")
        if preparation and status == "SUCCESS" and run.get("id"):
            try:
                self.execution.verify_preparation(run)
            except (ValueError, RuntimeError, OSError, KeyError) as exc:
                status, error = "FAILURE", str(exc)
        if preparation and status == "FAILURE" and run.get("issues"):
            issue = run["issues"][0]
            error = f"{issue['asset_id']}: {issue['message']}"
        if status in {"FAILURE", "INTERRUPTED"} and not error:
            error = (
                "The report run failed."
                if status == "FAILURE"
                else "The report run was interrupted."
            )
        details = {
            "snapshot_id": run.get("snapshot_id"),
            "cancel_requested": run.get("cancel_requested", False),
            "cancel_error": run.get("cancel_error"),
        }
        if preparation:
            details["launch_id"] = run.get("id")
        if run.get("shared_assets") and (not preparation or status == "SUCCESS"):
            details.update(
                {
                    "shared_versions": run.get("shared_versions", {}),
                    "reused_shared": run.get("reused_shared", []),
                }
            )
        self._update_item(batch_id, item, status=status, error=error, **details)

    def _update_item(
        self,
        batch_id: str,
        previous: dict,
        *,
        blocked_launch: str | None = None,
        **changes,
    ) -> bool:
        with self.lock:
            batch = self.get(batch_id)
            if batch is None:
                return False
            if (
                changes.get("status") == "STARTING"
                and previous["status"] == "WAITING"
                and (batch["status"] == "PAUSED" or self.stopped.is_set())
            ):
                return False
            preparation = previous.get("variant") == SHARED
            item = next(
                item
                for item in batch["preparations" if preparation else "items"]
                if _same_report(item, previous)
                and item.get("variant") == previous.get("variant")
            )
            if all(item.get(key) == value for key, value in changes.items()):
                return True
            item.update(changes)
            if preparation and item["status"] in TERMINAL - {"SUCCESS"}:
                # Record the cause once. Block unlaunched variants without
                # fabricating native runs or touching successful siblings.
                for row in batch["items"]:
                    if _same_report(row, item) and (
                        row["status"] == "WAITING"
                        or (blocked_launch and row["launch_id"] == blocked_launch)
                    ):
                        row.update(
                            status="FAILURE", blocked_by_shared=True, launch_id=None
                        )
            if all(item["status"] in TERMINAL for item in batch["items"]):
                batch.update(status="COMPLETE", error=None)
            elif batch["status"] != "PAUSED":
                batch["status"] = "RUNNING" if _active(batch) else "QUEUED"
            self._write(batch)
            return True
