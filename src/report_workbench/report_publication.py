"""Publication defaults, per-workbook overrides and input eligibility."""

from pathlib import Path
from typing import Literal

import dagster as dg


class PublicationSettings(dg.Model, dg.Resolvable):
    mode: Literal["strict", "partial"] = "partial"
    missing_output: Literal["preserve", "blank", "error"] = "preserve"
    delivery: Literal["complete_only", "include_partial"] = "complete_only"


def publication_settings(config: dict, name: str) -> PublicationSettings:
    step = config["steps"][name]
    values = dict(config.get("publication") or {})
    for field, key in (
        ("mode", "publication_mode"),
        ("missing_output", "missing_output"),
        ("delivery", "delivery_policy"),
    ):
        if step.get(key) is not None:
            values[field] = step[key]
    return PublicationSettings.model_validate(values)


def blocked_inputs(mode: str, plan: dict) -> list[str]:
    """Readiness is separate from completeness. All direct inputs are optional in partial mode."""
    if mode == "partial":
        return []
    return [name for name, item in plan.items() if not available(item)]


def partial_filename(filename: str) -> str:
    if filename.lower().endswith(".partial.xlsx"):
        raise ValueError("The .partial.xlsx suffix is reserved for incomplete reports")
    return Path(filename).with_suffix(".partial.xlsx").name


def available(value: dict) -> bool:
    return value["status"] in {"success", "reused"}
