"""Values and errors shared by the local Dagster integration."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from report_workbench.domain.report_graph import ResolvedSelection
from report_workbench.domain.sharing import SHARED

AssetKeyPath = tuple[str, ...]


class EngineUnavailable(RuntimeError):
    """The local engine could not give a reliable answer."""


class EngineOperationError(ValueError):
    """Dagster rejected an operation; retrying the same input will not help."""


class UpstreamRebuildRequired(EngineOperationError):
    def __init__(self, asset_ids: list[str]):
        self.asset_ids = asset_ids
        super().__init__(
            "Rerun these input assets successfully first: " + ", ".join(asset_ids)
        )


@dataclass(frozen=True)
class PreparedReport:
    snapshot_id: str
    snapshot_path: Path
    report_id: str
    location: str
    revision: str
    asset_keys: tuple[AssetKeyPath, ...]
    output_policy: dict | None = None
    addons_digest: str | None = None


@dataclass(frozen=True)
class NativeRun:
    run_id: str
    status: str
    tags: dict[str, str]
    start_time: float | None
    end_time: float | None
    created_time: float
    asset_keys: tuple[AssetKeyPath, ...]


@dataclass(frozen=True)
class EventPage:
    events: list[dict]
    cursor: str
    has_more: bool


@dataclass(frozen=True)
class LogPage:
    stdout: str
    stderr: str
    cursor: str | None


TERMINAL = {"SUCCESS", "FAILURE", "CANCELED", "INTERRUPTED"}
STATUS = {
    "STARTED": "RUNNING",
    "STARTING": "RUNNING",
    "NOT_STARTED": "QUEUED",
    "MANAGED": "QUEUED",
}


def occupies_slot(entry: dict) -> bool:
    """Native completion can precede the last event needed for safe reuse."""
    return entry["status"] not in TERMINAL or bool(
        entry.get("dagster_run_id") and not entry.get("events_complete")
    )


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

    def scope(self, config: dict) -> dict:
        return {
            "report_id": self.report_id,
            "report_location": self.location,
            "month": self.month,
            "variant": self.variant,
            "configuration": config,
        }

    def conflicts(self, entry: dict) -> bool:
        # Only distinct account databases of one report and period can overlap.
        return (
            self.location != entry["report_location"]
            or self.report_id != entry["report_id"]
            or self.month != entry["month"]
            or self.variant in (None, SHARED, entry.get("variant"))
            or entry.get("variant") in (None, SHARED)
        )


@dataclass(frozen=True)
class LaunchRequest:
    partition: RunPartition
    launch_id: str
    batch_id: str | None
    asset_id: str | None
    asset_ids: tuple[str, ...] | None
    check_name: str | None
    refresh_mail: bool
    refresh_shared: bool
    pinned_snapshot: str | None
    pinned_shared: dict[str, str] | None

    @property
    def preparing_shared(self) -> bool:
        return self.batch_id is not None and self.partition.variant == SHARED


@dataclass(frozen=True)
class ReservedRun:
    request: LaunchRequest
    report: dict
    available: dict[str, AssetKeyPath]
    selection: ResolvedSelection | None
    outlook_limit: int


@dataclass(frozen=True)
class LaunchPlan:
    reserved: ReservedRun
    prepared: PreparedReport
    keys: tuple[AssetKeyPath, ...]
    selection: ResolvedSelection | None
    revisions: dict[str, str]
    auth_digest: str | None
    input_plans: dict
    shared: set[str]
    versions: dict[str, str]
    checks: dict
    check_inputs: dict
    deliveries: dict
    addon_workbooks: list[str]

    @property
    def full(self) -> bool:
        return (
            self.reserved.selection is None and self.reserved.request.asset_id is None
        )


@dataclass(frozen=True)
class SharedCacheHit:
    snapshot_id: str
    versions: dict[str, str]

    def response(self) -> dict:
        return {
            "status": "SUCCESS",
            "events_complete": True,
            "snapshot_id": self.snapshot_id,
            "shared_versions": self.versions,
            "reused_shared": sorted(self.versions),
            "shared_assets": sorted(self.versions),
        }


@dataclass(frozen=True)
class SubmissionResult:
    state: Literal["accepted", "unknown", "rejected"]
    native_id: str | None = None
    error: EngineUnavailable | ValueError | None = None

    def apply(self, attempt: dict) -> None:
        # A concurrent poll can discover the native ID before launch returns.
        if not attempt.get("dagster_run_id"):
            attempt["submission_state"] = self.state
            if self.native_id:
                attempt["dagster_run_id"] = self.native_id
