"""Select checks without expanding the set of assets to materialize."""

from report_workbench.dagster_backend.freshness import invalid_reason
from report_workbench.dagster_backend.models import UpstreamRebuildRequired
from report_workbench.domain.report_graph import ReportGraph
from report_workbench.execution.sql_checks import inferred_check_inputs


def plan_checks(config: dict, selected: set[str], only: tuple[str, str] | None) -> dict:
    """Also gate downstream-only launches when the checked table is reused."""
    upstream = ReportGraph.from_config(config).ancestors(selected)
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
    """Mark unavailable warning checks skipped and pin reused inputs for the rest."""
    config = context["configuration"]
    graph = ReportGraph.from_config(config)
    inferred = inferred_check_inputs(config)
    reason = invalid_reason(state, context, False)

    def reusable(key: str) -> bool:
        record = state.get("validated", {}).get(key, {})
        return not (
            reason(key)
            or not record.get("fingerprint")
            or record.get("table") != config["steps"][key]["target_table"]
            or graph.ancestors({key}) & selected
        )

    required = set()
    unavailable = set()
    for key, item in checks.items():
        target = item["target"]
        external = {target, *inferred[key]} - selected
        missing = {name for name in external if not reusable(name)}
        # Preview and Run check select no assets and must evaluate the requested rule.
        if missing and target in selected and not item["blocking"]:
            item.update(status="SKIPPED", missing_inputs=sorted(missing))
            continue
        unavailable.update(missing)
        required.update(external)
    if unavailable:
        raise UpstreamRebuildRequired(sorted(unavailable))
    return {key: state["validated"][key]["fingerprint"] for key in required}


def blocked_by_checks(entry: dict, name: str) -> bool:
    if not entry.get("checks"):
        return False
    upstream = ReportGraph.from_config(entry["configuration"]).ancestors({name})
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
