"""Drain native event and log pages into journals, receipts and projections."""

from dataclasses import asdict

from report_workbench.dagster_backend.checks import record_check
from report_workbench.dagster_backend.graphql import DagsterApi
from report_workbench.dagster_backend.history import STEP_STATUS, RunProjection
from report_workbench.dagster_backend.journal import RunJournal
from report_workbench.dagster_backend.models import TERMINAL
from report_workbench.domain.report_graph import ReportGraph
from report_workbench.execution.issues import UNKNOWN_FAILURE
from report_workbench.outputs.artifacts import ArtifactStore


def _apply_events(entry: dict, events: list[dict]) -> list[dict]:
    scoped_events = []
    for event in events:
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
                entry.setdefault("fingerprints", {})[name] = event["output_version"]
            if event.get("publication"):
                entry.setdefault("publications", {})[name] = event["publication"]
            if event.get("table_schema"):
                entry.setdefault("table_schemas", {})[name] = event["table_schema"]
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
                entry.setdefault("mail_outcomes", {})[name] = event["mail_outcome"]
            status = STEP_STATUS.get(event.get("event_type"))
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

    return scoped_events


def _complete_steps(entry: dict, projection: RunProjection) -> None:
    if (entry["status"] == "FAILURE" or entry.get("collecting_failure")) and entry.get(
        "events_complete"
    ):
        skipped = []
        selected = {
            ("source:" if len(key) == 3 else "") + key[-1] for key in entry["selection"]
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
            projection.record(entry, skipped)
    if entry["status"] in TERMINAL and entry.get("events_complete"):
        for item in entry.get("checks", {}).values():
            if item["status"] in {"QUEUED", "RUNNING"}:
                item["status"] = "SKIPPED"


def _drain_logs(entry: dict, api: DagsterApi) -> None:
    logs_drained = True
    for key in entry.get("log_keys", []):
        token = "/".join(key)
        cursors = entry.setdefault("log_cursors", {})
        drained = False
        for _ in range(10):
            previous_cursor = cursors.get(token)
            page = api.logs(tuple(key), previous_cursor)
            entry["console"] = (entry.get("console", "") + page.stdout + page.stderr)[
                -24000:
            ]
            cursors[token] = page.cursor
            if not page.stdout and not page.stderr and page.cursor == previous_cursor:
                drained = True
                break
        logs_drained = logs_drained and drained
    entry["logs_complete"] = (
        entry["status"] in TERMINAL
        and entry.get("events_complete", False)
        and logs_drained
    )


def refresh_events(
    entry: dict, api: DagsterApi, projection: RunProjection, journal: RunJournal
) -> None:
    cursor = entry.get("event_cursor")
    for _ in range(10):
        page = api.events(entry.get("render_attempt", entry)["dagster_run_id"], cursor)

        scoped_events = _apply_events(entry, page.events)
        cursor = page.cursor
        entry["event_cursor"] = cursor
        projection.record(entry, scoped_events)
        ArtifactStore(projection.root).reconcile(entry)
        entry["events_complete"] = not page.has_more
        if not page.has_more:
            break

    _complete_steps(entry, projection)
    journal.write(entry)
    _drain_logs(entry, api)
    journal.write(entry)
