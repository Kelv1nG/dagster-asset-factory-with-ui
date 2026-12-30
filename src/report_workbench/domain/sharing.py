"""Report-local shared execution rules. Shared assets have no account value."""

import re
from typing import Literal

from report_workbench.domain.report_graph import ReportGraph

Scope = Literal["variant", "shared"]
SHARED = "_shared"


def asset_settings(config: dict) -> dict:
    return {
        **{
            "source:" + name: settings
            for name, settings in config.get("sources", {}).items()
        },
        **config.get("steps", {}),
    }


def shared_ids(config: dict) -> set[str]:
    return {
        name
        for name, values in asset_settings(config).items()
        if values.get("scope") == "shared"
    }


def validate_sharing(config: dict, sql: dict | None = None) -> None:
    shared = shared_ids(config)
    if not shared:
        return
    if len(config.get("variants", ())) < 2:
        raise ValueError(
            "Shared assets require at least two variants. Add a variant or remove scope: shared from defs.yaml."
        )
    graph = ReportGraph.from_config({"steps": {}, **config})
    settings = asset_settings(config)
    for name in sorted(shared):
        item = settings[name]
        if item.get("type") == "excel_report":
            raise ValueError(
                f"{name} is a final workbook. Remove scope: shared and share its input tables instead."
            )
        for parent in graph.parents[name]:
            if parent not in shared:
                raise ValueError(
                    f"{name} depends on per-variant {parent}. Share {parent} or remove scope: shared from {name}."
                )
        if re.search(r"\brun\s*\.\s*variant\b", str(item)) or re.search(
            r"""\bvar\s*\(\s*["']variant["']""", (sql or {}).get(name) or ""
        ):
            raise ValueError(
                f"{name} uses run.variant or var('variant'). Remove that reference or set this asset to per variant."
            )
        if (item.get("outlook") or {}).get("manual_overrides") and any(
            row.get("variant") for row in item["outlook"]["manual_overrides"]
        ):
            raise ValueError(
                f"{name} has account-specific mail overrides. Remove them before sharing."
            )
