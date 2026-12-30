"""Load explicitly configured workplace steps and pin their registry for workers."""

import hashlib
import inspect
import json
import os
import re
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
from pathlib import Path
from typing import (
    Annotated,
    Literal,
    NotRequired,
    Protocol,
    TypedDict,
    get_args,
    get_origin,
)

import dagster as dg
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from report_workbench.domain.identifiers import IDENTIFIER
from report_workbench.domain.periods import ReportPeriod
from report_workbench.domain.report_graph import ReportGraph
from report_workbench.domain.sharing import Scope
from report_workbench.execution.context import ReportWorkspace
from report_workbench.outputs.layout import validate_source_filename

CONFIG_ENV = "WORKBENCH_ADDONS_CONFIG"
HASH_ENV = "WORKBENCH_ADDONS_SHA256"
BUNDLED_MANIFEST = "workplace-addons.json"
BUNDLED_UI = "workplace-ui"
ALLOW_UNAVAILABLE = ContextVar("allow_unavailable_workplace_addons", default=False)
ArtifactType = Annotated[str, Field(pattern=r"^[a-z0-9]+$")]
IMPORT_PATH = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*", re.ASCII)


class AddOnStep(dg.Model, dg.Resolvable):
    """Base settings and execution interface for workplace processing steps."""

    scope: Scope = "variant"

    type: str
    depends_on: list[str] = Field(default_factory=list)
    target_table: str | None = None

    def run(
        self, workspace: ReportWorkspace, asset_name: str, base_path: Path
    ) -> dict[str, str | int]:
        raise NotImplementedError


class UnavailableAddOnStep(AddOnStep):
    """Keep the original settings while an add-on is absent from Workbench."""

    model_config = ConfigDict(extra="allow")

    def run(
        self, workspace: ReportWorkspace, asset_name: str, base_path: Path
    ) -> dict[str, str | int]:
        raise ValueError(unavailable_message(self.type))


@contextmanager
def allow_unavailable_addons(allowed: bool):
    token = ALLOW_UNAVAILABLE.set(allowed)
    try:
        yield
    finally:
        ALLOW_UNAVAILABLE.reset(token)


class ManifestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class NodeTypes(ManifestModel):
    """Registry-owned artifact types. Empty lists indicate no input or no output."""

    input_types: tuple[ArtifactType, ...] = ()
    output_types: tuple[ArtifactType, ...] = ()

    @model_validator(mode="after")
    def unique_types(self):
        for types in (self.input_types, self.output_types):
            if len(set(types)) != len(types):
                raise ValueError("Node types must be unique")
        return self

    def check_input(
        self, parent: str, outputs: tuple[str, ...], name: str, *, actual: bool = False
    ):
        if not set(outputs).intersection(self.input_types):
            verb = "produced" if actual else "produces"
            raise ValueError(
                f"{parent!r} {verb} [{', '.join(outputs)}], "
                f"but {name!r} accepts [{', '.join(self.input_types)}]"
            )


BUILTINS = {
    "source": NodeTypes(output_types=("xls", "xlsx")),
    "source:outlook": NodeTypes(output_types=("mail",)),
    "source:attachment": NodeTypes(
        input_types=("mail",), output_types=("xls", "xlsx", "pdf", "ppt", "pptx")
    ),
    "email_table": NodeTypes(input_types=("mail",), output_types=("duckdb",)),
    "source:api": NodeTypes(output_types=("json",)),
    "json_table": NodeTypes(input_types=("json",), output_types=("duckdb",)),
    "excel_table": NodeTypes(input_types=("xls", "xlsx"), output_types=("duckdb",)),
    "dbt_table": NodeTypes(input_types=("duckdb",), output_types=("duckdb",)),
    "excel_report": NodeTypes(input_types=("duckdb",), output_types=("xlsx",)),
}


BUILTIN_STEPS = frozenset(kind for kind in BUILTINS if not kind.startswith("source"))


class Setting(ManifestModel):
    key: str = Field(pattern=IDENTIFIER)
    label: str = Field(min_length=1)
    kind: Literal["text", "checkbox", "select"]
    required: StrictBool = False
    default: str | StrictBool | None = None
    options: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_choices(self):
        if self.key.casefold() in {
            "type",
            "depends_on",
            "__proto__",
            "prototype",
            "constructor",
        }:
            raise ValueError(f"Setting key {self.key!r} is reserved")
        if self.kind == "select":
            if not self.options or len(set(self.options)) != len(self.options):
                raise ValueError("Select settings need unique options")
            if self.default is not None and self.default not in self.options:
                raise ValueError("A select default must be one of its options")
        elif self.options or (
            self.default is not None
            and isinstance(self.default, bool) != (self.kind == "checkbox")
        ):
            raise ValueError("Default or options do not match the setting kind")
        return self


class Panel(ManifestModel):
    entry: str = Field(min_length=1)
    export: str = Field(pattern=IDENTIFIER)

    @model_validator(mode="after")
    def validate_entry(self):
        path = Path(self.entry)
        if (
            path.is_absolute()
            or path.anchor
            or ".." in path.parts
            or path.suffix != ".ts"
        ):
            raise ValueError(
                "Panel entry must be a relative TypeScript file under the manifest folder"
            )
        return self


