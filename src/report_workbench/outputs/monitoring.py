"""Keep analyst summaries separate from workbook publication and delivery."""

import json
import re
from datetime import datetime
from pathlib import Path

from report_workbench.outputs.layout import OutputPolicy, exact_path
from report_workbench.outputs.ownership import (
    MARKER,
    check_directory,
    claim_directory,
    output_identity,
)
from report_workbench.runtime.filesystem import write_runtime_state

LATEST = "latest_asset_checks.json"


def _history_file(directory: Path, launch_id: str) -> Path:
    if not isinstance(launch_id, str) or not re.fullmatch("[a-f0-9]{32}", launch_id):
        raise ValueError("Invalid monitoring launch ID")
    folder = exact_path(directory / "history")
    path = folder / f"{launch_id}.json"
    if len(str(path).encode("utf-16-le")) >= 520:
        raise ValueError("Monitoring history path is too long for Windows")
    return exact_path(path)


def _order(summary: dict) -> tuple[datetime, str]:
    return datetime.fromisoformat(summary["execution"]["submitted_at"]), summary[
        "launch_id"
    ]


def _may_replace(path: Path, summary: dict) -> bool:
    """Require an intact matching history record before replacing or removing latest."""
    try:
        current = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return True
    prior = json.loads(current)
    if (
        not isinstance(prior, dict)
        or prior.get("schema_version") != 1
        or prior.get("scope") != "full"
        or any(
            prior.get(key) != summary[key]
            for key in ("report_id", "period", "location", "variant")
        )
        or _history_file(path.parent, prior.get("launch_id")).read_text(
            encoding="utf-8"
        )
        != current
    ):
        raise ValueError("Unrecognized monitoring file")
    return _order(prior) < _order(summary)


def write_summary(
    sandbox: Path, policy: OutputPolicy, summary: dict, *, latest: bool
) -> None:
    report, period, location, variant = (
        summary[key] for key in ("report_id", "period", "location", "variant")
    )
    directory = policy.monitoring_directory(report, period, location, variant=variant)
    identity = output_identity(report, location, period, "monitoring", variant)
    update = latest and summary["scope"] == "full"
    if summary["scope"] == "full" and not summary["checks"]:
        # A full launch always plans all configured checks. Never claim an
        # existing folder merely because an unchecked report ran.
        if not update or not exact_path(directory / MARKER).is_file():
            return
        check_directory(sandbox, directory, identity, set(), create_owner=False)
        path = exact_path(directory / LATEST)
        if path.is_file() and _may_replace(path, summary):
            path.unlink()
        return

    history = _history_file(directory, summary["launch_id"])
    claim_directory(sandbox, directory, identity, set())
    content = json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if history.exists():
        if history.read_text(encoding="utf-8") != content:
            raise ValueError("Existing monitoring history differs from this launch")
    else:
        write_runtime_state(history, content)
    if update:
        path = exact_path(directory / LATEST)
        if _may_replace(path, summary):
            write_runtime_state(path, content)
