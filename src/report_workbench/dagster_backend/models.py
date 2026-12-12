"""Values and errors shared by the local Dagster integration."""

from dataclasses import dataclass
from pathlib import Path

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
