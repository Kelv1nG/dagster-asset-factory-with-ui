"""Report definitions can live on a shared drive while execution stays local."""

import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from copy import deepcopy
from datetime import date
from pathlib import Path
from uuid import uuid4

import yaml

from report_workbench.addons import AddOnRegistry, load_registry
from report_workbench.configuration import (
    COMPONENT,
    SCHEMA_VERSION,
    Compatibility,
    compatibility,
    inspect_definition,
    read_configuration,
)
from report_workbench.output_layout import DEFAULT_TEMPLATE
from report_workbench.periods import PeriodType, ReportPeriod
from report_workbench.report_workspace import identifier, table_identifier

IGNORED = {"target", "logs", "__pycache__", ".git"}
WORKBENCH_TARGETS_MARKER = "# Report Workbench owns the SQL destinations below.\n"
WORKBENCH_EXACT_SCHEMA = "report_workbench_exact_schema"
WORKBENCH_SCHEMA_MACRO = """{% macro generate_schema_name(custom_schema_name, node) -%}
{%- if node.config.meta.get('report_workbench_exact_schema') -%}
    {{ custom_schema_name | trim }}
{%- elif custom_schema_name is none -%}
    {{ target.schema }}
{%- else -%}
    {{ target.schema }}_{{ custom_schema_name | trim }}
{%- endif -%}
{%- endmacro %}
"""


class ReportConflict(ValueError):
    """The report changed after it was opened or another writer is saving it."""


@contextmanager
def report_lock(folder: Path) -> Iterator[None]:
    """Serialize app saves; the OS releases the lock if a process exits."""
    with (folder / ".workbench-save.lock").open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ReportConflict(
                "Another analyst is saving this report. Reload and try again."
            ) from error
        # Closing the handle releases its lock on both supported platforms.
        yield


@contextmanager
def report_read_lock(folder: Path) -> Iterator[None]:
    """Avoid opening a bundle halfway through a save, including on read-only shares."""
    path = folder / ".workbench-save.lock"
    if not path.exists():
        yield
        # The first save creates this permanent marker before editing any files.
        if path.exists():
            raise ReportConflict("The report is being saved. Reload and try again.")
        return
    with path.open("rb") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBRLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError as error:
            raise ReportConflict(
                "The report is being saved. Reload and try again."
            ) from error
        yield


def atomic_text(path: Path, content: str, *, create_parent: bool = True) -> None:
    """Replace a single authored file without exposing a partially written file."""
    if create_parent:
        path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".workbench-{uuid4().hex}.tmp")
    try:
        temporary.write_text(content, encoding="utf-8")
        if path.exists():
            shutil.copymode(path, temporary)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def bundle_files(folder: Path) -> Iterator[Path]:
    """Skip runtime artifacts and editor lock files when copying a report."""

    def walk(directory: Path, ancestors: set[Path]) -> Iterator[Path]:
        resolved = directory.resolve()
        if resolved in ancestors:
            raise ValueError("Report dependencies contain a directory link cycle")
        for path in sorted(directory.iterdir()):
            relative = path.relative_to(folder)
            if (
                path.name in IGNORED
                or path.name.startswith((".~", "~$", ".workbench-"))
                or path.name.endswith(".tmp")
            ):
                continue
            if (
                not path.resolve().is_relative_to(folder.resolve())
                and "dbt_packages" not in relative.parts
            ):
                raise ValueError(
                    "Use configured external paths instead of symlinks out of a report folder"
                )
            if path.is_dir():
                yield from walk(path, ancestors | {resolved})
            elif path.is_file():
                yield path

    yield from walk(folder, set())


def reference_path(folder: Path, value: str) -> Path:
    """Resolve authored paths using the same home expansion as execution."""
    return (folder / Path(value).expanduser()).resolve()


def model_path(folder: Path, step: dict) -> Path:
    model = identifier(step["dbt_model"])
    path = (
        folder / step.get("project_dir", "dbt") / "models" / f"{model}.sql"
    ).resolve()
    if not path.is_relative_to(folder.resolve()):
        raise ValueError("The SQL editor supports models inside the report folder")
    return path


def model_key(folder: Path, step: dict) -> tuple[str, str]:
    """Identify a dbt model by its project and case-insensitive model name."""
    project = reference_path(folder, step.get("project_dir", "dbt"))
    return str(project).casefold(), str(step["dbt_model"]).casefold()


