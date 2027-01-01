"""Validate output preferences against report originals and sandbox runtime state."""

import json
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from report_workbench.domain.periods import ReportPeriod
from report_workbench.domain.sharing import SHARED, shared_ids
from report_workbench.domain.variants import variant_segment
from report_workbench.ingestion.sources import mail_input_names
from report_workbench.outputs.collisions import DirectoryReservations
from report_workbench.outputs.layout import (
    STAGES,
    OutputPolicy,
    effective_output_policy,
    validate_identity,
    validate_workbook_filename,
)
from report_workbench.outputs.ownership import output_identity
from report_workbench.outputs.policy_paths import (
    Originals,
    ReportPaths,
    check_filenames,
    check_originals,
    check_root,
)
from report_workbench.reports.configuration import (
    path_configuration,
    read_configuration,
)
from report_workbench.reports.period_headers import resolve_report_filename
from report_workbench.runtime.filesystem import project_path

if TYPE_CHECKING:
    from report_workbench.reports.library import ReportLibrary


def _plan_reports(
    library: "ReportLibrary",
    settings: dict,
    focus: tuple[str, str] | None,
    draft: dict | None,
) -> tuple[OutputPolicy, list[Path], list[ReportPaths], Originals]:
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
    originals = Originals()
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
            reports.append(ReportPaths(*identity, config, policy, active, compatible))
            originals.add(definition.parent, config)
    return selected, protected, reports, originals


def _periods(
    workspace: Path,
    periods: tuple[str, ...],
    registered: list[dict],
    reports: list[ReportPaths],
    *,
    include_defaults: bool,
) -> list[ReportPeriod]:
    keys = set(periods) | {item["period"] for item in registered}
    if include_defaults:
        keys.update(
            ReportPeriod.containing(
                date(2026, 12, 1), plan.config.get("period_type", "monthly")
            ).key
            for plan in reports
        )
    for journal in (workspace / "runs").glob("*.json"):
        data = json.loads(journal.read_text(encoding="utf-8"))
        if data.get("month"):
            keys.add(data["month"])
    return [ReportPeriod.parse(key) for key in sorted(keys)]


def _check_report(
    library: "ReportLibrary",
    plan: ReportPaths,
    reporting_period: ReportPeriod,
    variant: str | None,
    protected: list[Path],
    resolved_originals: list[Path],
    reservations: DirectoryReservations,
) -> None:
    report, location, config, policy = (
        plan.report,
        plan.location,
        plan.config,
        plan.policy,
    )
    period = reporting_period.key
    keys_for_report = (
        [variant] if variant is not None else config.get("variants") or [None]
    )
    shared = shared_ids(config)
    if shared:
        keys_for_report = [*keys_for_report, SHARED]
    for key_variant in keys_for_report:
        sources = {
            k: v
            for k, v in config.get("sources", {}).items()
            if (("source:" + k) in shared) == (key_variant == SHARED)
        }
        value_variant = None if key_variant == SHARED else key_variant
        declared = (
            mail_input_names(sources, reporting_period, value_variant)
            if plan.active
            else set()
        )
        for stage in STAGES:
            try:
                path = policy.directory(
                    report,
                    period,
                    stage,
                    location,
                    check_filesystem=plan.active,
                    variant=key_variant,
                )
            except ValueError:
                if plan.compatible:
                    raise
                # A blocked destination can be unrenderable. Its originals
                # and published files are still reserved independently.
                continue
            if plan.active:
                check_originals(path, protected, resolved_originals)
            reservations.reserve(
                path,
                output_identity(report, location, period, stage, key_variant),
                active=plan.active,
                declared=declared if stage == "sources" else set(),
            )
        if plan.active:
            check_filenames(
                library, plan, reporting_period, key_variant, shared, sources, declared
            )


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

    selected, protected, reports, originals = _plan_reports(
        library, settings, focus, draft
    )
    for policy in {selected, *(plan.policy for plan in reports if plan.active)}:
        check_root(policy, protected)
    registered = ArtifactStore(library.workspace).entries()
    reservations = DirectoryReservations(library.workspace, registered)
    for period in _periods(
        library.workspace, periods, registered, reports, include_defaults=focus is None
    ):
        resolved = originals.resolve(period, variant)
        for plan in reports:
            if plan.config.get("period_type", "monthly") == period.period_type:
                selected_variant = (
                    variant if (plan.report, plan.location) == focus else None
                )
                _check_report(
                    library,
                    plan,
                    period,
                    selected_variant,
                    protected,
                    resolved,
                    reservations,
                )
    reservations.check_collisions()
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
