"""Plan report-local dbt changes without modifying authored files."""

import hashlib
import json
import re
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

import yaml

from report_workbench.domain.identifiers import identifier, table_identifier
from report_workbench.reports.configuration import read_configuration
from report_workbench.runtime.filesystem import reference_path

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


@dataclass(frozen=True)
class DbtWrites:
    """New project files must never overwrite an existing project or profile."""

    scaffold: list[tuple[Path, str]]
    changes: list[tuple[Path, str | None]]


def plan_dbt_writes(
    folder: Path, configuration: dict, sql: dict, previous: set[tuple[str, str]]
) -> DbtWrites:
    models = sql_model_writes(folder, configuration, sql, previous)
    scaffold = default_dbt_scaffold(folder, configuration)
    targets = dbt_target_writes(folder, configuration, scaffold)
    cleanup = _managed_model_changes(folder, configuration, previous, models)
    return DbtWrites(scaffold, [*targets, *models, *cleanup])


def _sql_digest(text: str) -> str:
    # The editor and Python's text I/O can use different line endings.
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def _managed_model_changes(
    folder: Path,
    configuration: dict,
    previous: set[tuple[str, str]],
    writes: list[tuple[Path, str]],
) -> list[tuple[Path, str | None]]:
    """Retire only unchanged SQL created by the editor in the default project."""
    index = folder / ".ui-sql-models.json"
    if not writes and not index.exists():
        return []
    project = folder.resolve() / "dbt"
    models = project / "models"
    if models.resolve() != models:
        return []

    tracked = json.loads(index.read_text(encoding="utf-8")) if index.exists() else {}
    if not isinstance(tracked, dict):
        raise TypeError(f"Invalid SQL ownership data in {index.name}")
    active = {
        model_key(folder, step)
        for step in configuration["steps"].values()
        if step["type"] == "dbt_table"
    }
    changes: list[tuple[Path, str | None]] = []
    retained: dict[Path, str] = {}
    for name, digest in tracked.items():
        path = models / f"{identifier(name)}.sql"
        key = (str(project).casefold(), name.casefold())
        if key not in previous or path.is_symlink() or not path.is_file():
            continue
        if _sql_digest(path.read_text(encoding="utf-8")) != digest:
            continue  # An outside edit transfers ownership to the author.
        if key in active:
            retained[path] = digest
        else:
            changes.append((path, None))

    for path, text in writes:
        if path.parent == models and (not path.exists() or path in retained):
            retained[path] = _sql_digest(text)
    updated = {path.stem: digest for path, digest in retained.items()}
    if updated != tracked:
        changes.append(
            (index, json.dumps(updated, sort_keys=True) if updated else None)
        )
    return changes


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
            for candidate in models.rglob("*"):
                if (
                    candidate.suffix.casefold() == ".sql"
                    and candidate.stem.casefold() == model
                    and candidate.is_file()
                ):
                    raise ValueError(
                        f"SQL model {step['dbt_model']!r} already exists in this dbt project "
                        f"at {candidate.relative_to(models.parent)}. Choose a different model "
                        "name or, if the file is unused, move it outside the models folder."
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


def _project_settings(
    project_file: Path, scaffold: list[tuple[Path, str]]
) -> dict | None:
    """Only manage the default models and macros directories."""
    text = dict(scaffold).get(project_file)
    if text is None:
        if not project_file.is_file():
            return None
        text = project_file.read_text(encoding="utf-8")
    try:
        settings = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    if not isinstance(settings, dict):
        return None
    if "models" not in settings.get("model-paths", ["models"]):
        return None
    if "macros" not in settings.get("macro-paths", ["macros"]):
        return None
    return settings


def _target_document(text: str | None) -> dict | None:
    """Leave unmarked and unrecognized model properties untouched."""
    if text is None:
        return {"version": 2, "models": []}
    if not text.startswith(WORKBENCH_TARGETS_MARKER):
        return None
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    if (
        not isinstance(document, dict)
        or document.get("version") != 2
        or not isinstance(document.get("models"), list)
    ):
        return None
    return document


def _merge_targets(
    entries: list, targets: dict[str, tuple[str, str]], described_models: set[str]
) -> list[dict] | None:
    """Preserve authored fields, returning None if a target would overwrite them."""
    updated = []
    configured = set()
    for entry in entries:
        if not isinstance(entry, dict):
            return None
        model = entry.get("name")
        config = entry.get("config") or {}
        meta = (config.get("meta") or {}) if isinstance(config, dict) else {}
        if not isinstance(meta, dict):
            return None
        if not meta.get(WORKBENCH_EXACT_SCHEMA):
            if model in targets:
                return None
            updated.append(entry)
            continue

        if model not in targets:
            retired = without_workbench_destination(entry)
            if retired is None:
                continue
            if model in described_models:
                raise ValueError(
                    f"Model properties for {model!r} are defined in both "
                    "workbench_targets.yml and another model YAML file. "
                    "Move authored fields into one file before saving."
                )
            updated.append(retired)
            continue

        schema, table = targets[model]
        changed = deepcopy(entry)
        changed["config"].update({"schema": schema, "alias": table})
        changed["config"]["meta"][WORKBENCH_EXACT_SCHEMA] = True
        configured.add(model)
        updated.append(changed)

    for model, (schema, table) in targets.items():
        if model not in configured:
            updated.append(
                {
                    "name": model,
                    "config": {
                        "schema": schema,
                        "alias": table,
                        "meta": {WORKBENCH_EXACT_SCHEMA: True},
                    },
                }
            )
    return updated


def dbt_target_writes(
    folder: Path, configuration: dict, scaffold: list[tuple[Path, str]]
) -> list[tuple[Path, str | None]]:
    """Plan only app-owned properties and macros in the report's default project."""
    project = (folder / "dbt").resolve()
    settings = _project_settings(project / "dbt_project.yml", scaffold)
    if settings is None:
        return []

    macro = project / "macros/generate_schema_name.sql"
    properties = project / "models/workbench_targets.yml"
    existing = properties.read_text(encoding="utf-8") if properties.exists() else None
    document = _target_document(existing)
    if document is None:
        return []

    # Even an empty plan must retire destinations when the last SQL step is removed.
    custom_macro, described_models = authored_dbt_naming(
        project, settings, macro, properties
    )
    targets: dict[str, tuple[str, str]] = {}
    for step in configuration["steps"].values():
        if step["type"] != "dbt_table" or step.get("target_table") is None:
            continue
        if reference_path(folder, step.get("project_dir", "dbt")) != project:
            continue
        table_identifier(step["target_table"])
        model = identifier(step["dbt_model"])
        if not custom_macro and model not in described_models:
            schema, table = step["target_table"].split(".")
            targets[model] = (schema, table)

    models = _merge_targets(document["models"], targets, described_models)
    if models is None:
        return []
    document["models"] = models

    writes: list[tuple[Path, str | None]] = []
    if not models and set(document) == {"version", "models"}:
        if existing is not None:
            writes.append((properties, None))
    else:
        content = WORKBENCH_TARGETS_MARKER + yaml.safe_dump(document, sort_keys=False)
        if content != existing:
            writes.append((properties, content))

    if targets and not macro.exists():
        writes.append((macro, WORKBENCH_SCHEMA_MACRO))
    elif (
        custom_macro
        and macro.is_file()
        and macro.read_text(encoding="utf-8") == WORKBENCH_SCHEMA_MACRO
    ):
        writes.append((macro, None))
    return writes
