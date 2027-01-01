"""Run one partial workbook attempt after the primary events are complete."""

from pathlib import Path
from uuid import uuid4

from report_workbench.dagster_backend.checks import blocked_by_checks
from report_workbench.dagster_backend.freshness import input_plan
from report_workbench.dagster_backend.graphql import DagsterApi
from report_workbench.dagster_backend.history import RunProjection
from report_workbench.dagster_backend.journal import RunJournal
from report_workbench.dagster_backend.models import PreparedReport
from report_workbench.dagster_backend.recovery import partial_reports
from report_workbench.dagster_backend.submission import submit_once


def finish_failed_graph(
    entry: dict,
    api: DagsterApi,
    projection: RunProjection,
    journal: RunJournal,
    *,
    closed: bool,
    loaded_snapshot: str | None,
    addons_digest: str | None,
    generation_id: str,
) -> None:
    """Submit one render-only selection after all primary results have arrived."""
    entry.pop("collecting_failure", None)
    entry["status"] = "FAILURE"
    if closed or entry.get("cancel_requested") or entry.get("interrupted_session"):
        journal.write(entry)
        return
    reports = [
        name
        for name in partial_reports(entry)
        if entry["nodes"].get(name) == "SKIPPED" and not blocked_by_checks(entry, name)
    ]
    if not reports:
        journal.write(entry)
        return
    state = projection.read(entry)
    for name in reports:
        entry["input_plans"][name] = input_plan(state, entry, name, current_run=True)
    prepared = PreparedReport(
        entry["snapshot_id"],
        Path(entry["snapshot_path"]),
        entry["report_id"],
        entry["report_location"],
        entry["source_revision"],
        tuple(tuple(key) for key in entry["selection"]),
        entry["output_policy"],
        addons_digest,
    )
    # A fresh engine has no report job. Finish reconciling the old run
    # without launching new work against a different session's snapshot.
    if loaded_snapshot != prepared.snapshot_id:
        entry["error"] = (
            "The original report is no longer loaded. Run the report again "
            "to generate a partial workbook."
        )
        journal.write(entry)
        return
    attempt = {
        "id": uuid4().hex,
        "reports": reports,
        "submission_state": "pending",
        "service_generation": generation_id,
    }
    entry.update(
        render_attempt=attempt,
        status="RUNNING",
        events_complete=False,
        logs_complete=False,
    )
    entry.pop("event_cursor", None)
    journal.write(entry)

    result = submit_once(
        api,
        prepared,
        attempt["id"],
        entry["month"],
        tuple((entry["report_id"], name) for name in reports),
        variant=entry.get("variant"),
        parent_launch=entry["id"],
    )
    result.apply(attempt)
    if result.state == "rejected":
        entry.update(
            status="FAILURE",
            error=str(result.error),
            events_complete=True,
            logs_complete=True,
        )
    journal.write(entry)
    if result.state == "unknown" and result.error:
        raise result.error
