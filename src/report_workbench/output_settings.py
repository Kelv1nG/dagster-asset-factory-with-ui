"""Validate output preferences against report originals and sandbox runtime state."""

import json
import os
from datetime import date
from itertools import combinations
from pathlib import Path
from typing import TYPE_CHECKING

from report_workbench.output_layout import (
    STAGES,
    OutputPolicy,
    effective_output_policy,
    validate_identity,
    validate_workbook_filename,
)
from report_workbench.output_ownership import check_directory
from report_workbench.period_headers import (
    resolve_raw_period_path,
    resolve_report_filename,
)
from report_workbench.periods import PeriodType, ReportPeriod
from report_workbench.report_sources import (
    configured_source_filenames,
    source_original_path_templates,
)

if TYPE_CHECKING:
    from report_workbench.report_library import ReportLibrary


def validate_policy(
    library: "ReportLibrary",
    settings: dict,
    periods: tuple[str, ...] = ("2026-12",),
    *,
    focus: tuple[str, str] | None = None,
    draft: dict | None = None,
) -> OutputPolicy:
    from report_workbench.output_artifacts import ArtifactStore
    from report_workbench.report_library import read_configuration, reference_path

    selected = effective_output_policy(
        library.workspace,
        settings,
        (draft or {}).get("output_storage"),
        check_filesystem=focus is None or draft is not None,
    )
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
    reports = []
    originals: list[tuple[Path, str, bool, PeriodType]] = []
    attachment_originals: list[tuple[str, PeriodType]] = []
    for location, root in roots:
        for definition in sorted(root.glob("*/defs.yaml")):
            identity = (definition.parent.name, location)
            config = (
                draft
                if identity == focus and draft is not None
                else read_configuration(definition.parent)
            )
            storage = config.get("output_storage")
            policy = effective_output_policy(
                library.workspace, settings, storage, check_filesystem=False
            )
            active = identity == focus
            if focus is None:
                previous = effective_output_policy(
                    library.workspace, library.settings, storage, check_filesystem=False
                )
                active = (
                    not any(
                        ((storage or {}).get(key) or "").strip()
                        for key in ("root", "layout")
                    )
                    or policy != previous
                    or (
                        location == "shared"
                        and settings.get("shared_reports_path")
                        != library.settings.get("shared_reports_path")
                    )
                )
            if active:
                policy = OutputPolicy.from_dict(policy.as_dict())
            if identity == focus:
                selected = policy
            reports.append((*identity, config, policy, active))
            period_type = config.get("period_type", "monthly")
            originals.extend(
                (definition.parent, source["path"], True, period_type)
                for source in config.get("sources", {}).values()
                if source.get("path") is not None
            )
            attachment_originals.extend(
                (path, period_type)
                for source in config.get("sources", {}).values()
                if source.get("attachment")
                for path in source_original_path_templates(source)
            )
            for step in config["steps"].values():
                if step["type"] == "excel_table" and step.get("source_path"):
                    originals.append(
                        (definition.parent, step["source_path"], True, period_type)
                    )
                elif step["type"] == "excel_report" and step.get("template_path"):
                    originals.append(
                        (definition.parent, step["template_path"], False, period_type)
                    )
    destinations = {}
    for policy in {
        selected,
        *(policy for _, _, _, policy, active in reports if active),
    }:
        if any(policy.root.is_relative_to(path) for path in protected):
            raise ValueError(
                "Output folder overlaps a protected report or runtime directory"
            )
        parent = policy.root
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        if not parent.is_dir() or not os.access(parent, os.W_OK):
            raise ValueError(
                "Output folder is unavailable or not writable from this computer"
            )
    registered = ArtifactStore(library.workspace).entries()
    known_paths = {Path(item["path"]) for item in registered}
    keys = set(periods) | {item["period"] for item in registered}
    if focus is None:
        keys.update(
            ReportPeriod.containing(
                date(2026, 12, 1), config.get("period_type", "monthly")
            ).key
            for _, _, config, _, _ in reports
        )
    for journal in (library.workspace / "runs").glob("*.json"):
        data = json.loads(journal.read_text(encoding="utf-8"))
        if data.get("month"):
            keys.add(data["month"])
    for period in sorted(keys):
        reporting_period = ReportPeriod.parse(period)
        resolved_originals = [
            reference_path(
                folder,
                resolve_raw_period_path(
                    value, ReportPeriod.containing(reporting_period.start, kind)
                )
                if workbook
                else value,
            )
            for folder, value, workbook, kind in originals
        ]
        resolved_originals.extend(
            Path(
                os.path.normpath(
                    resolve_raw_period_path(
                        value, ReportPeriod.containing(reporting_period.start, kind)
                    )
                )
            )
            for value, kind in attachment_originals
        )
        for report, location, config, policy, active in reports:
            if config.get("period_type", "monthly") != reporting_period.period_type:
                continue
            for stage in STAGES:
                path = policy.directory(
                    report, period, stage, location, check_filesystem=active
                )
                if active and any(
                    path.is_relative_to(item) or item.is_relative_to(path)
                    for item in protected
                ):
                    raise ValueError(
                        "Output layout overlaps a protected report or runtime directory"
                    )
                if active and any(
                    item.is_relative_to(path) for item in resolved_originals
                ):
                    raise ValueError(
                        "Output layout overlaps an original source workbook or template"
                    )
                key = os.path.normcase(str(path))
                identity = (report, location, period, stage)
                destinations[key, identity] = active
                if not active:
                    continue
                check_directory(
                    library.workspace, path, identity, known_paths, create_owner=False
                )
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
            if not active:
                continue
            filenames = [
                ("sources", filename)
                for name, source in config.get("sources", {}).items()
                if not source.get("attachment")
                for filename in configured_source_filenames(
                    name, source, reporting_period
                )
            ]
            for name, source in config.get("sources", {}).items():
                if attachment := source.get("attachment"):
                    policy.attachment_file_path(
                        report,
                        period,
                        location,
                        name,
                        "0" * 32,
                        attachment["output_filename"],
                    )
            for name, step in config["steps"].items():
                if step["type"] == "excel_report":
                    filenames.append(
                        (
                            "reports",
                            resolve_report_filename(
                                step["output_filename"], reporting_period
                            ),
                        )
                    )
                elif step["type"] == "dbt_table":
                    filenames.append(("processed", name + ".xlsx"))
                elif step["type"] == "excel_table":
                    filenames.append(("inputs", name + ".xlsx"))
                    if step.get("source_path"):
                        filenames.append(("sources", name + "_source.xlsx"))
                elif (
                    addon := library.addons.get(step["type"])
                ) and addon.descriptor.output == "processed_workbook":
                    filenames.append(("processed", name + ".xlsx"))
            for stage, filename in filenames:
                policy.file_path(report, period, stage, filename, location)
    for ((first, owner), active), ((second, other), other_active) in combinations(
        destinations.items(), 2
    ):
        if (
            (active or other_active)
            and owner != other
            and (
                Path(first).is_relative_to(second) or Path(second).is_relative_to(first)
            )
        ):
            raise ValueError(
                "Output layout causes a collision between report directories"
            )
    return selected


