"""Select checks without expanding the set of assets to materialize."""

from report_workbench.dagster_backend.freshness import invalid_reason
from report_workbench.dagster_backend.history import asset_parents
from report_workbench.dagster_backend.models import UpstreamRebuildRequired


def ancestors(config: dict, nodes: set[str]) -> set[str]:
    found = set()
    pending = list(nodes)
    while pending:
        for parent in asset_parents(config, pending.pop()):
            if parent not in found:
                found.add(parent)
                pending.append(parent)
    return found


def plan_checks(config: dict, selected: set[str], only: tuple[str, str] | None) -> dict:
    """Also gate downstream-only launches when the checked table is reused."""
    upstream = ancestors(config, selected)
    planned = {}
    for target, rules in config.get("checks", {}).items():
        for name, rule in rules.items():
            blocking = rule.get("on_failure") == "block"
            if only:
                if (target, name) != only:
                    continue
            elif target not in selected and not (blocking and target in upstream):
                continue
            planned[f"{target}:{name}"] = {
                "target": target,
                "name": name,
                "blocking": blocking,
                "status": "QUEUED",
            }
    return planned


def check_inputs(state: dict, context: dict, selected: set[str], checks: dict) -> dict:
    config = context["configuration"]
    required = set()
    for item in checks.values():
        target = item["target"]
        required.add(target)
        required.update(config["checks"][target][item["name"]].get("compare_with", []))
    reason = invalid_reason(state, context, False)
    fingerprints = {}
    stale = []
    for key in required - selected:
        record = state.get("validated", {}).get(key, {})
        if (
            reason(key)
            or not record.get("fingerprint")
            or record.get("table") != config["steps"][key]["target_table"]
            or ancestors(config, {key}) & selected
        ):
            stale.append(key)
        else:
            fingerprints[key] = record["fingerprint"]
    if stale:
        raise UpstreamRebuildRequired(sorted(stale))
    return fingerprints


def blocked_by_checks(entry: dict, name: str) -> bool:
    upstream = ancestors(entry["configuration"], {name})
    return any(
        check["blocking"]
        and check["target"] in upstream
        and check["status"] != "PASSED"
        for check in entry.get("checks", {}).values()
    )


def record_check(entry: dict, event: dict) -> bool:
    """Keep check steps out of the materialization and freshness projections."""
    for item in entry.get("checks", {}).values():
        step = f"{entry['report_id']}__{item['target']}_{item['name']}"
        if event.get("check") == f"{item['target']}:{item['name']}":
            item.update(
                status="PASSED" if event["passed"] else "FAILED", count=event["count"]
            )
            return True
        if event.get("step_key") == step:
            if item["status"] in {"QUEUED", "RUNNING"}:
                status = {
                    "STEP_START": "RUNNING",
                    "STEP_FAILURE": "ERROR",
                    "STEP_SKIPPED": "SKIPPED",
                }.get(event.get("event_type"))
                if status:
                    item["status"] = status
            return True
    return False
