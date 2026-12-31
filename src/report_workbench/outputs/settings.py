"""Validate output preferences against report originals and sandbox runtime state."""

import json
import os
from datetime import date
from itertools import combinations
from pathlib import Path
from typing import TYPE_CHECKING

from report_workbench.domain.periods import PeriodType, ReportPeriod
from report_workbench.domain.variants import variant_segment
from report_workbench.ingestion.sources import (
    configured_source_filenames,
    mail_input_names,
    source_original_path_templates,
)
from report_workbench.outputs.layout import (
    STAGES,
    OutputPolicy,
    effective_output_policy,
    exact_path,
    validate_identity,
    validate_workbook_filename,
)
from report_workbench.outputs.ownership import check_directory, output_identity
from report_workbench.reports.configuration import (
    path_configuration,
    read_configuration,
)
from report_workbench.reports.period_headers import (
    resolve_raw_period_path,
    resolve_report_filename,
)
from report_workbench.reports.publication import partial_filename
from report_workbench.runtime.filesystem import project_path, reference_path

if TYPE_CHECKING:
    from report_workbench.reports.library import ReportLibrary


def validate_policy(
    library: "ReportLibrary",
    settings: dict,
    periods: tuple[str, ...] = ("2026-12",),
    *,
    focus: tuple[str, str] | None = None,
    draft: dict | None = None,
    variant: str | None = None,
) -> OutputPolicy:
    from report_workbench.outputs.artifacts import ArtifactStore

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
    originals: list[tuple[Path, str, bool, PeriodType, str | None]] = []
    attachment_originals: list[tuple[str, PeriodType, str | None]] = []
    for location, root in roots:
        for definition in sorted(root.glob("*/defs.yaml")):
            identity = (definition.parent.name, location)
            if identity == focus and draft is not None:
                config, compatible = draft, True
            else:
                config, compatible = path_configuration(definition.parent)
                if identity == focus and not compatible:
                    raise ValueError("Cannot run an incompatible report.")
            storage = config.get("output_storage")
            policy = effective_output_policy(
                library.workspace, settings, storage, check_filesystem=False
            )
            active = identity == focus
            if focus is None and compatible:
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
            reports.append((*identity, config, policy, active, compatible))
            period_type = config.get("period_type", "monthly")
            run_variants = config.get("variants") or [None]
            originals.extend(
                (definition.parent, source["path"], True, period_type, key)
                for source in config.get("sources", {}).values()
                if source.get("path") is not None
                for key in run_variants
            )
            attachment_originals.extend(
                (path, period_type, key)
                for source in config.get("sources", {}).values()
                if source.get("attachment")
                for path in source_original_path_templates(source)
                for key in run_variants
            )
            for step in config["steps"].values():
                if step["type"] == "excel_table" and step.get("source_path"):
                    originals.extend(
                        (definition.parent, step["source_path"], True, period_type, key)
                        for key in run_variants
                    )
                elif step["type"] == "excel_report" and step.get("template_path"):
                    originals.append(
                        (
                            definition.parent,
                            step["template_path"],
                            False,
                            period_type,
                            None,
                        )
                    )
    destinations = {}
    for policy in {
        selected,
        *(policy for _, _, _, policy, active, _ in reports if active),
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
            for _, _, config, _, _, _ in reports
        )
    for journal in (library.workspace / "runs").glob("*.json"):
        data = json.loads(journal.read_text(encoding="utf-8"))
        if data.get("month"):
            keys.add(data["month"])
    for period in sorted(keys):
        reporting_period = ReportPeriod.parse(period)
        resolved_originals = []
        for folder, value, workbook, kind, key in originals:
            if workbook:
                value = resolve_raw_period_path(
                    value,
                    ReportPeriod.containing(reporting_period.start, kind),
                    variant=key,
                )
            if variant is not None and key is not None and key != variant:
                # A launch should not resolve network paths for another variant.
                path = Path(os.path.abspath(folder / Path(value).expanduser()))
            else:
                path = reference_path(folder, value)
            resolved_originals.append(path)
        resolved_originals.extend(
            Path(
                os.path.normpath(
                    resolve_raw_period_path(
                        value,
                        ReportPeriod.containing(reporting_period.start, kind),
                        variant=key,
                    )
                )
            )
            for value, kind, key in attachment_originals
        )
        for report, location, config, policy, active, compatible in reports:
            if config.get("period_type", "monthly") != reporting_period.period_type:
                continue
            keys_for_report = (
                [variant]
                if (report, location) == focus and variant is not None
                else config.get("variants") or [None]
            )
            from report_workbench.domain.sharing import shared_ids

            shared = shared_ids(config)
            if shared:
                keys_for_report = [*keys_for_report, "_shared"]
            for key_variant in keys_for_report:
                sources = {
                    k: v
                    for k, v in config.get("sources", {}).items()
                    if (("source:" + k) in shared) == (key_variant == "_shared")
                }
                value_variant = None if key_variant == "_shared" else key_variant
                declared = (
                    mail_input_names(sources, reporting_period, value_variant)
                    if active
                    else set()
                )
                for stage in STAGES:
                    try:
                        path = policy.directory(
                            report,
                            period,
                            stage,
                            location,
                            check_filesystem=active,
                            variant=key_variant,
                        )
                    except ValueError:
                        if compatible:
                            raise
                        # A blocked destination can be unrenderable. Its originals
                        # and published files are still reserved independently.
                        continue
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
                    identity = output_identity(
                        report, location, period, stage, key_variant
                    )
                    destinations[key, identity] = active
                    if not active:
                        continue
                    check_directory(
                        library.workspace,
                        path,
                        identity,
                        known_paths
                        | (
                            {exact_path(path / name) for name in declared}
                            if stage == "sources"
                            else set()
                        ),
                        create_owner=False,
                    )
                    for record in registered:
                        owner = output_identity(
                            record["report_id"],
                            record["location"],
                            record["period"],
                            record["stage"],
                            record.get("variant"),
                        )
                        existing = Path(
                            os.path.normcase(str(Path(record["path"]).parent))
                        )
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
                    for name, source in sources.items()
                    if not source.get("attachment")
                    for filename in configured_source_filenames(
                        name, source, reporting_period, variant=value_variant
                    )
                ]
                for name, source in sources.items():
                    if source.get("attachment"):
                        (saved,) = configured_source_filenames(
                            name, source, reporting_period, variant=value_variant
                        )
                        policy.attachment_file_path(
                            report,
                            period,
                            location,
                            name,
                            "0" * 32,
                            saved,
                            variant=key_variant,
                        )
                for name, step in config["steps"].items():
                    if (name in shared) != (key_variant == "_shared"):
                        continue
                    if step["type"] == "excel_report":
                        filename = resolve_report_filename(
                            step["output_filename"],
                            reporting_period,
                            variant=key_variant,
                        )
                        filenames.extend(
                            [
                                ("reports", filename),
                                ("reports", partial_filename(filename)),
                            ]
                        )
                    elif step["type"] == "dbt_table":
                        filenames.append(("processed", name + ".xlsx"))
                    elif step["type"] in {"excel_table", "email_table", "json_table"}:
                        filenames.append(("inputs", name + ".xlsx"))
                        if step.get("source_path"):
                            filenames.append(
                                (
                                    "sources",
                                    name
                                    + "_source"
                                    + Path(step["source_path"]).suffix.lower(),
                                )
                            )
                    elif addon := library.addons.get(step["type"]):
                        if addon.descriptor.output == "processed_workbook":
                            filenames.append(("processed", name + ".xlsx"))
                        filenames.extend(
                            ("processed", f"{name}.{kind}")
                            for kind in addon.descriptor.file_types
                        )
                for stage, filename in filenames:
                    if stage == "sources" and filename.casefold() in {
                        item.casefold() for item in declared
                    }:
                        raise ValueError(
                            "A mail input overlaps a generated source file"
                        )
                    policy.file_path(
                        report, period, stage, filename, location, variant=key_variant
                    )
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
    *,
    variant: str | None = None,
) -> dict:
    validate_identity(report, period, location)
    filename = resolve_report_filename(
        filename, ReportPeriod.parse(period), variant=variant
    )
    merged = {**library.settings, **settings}
    if settings:
        default_policy = validate_policy(library, merged, (period,))
        if report_storage is None:
            return _preview_paths(
                default_policy, {}, report, period, location, filename, variant=variant
            )
    shared = merged.get("shared_reports_path")
    base = library.local if location == "local" else Path(shared) if shared else None
    config = None
    if base is not None and (base / report / "defs.yaml").is_file():
        config = read_configuration(base / report)
    if report_storage is not None and config is not None:
        config["output_storage"] = report_storage
    if config and config.get("storage_path") and config.get("output_storage") is None:
        root = project_path(config["storage_path"])
        if variant is not None:
            root /= variant_segment(variant)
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
        library,
        merged,
        (period,),
        focus=(report, location),
        draft=config,
        variant=variant,
    )
    return _preview_paths(
        policy, storage, report, period, location, filename, variant=variant
    )


def _preview_paths(
    policy: OutputPolicy,
    storage: dict,
    report: str,
    period: str,
    location: str,
    filename: str,
    *,
    variant: str | None = None,
) -> dict:
    return {
        **policy.as_dict(),
        "sources": {
            key: "report" if (storage.get(key) or "").strip() else "app"
            for key in ("root", "layout")
        },
        "directories": {
            stage: str(
                policy.directory(report, period, stage, location, variant=variant)
            )
            for stage in STAGES
        },
        "report_path": str(
            policy.file_path(
                report, period, "reports", filename, location, variant=variant
            )
        ),
    }
