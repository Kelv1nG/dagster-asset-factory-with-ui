"""Version validated materializations independently of the last attempted run."""

import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from report_workbench.dagster_backend.selection import ResolvedSelection

from report_workbench.dagster_backend.models import UpstreamRebuildRequired
from report_workbench.outputs.transactions import checksum
from report_workbench.reports.configuration import read_configuration
from report_workbench.reports.publication import available, publication_settings
from report_workbench.reports.transactions import bundle_files
from report_workbench.runtime.filesystem import reference_path


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, default=str).encode()
    ).hexdigest()


def node_revisions(
    report: dict,
    addons: str | None,
    snapshot: Path | None = None,
    *,
    api_authenticator_digest: str | None = None,
) -> dict[str, str]:
    """Layout, delivery and unrelated edits need not invalidate available tables."""
    config = report["configuration"]
    folder = Path(report["path"])
    # Use the same immutable model sources as the worker, including projects
    # outside the report folder that cannot be opened by the SQL editor.
    # The snapshot lives in a generated directory, independent of its report ID.
    files = (
        read_configuration(snapshot, report_id=config["report_id"])
        if snapshot is not None
        else config
    )
    projects = defaultdict(dict)
    for name, step in files["steps"].items():
        if step["type"] == "dbt_table":
            project = reference_path(snapshot or folder, step.get("project_dir", "dbt"))
            projects[project][name] = step["dbt_model"]
    models = {}
    for project, names in projects.items():
        if not project.is_dir():
            continue
        shared = {}
        own = defaultdict(dict)
        for path in bundle_files(project):
            relative = path.relative_to(project)
            if path.suffix.lower() not in {".yml", ".yaml", ".sql", ".py", ".csv"}:
                continue
            if (
                relative.parts[0] == "models"
                and path.suffix == ".sql"
                and path.stem in names.values()
            ):
                own[path.stem][str(relative)] = checksum(path)
            else:
                shared[str(relative)] = checksum(path)
        common = digest(shared)
        for name, model in names.items():
            models[name] = [common, own[model]]
    revisions = {}
    for name, settings in config.get("sources", {}).items():
        extra = None
        if settings.get("api"):
            extra = api_authenticator_digest
        elif settings.get("addon"):
            extra = addons
        revisions["source:" + name] = digest([str(folder), settings, extra])
    for name, step in config["steps"].items():
        extra = None
        if step["type"] == "dbt_table":
            extra = [report["sql"].get(name), models.get(name)]
        elif step["type"] == "json_table":
            # Sorted JSON alone loses the requested column order.
            extra = list(step.get("fields") or {})
        elif step["type"] not in {"excel_report", "excel_table", "email_table"}:
            extra = addons
        revisions[name] = digest([str(folder), step, extra])
    return revisions


def invalid_reason(state: dict, entry: dict, current_run: bool):
    """Check the entire provenance chain, including unselected ancestors."""
    records = state.get("validated", {})
    selected = entry.get("resolved_asset_ids")
    memo = {}

    def reason(node):
        if node in memo:
            return memo[node]
        record = records.get(node)
        status = state["nodes"].get(node)
        if status in {"FAILURE", "SKIPPED", "CANCELED", "INTERRUPTED", "RUNNING"}:
            result = (
                "skipped" if status == "SKIPPED" else "failed",
                f"{node} "
                + {
                    "FAILURE": "failed",
                    "SKIPPED": "was skipped",
                    "CANCELED": "was canceled",
                    "INTERRUPTED": "was interrupted",
                    "RUNNING": "has not completed",
                }[status],
            )
        elif not record or status not in {"SUCCESS", "NO_MATCH"}:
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


def input_plan(state: dict, entry: dict, name: str, *, current_run: bool) -> dict:
    """Separate existing tables from those Dagster will produce in this run."""
    records = state.get("validated", {})
    steps = entry["configuration"]["steps"]
    reason = invalid_reason(state, entry, current_run)
    selected = entry.get("resolved_asset_ids")
    plan = {}
    for parent in steps[name].get("depends_on", []):
        step = steps.get(parent)
        if not step or (
            step["type"]
            not in {"excel_table", "email_table", "json_table", "dbt_table"}
            and not step.get("target_table")
        ):
            continue
        in_selection = selected is None or parent in selected
        if selected is not None and in_selection and not current_run:
            plan[parent] = {"status": "selected"}
            continue
        record = records.get(parent, {})
        table = step.get("target_table") or record.get("table") or parent
        cause = reason(parent)
        if not cause and (
            record.get("table") != table or not record.get("fingerprint")
        ):
            cause = ("stale", f"Unverified table for {parent}")
        if not in_selection and current_run:
            pinned = entry.get("input_plans", {}).get(name, {}).get(parent)
            if pinned and (
                not available(pinned) or pinned["version"] != record.get("version")
            ):
                cause = ("stale", f"{parent} was unavailable or changed since launch")
        if cause:
            plan[parent] = {"table": table, "status": cause[0], "reason": cause[1]}
        else:
            plan[parent] = {
                "table": table,
                "status": "success" if current_run and in_selection else "reused",
                "run_id": record["run_id"],
                "fingerprint": record["fingerprint"],
                "version": record["version"],
            }
    return plan


def selection_plans(state: dict, entry: dict, selection: "ResolvedSelection") -> dict:
    """Require reusable boundary inputs except for partial workbook renders."""
    entry = {**entry, "resolved_asset_ids": selection.asset_ids}
    config = entry["configuration"]
    reason = invalid_reason(state, entry, False)
    plans = {}
    blocked = set()
    for name, external in selection.external_parents.items():
        step = config["steps"].get(name, {})
        plan = input_plan(state, entry, name, current_run=False) if step else {}
        partial = (
            step.get("type") == "excel_report"
            and publication_settings(config, name).mode == "partial"
        )
        for parent in external:
            if parent not in plan:
                # File and mail consumers verify the actual receipt on read.
                cause = reason(parent)
                plan[parent] = (
                    {"status": cause[0], "reason": cause[1]}
                    if cause
                    else {"status": "reused"}
                )
                source = config.get("sources", {}).get(
                    parent.removeprefix("source:"), {}
                )
                if (
                    parent.startswith("source:")
                    and (source.get("path") or source.get("api"))
                    and not cause
                ):
                    fingerprint = state["validated"][parent].get("fingerprint")
                    if fingerprint:
                        plan[parent]["file_checksum"] = fingerprint
                    else:
                        plan[parent].update(
                            status="stale", reason="Unverified source file"
                        )
            if not partial and not available(plan[parent]):
                blocked.add(parent)
        if plan:
            plans[name] = plan
    if blocked:
        raise UpstreamRebuildRequired(sorted(blocked))
    return plans