def existing_model_keys(source: Path, destination: Path) -> set[tuple[str, str]]:
    """Map a bundle's authored models to their paths in a copy."""
    keys = set()
    for name, step in read_configuration(source)["steps"].items():
        if step["type"] != "dbt_table":
            continue
        project = reference_path(source, step.get("project_dir", "dbt"))
        target = (
            destination / project.relative_to(source.resolve())
            if project.is_relative_to(source.resolve())
            else destination / "_dbt" / name
        )
        keys.add((str(target.resolve()).casefold(), str(step["dbt_model"]).casefold()))
    return keys


def sql_model_writes(
    folder: Path,
    configuration: dict,
    sql: dict,
    previous: set[tuple[str, str]],
) -> list[tuple[Path, str]]:
    """Resolve editor writes without claiming another model's file."""
    chosen: dict[tuple[str, str], str] = {}
    writes = []
    for name, step in configuration["steps"].items():
        if step["type"] != "dbt_table":
            continue
        project, model = model_key(folder, step)
        key = (project, model)
        if key in chosen:
            raise ValueError(
                f"SQL model collision: {step['dbt_model']!r} is used by both {chosen[key]!r} and {name!r}"
            )
        chosen[key] = name
        if name not in sql:
            continue
        path = model_path(folder, step)
        if key not in previous:
            models = reference_path(folder, step.get("project_dir", "dbt")) / "models"
            if models.is_dir() and any(
                candidate.is_file()
                and candidate.suffix.casefold() == ".sql"
                and candidate.stem.casefold() == model
                for candidate in models.rglob("*")
            ):
                raise ValueError(
                    f"SQL model {step['dbt_model']!r} already exists in this dbt project"
                )
        writes.append((path, str(sql[name])))
    return writes


def default_dbt_scaffold(folder: Path, configuration: dict) -> list[tuple[Path, str]]:
    """Prepare a default project only when a report-local dbt step needs one."""
    project = (folder / "dbt").resolve()
    if not any(
        step["type"] == "dbt_table"
        and reference_path(folder, step.get("project_dir", "dbt")) == project
        for step in configuration["steps"].values()
    ):
        return []
    project_file, profile_file = project / "dbt_project.yml", project / "profiles.yml"
    if project_file.exists() and profile_file.exists():
        return []
    if project_file.exists() or profile_file.exists():
        raise ValueError(
            "The report's dbt folder needs both dbt_project.yml and profiles.yml"
        )
    report_id = identifier(configuration["report_id"])
    project_config = {
        "name": report_id,
        "version": "1.0.0",
        "config-version": 2,
        "profile": "report",
        "model-paths": ["models"],
        "models": {report_id: {"+materialized": "table"}},
    }
    profile_config = {
        "report": {
            "target": "local",
            "outputs": {
                "local": {
                    "type": "duckdb",
                    "path": "{{ var('duckdb_path', 'data.duckdb') }}",
                    "schema": "processed",
                    "threads": 1,
                }
            },
        }
    }
    return [
        (project_file, yaml.safe_dump(project_config, sort_keys=False)),
        (profile_file, yaml.safe_dump(profile_config, sort_keys=False)),
    ]


def authored_dbt_naming(
    project: Path, project_config: dict, macro: Path, properties: Path
) -> tuple[bool, set[str]]:
    """Find naming controls in other files before adding app-owned dbt config."""
    custom_macro = (
        macro.is_file() and macro.read_text(encoding="utf-8") != WORKBENCH_SCHEMA_MACRO
    )
    described_models = set()
    for relative in project_config.get("macro-paths", ["macros"]):
        root = (project / relative).resolve()
        if not root.is_relative_to(project.resolve()):
            return True, described_models
        if not root.is_dir():
            continue
        for path in root.rglob("*.sql"):
            if path.resolve() == macro.resolve():
                continue
            if not path.resolve().is_relative_to(project.resolve()):
                return True, described_models
            if re.search(
                r"\{%-?\s*macro\s+generate_schema_name\s*\(",
                path.read_text(encoding="utf-8"),
            ):
                custom_macro = True
    for relative in project_config.get("model-paths", ["models"]):
        root = (project / relative).resolve()
        if not root.is_relative_to(project.resolve()):
            return True, described_models
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if path.suffix.casefold() not in {".yml", ".yaml"}:
                continue
            if path.resolve() == properties.resolve():
                continue
            if not path.resolve().is_relative_to(project.resolve()):
                return True, described_models
            try:
                document = yaml.safe_load(path.read_text(encoding="utf-8"))
            except yaml.YAMLError:
                return True, described_models
            if isinstance(document, dict) and isinstance(document.get("models"), list):
                described_models.update(
                    entry["name"]
                    for entry in document["models"]
                    if isinstance(entry, dict) and isinstance(entry.get("name"), str)
                )
    return custom_macro, described_models


