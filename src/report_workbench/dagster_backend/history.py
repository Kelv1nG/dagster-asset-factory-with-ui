"""Rebuildable monthly asset state from native run events, scoped to report location."""

import json
import threading
from datetime import datetime
from pathlib import Path

from report_workbench.dagster_backend.freshness import digest, invalid_reason
from report_workbench.dagster_backend.models import UpstreamRebuildRequired
from report_workbench.domain.identifiers import identifier
from report_workbench.domain.report_graph import ReportGraph
from report_workbench.domain.sharing import SHARED, shared_ids
from report_workbench.domain.variants import variant_segment
from report_workbench.runtime.filesystem import atomic_text

STEP_STATUS = {
    "STEP_START": "RUNNING",
    "STEP_SUCCESS": "SUCCESS",
    "STEP_FAILURE": "FAILURE",
    "STEP_SKIPPED": "SKIPPED",
}


def asset_parents(config: dict, asset_id: str) -> list[str]:
    """Compatibility adapter for callers that need a single asset's direct inputs."""
    return list(ReportGraph.from_config(config).parents[asset_id])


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
        with self.lock:
            state = self._read(entry)
            shared = shared_ids(entry.get("configuration", {}))
            if shared and entry.get("variant") != SHARED:
                common = self._read({**entry, "variant": SHARED})
                for key in state.keys() | common.keys():
                    values = state.setdefault(key, {})
                    for name in shared:
                        values.pop(name, None)
                        if name in common.get(key, {}):
                            values[name] = common[key][name]
            return state

    def _read(self, entry: dict) -> dict:
        path = self.path(entry)
        return (
            json.loads(path.read_text(encoding="utf-8"))
            if path.exists()
            else {"nodes": {}, "times": {}, "runs": {}, "invalid": {}}
        )

    def nodes(self, entry: dict) -> dict[str, str]:
        with self.lock:
            state = self.read(entry)
            nodes = state["nodes"]
            if entry.get("shared_assets") and entry.get("node_revisions"):
                reason = invalid_reason(state, entry, False)
                for key, status in nodes.items():
                    if (
                        status == "SUCCESS"
                        and key in state.get("validated", {})
                        and reason(key)
                    ):
                        nodes[key] = "STALE"
            return nodes

    def restore_missing(self, entries: list[dict]) -> None:
        with self.lock:
            missing = {
                self.path(entry)
                for entry in entries
                if not self.path(entry).exists()
                or (
                    shared_ids(entry.get("configuration", {}))
                    and not self.path({**entry, "variant": SHARED}).exists()
                )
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
            graph = None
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
                            if graph is None:
                                graph = ReportGraph.from_config(entry["configuration"])
                            inputs = {
                                parent: validated.get(parent, {}).get("version")
                                for parent in graph.parents[name]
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
            shared = shared_ids(entry.get("configuration", {}))
            for common in [True, False] if shared else [False]:
                if common and entry.get("shared_consumer"):
                    continue
                if shared and not common and entry.get("variant") == SHARED:
                    continue
                path = self.path({**entry, "variant": SHARED} if common else entry)
                path.parent.mkdir(parents=True, exist_ok=True)
                subset = {
                    key: {k: v for k, v in items.items() if (k in shared) == common}
                    for key, items in state.items()
                }
                atomic_text(path, json.dumps(subset))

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
            "configuration": config,
        }
        ancestors = ReportGraph.from_config(config).ancestors({asset_id})
        with self.lock:
            invalid = self.read(entry)["invalid"]
            affected = sorted(name for name in ancestors if name in invalid)
        if affected:
            raise UpstreamRebuildRequired(affected)
