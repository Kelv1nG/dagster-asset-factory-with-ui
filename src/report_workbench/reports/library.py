"""Coordinate access to the local and shared report catalogs."""

import json
import os
import shutil
from collections.abc import Callable
from contextlib import suppress
from copy import deepcopy
from pathlib import Path

from report_workbench.addons import AddOnRegistry, load_registry
from report_workbench.domain.identifiers import identifier
from report_workbench.domain.periods import PeriodType
from report_workbench.outputs.layout import DEFAULT_TEMPLATE
from report_workbench.reports.bundles import copy_bundle
from report_workbench.reports.configuration import (
    COMPONENT,
    SCHEMA_VERSION,
    Compatibility,
    compatibility,
    configuration_yaml,
    inspect_definition,
    read_configuration,
    validate_save,
    write_configuration,
)
from report_workbench.reports.dbt import (
    WORKBENCH_EXACT_SCHEMA,
    WORKBENCH_SCHEMA_MACRO,
    WORKBENCH_TARGETS_MARKER,
    authored_dbt_naming,
    dbt_target_writes,
    default_dbt_scaffold,
    existing_model_keys,
    model_key,
    model_path,
    plan_dbt_writes,
    sql_model_writes,
    without_workbench_destination,
)
from report_workbench.reports.transactions import (
    IGNORED,
    ReportConflict,
    bundle_files,
    check_revision,
    report_lock,
    report_read_lock,
    revision,
    write_reversible,
    write_scaffold,
)
from report_workbench.runtime.filesystem import atomic_text

# Existing callers can still import these helpers from the library.
__all__ = [
    "COMPONENT",
    "IGNORED",
    "SCHEMA_VERSION",
    "WORKBENCH_EXACT_SCHEMA",
    "WORKBENCH_SCHEMA_MACRO",
    "WORKBENCH_TARGETS_MARKER",
    "ReportConflict",
    "ReportLibrary",
    "authored_dbt_naming",
    "bundle_files",
    "configuration_yaml",
    "copy_bundle",
    "dbt_target_writes",
    "default_dbt_scaffold",
    "existing_model_keys",
    "model_key",
    "model_path",
    "report_lock",
    "report_read_lock",
    "revision",
    "sql_model_writes",
    "without_workbench_destination",
    "write_configuration",
    "write_reversible",
    "write_scaffold",
]