def without_workbench_destination(entry: dict) -> dict | None:
    """Remove generated naming fields while keeping authored model properties."""
    retired = deepcopy(entry)
    config = retired.get("config") or {}
    meta = config.get("meta") or {}
    config.pop("schema", None)
    config.pop("alias", None)
    meta.pop(WORKBENCH_EXACT_SCHEMA, None)
    if meta:
        config["meta"] = meta
    else:
        config.pop("meta", None)
    if config:
        retired["config"] = config
    else:
        retired.pop("config", None)
    return retired if set(retired) != {"name"} else None


def dbt_target_writes(
    folder: Path, configuration: dict, scaffold: list[tuple[Path, str]]
) -> list[tuple[Path, str | None]]:
    """Keep explicit SQL destinations in app-owned model properties.

    Existing project YAML is left intact. A custom schema macro or a properties
    filename collision makes that project author-controlled; runtime checks the
    materialized relation against the declared destination.
    """
    planned = dict(scaffold)
    default_project = (folder / "dbt").resolve()
    projects: dict[Path, list[dict]] = {default_project: []}
    for step in configuration["steps"].values():
        if step["type"] != "dbt_table":
            continue
        project = reference_path(folder, step.get("project_dir", "dbt"))
        if project == default_project:
            projects.setdefault(project, []).append(step)

    writes: list[tuple[Path, str | None]] = []
    for project, steps in projects.items():
        project_file = project / "dbt_project.yml"
        if project_file in planned:
            project_text = planned[project_file]
        elif project_file.is_file():
            project_text = project_file.read_text(encoding="utf-8")
        else:
            continue
        try:
            project_config = yaml.safe_load(project_text)
        except yaml.YAMLError:
            continue
        if not isinstance(project_config, dict):
            continue
        if "models" not in project_config.get(
            "model-paths", ["models"]
        ) or "macros" not in project_config.get("macro-paths", ["macros"]):
            continue

        macro = project / "macros/generate_schema_name.sql"
        properties = project / "models/workbench_targets.yml"
        existing_text = (
            properties.read_text(encoding="utf-8") if properties.exists() else None
        )
        if existing_text is not None and not existing_text.startswith(
            WORKBENCH_TARGETS_MARKER
        ):
            continue
        try:
            document = (
                yaml.safe_load(existing_text)
                if existing_text is not None
                else {"version": 2, "models": []}
            )
        except yaml.YAMLError:
            continue
        model_entries = document.get("models") if isinstance(document, dict) else None
        if (
            not isinstance(document, dict)
            or document.get("version") != 2
            or not isinstance(model_entries, list)
        ):
            continue

        targets = {}
        for step in steps:
            if step.get("target_table") is None:
                continue
            table_identifier(step["target_table"])
            targets[identifier(step["dbt_model"])] = tuple(
                step["target_table"].split(".")
            )
        custom_macro, described_models = authored_dbt_naming(
            project, project_config, macro, properties
        )
        managed_targets = (
            {}
            if custom_macro
            else {
                model: target
                for model, target in targets.items()
                if model not in described_models
            }
        )

        updated_models = []
        configured = set()
        collision = False
        for entry in model_entries:
            if not isinstance(entry, dict):
                collision = True
                break
            model = entry.get("name")
            config = entry.get("config") or {}
            meta = config.get("meta") or {} if isinstance(config, dict) else {}
            if not isinstance(meta, dict):
                collision = True
                break
            if not meta.get(WORKBENCH_EXACT_SCHEMA):
                if model in managed_targets:
                    collision = True
                    break
                updated_models.append(entry)
                continue
            if custom_macro or model in described_models:
                retired = without_workbench_destination(entry)
                if retired is not None:
                    if model in described_models:
                        raise ValueError(
                            f"Model properties for {model!r} are defined in both "
                            "workbench_targets.yml and another model YAML file. "
                            "Move authored fields into one file before saving."
                        )
                    updated_models.append(retired)
                continue
            entry = deepcopy(entry)
            config = entry.get("config") or {}
            meta = config.get("meta") or {}
            if model in managed_targets:
                schema, table = managed_targets[model]
                config.update({"schema": schema, "alias": table})
                meta[WORKBENCH_EXACT_SCHEMA] = True
                config["meta"] = meta
                entry["config"] = config
                configured.add(model)
                updated_models.append(entry)
            else:
                retired = without_workbench_destination(entry)
                if retired is not None:
                    updated_models.append(retired)
        if collision:
            continue
        for model, (schema, table) in managed_targets.items():
            if model not in configured:
                updated_models.append(
                    {
                        "name": model,
                        "config": {
                            "schema": schema,
                            "alias": table,
                            "meta": {WORKBENCH_EXACT_SCHEMA: True},
                        },
                    }
                )
        document["models"] = updated_models
        remove_owned_macro = (
            custom_macro
            and macro.is_file()
            and macro.read_text(encoding="utf-8") == WORKBENCH_SCHEMA_MACRO
        )
        if not updated_models and set(document) == {"version", "models"}:
            if existing_text is not None:
                writes.append((properties, None))
            if remove_owned_macro:
                writes.append((macro, None))
            continue
        content = WORKBENCH_TARGETS_MARKER + yaml.safe_dump(document, sort_keys=False)
        if content != existing_text:
            writes.append((properties, content))
        if managed_targets and not macro.exists():
            writes.append((macro, WORKBENCH_SCHEMA_MACRO))
        elif remove_owned_macro:
            writes.append((macro, None))
    return writes


