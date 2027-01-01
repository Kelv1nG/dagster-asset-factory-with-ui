"""Activate the reserved snapshot and classify a single native mutation."""

from report_workbench.dagster_backend.graphql import DagsterApi
from report_workbench.dagster_backend.models import (
    AssetKeyPath,
    EngineUnavailable,
    PreparedReport,
    SubmissionResult,
)
from report_workbench.dagster_backend.snapshots import SnapshotCatalog


def activate_snapshot(
    catalog: SnapshotCatalog, api: DagsterApi, prepared: PreparedReport
) -> str:
    catalog.activate(prepared)
    api.reload_location(prepared.snapshot_id)
    return prepared.snapshot_id


def submit_once(
    api: DagsterApi,
    prepared: PreparedReport,
    launch_id: str,
    month: str,
    keys: tuple[AssetKeyPath, ...],
    *,
    variant: str | None = None,
    checks: dict | None = None,
    parent_launch: str | None = None,
) -> SubmissionResult:
    """Local validation and explicit engine rejections both end an attempt."""
    try:
        native_id = api.launch(
            prepared,
            launch_id,
            month,
            keys,
            **({"variant": variant} if variant is not None or parent_launch else {}),
            **({"checks": checks} if checks else {}),
            **({"parent_launch": parent_launch} if parent_launch else {}),
        )
    except ValueError as error:
        # Includes EngineOperationError. DagsterApi.execute translates response
        # decoding failures to EngineUnavailable before returning to this layer.
        return SubmissionResult("rejected", error=error)
    except EngineUnavailable as error:
        return SubmissionResult("unknown", error=error)
    except (OSError, KeyError, TypeError) as error:
        return SubmissionResult(
            "unknown", error=EngineUnavailable(f"Cannot confirm submission: {error}")
        )
    if not isinstance(native_id, str) or not native_id:
        return SubmissionResult(
            "unknown", error=EngineUnavailable("Missing native run ID")
        )
    return SubmissionResult("accepted", native_id=native_id)
