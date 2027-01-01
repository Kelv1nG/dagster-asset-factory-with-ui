"""Version successful outputs and explain invalid inputs for both live and replayed history."""

import hashlib
import json


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, default=str).encode()
    ).hexdigest()


_FAILURES = {
    "FAILURE": "failed",
    "SKIPPED": "was skipped",
    "CANCELED": "was canceled",
    "INTERRUPTED": "was interrupted",
    "RUNNING": "has not completed",
}


def attempt_failure(state: dict, node: str) -> tuple[str, str] | None:
    # Older projections kept a separate invalid map without skipped steps.
    status = state["nodes"].get(node, state.get("invalid", {}).get(node))
    if status in _FAILURES:
        return (
            "skipped" if status == "SKIPPED" else "failed",
            f"{node} {_FAILURES[status]}",
        )
    return None


def materialization(
    entry: dict, name: str, parents: tuple[str, ...], validated: dict
) -> dict:
    """A replay must keep the original parent versions even if another run replaced them."""
    saved = entry.setdefault("validated", {})
    if name not in saved:
        inputs = {
            parent: validated.get(parent, {}).get("version") for parent in parents
        }
        revision = entry["node_revisions"][name]
        fingerprint = entry.get("fingerprints", {}).get(name)
        saved[name] = {
            "run_id": entry["id"],
            "revision": revision,
            "inputs": inputs,
            "fingerprint": fingerprint,
            "table": entry.get("table_schemas", {}).get(name, {}).get("table"),
            "version": digest([revision, inputs, fingerprint or entry["id"]]),
        }
    return saved[name]


def invalid_reason(state: dict, entry: dict, current_run: bool):
    """Check the entire provenance chain, including unselected ancestors."""
    records = state.get("validated", {})
    selected = entry.get("resolved_asset_ids")
    memo = {}

    def reason(node):
        if node in memo:
            return memo[node]
        record = records.get(node)
        cause = attempt_failure(state, node)
        if cause:
            result = cause
        elif not record or state["nodes"].get(node) not in {"SUCCESS", "NO_MATCH"}:
            result = ("missing", f"No validated output for {node}")
        elif (
            current_run
            and (selected is None or node in selected)
            and record["run_id"] != entry["id"]
        ):
            result = ("stale", f"{node} did not succeed in this run")
        elif record["revision"] != entry["node_revisions"].get(node):
            result = ("stale", f"Settings or SQL changed for {node}")
        else:
            result = None
            for parent, version in record["inputs"].items():
                cause = reason(parent)
                if cause or not version or records[parent]["version"] != version:
                    result = ("stale", cause[1] if cause else f"Input {parent} changed")
                    break
        memo[node] = result
        return result

    return reason