def preview(
    library: "ReportLibrary",
    settings: dict,
    report: str,
    period: str,
    location: str,
    filename: str,
    report_storage: dict | None = None,
) -> dict:
    validate_identity(report, period, location)
    filename = resolve_report_filename(filename, ReportPeriod.parse(period))
    merged = {**library.settings, **settings}
    if settings:
        default_policy = validate_policy(library, merged, (period,))
        if report_storage is None:
            return _preview_paths(
                default_policy, {}, report, period, location, filename
            )
    from report_workbench.report_library import read_configuration

    base = (
        library.local
        if location == "local"
        else Path(merged["shared_reports_path"])
        if merged.get("shared_reports_path")
        else None
    )
    config = None
    if base is not None and (base / report / "defs.yaml").is_file():
        config = read_configuration(base / report)
    if report_storage is not None and config is not None:
        config["output_storage"] = report_storage
    if config and config.get("storage_path") and config.get("output_storage") is None:
        from report_workbench.report_workspace import project_path

        root = project_path(config["storage_path"])
        directories = {stage: str(root / stage / period) for stage in STAGES}
        return {
            "root": str(root),
            "template": "{stage}/{period}",
            "sources": {"root": "legacy", "layout": "legacy"},
            "directories": directories,
            "report_path": str(
                Path(directories["reports"]) / validate_workbook_filename(filename)
            ),
        }
    storage = (config or {}).get("output_storage") or {}
    policy = validate_policy(
        library, merged, (period,), focus=(report, location), draft=config
    )
    return _preview_paths(policy, storage, report, period, location, filename)


def _preview_paths(
    policy: OutputPolicy,
    storage: dict,
    report: str,
    period: str,
    location: str,
    filename: str,
) -> dict:
    return {
        **policy.as_dict(),
        "sources": {
            key: "report" if (storage.get(key) or "").strip() else "app"
            for key in ("root", "layout")
        },
        "directories": {
            stage: str(policy.directory(report, period, stage, location))
            for stage in STAGES
        },
        "report_path": str(
            policy.file_path(report, period, "reports", filename, location)
        ),
    }