def write_reversible(files: list[tuple[Path, str | None]]) -> None:
    """Restore every prior byte when a multi-file report save fails."""
    before = {path: path.read_bytes() if path.exists() else None for path, _ in files}
    written = []
    try:
        for path, content in files:
            if content is None:
                path.unlink(missing_ok=True)
            else:
                atomic_text(path, content)
            written.append(path)
    except Exception:
        for path in reversed(written):
            previous = before[path]
            if previous is None:
                path.unlink(missing_ok=True)
                continue
            temporary = path.with_name(f".workbench-{uuid4().hex}.tmp")
            try:
                temporary.write_bytes(previous)
                if path.exists():
                    shutil.copymode(path, temporary)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        raise


def write_scaffold(files: list[tuple[Path, str]]) -> None:
    """Publish the new project pair, removing a partial pair after failure."""
    created = []
    try:
        for path, content in files:
            if path.exists():
                raise ReportConflict(
                    "The dbt project changed while this report was open"
                )
            atomic_text(path, content)
            created.append(path)
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def revision(folder: Path) -> str:
    """Fingerprint the bundle and any externally referenced templates/projects."""
    files = {str(path.relative_to(folder)): path for path in bundle_files(folder)}
    configuration = read_configuration(folder)
    for step in configuration["steps"].values():
        if step["type"] == "excel_report":
            path = reference_path(folder, step["template_path"])
            if not path.is_relative_to(folder.resolve()):
                files[f"template:{path}"] = path
        elif step["type"] == "dbt_table":
            project = reference_path(folder, step.get("project_dir", "dbt"))
            if not project.is_relative_to(folder.resolve()) and project.is_dir():
                for path in bundle_files(project):
                    files[f"project:{path}"] = path
    digest = hashlib.sha256()
    for name, path in sorted(files.items()):
        digest.update(name.encode())
        digest.update(b"\0")
        if path.exists():
            with path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
        else:
            digest.update(b"missing")
    return digest.hexdigest()


def configuration_yaml(configuration: dict) -> str:
    """Serialize the same Dagster definition for validation, creation and saving."""
    compatibility(configuration).require_current()
    return yaml.safe_dump(
        {
            "type": COMPONENT,
            "attributes": configuration,
        },
        sort_keys=False,
    )


def write_configuration(folder: Path, configuration: dict) -> None:
    atomic_text(
        folder / "defs.yaml",
        configuration_yaml(configuration),
        create_parent=False,
    )


def copy_bundle(
    source: Path, destination: Path, data: dict, expected_revision: str | None = None
) -> dict:
    """Copy authored files and preserve the meaning of relative external paths."""
    copied = False
    try:
        with report_read_lock(source):
            result = _copy_bundle(source, destination, data, expected_revision)
            copied = True
        return result
    except Exception:
        if copied:
            shutil.rmtree(destination)
        raise


