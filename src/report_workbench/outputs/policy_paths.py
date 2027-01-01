"""Resolve original files and validate generated paths for a report and period."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from report_workbench.domain.periods import PeriodType, ReportPeriod
from report_workbench.domain.sharing import SHARED
from report_workbench.ingestion.sources import (
    configured_source_filenames,
    source_original_path_templates,
)
from report_workbench.outputs.collisions import overlaps
from report_workbench.outputs.layout import OutputPolicy
from report_workbench.reports.period_headers import (
    resolve_raw_period_path,
    resolve_report_filename,
)
from report_workbench.reports.publication import partial_filename
from report_workbench.runtime.filesystem import reference_path

if TYPE_CHECKING:
    from report_workbench.reports.library import ReportLibrary


@dataclass(frozen=True)
class ReportPaths:
    report: str
    location: str
    config: dict
    policy: OutputPolicy
    active: bool
    compatible: bool


@dataclass
class Originals:
    files: list[tuple[Path, str, bool, PeriodType, str | None]] = field(
        default_factory=list
    )
    fallbacks: list[tuple[str, PeriodType, str | None]] = field(default_factory=list)

    def add(self, folder: Path, config: dict) -> None:
        period_type = config.get("period_type", "monthly")
        run_variants = config.get("variants") or [None]
        self.files.extend(
            (folder, source["path"], True, period_type, key)
            for source in config.get("sources", {}).values()
            if source.get("path") is not None
            for key in run_variants
        )
        self.fallbacks.extend(
            (path, period_type, key)
            for source in config.get("sources", {}).values()
            if source.get("attachment")
            for path in source_original_path_templates(source)
            for key in run_variants
        )
        for step in config["steps"].values():
            if step["type"] == "excel_table" and step.get("source_path"):
                self.files.extend(
                    (folder, step["source_path"], True, period_type, key)
                    for key in run_variants
                )
            elif step["type"] == "excel_report" and step.get("template_path"):
                self.files.append(
                    (
                        folder,
                        step["template_path"],
                        False,
                        period_type,
                        None,
                    )
                )

    def resolve(
        self, reporting_period: ReportPeriod, variant: str | None
    ) -> list[Path]:
        resolved_originals = []
        for folder, value, workbook, kind, key in self.files:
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
            for value, kind, key in self.fallbacks
        )
        return resolved_originals


def check_root(policy: OutputPolicy, protected: list[Path]) -> None:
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


def check_originals(
    path: Path, protected: list[Path], resolved_originals: list[Path]
) -> None:
    if any(overlaps(path, item) for item in protected):
        raise ValueError(
            "Output layout overlaps a protected report or runtime directory"
        )
    if any(item.is_relative_to(path) for item in resolved_originals):
        raise ValueError(
            "Output layout overlaps an original source workbook or template"
        )


def check_filenames(
    library: "ReportLibrary",
    plan: ReportPaths,
    reporting_period: ReportPeriod,
    key_variant: str | None,
    shared: set[str],
    sources: dict,
    declared: set[str],
) -> None:
    report, location, config, policy = (
        plan.report,
        plan.location,
        plan.config,
        plan.policy,
    )
    period = reporting_period.key
    value_variant = None if key_variant == SHARED else key_variant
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
        if (name in shared) != (key_variant == SHARED):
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
                        name + "_source" + Path(step["source_path"]).suffix.lower(),
                    )
                )
        elif addon := library.addons.get(step["type"]):
            if addon.descriptor.output == "processed_workbook":
                filenames.append(("processed", name + ".xlsx"))
            filenames.extend(
                ("processed", f"{name}.{kind}") for kind in addon.descriptor.file_types
            )
    mail_inputs = {item.casefold() for item in declared}
    for stage, filename in filenames:
        if stage == "sources" and filename.casefold() in mail_inputs:
            raise ValueError("A mail input overlaps a generated source file")
        policy.file_path(report, period, stage, filename, location, variant=key_variant)
