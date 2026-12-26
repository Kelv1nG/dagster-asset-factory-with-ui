"""The report schema is independent of the application and snapshot versions."""

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import get_args

import yaml
from pydantic import ValidationError
from yaml.constructor import ConstructorError

from report_workbench.domain.identifiers import identifier
from report_workbench.domain.periods import PeriodType, ReportPeriod
from report_workbench.domain.variants import validate_variants
from report_workbench.outputs.layout import effective_output_policy, validate_identity
from report_workbench.reports.period_headers import resolve_raw_period_path

SCHEMA_VERSION = "0.1"
COMPONENT = "report_workbench.components.report.ReportComponent"
VERSION = re.compile(r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})")


class _DefinitionLoader(yaml.SafeLoader):
    """PyYAML otherwise silently chooses the last of two schema declarations."""

    def construct_mapping(self, node, deep=False):
        if isinstance(node, yaml.MappingNode):
            self.flatten_mapping(node)
        seen = set()
        for key, _ in node.value:
            if isinstance(key, yaml.ScalarNode):
                if key.value in seen:
                    raise ConstructorError(None, None, "Duplicate key", key.start_mark)
                seen.add(key.value)
        return super().construct_mapping(node, deep=deep)


@dataclass(frozen=True)
class Compatibility:
    status: str
    stored: str | None
    message: str = ""

    def public(self) -> dict:
        return {
            "status": self.status,
            "stored": self.stored,
            "supported": SCHEMA_VERSION,
            "message": self.message,
        }

    def require_current(self) -> None:
        if self.status != "current":
            raise ValueError(
                f"defs.yaml (supported schema {SCHEMA_VERSION}): {self.message}"
            )


def compatibility(attributes: dict) -> Compatibility:
    if "schema_version" not in attributes:
        return Compatibility(
            "unversioned",
            None,
            "Missing attributes.schema_version. Review the unversioned definition against the current report format before updating it manually.",
        )
    version = attributes["schema_version"]
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        return Compatibility(
            "invalid",
            None,
            'Use a quoted major.minor string for attributes.schema_version, such as "0.1".',
        )
    if version == SCHEMA_VERSION:
        return Compatibility("current", version)
    if tuple(map(int, version.split("."))) < tuple(map(int, SCHEMA_VERSION.split("."))):
        return Compatibility(
            "older",
            version,
            f"Schema {version} requires a manual update. Back up the report and follow the configuration guide.",
        )
    return Compatibility(
        "newer",
        version,
        f"Open this schema {version} report with a newer version of Workbench.",
    )


def _check_path(value: str, config: dict) -> None:
    if not isinstance(value, str) or "\x00" in value:
        raise ValueError("Invalid workbook path.")
    period = ReportPeriod.containing(
        date(2026, 12, 1), config.get("period_type", "monthly")
    )
    resolve_raw_period_path(
        value, period, variant=(config.get("variants") or [None])[0]
    )


def validate_structure(config: dict, folder: Path) -> None:
    """Check authored settings without running templates, SQL or add-on code."""
    from report_workbench.components.report import validate_report_settings

    if not isinstance(config.get("report_id"), str):
        raise TypeError("Missing or invalid report_id.")
    validate_identity(config["report_id"], "2026-12", "local")
    if config.get("period_type", "monthly") not in get_args(PeriodType):
        raise ValueError(
            "Invalid period_type. Choose daily, monthly, quarterly or annual."
        )
    for key in ("steps", "sources"):
        items = config.get(key, {})
        if not isinstance(items, dict):
            raise TypeError(f"{key} must be a mapping.")
        for name, item in items.items():
            if not isinstance(name, str) or not isinstance(item, dict):
                raise TypeError(f"Invalid entry in {key}.")
            identifier(name)
            if key == "steps" and not isinstance(item.get("type"), str):
                raise TypeError(f"Step {name} must declare a type.")
    variants = config.get("variants", [])
    if not isinstance(variants, list):
        raise TypeError("variants must be a list.")
    validate_variants(variants)
    try:
        validate_report_settings(config)
    except ValidationError as error:
        issue = error.errors(include_input=False)[0]
        field = ".".join(map(str, issue["loc"]))
        raise TypeError(
            f"Invalid report settings at {field}. {issue['msg']}"
        ) from error
    storage = config.get("output_storage")
    if storage is not None:
        if not isinstance(storage, dict) or any(
            storage.get(k) is not None and not isinstance(storage[k], str)
            for k in ("root", "layout")
        ):
            raise ValueError("Invalid output_storage settings.")
        effective_output_policy(folder, {}, storage, check_filesystem=False)
    for source in config.get("sources", {}).values():
        attachment = source.get("attachment") or {}
        if not isinstance(attachment, dict):
            raise TypeError("Invalid source attachment.")
        for path in (source.get("path"), attachment.get("fallback_path")):
            if path is not None:
                _check_path(path, config)
    for step in config.get("steps", {}).values():
        if step["type"] == "excel_table" and step.get("source_path"):
            _check_path(step["source_path"], config)