class SourceResult(TypedDict):
    artifact_type: str
    filename: NotRequired[str]


def source_file_result(basename: str) -> SourceResult:
    """Keep a fetched file's original basename without configuring it twice."""
    validate_source_filename(basename)
    return {"artifact_type": Path(basename).suffix[1:].lower(), "filename": basename}


class SourceProvider(Protocol):
    def __call__(
        self,
        *,
        settings: dict,
        period: ReportPeriod,
        variant: str | None,
        staging_path: Path,
    ) -> str | SourceResult: ...


class Registration(NodeTypes):
    id: str = Field(pattern=IDENTIFIER)
    label: str = Field(min_length=1)
    backend: str
    revision: str = Field(default="1", min_length=1)
    settings: tuple[Setting, ...] = ()
    panel: Panel | None = None
    output: Literal["processed_workbook"] | None = None
    kind: Literal["processing", "source"] = "processing"

    @model_validator(mode="after")
    def validate_settings(self):
        if self.kind == "source" and (
            not self.output_types or self.input_types or self.output
        ):
            raise ValueError(
                "File sources require output_types and cannot declare inputs or previews"
            )
        if (
            "mail" in self.output_types
            or "mail" in self.input_types
            or (
                "duckdb" in self.output_types
                and (self.kind == "source" or len(self.output_types) != 1)
            )
        ):
            raise ValueError(
                "Mail is reserved for Outlook and duckdb is a standalone processing output"
            )
        if self.output and self.output_types not in ((), ("duckdb",)):
            raise ValueError(
                "Processed workbook previews cannot be combined with file outputs"
            )
        if len({setting.key for setting in self.settings}) != len(self.settings):
            raise ValueError("Setting keys must be unique")
        if not IMPORT_PATH.fullmatch(self.backend):
            raise ValueError(
                "Backend must be an installed entry point in module:name form"
            )
        return self

    @property
    def file_types(self) -> tuple[str, ...]:
        return () if self.output_types == ("duckdb",) else self.output_types

    def source_settings(self, values: dict) -> dict:
        settings = {}
        unknown = values.keys() - {field.key for field in self.settings}
        if unknown:
            raise ValueError(f"Unknown settings for {self.id}: {sorted(unknown)}")
        for field in self.settings:
            value = values.get(field.key, field.default)
            if value is None and not field.required:
                continue
            valid = (
                isinstance(value, bool)
                if field.kind == "checkbox"
                else (
                    isinstance(value, str)
                    and (not field.required or bool(value.strip()))
                    and (field.kind != "select" or value in field.options)
                )
            )
            if not valid:
                raise ValueError(f"Invalid setting {field.label!r} for {self.id}")
            settings[field.key] = value
        return settings


class Manifest(ManifestModel):
    version: Literal[1]
    addons: tuple[Registration, ...]


@dataclass(frozen=True)
class AddOn:
    descriptor: Registration
    step: type[AddOnStep] | None = None
    provider: SourceProvider | None = None


@dataclass(frozen=True)
class AddOnRegistry:
    path: Path | None
    digest: str | None
    entries: tuple[AddOn, ...] = ()

    def get(self, step_id: str) -> AddOn | None:
        return next(
            (entry for entry in self.entries if entry.descriptor.id == step_id), None
        )

    def resolve(self, step_id: str) -> type[AddOnStep] | None:
        entry = self.get(step_id)
        return entry.step if entry else None

    def public(self) -> list[dict]:
        return [
            {
                **entry.descriptor.model_dump(
                    mode="json",
                    include={
                        "id",
                        "label",
                        "settings",
                        "output",
                        "kind",
                        "input_types",
                        "output_types",
                    },
                    exclude_none=True,
                ),
                "panel": entry.descriptor.panel is not None,
            }
            for entry in self.entries
        ]

    def types_for(self, kind: str) -> NodeTypes | None:
        if kind in BUILTINS:
            return BUILTINS[kind]
        entry = self.get(kind)
        return entry.descriptor if entry else None

    def node_types(self) -> dict[str, dict]:
        return {
            key: declaration.model_dump(
                mode="json", include={"input_types", "output_types"}
            )
            for key, declaration in {
                **BUILTINS,
                **{entry.descriptor.id: entry.descriptor for entry in self.entries},
            }.items()
        }

    def assert_current(self) -> None:
        if self.path is not None and _read(self.path)[1] != self.digest:
            raise ValueError(
                "The workplace add-ons manifest changed. Restart Workbench to load it."
            )

    def assert_available(
        self, config: dict, asset_id: str | tuple[str, ...] | None
    ) -> None:
        """Check each selected asset and its upstream add-ons only once."""
        steps = config["steps"]
        sources = config.get("sources", {})
        graph = ReportGraph.from_config(config)
        required = None
        if asset_id is not None:
            selected = {asset_id} if isinstance(asset_id, str) else set(asset_id)
            required = selected | graph.ancestors(selected)
        for name in graph.asset_ids:
            if required is not None and name not in required:
                continue
            if name.startswith("source:"):
                source = sources.get(name.removeprefix("source:"), {})
                if addon := source.get("addon"):
                    registration = self.get(addon["id"])
                    if not registration or not registration.provider:
                        raise ValueError(unavailable_message(addon["id"]))
            elif name in steps:
                kind = steps[name]["type"]
                if kind not in BUILTIN_STEPS and self.resolve(kind) is None:
                    raise ValueError(unavailable_message(kind))


