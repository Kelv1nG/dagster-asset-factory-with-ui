"""Reconcile analyst summaries after the last native event for a launch."""

import time
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from report_workbench.dagster_backend.checks import blocked_by_checks
from report_workbench.execution.run_summary import build_run_summary, run_scope
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.layout import OutputPolicy
from report_workbench.outputs.monitoring import write_summary

SUMMARY_WARNING = (
    "Could not update the asset check summary. Check the monitoring folder "
    "and permissions. Workbench will retry."
)


def _final(entry: dict) -> bool:
    if entry["status"] not in {
        "SUCCESS",
        "FAILURE",
        "CANCELED",
        "INTERRUPTED",
    } or entry.get("collecting_failure"):
        return False
    attempt = entry.get("render_attempt", entry)
    if attempt.get("submission_state") == "rejected":
        return True
    return attempt.get("submission_state") == "accepted" and bool(
        entry.get("events_complete")
    )


def summary_ready(entry: dict) -> bool:
    state = entry.get("summary_export", {})
    return (
        state.get("version") == 1
        and not state.get("complete")
        and _final(entry)
        and state.get("retry_after", 0) <= time.time()
    )


def _scope(entry: dict) -> tuple:
    policy = entry["output_policy"]
    return (
        entry["report_location"],
        entry["report_id"],
        entry["month"],
        entry.get("variant"),
        Path(policy["root"]),
        policy["template"],
    )


def _blocked(entry: dict) -> set[str]:
    # Never infer a failed gate just because cancellation skipped a check.
    if entry["status"] != "FAILURE" or entry.get("submission_state") == "rejected":
        return set()
    return {
        name
        for name, step in entry["configuration"]["steps"].items()
        if step["type"] == "excel_report" and blocked_by_checks(entry, name)
    }


def reconcile_summaries(
    root: Path,
    entries: list[dict],
    save: Callable[[dict], None],
    *,
    only: dict | None = None,
) -> None:
    """Call under the execution refresh lock. Older journals have no export intent."""
    pending = [e for e in ([only] if only is not None else entries) if summary_ready(e)]
    if not pending:
        return
    latest = {}
    for entry in entries:
        if "summary_export" in entry and _final(entry) and run_scope(entry) == "full":
            key = _scope(entry)
            latest[key] = max(
                latest.get(key, ("", "")), (entry["created_at"], entry["id"])
            )

    receipts = None
    for entry in pending:
        state = entry["summary_export"]
        try:
            is_latest = latest.get(_scope(entry)) == (entry["created_at"], entry["id"])
            configured = bool(entry["configuration"].get("checks"))
            if configured and receipts is None:
                grouped = defaultdict(list)
                for item in ArtifactStore(root).entries():
                    if item.get("stage") == "reports":
                        grouped[item["run_id"]].append(item)
                receipts = grouped
            if configured or is_latest:
                summary = build_run_summary(
                    entry,
                    receipts[entry["id"]] if receipts else [],
                    blocked=_blocked(entry),
                )
                write_summary(
                    root,
                    OutputPolicy.from_dict(entry["output_policy"]),
                    summary,
                    latest=is_latest,
                )
            state.update(complete=True)
            state.pop("retry_after", None)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            state["retry_after"] = time.time() + 30
        # Engine warnings are transient and should never be written into a journal.
        try:
            save({k: v for k, v in entry.items() if k != "engine_warning"})
        except OSError:
            # The durable journal still has pending intent. Replay is idempotent.
            state.pop("complete", None)
            state["retry_after"] = time.time() + 30