def inspect_definition(
    folder: Path, *, report_id: str | None = None
) -> tuple[Compatibility, dict]:
    """Retain parsed settings for path protection even when execution is blocked."""
    attributes = {}
    stored = None
    try:
        path = folder / "defs.yaml"
        if path.resolve().parent != folder.resolve():
            raise ValueError("Definition must be inside the report folder.")
        try:
            doc = yaml.load(path.read_text(encoding="utf-8"), Loader=_DefinitionLoader)
        except (
            LookupError,
            AttributeError,
            OverflowError,
            ValueError,
            TypeError,
        ) as error:
            # Explicit scalar tags can fail inside PyYAML's native constructors.
            raise ValueError(
                "Invalid YAML value. Review the definition and refresh."
            ) from error
        if not isinstance(doc, dict) or not isinstance(doc.get("attributes"), dict):
            raise TypeError("Expected a report with an attributes mapping.")
        attributes = doc["attributes"]
        status = compatibility(attributes)
        if status.status != "current":
            return status, attributes
        stored = status.stored
        if doc.get("type") != COMPONENT:
            raise ValueError(f"Expected component {COMPONENT}.")
        # The editor and run journal must be able to represent every setting.
        json.dumps(attributes, allow_nan=False, ensure_ascii=False).encode("utf-8")
        validate_structure(attributes, folder)
        if attributes["report_id"] != (report_id or folder.name):
            raise ValueError("The report_id must match the report folder name.")
        attributes.setdefault("steps", {})
        return status, attributes
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        detail = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        cause = (
            "Duplicate YAML key"
            if getattr(error, "problem", None) == "Duplicate key"
            else "Invalid YAML"
        )
        message = f"{cause}{detail}. Correct the definition and refresh."
    except (OSError, UnicodeError, RuntimeError):
        message = "Cannot read this definition. Check file access and UTF-8 encoding."
    except (ValueError, TypeError, OverflowError) as error:
        message = str(error)
    return Compatibility("invalid", stored, message), attributes


def read_configuration(folder: Path, *, report_id: str | None = None) -> dict:
    status, attributes = inspect_definition(folder, report_id=report_id)
    status.require_current()
    return attributes


def path_configuration(folder: Path) -> tuple[dict, bool]:
    """Keep known paths reserved even when a neighbor cannot be run.

    Only use fields with a known shape for blocked definitions. The caller
    still checks registered output paths independently of the catalog.
    """
    status, config = inspect_definition(folder)
    if status.status == "current":
        return config, True

    def mapping(value):
        return value if isinstance(value, dict) else {}

    def path(value):
        return isinstance(value, str) and value and "\x00" not in value

    known: dict = {"report_id": folder.name, "steps": {}, "sources": {}}
    if config.get("period_type") in get_args(PeriodType):
        known["period_type"] = config["period_type"]
    variants = config.get("variants")
    if isinstance(variants, list):
        try:
            known["variants"] = list(validate_variants(variants))
        except ValueError:
            pass
    storage = mapping(config.get("output_storage"))
    known["output_storage"] = {
        k: v for k, v in storage.items() if k in ("root", "layout") and path(v)
    }
    # Ignore malformed overrides and unresolved path expressions in an
    # unsupported neighbor while keeping its independently valid fields.
    for key in list(known["output_storage"]):
        try:
            effective_output_policy(
                folder, {}, {key: known["output_storage"][key]}, check_filesystem=False
            )
        except (OSError, ValueError, RuntimeError):
            del known["output_storage"][key]

    def usable_path(value):
        if not path(value):
            return False
        try:
            _check_path(value, known)
        except (ValueError, OverflowError):
            return False
        return True

    for name, value in mapping(config.get("sources")).items():
        source = mapping(value)
        fallback = mapping(source.get("attachment")).get("fallback_path")
        if usable_path(source.get("path")):
            known["sources"][name] = {"path": source["path"]}
        elif usable_path(fallback):
            known["sources"][name] = {"attachment": {"fallback_path": fallback}}
    for name, value in mapping(config.get("steps")).items():
        step = mapping(value)
        for kind, key in (
            ("excel_table", "source_path"),
            ("excel_report", "template_path"),
        ):
            if step.get("type") == kind and usable_path(step.get(key)):
                known["steps"][name] = {"type": kind, key: step[key]}
    return known, False