class ReportLibrary:
    def __init__(self, workspace: Path, *, addons: AddOnRegistry | None = None):
        self.workspace = workspace
        self.addons = addons if addons is not None else load_registry()
        self.local = workspace / "reports"
        self.settings_path = workspace / "settings.json"
        self.settings = {
            "shared_reports_path": None,
            "default_location": "local",
            "output_root": None,
            "output_template": DEFAULT_TEMPLATE,
        }
        if self.settings_path.exists():
            self.settings.update(
                json.loads(self.settings_path.read_text(encoding="utf-8"))
            )

    def configure(self, settings: dict) -> dict:
        from report_workbench.outputs.settings import validate_policy

        if "shared_reports_path" in settings and "default_location" not in settings:
            settings = {
                **settings,
                "default_location": "shared"
                if settings["shared_reports_path"]
                else "local",
            }
        settings = {**self.settings, **settings}
        shared = str(settings.get("shared_reports_path") or "").strip()
        location = settings.get("default_location", "shared" if shared else "local")
        if location not in {"shared", "local"}:
            raise ValueError("Choose Shared or Local for the default report location")
        if shared:
            path = Path(shared).expanduser().resolve()
            if not path.is_dir():
                raise ValueError(
                    "The shared reports folder must exist and be accessible from this computer"
                )
            if path == self.local:
                raise ValueError(
                    "Choose a shared reports folder different from the local reports folder"
                )
            shared = str(path)
        elif location == "shared":
            raise ValueError(
                "Set a shared reports folder before choosing Shared as the default"
            )
        proposed = {
            **settings,
            "shared_reports_path": shared or None,
            "default_location": location,
        }
        policy = validate_policy(self, proposed)
        proposed["output_root"] = (
            str(policy.root) if proposed.get("output_root") else None
        )
        proposed["output_template"] = policy.template
        atomic_text(self.settings_path, json.dumps(proposed, indent=2))
        self.settings = proposed
        return self.describe()

    def describe(self) -> dict:
        return {
            **self.settings,
            "local_reports_path": str(self.local),
            "default_output_root": str(self.workspace / "output"),
        }

    def root(self, location: str) -> Path:
        if location == "local":
            return self.local
        if location != "shared" or not self.settings["shared_reports_path"]:
            raise ValueError("Configure a shared reports folder first")
        path = Path(self.settings["shared_reports_path"])
        if not path.is_dir():
            raise ValueError(
                "The shared reports folder is unavailable. Use a local report or reconnect the share."
            )
        return path

    def folder(self, report_id: str, location: str) -> Path:
        identifier(report_id)
        return self._definition_folder(report_id, location)

    def _definition_folder(self, report_id: str, location: str) -> Path:
        if (
            not report_id
            or Path(report_id).name != report_id
            or report_id in (".", "..")
            or ":" in report_id
        ):
            raise ValueError("Invalid report folder")
        root = self.root(location)
        path = root / report_id
        if (
            path.resolve().parent != root.resolve()
            or (path / "defs.yaml").resolve().parent != path.resolve()
            or not (path / "defs.yaml").is_file()
        ):
            raise ValueError("Report does not exist in the selected location")
        return path

    def catalog(self) -> tuple[list[dict], list[str]]:
        reports, warnings = [], []
        locations = [str(self.settings["default_location"])]
        locations += [
            location for location in ("local", "shared") if location not in locations
        ]
        for location in locations:
            if location == "shared" and not self.settings["shared_reports_path"]:
                continue
            try:
                root = self.root(location)
                for path in sorted(root.glob("*/defs.yaml")):
                    try:
                        folder = self.folder(path.parent.name, location)
                        status, configuration = inspect_definition(folder)
                    except (ValueError, OSError) as error:
                        status, configuration = (
                            Compatibility("invalid", None, str(error)),
                            {},
                        )
                    if status.status != "current":
                        configuration = {}
                    from report_workbench.domain.sharing import shared_ids

                    reports.append(
                        {
                            "id": path.parent.name,
                            "location": location,
                            "compatibility": status.public(),
                            "steps": len(configuration.get("steps", {})),
                            **(
                                {"has_shared_assets": True}
                                if shared_ids(configuration)
                                else {}
                            ),
                            "period_type": configuration.get("period_type", "monthly"),
                            **(
                                {"variants": configuration["variants"]}
                                if configuration.get("variants")
                                else {}
                            ),
                        }
                    )
            except (OSError, ValueError, KeyError) as error:
                warnings.append(str(error))
        return reports, warnings

    def inspect(self, report_id: str, location: str) -> dict:
        folder = self._definition_folder(report_id, location)
        with report_read_lock(folder):
            status, _ = inspect_definition(folder)
            try:
                identifier(report_id)
            except ValueError as error:
                status = Compatibility("invalid", status.stored, str(error))
            path = folder / "defs.yaml"
            with path.open("rb") as stream:
                text = stream.read(256_001)
            return {
                "path": str(path),
                "compatibility": status.public(),
                "text": text[:256_000].decode("utf-8", errors="replace"),
                "truncated": len(text) > 256_000,
            }

    def read(self, report_id: str, location: str) -> dict:
        with report_read_lock(self.folder(report_id, location)):
            return self._read(report_id, location)

    def _read(self, report_id: str, location: str) -> dict:
        folder = self.folder(report_id, location)
        before = revision(folder)
        configuration = read_configuration(folder)
        sql = {}
        for name, step in configuration["steps"].items():
            if step["type"] == "dbt_table":
                try:
                    path = model_path(folder, step)
                    sql[name] = (
                        path.read_text(encoding="utf-8") if path.exists() else ""
                    )
                except ValueError:
                    pass
        layout = folder / ".ui-layout.json"
        result = {
            "configuration": configuration,
            "sql": sql,
            "layout": json.loads(layout.read_text(encoding="utf-8"))
            if layout.exists()
            else {},
            "revision": before,
            "location": location,
            "path": str(folder),
            "writable": os.access(folder, os.W_OK)
            and os.access(folder / "defs.yaml", os.W_OK),
        }
        if revision(folder) != before:
            raise ReportConflict(
                "The report changed while opening it. Reload and try again."
            )
        return result

    def create(
        self,
        report_id: str,
        location: str,
        validate: Callable[[dict], None],
        *,
        period_type: PeriodType = "monthly",
    ) -> dict:
        """Publish a configurable starter without inheriting an existing bundle."""
        identifier(report_id)
        destination = self.root(location) / report_id
        configuration = {
            "schema_version": SCHEMA_VERSION,
            "report_id": report_id,
            "period_type": period_type,
            "storage_path": None,
            "sources": {
                "workbook": {"path": "source.xlsx", "filename_mode": "original"}
            },
            "steps": {
                "raw": {
                    "type": "excel_table",
                    "source": "workbook",
                    "sheet": "Sheet1",
                    "columns": ["Column1"],
                    "target_table": "inputs.data",
                },
                "report": {
                    "type": "excel_report",
                    "depends_on": ["raw"],
                    "template_path": "template.xlsx",
                    "output_filename": f"{report_id}.xlsx",
                },
            },
        }
        validate(configuration)
        try:
            destination.mkdir(exist_ok=False)
        except FileExistsError as error:
            raise ValueError(
                "A report with that ID already exists in the destination folder"
            ) from error
        try:
            # Catalogs discover the report only after its configuration is complete.
            write_configuration(destination, configuration)
        except Exception:
            with suppress(FileNotFoundError):
                shutil.rmtree(destination)
            raise
        return {"id": report_id, "location": location}

    def save(
        self,
        report_id: str,
        data: dict,
        location: str,
        validate: Callable[[dict], None],
    ) -> dict:
        folder = self.folder(report_id, location)
        expected = data.get("revision")
        with report_lock(folder):
            check_revision(folder, expected)
            saved = read_configuration(folder)
            configuration = data["configuration"]
            validate_save(
                configuration,
                saved,
                report_id=report_id,
                location=location,
                library=self,
                validate=validate,
            )
            from report_workbench.domain.sharing import validate_sharing

            validate_sharing(configuration, data.get("sql"))
            previous = {
                model_key(folder, step)
                for step in saved["steps"].values()
                if step["type"] == "dbt_table"
            }
            dbt = plan_dbt_writes(folder, configuration, data.get("sql", {}), previous)
            changes = [
                *dbt.changes,
                (folder / ".ui-layout.json", json.dumps(data.get("layout", {}))),
                (folder / "defs.yaml", configuration_yaml(configuration)),
            ]
            check_revision(folder, expected)
            write_reversible(changes, create_only=dbt.scaffold)
            return self._read(report_id, location)

    def duplicate(
        self,
        report_id: str,
        copy_from: str,
        copy_from_location: str,
        location: str,
        validate: Callable[[dict], None],
        *,
        draft: dict | None = None,
    ) -> dict:
        """Create an independent editable copy without inheriting delivery settings."""
        identifier(report_id)
        source = self.folder(copy_from, copy_from_location)
        destination = self.root(location) / report_id
        if destination.exists():
            raise ValueError(
                "A report with that ID already exists in the destination folder"
            )
        if draft is not None:
            read_configuration(source)
            compatibility(draft["configuration"]).require_current()
        data = draft or self.read(copy_from, copy_from_location)
        # Copy dictionaries without mutating the caller's unsaved draft.
        data = deepcopy(data)
        data["configuration"]["report_id"] = report_id
        data["configuration"]["storage_path"] = None
        for step in data["configuration"]["steps"].values():
            if step["type"] == "excel_report":
                step.pop("delivery_folder", None)
        validate(data["configuration"])
        try:
            copy_bundle(source, destination, data)
        except FileExistsError as error:
            raise ValueError(
                "A report with that ID already exists in the destination folder"
            ) from error
        return {"id": report_id, "location": location}