def unavailable_message(step_id: str) -> str:
    return f"Workplace add-on {step_id!r} is unavailable. Enable it or remove its node before running."


def _read(path: Path) -> tuple[bytes, str]:
    try:
        content = path.read_bytes()
    except OSError as error:
        raise ValueError(
            f"Could not read the workplace add-ons manifest: {path}"
        ) from error
    return content, hashlib.sha256(content).hexdigest()


def bundled_addons() -> tuple[Path, str] | None:
    root = Path(sys.executable).resolve().parent.parent
    metadata = root / "release.json"
    if not metadata.is_file():
        return None
    digest = json.loads(metadata.read_text(encoding="utf-8")).get("addons_sha256")
    if digest is None:
        return None
    if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("Invalid packaged add-on manifest identity")
    return root / BUNDLED_MANIFEST, digest


def load_registry() -> AddOnRegistry:
    configured = os.environ.get(CONFIG_ENV)
    expected = os.environ.get(HASH_ENV)
    if not configured:
        if expected:
            raise ValueError("The pinned workplace add-ons manifest path is missing.")
        bundled = bundled_addons()
        if bundled is None:
            return AddOnRegistry(None, None)
        path, expected = bundled
    else:
        path = Path(configured).expanduser()
    if not path.is_absolute():
        raise ValueError(f"{CONFIG_ENV} must be an absolute path to addons.json")
    path = path.resolve()
    content, digest = _read(path)
    if expected and digest != expected:
        raise ValueError(
            "The workplace add-ons manifest changed. Restart Workbench to load it."
        )
    return _register(path, content, digest)


@lru_cache(maxsize=16)
def _register(path: Path, content: bytes, digest: str) -> AddOnRegistry:
    try:
        manifest = Manifest.model_validate_json(content)
    except ValueError as error:
        # Include the ID even when the invalid nested setting does not carry it.
        try:
            document = json.loads(content)
            ids = [
                entry.get("id")
                for entry in document.get("addons", [])
                if isinstance(entry, dict)
            ]
        except (ValueError, AttributeError, TypeError):
            ids = []
        raise ValueError(
            f"Invalid workplace add-ons manifest (IDs: {ids}): {error}"
        ) from error

    reserved = {"source", "__proto__", "prototype", "constructor", *BUILTIN_STEPS}
    seen: set[str] = set()
    for entry in manifest.addons:
        kind = entry.id.casefold()
        if kind in reserved:
            raise ValueError(f"Workplace add-on ID {entry.id!r} is reserved")
        if kind in seen:
            raise ValueError(
                f"Workplace add-on {entry.id!r} has a duplicate ID ignoring case"
            )
        seen.add(kind)

    entries = []
    for entry in manifest.addons:
        module, name = entry.backend.split(":")
        try:
            step = getattr(import_module(module), name)
        except (ImportError, AttributeError) as error:
            if entry.kind == "source" and isinstance(error, ModuleNotFoundError):
                # An optional provider or its dependency may be absent on this machine.
                continue
            raise ValueError(
                f"Could not load workplace add-on {entry.id!r}: {error}"
            ) from error
        if entry.kind == "source":
            if (
                not callable(step)
                or isinstance(step, type)
                or inspect.iscoroutinefunction(step)
            ):
                raise ValueError(
                    f"Source add-on {entry.id!r} must provide a synchronous function"
                )
            try:
                inspect.signature(step).bind(
                    settings={}, period=None, variant=None, staging_path=None
                )
            except (TypeError, ValueError) as error:
                raise ValueError(
                    f"Invalid source provider {entry.id!r}: {error}"
                ) from error
            entries.append(AddOn(entry, provider=step))
            continue
        if (
            not isinstance(step, type)
            or not issubclass(step, AddOnStep)
            or step.run is AddOnStep.run
        ):
            raise ValueError(
                f"Workplace add-on {entry.id!r} must implement AddOnStep.run"
            )
        model_field = step.model_fields.get("type")
        if (
            model_field is None
            or get_origin(model_field.annotation) is not Literal
            or get_args(model_field.annotation) != (entry.id,)
        ):
            raise ValueError(
                f"Workplace add-on {entry.id!r} must declare a matching literal type"
            )
        for setting in entry.settings:
            if setting.key not in step.model_fields:
                raise ValueError(
                    f"Workplace add-on {entry.id!r} has an unknown setting {setting.key!r}"
                )
        entries.append(AddOn(entry, step))
    return AddOnRegistry(path, digest, tuple(entries))
