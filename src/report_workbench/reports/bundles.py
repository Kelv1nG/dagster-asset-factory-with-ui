"""Copy report dependencies for editable duplicates and immutable run snapshots."""

import json
import shutil
from copy import deepcopy
from pathlib import Path

from report_workbench.reports.configuration import write_configuration
from report_workbench.reports.dbt import existing_model_keys, plan_dbt_writes
from report_workbench.reports.transactions import (
    ReportConflict,
    bundle_files,
    report_read_lock,
    revision,
    write_reversible,
)
from report_workbench.runtime.filesystem import reference_path


def copy_bundle(
    source: Path,
    destination: Path,
    data: dict,
    expected_revision: str | None = None,
    *,
    live_inputs: bool = False,
) -> dict:
    """Publish defs.yaml last. Only snapshots keep reading the original workbooks."""
    if destination.resolve().is_relative_to(source.resolve()):
        raise ValueError("A report folder cannot contain its sandbox run directory")
    created = False
    try:
        with report_read_lock(source):
            before = revision(source)
            if expected_revision is not None and before != expected_revision:
                raise ReportConflict(
                    "The report changed before the run started. Reload and try again."
                )
            destination.mkdir(parents=True, exist_ok=False)
            created = True
            _copy_files(source, destination, skip_definitions=True)
            configuration = _copy_references(source, destination, data, live_inputs)
            dbt = plan_dbt_writes(
                destination,
                configuration,
                data.get("sql", {}),
                existing_model_keys(source, destination),
            )
            write_reversible(
                [
                    *dbt.changes,
                    (
                        destination / ".ui-layout.json",
                        json.dumps(data.get("layout", {})),
                    ),
                ],
                create_only=dbt.scaffold,
            )
            if revision(source) != before:
                raise ReportConflict(
                    "The report changed while being copied. Reload and try again."
                )
            write_configuration(destination, configuration)
        return configuration
    except Exception:
        # The read lock can also detect a first save when leaving the context.
        if created:
            shutil.rmtree(destination)
        raise


def _copy_files(
    source: Path, destination: Path, *, skip_definitions: bool = False
) -> None:
    for path in bundle_files(source):
        if skip_definitions and path.name == "defs.yaml":
            continue
        target = destination / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


def _copy_references(
    source: Path, destination: Path, data: dict, live_inputs: bool
) -> dict:
    """Rebase internal paths and bring external templates and dbt projects into the copy."""
    configuration = deepcopy(data["configuration"])
    configuration["storage_path"] = None

    def input_reference(settings: dict, key: str) -> None:
        if settings.get(key) or (
            live_inputs and key == "path" and settings.get(key) is not None
        ):
            path = reference_path(source, settings[key])
            settings[key] = (
                str(path.relative_to(source.resolve()))
                if not live_inputs and path.is_relative_to(source.resolve())
                else str(path)
            )

    for settings in configuration.get("sources", {}).values():
        input_reference(settings, "path")
    for name, step in configuration["steps"].items():
        if step["type"] == "excel_table":
            input_reference(step, "source_path")
        elif step["type"] == "excel_report":
            template = reference_path(source, step["template_path"])
            if not template.is_relative_to(source.resolve()):
                local = destination / "_templates" / f"{name}.xlsx"
                local.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(template, local)
                step["template_path"] = str(local.relative_to(destination))
            else:
                step["template_path"] = str(template.relative_to(source.resolve()))
        elif step["type"] == "dbt_table":
            project = reference_path(source, step.get("project_dir", "dbt"))
            if not project.is_relative_to(source.resolve()):
                local = destination / "_dbt" / name
                _copy_files(project, local)
                step["project_dir"] = str(local.relative_to(destination))
            else:
                step["project_dir"] = str(project.relative_to(source.resolve()))
    return configuration
