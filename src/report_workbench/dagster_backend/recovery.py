"""Reconcile native identities and cancellation intent without submitting work."""

from report_workbench.dagster_backend.graphql import DagsterApi
from report_workbench.dagster_backend.journal import RunJournal
from report_workbench.dagster_backend.models import (
    STATUS,
    TERMINAL,
    EngineOperationError,
    EngineUnavailable,
    NativeRun,
)
from report_workbench.dagster_backend.runtime import DagsterRuntime
from report_workbench.reports.publication import publication_settings


def recover_attempt(
    entry: dict, api: DagsterApi, runtime: DagsterRuntime, journal: RunJournal
) -> NativeRun | None:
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
        and previous != runtime.generation_id
        and entry.get("submission_state") == "preparing"
        and "dagster_run_id" not in entry
    ):
        entry.update(
            status="FAILURE",
            submission_state="rejected",
            error="The application stopped while preparing this run. Run it again.",
        )
        journal.write(entry)
        return
    stopped = (
        previous
        and previous != runtime.generation_id
        and runtime.generation_stopped(previous)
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
            # Persist the only match before the next fallible status request.
            journal.write(entry)
        elif stopped:
            attempt.update(submission_state="rejected")
            entry.update(
                status="FAILURE",
                events_complete=True,
                logs_complete=True,
                error="The application stopped before submission completed. No native run was found.",
            )
            journal.write(entry)
            return
    if "dagster_run_id" not in attempt:
        if entry.get("cancel_requested"):
            entry["status"] = "CANCELING"
        journal.write(entry)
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

    return native


def _cancel(
    entry: dict, native: NativeRun, api: DagsterApi, journal: RunJournal
) -> None:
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
            journal.write(entry)
            if isinstance(error, EngineOperationError):
                completed = api.get_run(native.run_id)
                if completed.status in TERMINAL:
                    entry["status"] = STATUS.get(completed.status, completed.status)
    if entry["status"] not in TERMINAL:
        entry["status"] = "CANCELING"


def reconcile_status(
    entry: dict, native: NativeRun, api: DagsterApi, journal: RunJournal
) -> None:
    attempt = entry.get("render_attempt", entry)
    previous_status = entry["status"]
    entry["status"] = STATUS.get(native.status, native.status)
    if native.end_time is not None:
        entry["end_time"] = native.end_time
        started = entry.setdefault(
            "start_time", native.start_time or native.created_time
        )
        entry["duration"] = round(native.end_time - started, 1)
    if entry.get("cancel_requested") and entry["status"] not in TERMINAL:
        _cancel(entry, native, api, journal)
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
        and partial_reports(entry)
    ):
        entry["collecting_failure"] = True
        entry["status"] = "RUNNING"
    if entry["status"] in TERMINAL:
        entry.pop("cancel_error", None)
        if previous_status not in TERMINAL:
            entry["events_complete"] = False
            entry["logs_complete"] = False
    journal.write(entry)


def partial_reports(entry: dict) -> list[str]:
    config = entry["configuration"]
    selected = entry.get("resolved_asset_ids")
    return [
        name
        for name, step in config["steps"].items()
        if step["type"] == "excel_report"
        and (selected is None or name in selected)
        and publication_settings(config, name).mode == "partial"
    ]