def _copy_bundle(
    source: Path, destination: Path, data: dict, expected_revision: str | None
) -> dict:
    if destination.resolve().is_relative_to(source.resolve()):
        raise ValueError("A report folder cannot contain its sandbox run directory")
    before = revision(source)
    if expected_revision is not None and before != expected_revision:
        raise ReportConflict(
            "The report changed before the run started. Reload and try again."
        )
    destination.mkdir(parents=True, exist_ok=False)
    try:
        for path in bundle_files(source):
            if path.name == "defs.yaml":
                continue
            target = destination / path.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        configuration = deepcopy(data["configuration"])
        configuration["storage_path"] = None

        def input_reference(settings: dict, key: str) -> None:
            if settings.get(key):
                path = reference_path(source, settings[key])
                settings[key] = (
                    str(path.relative_to(source.resolve()))
                    if path.is_relative_to(source.resolve())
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
                    for path in bundle_files(project):
                        target = local / path.relative_to(project)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(path, target)
                    step["project_dir"] = str(local.relative_to(destination))
                else:
                    step["project_dir"] = str(project.relative_to(source.resolve()))
        model_writes = sql_model_writes(
            destination,
            configuration,
            data.get("sql", {}),
            existing_model_keys(source, destination),
        )
        scaffold = default_dbt_scaffold(destination, configuration)
        targets = dbt_target_writes(destination, configuration, scaffold)
        write_scaffold(scaffold)
        write_reversible(targets)
        for path, content in model_writes:
            atomic_text(path, content)
        atomic_text(destination / ".ui-layout.json", json.dumps(data.get("layout", {})))
        if revision(source) != before:
            raise ReportConflict(
                "The report changed while being copied. Reload and try again."
            )
        # Catalogs discover new reports only after the complete bundle is ready.
        write_configuration(destination, configuration)
        return configuration
    except Exception:
        shutil.rmtree(destination)
        raise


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
        from report_workbench.output_settings import validate_policy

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
                    reports.append(
                        {
                            "id": path.parent.name,
                            "location": location,
                            "compatibility": status.public(),
                            "steps": len(configuration.get("steps", {})),
                            "period_type": configuration.get("period_type", "monthly"),
                            **(
                                {"variants": configuration["variants"]}
                                if configuration.get("variants")
                                else {}
                            ),
                        }
                    )
            except (OSError, ValueError, KeyError, yaml.YAMLError) as error:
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

            def check_revision() -> None:
                if not expected or revision(folder) != expected:
                    raise ReportConflict(
                        "This report changed since you opened it. Reload it or save your draft as a local copy."
                    )

            check_revision()
            configuration = data["configuration"]
            compatibility(configuration).require_current()
            configuration.setdefault("steps", {})
            if configuration["report_id"] != report_id:
                raise ValueError("Save a copy to use a different report ID")
            saved = read_configuration(folder)
            if (
                configuration.get("storage_path") is not None
                and configuration.get("output_storage") is None
            ):
                raise ValueError(
                    "Use the sandbox's default output storage in this prototype"
                )
            validate(configuration)
            old_keys = {key.casefold(): key for key in saved.get("variants", [])}
            for key in configuration.get("variants", []):
                if old_keys.get(key.casefold(), key) != key:
                    raise ValueError(
                        "Keep the spelling of existing variant keys; case-only renames can collide on Windows"
                    )
            from report_workbench.report_delivery import delivery_destinations

            sample_period = ReportPeriod.containing(
                date(2026, 12, 1), configuration.get("period_type", "monthly")
            ).key
            for variant in configuration.get("variants") or [None]:
                delivery_destinations(
                    configuration, sample_period, None, variant=variant
                )
            if (
                configuration.get("output_storage") is not None
                or saved.get("output_storage") is not None
            ):
                from report_workbench.output_settings import validate_policy

                validate_policy(
                    self,
                    self.settings,
                    (sample_period,),
                    focus=(report_id, location),
                    draft=configuration,
                )
            previous = {
                model_key(folder, step)
                for step in saved["steps"].values()
                if step["type"] == "dbt_table"
            }
            models = sql_model_writes(
                folder, configuration, data.get("sql", {}), previous
            )
            scaffold = default_dbt_scaffold(folder, configuration)
            targets = dbt_target_writes(folder, configuration, scaffold)
            layout = json.dumps(data.get("layout", {}))
            check_revision()
            write_scaffold(scaffold)
            try:
                write_reversible(
                    [
                        *targets,
                        *models,
                        (folder / ".ui-layout.json", layout),
                        (folder / "defs.yaml", configuration_yaml(configuration)),
                    ]
                )
            except Exception:
                for path, _ in scaffold:
                    path.unlink(missing_ok=True)
                raise
            return self._read(report_id, location)
