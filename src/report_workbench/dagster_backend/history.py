"""Rebuildable monthly asset state from native run events, scoped to report location."""

import json
import threading
from datetime import datetime
from pathlib import Path

from report_workbench.dagster_backend.freshness import digest
from report_workbench.dagster_backend.models import UpstreamRebuildRequired
from report_workbench.domain.identifiers import identifier
from report_workbench.domain.variants import variant_segment
from report_workbench.runtime.filesystem import atomic_text

STEP_STATUS = {
    "STEP_START": "RUNNING",
    "STEP_SUCCESS": "SUCCESS",
    "STEP_FAILURE": "FAILURE",
    "STEP_SKIPPED": "SKIPPED",
}


def asset_parents(config: dict, asset_id: str) -> list[str]:
    if asset_id.startswith("source:"):
        settings = config.get("sources", {}).get(asset_id.removeprefix("source:"), {})
        attachment = settings.get("attachment")
        return ["source:" + attachment["mail"]] if attachment else []
    step = config["steps"][asset_id]
    parents = list(step.get("depends_on", []))
    if step["type"] == "excel_table" and step.get("source"):
        parents.append("source:" + step["source"])
    return parents


class RunProjection:
    def __init__(self, root: Path):
        self.root = root
        self.lock = threading.RLock()

    def path(self, entry: dict) -> Path:
        location = entry["report_location"]
        if location not in {"local", "shared"}:
            raise ValueError("Invalid report location")
        base = (
            self.root
            / "execution/projections"
            / location
            / identifier(entry["report_id"])
        )
        variant = entry.get("variant")
        if variant is not None:
            return base / entry["month"] / (variant_segment(variant) + ".json")
        return base / (entry["month"] + ".json")

    def read(self, entry: dict) -> dict:
        path = self.path(entry)
        return (
            json.loads(path.read_text(encoding="utf-8"))
            if path.exists()
            else {"nodes": {}, "times": {}, "runs": {}, "invalid": {}}
        )

    def nodes(self, entry: dict) -> dict[str, str]:
        with self.lock:
            return self.read(entry)["nodes"]

    def restore_missing(self, entries: list[dict]) -> None:
        with self.lock:
            missing = {
                self.path(entry) for entry in entries if not self.path(entry).exists()
            }
            for entry in sorted(entries, key=lambda item: item["created_at"]):
                if self.path(entry) not in missing:
                    continue
                if (
                    entry["status"]
                    not in {"SUCCESS", "FAILURE", "CANCELED", "INTERRUPTED"}
                    or entry.get("events_complete") is False
                ):
                    continue
                when = (
                    entry.get("end_time")
                    or datetime.fromisoformat(entry["created_at"]).timestamp()
                )
                events = []
                for name, status in entry.get("nodes", {}).items():
                    kind = (
                        "START"
                        if status in {"RUNNING", "CANCELED", "INTERRUPTED"}
                        else status
                    )
                    events.append(
                        {
                            "step_key": entry["report_id"]
                            + "__"
                            + name.replace("source:", "sources__", 1),
                            "event_type": "STEP_" + kind,
                            "time": when,
                        }
                    )
                self.record(entry, events)

    def record(self, entry: dict, events: list[dict]) -> None:
        with self.lock:
            state = self.read(entry)
            for event in events:
                if (
                    not event.get("step_key")
                    or event.get("event_type") not in STEP_STATUS
                ):
                    continue
                name = (
                    event["step_key"]
                    .removeprefix(entry["report_id"] + "__")
                    .replace("sources__", "source:", 1)
                )
                when = event["time"]
                if when < state["times"].get(name, -1):
                    continue
                status = STEP_STATUS[event["event_type"]]
                # A completed empty search is reusable by attachment fallbacks.
                state["nodes"][name] = (
                    "NO_MATCH"
                    if status == "SUCCESS"
                    and entry.get("mail_outcomes", {}).get(name) == "no_match"
                    else status
                )
                state["times"][name] = when
                state["runs"][name] = entry["id"]
                if status == "SUCCESS":
                    state["invalid"].pop(name, None)
                    if name in entry.get("node_revisions", {}):
                        validated = state.setdefault("validated", {})
                        saved = entry.setdefault("validated", {})
                        if name not in saved:
                            parents = asset_parents(entry["configuration"], name)
                            inputs = {
                                parent: validated.get(parent, {}).get("version")
                                for parent in parents
                            }
                            revision = entry["node_revisions"][name]
                            fingerprint = entry.get("fingerprints", {}).get(name)
                            saved[name] = {
                                "run_id": entry["id"],
                                "revision": revision,
                                "inputs": inputs,
                                "fingerprint": fingerprint,
                                "table": entry.get("table_schemas", {})
                                .get(name, {})
                                .get("table"),
                                "version": digest(
                                    [revision, inputs, fingerprint or entry["id"]]
                                ),
                            }
                        validated[name] = saved[name]
                    else:
                        state.get("validated", {}).pop(name, None)
                elif status in {"RUNNING", "FAILURE"}:
                    state["invalid"][name] = status
            if entry["status"] in {"CANCELED", "INTERRUPTED"}:
                for name, status in entry["nodes"].items():
                    if status in {"RUNNING", "FAILURE", "CANCELED", "INTERRUPTED"}:
                        entry["nodes"][name] = entry["status"]
                        if state["runs"].get(name) in {None, entry["id"]}:
                            state["nodes"][name] = entry["status"]
                            state["invalid"][name] = entry["status"]
                            state["runs"][name] = entry["id"]
                            # Keep the last asset-event time: a later page may
                            # still contain its success before the run canceled.
                            state["times"][name] = state["times"].get(
                                name, entry.get("end_time") or 0
                            )
            path = self.path(entry)
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_text(path, json.dumps(state))

    def assert_reusable(
        self,
        report_id: str,
        location: str,
        month: str,
        config: dict,
        asset_id: str,
        *,
        variant: str | None = None,
    ) -> None:
        entry = {
            "report_id": report_id,
            "report_location": location,
            "month": month,
            "variant": variant,
        }
        ancestors: set[str] = set()

        def visit(name):
            for parent in asset_parents(config, name):
                if parent not in ancestors:
                    ancestors.add(parent)
                    visit(parent)

        visit(asset_id)
        with self.lock:
            invalid = self.read(entry)["invalid"]
            affected = sorted(name for name in ancestors if name in invalid)
        if affected:
            raise UpstreamRebuildRequired(affected)
