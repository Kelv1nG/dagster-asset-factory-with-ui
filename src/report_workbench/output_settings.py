"""Validate output preferences against report originals and sandbox runtime state."""

import json
import os
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from report_workbench.output_layout import STAGES, OutputPolicy
from report_workbench.output_ownership import check_directory
from report_workbench.period_headers import resolve_raw_period_path
from report_workbench.report_sources import ReportSource

if TYPE_CHECKING:
    from report_workbench.report_library import ReportLibrary


def validate_policy(
    library: "ReportLibrary", settings: dict, periods: tuple[str, ...] = ("2026-12",)
) -> OutputPolicy:
    from report_workbench.output_artifacts import ArtifactStore
    from report_workbench.report_library import read_configuration, reference_path

    policy = OutputPolicy.from_settings(library.workspace, settings)
    protected = [
        library.workspace / name
        for name in ("reports", "resources", "workspaces", "state", "runs", "execution")
    ]
    roots = [("local", library.local)]
    if settings.get("shared_reports_path"):
        shared = Path(settings["shared_reports_path"])
        roots.append(("shared", shared))
        protected.append(shared)
    protected = [path.resolve() for path in protected]
    if any(policy.root.is_relative_to(path) for path in protected):
        raise ValueError(
            "Output folder overlaps a protected report or runtime directory"
        )
    reports = []
    originals: list[tuple[Path, str, bool]] = []
    for location, root in roots:
        for definition in sorted(root.glob("*/defs.yaml")):
            config = read_configuration(definition.parent)
            reports.append((definition.parent.name, location, config))
            originals.extend(
                (definition.parent, source["path"], True)
                for source in config.get("sources", {}).values()
            )
            for step in config["steps"].values():
                for key in ("source_path", "template_path"):
                    if step.get(key):
                        originals.append(
                            (definition.parent, step[key], key == "source_path")
                        )
    destinations = {}
    registered = ArtifactStore(library.workspace).entries()
    known_paths = {Path(item["path"]) for item in registered}
    periods = tuple(sorted(set(periods) | {item["period"] for item in registered}))
    for journal in (library.workspace / "runs").glob("*.json"):
        data = json.loads(journal.read_text(encoding="utf-8"))
        if data.get("month") and data["month"] not in periods:
            periods = (*periods, data["month"])
    for period in periods:
        reporting_period = date.fromisoformat(period + "-01")
        resolved_originals = [
            reference_path(
                folder,
                resolve_raw_period_path(value, reporting_period) if workbook else value,
            )
            for folder, value, workbook in originals
        ]
        for report, location, config in reports:
            for stage in STAGES:
                path = policy.directory(report, period, stage, location)
                if any(
                    path.is_relative_to(item) or item.is_relative_to(path)
                    for item in protected
                ):
                    raise ValueError(
                        "Output layout overlaps a protected report or runtime directory"
                    )
                if any(item.is_relative_to(path) for item in resolved_originals):
                    raise ValueError(
                        "Output layout overlaps an original source workbook or template"
                    )
                key = os.path.normcase(str(path))
                identity = (report, location, period, stage)
                check_directory(library.workspace, path, identity, known_paths)
                for record in registered:
                    owner = (
                        record["report_id"],
                        record["location"],
                        record["period"],
                        record["stage"],
                    )
                    existing = Path(os.path.normcase(str(Path(record["path"]).parent)))
                    if owner != identity and (
                        Path(key).is_relative_to(existing)
                        or existing.is_relative_to(key)
                    ):
                        raise ValueError(
                            "Output layout collides with previously published report files"
                        )
                for existing, owner in destinations.items():
                    if owner != identity and (
                        Path(key).is_relative_to(existing)
                        or Path(existing).is_relative_to(key)
                    ):
                        raise ValueError(
                            "Output layout causes a collision between report directories"
                        )
                destinations[key] = identity
            filenames = [
                (
                    "sources",
                    ReportSource(
                        **{
                            **source,
                            "path": resolve_raw_period_path(
                                source["path"], reporting_period
                            ),
                        }
                    ).filename_for(name),
                )
                for name, source in config.get("sources", {}).items()
            ]
            for name, step in config["steps"].items():
                if step["type"] == "excel_report":
                    filenames.append(("reports", step["output_filename"]))
                elif step["type"] == "dbt_table":
                    filenames.append(("processed", name + ".xlsx"))
                else:
                    filenames.append(("inputs", name + ".xlsx"))
                    if step.get("source_path"):
                        filenames.append(("sources", name + "_source.xlsx"))
            for stage, filename in filenames:
                policy.file_path(report, period, stage, filename, location)
    parent = policy.root
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    if not parent.is_dir() or not os.access(parent, os.W_OK):
        raise ValueError(
            "Output folder is unavailable or not writable from this computer"
        )
    return policy


def preview(
    library: "ReportLibrary",
    settings: dict,
    report: str,
    period: str,
    location: str,
    filename: str,
) -> dict:
    merged = {**library.settings, **settings}
    policy = validate_policy(library, merged, (period,))
    return {
        **policy.as_dict(),
        "directories": {
            stage: str(policy.directory(report, period, stage, location))
            for stage in STAGES
        },
        "report_path": str(
            policy.file_path(report, period, "reports", filename, location)
        ),
    }
