"""Build the public, offline summary from one launch and its committed receipts."""

from datetime import UTC, datetime
from pathlib import Path

CHECK_ORDER = ("ERROR", "FAILED", "SKIPPED", "PASSED")


def run_scope(entry: dict) -> str:
    if entry.get("check_name"):
        return "check"
    if entry.get("selection_mode") == "full":
        return "full"
    if entry.get("selection_mode") or entry.get("resolved_asset_ids"):
        return "selected"
    return "asset" if entry.get("asset_id") else "full"


def _timestamp(value: float | None) -> str | None:
    if value is None:
        return None
    return datetime.fromtimestamp(value, UTC).isoformat().replace("+00:00", "Z")


def _checks(entry: dict) -> list[dict]:
    results = []
    for item in entry.get("checks", {}).values():
        status = item["status"]
        if status in {"QUEUED", "RUNNING"}:
            status = "SKIPPED"
        results.append(
            {
                "target": item["target"],
                "name": item["name"],
                "blocking": item["blocking"],
                "status": status,
                "count": item.get("count") if status in {"PASSED", "FAILED"} else None,
                "missing_inputs": item.get("missing_inputs", []),
            }
        )
    return sorted(
        results, key=lambda c: (CHECK_ORDER.index(c["status"]), c["target"], c["name"])
    )


def _quality(checks: list[dict], execution_status: str) -> dict:
    failures = [c for c in checks if c["status"] == "FAILED"]
    blocking = sum(c["blocking"] for c in failures)
    errors = sum(c["status"] == "ERROR" for c in checks)
    skipped = sum(c["status"] == "SKIPPED" for c in checks)
    if not checks or (
        skipped == len(checks)
        and execution_status != "SUCCESS"
        and not any(c["missing_inputs"] for c in checks)
    ):
        status = "NOT_EVALUATED"
    elif errors:
        status = "ERROR"
    elif blocking:
        status = "FAILED"
    elif failures:
        status = "WARNING"
    elif skipped:
        status = "INCOMPLETE"
    else:
        status = "PASSED"
    return {
        "status": status,
        "passed": sum(c["status"] == "PASSED" for c in checks),
        "warnings": len(failures) - blocking,
        "blocking_failures": blocking,
        "errors": errors,
        "skipped": skipped,
    }


def _outputs(entry: dict, receipts: list[dict], blocked: set[str]) -> list[dict]:
    scope = run_scope(entry)
    if scope == "check":
        return []
    root = Path(entry["output_policy"]["root"])
    published = {}
    for record in receipts:
        if (
            record.get("stage") != "reports"
            or record.get("run_id") != entry["id"]
            or record.get("report_id") != entry["report_id"]
            or record.get("location") != entry["report_location"]
            or record.get("period") != entry["month"]
            or record.get("variant") != entry.get("variant")
        ):
            continue
        path = Path(record["path"])
        if ".." in path.parts or not path.is_relative_to(root):
            continue
        published[record["asset_id"]] = (
            "PARTIAL" if record.get("partial") else "PUBLISHED",
            path.relative_to(root).as_posix(),
        )

    outputs = []
    for name, step in sorted(entry["configuration"]["steps"].items()):
        if step["type"] != "excel_report":
            continue
        if scope == "selected" and name not in entry["resolved_asset_ids"]:
            continue
        if scope == "asset" and name != entry["asset_id"]:
            continue
        if name in blocked:
            fallback = "BLOCKED"
        elif entry["nodes"].get(name) == "SUCCESS":
            fallback = "UNKNOWN"
        else:
            fallback = "NOT_PUBLISHED"
        state, relative = published.get(name, (fallback, None))
        outputs.append({"asset_id": name, "status": state, "path": relative})
    return outputs


def build_run_summary(entry: dict, receipts: list[dict], *, blocked: set[str]) -> dict:
    """Allowlist fields so SQL, diagnostics and source data stay in the sandbox."""
    checks = _checks(entry)
    return {
        "schema_version": 1,
        "launch_id": entry["id"],
        "report_id": entry["report_id"],
        "location": entry["report_location"],
        "period": entry["month"],
        "variant": entry.get("variant"),
        "revision": entry["source_revision"],
        "scope": run_scope(entry),
        "execution": {
            "status": entry["status"],
            "submitted_at": entry["created_at"].replace("+00:00", "Z"),
            "started_at": _timestamp(entry.get("start_time")),
            "ended_at": _timestamp(entry.get("end_time")),
            "duration_seconds": entry.get("duration"),
        },
        "quality": _quality(checks, entry["status"]),
        "checks": checks,
        "nodes": dict(sorted(entry["nodes"].items())),
        "outputs": _outputs(entry, receipts, blocked),
    }
