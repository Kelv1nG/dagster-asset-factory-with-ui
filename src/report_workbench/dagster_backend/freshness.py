"""Version validated materializations independently of the last attempted run."""

import hashlib
import json
from collections import defaultdict
from pathlib import Path

from report_workbench.configuration import read_configuration
from report_workbench.publication import checksum
from report_workbench.report_library import (
    bundle_files,
    reference_path,
)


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
        revisions["source:" + name] = digest(
            [str(folder), settings, addons if settings.get("addon") else None]
        )
    for name, step in config["steps"].items():
        extra = None
        if step["type"] == "dbt_table":
            extra = [report["sql"].get(name), models.get(name)]
        elif step["type"] == "api_table":
            # Sorted JSON alone loses the requested column order.
            extra = [api_authenticator_digest, list(step.get("fields") or {})]
        elif step["type"] not in {"excel_report", "excel_table", "email_table"}:
            extra = addons
        revisions[name] = digest([str(folder), step, extra])
    return revisions


def input_plan(state: dict, entry: dict, name: str, *, current_run: bool) -> dict:
    """Use only direct producers with intact provenance all the way to the source."""
    records = state.get("validated", {})
    steps = entry["configuration"]["steps"]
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
        elif current_run and record["run_id"] != entry["id"]:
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

    plan = {}
    for parent in steps[name].get("depends_on", []):
        step = steps.get(parent)
        if not step or (
            step["type"] not in {"excel_table", "email_table", "api_table", "dbt_table"}
            and not step.get("target_table")
        ):
            continue
        record = records.get(parent, {})
        table = step.get("target_table") or record.get("table") or parent
        cause = reason(parent)
        if not cause and (
            record.get("table") != table or not record.get("fingerprint")
        ):
            cause = ("stale", f"Unverified table for {parent}")
        if cause:
            plan[parent] = {"table": table, "status": cause[0], "reason": cause[1]}
        else:
            plan[parent] = {
                "table": table,
                "status": "success" if current_run else "reused",
                "run_id": record["run_id"],
                "fingerprint": record["fingerprint"],
                "version": record["version"],
            }
    return plan
