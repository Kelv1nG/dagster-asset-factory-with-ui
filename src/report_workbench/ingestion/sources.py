"""Report source definitions and original workbook copying."""

import shutil
import tempfile
from collections.abc import Callable
from contextlib import ExitStack
from datetime import date, datetime, time
from pathlib import Path, PureWindowsPath
from typing import Annotated, Any, Literal, Self

import dagster as dg
from excel_data_reader import ExcelReader
from pydantic import Field, field_validator, model_validator

from report_workbench.addons import (
    ALLOW_UNAVAILABLE,
    BUILTINS,
    AddOnRegistry,
    NodeTypes,
    Registration,
    unavailable_message,
)
from report_workbench.domain.filenames import validate_segment
from report_workbench.domain.identifiers import IDENTIFIER, identifier
from report_workbench.domain.issues import MissingFileIssue, WorkbenchIssue
from report_workbench.domain.periods import ReportPeriod
from report_workbench.domain.sharing import Scope
from report_workbench.execution.context import ReportWorkspace
from report_workbench.ingestion.http.authentication import (
    authenticator_digest,
    load_authenticator,
)
from report_workbench.ingestion.http.client import fetch_snapshot, validate_url
from report_workbench.outputs.inspection import atomic_output
from report_workbench.outputs.layout import (
    exact_path,
    validate_attachment_filename,
    validate_source_filename,
)
from report_workbench.outputs.records import FileRecord, write_file_record
from report_workbench.outputs.sources import source_output
from report_workbench.outputs.transactions import checksum, publication_transaction
from report_workbench.reports.period_headers import (
    resolve_path_template,
    resolve_period_header,
    resolve_period_path,
    resolve_raw_period_path,
)
from report_workbench.runtime.filesystem import PROJECT_ROOT, project_path

PeriodText = Annotated[
    str,
    dg.Resolver(resolve_path_template, inject_before_resolve=False),
    Field(min_length=1),
]
OptionalPeriodText = Annotated[
    Annotated[str, Field(min_length=1)] | None,
    dg.Resolver(
        resolve_path_template, model_field_type=str | None, inject_before_resolve=False
    ),
]


def unc_attachment(value: str) -> PureWindowsPath:
    path = PureWindowsPath(value)
    if (
        not path.drive.startswith("\\\\")
        or path.drive.startswith(("\\\\?", "\\\\."))
        or not path.root
        or len(path.parts) < 2
        or ".." in path.parts
        or any(character in value for character in ("*", "?", '"', "<", ">", "|"))
    ):
        raise ValueError("Enter a full UNC fallback file path")
    validate_attachment_filename(path.name)
    return path


def _resolve_subjects(
    context: dg.ResolutionContext, value: str | list[str]
) -> list[str]:
    if isinstance(value, str):
        return [resolve_path_template(context, value) or ""]
    return [
        resolve_path_template(context.at_path(i), item) or ""
        for i, item in enumerate(value)
    ]


class ManualMessage(dg.Model, dg.Resolvable):
    period: str
    variant: str | None = None
    filename: str

    @model_validator(mode="after")
    def validate_override(self) -> Self:
        ReportPeriod.parse(self.period)
        validate_segment(self.filename)
        if self.filename.startswith((".", "~$")) or not self.filename.lower().endswith(
            ".msg"
        ):
            raise ValueError(
                "Enter a plain .msg filename in the selected Sources folder"
            )
        return self


def fallback_filename(value: str) -> str:
    if PureWindowsPath(value).drive:
        return unc_attachment(value).name
    return validate_attachment_filename(value)


def mail_input_names(
    sources: dict, period: ReportPeriod, variant: str | None
) -> set[str]:
    """Only explicitly declared partition inputs can predate the ownership marker."""
    names = set()
    for source in sources.values():
        for override in (source.get("outlook") or {}).get("manual_overrides", []):
            item = ManualMessage.model_validate(override)
            if item.period == period.key and item.variant == variant:
                names.add(item.filename)
        fallback = (source.get("attachment") or {}).get("fallback_path")
        if fallback:
            value = resolve_raw_period_path(fallback, period, variant=variant)
            if not PureWindowsPath(value).drive:
                names.add(validate_attachment_filename(value))
    return names


class OutlookMailSettings(dg.Model, dg.Resolvable):
    folder: str = "Inbox"
    subject: Annotated[
        list[str],
        dg.Resolver(
            _resolve_subjects,
            model_field_type=str | list[str],
            inject_before_resolve=False,
        ),
    ] = Field(default_factory=list)
    manual_overrides: list[ManualMessage] = Field(default_factory=list)
    require_match: bool = False
    exact_match: bool = True
    date_from: OptionalPeriodText = None
    date_to: OptionalPeriodText = None
    sender: str | None = None
    # Read old reports without carrying account selectors into new searches or exports.
    mailbox: str | None = Field(default=None, exclude=True)
    on_multiple: str | None = Field(default=None, exclude=True)

    @field_validator("manual_overrides")
    @classmethod
    def unique_overrides(cls, items):
        if len({(item.period, item.variant) for item in items}) != len(items):
            raise ValueError("Only one manual MSG is allowed per period and variant")
        return items

    def manual_filename(self, period: ReportPeriod, variant: str | None) -> str | None:
        return next(
            (
                item.filename
                for item in self.manual_overrides
                if item.period == period.key and item.variant == variant
            ),
            None,
        )

    @field_validator("folder")
    @classmethod
    def required_folder(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Enter the Outlook folder")
        return value.strip()

    @field_validator("subject", mode="before")
    @classmethod
    def subject_list(cls, value):
        return [value] if isinstance(value, str) else value

    @field_validator("subject")
    @classmethod
    def required_subjects(cls, value: list[str]) -> list[str]:
        if value == [""]:
            return []
        if any(not item.strip() for item in value):
            raise ValueError(
                "Enter at least one Outlook subject and remove blank entries"
            )
        return [item.strip() for item in value]

    @field_validator("sender", "date_from", "date_to", mode="before")
    @classmethod
    def optional_text(cls, value):
        return (value.strip() or None) if isinstance(value, str) else value

    @staticmethod
    def _date_range(
        start_text: str | None, end_text: str | None
    ) -> tuple[datetime | None, datetime | None]:
        def bound(text: str | None, label: str, clock: time) -> datetime | None:
            if text is None:
                return None
            try:
                day = date.fromisoformat(text)
                if day.isoformat() != text:
                    raise ValueError
            except ValueError as exc:
                raise ValueError(f"Outlook {label} must resolve to YYYY-MM-DD") from exc
            return datetime.combine(day, clock)

        start = bound(start_text, "From", time.min)
        end = bound(end_text, "To", time.max)
        if start and end and start > end:
            raise ValueError("Outlook From date must be on or before To")
        return start, end

    @model_validator(mode="after")
    def validate_literal_dates(self) -> Self:
        if not self.subject and not self.manual_overrides:
            raise ValueError("Enter an Outlook subject or a manual MSG override")

        def literal(text: str | None) -> str | None:
            return None if text and "{{" in text else text

        self._date_range(literal(self.date_from), literal(self.date_to))
        return self

    def search_filters(
        self, period: ReportPeriod, variant: str | None
    ) -> dict[str, Any]:
        def resolve(text: str) -> str:
            return resolve_period_header(text, period, variant=variant).strip()

        start, end = self._date_range(
            resolve(self.date_from) if self.date_from else None,
            resolve(self.date_to) if self.date_to else None,
        )
        subjects = list(dict.fromkeys(resolve(item) for item in self.subject))
        if not subjects or not all(subjects):
            raise ValueError("Outlook subjects must resolve to nonempty text")
        return {
            "folder": self.folder,
            "subjects": subjects,
            "exact_match": self.exact_match,
            "date_from": start,
            "date_to": end,
            "sender": self.sender,
        }


class AttachmentSettings(dg.Model, dg.Resolvable):
    mail: str
    filename: PeriodText
    output_filename: OptionalPeriodText = None
    fallback_path: OptionalPeriodText = None

    @field_validator("output_filename", "fallback_path", mode="before")
    @classmethod
    def blank_optional_name(cls, value):
        return None if isinstance(value, str) and not value.strip() else value

    @property
    def saved_filename(self) -> str:
        return self.output_filename or self.filename

    @model_validator(mode="after")
    def validate_attachment(self) -> Self:
        identifier(self.mail)
        literals = [
            validate_attachment_filename(name)
            for name in (self.filename, self.output_filename)
            if name is not None and "{{" not in name
        ]
        if self.fallback_path and "{{" not in self.fallback_path:
            literals.append(fallback_filename(self.fallback_path))
        self.check_extensions(*literals)
        return self

    @staticmethod
    def check_extensions(*filenames: str) -> None:
        if len({Path(name).suffix.casefold() for name in filenames}) > 1:
            raise ValueError(
                "The attachment, fallback and saved filenames must use the same extension"
            )

    def filename_for(
        self, period: date | ReportPeriod, *, variant: str | None = None
    ) -> str:
        return validate_attachment_filename(
            resolve_period_header(self.filename, period, variant=variant)
        )

    def resolved_filenames(
        self, period: date | ReportPeriod, *, variant: str | None = None
    ) -> tuple[str, str]:
        """Resolve the Outlook lookup name and the published basename for this run."""
        original = self.filename_for(period, variant=variant)
        if not self.output_filename:
            return original, original
        saved = validate_attachment_filename(
            resolve_period_header(self.output_filename, period, variant=variant)
        )
        self.check_extensions(original, saved)
        return original, saved


def copy_source(
    source: Path, destination: Path, workspace: ReportWorkspace, asset_id: str
) -> None:
    """Publish a complete workbook snapshot while preserving an existing copy on failure."""
    if not source.is_file():
        raise MissingFileIssue(
            f"Excel source does not exist: {source}",
            WorkbenchIssue(
                "file.missing",
                "Source workbook not found",
                "The source workbook is unavailable for the selected period.",
                "Check the workbook path, date in the filename and network connection.",
                field_path="path" if asset_id.startswith("source:") else "source_path",
            ),
        )
    if (
        source.suffix.lower()[1:] not in BUILTINS["source"].output_types
        or source.suffix.lower() != destination.suffix.lower()
    ):
        raise ValueError("Use a matching .xls or .xlsx source and snapshot extension")
    if source.resolve() == destination.resolve():
        raise ValueError(
            "The source original and snapshot destination must be different"
        )
    with source_output(workspace, asset_id, destination) as temporary:
        shutil.copyfile(source, temporary)


def normalize_source_result(
    value: object,
    name: str,
    descriptor: Registration,
    *,
    period: ReportPeriod,
    variant: str | None = None,
) -> tuple[str, str]:
    """Accept a type or a provider result, without accepting publication paths."""
    result = value if isinstance(value, dict) else {"artifact_type": value}
    if result.keys() - {"artifact_type", "filename"}:
        raise ValueError(f"{descriptor.id!r} returned unexpected source result fields")
    actual = result.get("artifact_type")
    if not isinstance(actual, str) or actual not in descriptor.file_types:
        raise ValueError(
            f"{descriptor.id!r} reported {actual!r}, expected one of {list(descriptor.file_types)}"
        )
    filename = result.get("filename", f"{name}.{actual}")
    if not isinstance(filename, str) or not filename:
        raise ValueError("Expected a source filename")
    filename = validate_source_filename(
        resolve_period_path(filename, period, variant=variant)
    )
    if Path(filename).suffix.lower() != f".{actual}":
        raise ValueError(f"Source filename {filename!r} must have extension .{actual}")
    return actual, filename


def validate_source_payload(temporary: Path, actual: str) -> None:
    if actual in {"xls", "xlsx"}:
        try:
            with ExcelReader.open(temporary):
                pass
        except Exception as error:
            raise ValueError(
                f"Provider did not produce a readable {actual} workbook"
            ) from error


@publication_transaction()
def publish_file(
    workspace: ReportWorkspace,
    name: str,
    descriptor: Registration,
    produce: Callable[[Path], dict[str, str | int]],
) -> dict[str, str | int]:
    """Check a provider's completed file and reported type before atomic publication."""
    identifier(name)
    source = descriptor.kind == "source"
    # Leave the staging directory before committing the replacement. On Windows
    # a provider that forgot to close its file can fail during cleanup.
    with (
        ExitStack() as publication,
        tempfile.TemporaryDirectory(dir=workspace.directory) as folder,
    ):
        staged = Path(folder) / "artifact"
        metadata = produce(staged)
        actual = metadata.get("artifact_type")
        if not isinstance(actual, str) or actual not in descriptor.file_types:
            raise ValueError(
                f"{descriptor.id!r} reported {actual!r}, expected one of {list(descriptor.file_types)}"
            )
        if (
            staged.resolve() != staged
            or not staged.is_file()
            or not staged.stat().st_size
        ):
            raise ValueError(
                f"{descriptor.id!r} did not produce a complete {actual} file"
            )
        filename = str(metadata["filename"]) if source else f"{name}.{actual}"
        if source:
            destination = workspace.source_path(name, filename)
        elif workspace.output_policy:
            destination = workspace.output_policy.file_path(
                workspace.report_name,
                workspace.period.key,
                "processed",
                filename,
                workspace.report_location,
                variant=workspace.storage_variant,
            )
        else:
            destination = workspace.processed_dir / filename
            if destination.resolve() != destination:
                raise ValueError("Artifact destination cannot be redirected")
        temporary = publication.enter_context(
            source_output(workspace, "source:" + name, destination, addon=True)
            if source
            else atomic_output(destination)
        )
        shutil.copyfile(staged, temporary)
        size = temporary.stat().st_size
        if source:
            validate_source_payload(temporary, actual)
            record = FileRecord(
                artifact_type=actual, filename=filename, sha256=checksum(temporary)
            )
    record_path = type_record(workspace, name, source)
    if source:
        write_file_record(record_path, record)
    else:
        with atomic_output(record_path) as output:
            output.write_text(actual, encoding="ascii")
    return {
        **metadata,
        "source_path" if source else "artifact_path": str(destination),
        "size_bytes": size,
    }


def type_record(workspace: ReportWorkspace, name: str, source: bool) -> Path:
    stage = "sources" if source else "processed"
    if workspace.sandbox_path and workspace.launch_id:
        from report_workbench.outputs.artifacts import ArtifactStore

        return ArtifactStore(workspace.sandbox_path).type_record(
            workspace.launch_id, stage, name
        )
    return exact_path(workspace.directory / "artifacts" / stage / identifier(name))


class SourceAddOn(dg.Model, dg.Resolvable):
    id: Annotated[str, Field(pattern=IDENTIFIER)]
    settings: Annotated[dict[str, Any], dg.Resolver.passthrough()] = Field(
        default_factory=dict
    )

    def bind(self, registry: AddOnRegistry):
        """Resolve a trusted entry point and validate saved settings before execution."""
        entry = registry.get(self.id)
        if not entry or not entry.provider:
            if ALLOW_UNAVAILABLE.get() and not entry:
                return None
            raise ValueError(unavailable_message(self.id))
        return entry, entry.descriptor.source_settings(self.settings)

    def fetch(
        self, workspace: ReportWorkspace, source_name: str, registry: AddOnRegistry
    ) -> dict[str, str | int]:
        bound = self.bind(registry)
        if not bound:
            raise ValueError(unavailable_message(self.id))
        entry, settings = bound
        settings = {
            key: resolve_raw_period_path(
                value, workspace.period, variant=workspace.variant
            )
            if isinstance(value, str)
            else value
            for key, value in settings.items()
        }
        provider = entry.provider
        assert provider is not None

        def produce(staged: Path) -> dict[str, str | int]:
            result = provider(
                settings=settings,
                period=workspace.period,
                variant=workspace.variant,
                staging_path=staged,
            )
            actual, filename = normalize_source_result(
                result,
                source_name,
                entry.descriptor,
                period=workspace.period,
                variant=workspace.variant,
            )
            return {"artifact_type": actual, "filename": filename}

        return publish_file(workspace, source_name, entry.descriptor, produce)


class ApiSource(dg.Model, dg.Resolvable):
    """Acquire one complete JSON document. Row selection belongs to consumers."""

    url: Annotated[str, dg.Resolver.passthrough()]
    params: Annotated[dict[str, str], dg.Resolver.passthrough()] = Field(
        default_factory=dict
    )

    @model_validator(mode="after")
    def validate_request(self) -> Self:
        validate_url(self.url)
        if any(not key.strip() for key in self.params):
            raise ValueError("Use nonblank query parameter names.")
        return self

    @publication_transaction()
    def fetch(
        self, workspace: ReportWorkspace, source_name: str
    ) -> dict[str, str | int]:
        params = {
            key: resolve_period_header(
                value, workspace.period, variant=workspace.variant
            )
            for key, value in self.params.items()
        }
        digest = (
            workspace.api_authenticator_digest
            if workspace.launch_id
            else authenticator_digest()
        )
        filename = f"{identifier(source_name)}.json"
        path = workspace.source_path(source_name, filename)
        data = fetch_snapshot(self.url, params, auth=load_authenticator(digest))
        with source_output(workspace, "source:" + source_name, path) as temporary:
            temporary.write_bytes(data)
            record = FileRecord(
                artifact_type="json", filename=filename, sha256=checksum(temporary)
            )
        if not workspace.sandbox_path:
            write_file_record(type_record(workspace, source_name, True), record)
        return {
            "artifact_type": "json",
            "source_path": str(path),
            "size_bytes": len(data),
            "output_version": record.sha256,
        }


class ReportSource(dg.Model, dg.Resolvable):
    """A workbook, API response, Outlook mail or attachment, or a registered file provider."""

    scope: Scope = "variant"

    api: ApiSource | None = None
    addon: SourceAddOn | None = None
    path: OptionalPeriodText = None
    outlook: OutlookMailSettings | None = None
    attachment: AttachmentSettings | None = None
    filename_mode: Literal["original", "custom"] | None = None
    output_filename: Annotated[str, Field(min_length=1)] | None = None

    @model_validator(mode="after")
    def validate_filename_settings(self) -> Self:
        if (
            sum(
                value is not None
                for value in (
                    self.path,
                    self.outlook,
                    self.attachment,
                    self.addon,
                    self.api,
                )
            )
            != 1
        ):
            raise ValueError(
                "Configure exactly one workbook path, API source, Outlook Mail source, Attachment source or source add-on"
            )
        if self.path is None and (
            self.filename_mode is not None or self.output_filename is not None
        ):
            raise ValueError("Configure a saved filename in the Attachment settings")
        if self.filename_mode == "custom" and self.output_filename is None:
            raise ValueError(
                "Set an output filename when replacing the source filename"
            )
        if self.filename_mode != "custom" and self.output_filename is not None:
            raise ValueError("Output filename requires custom filename mode")
        if self.filename_mode == "custom":
            self.filename_for("source")
        return self

    def types(self, registry: AddOnRegistry) -> NodeTypes | None:
        if self.api:
            return BUILTINS["source:api"]
        if self.addon:
            return registry.types_for(self.addon.id)
        if self.outlook:
            return BUILTINS["source:outlook"]
        kind = "source:attachment" if self.attachment else "source"
        declared = BUILTINS[kind]
        filename = self.attachment.saved_filename if self.attachment else self.path
        assert filename is not None
        suffix = Path(filename).suffix[1:].lower()
        if suffix in declared.output_types:
            return declared.model_copy(update={"output_types": (suffix,)})
        if "{{" in filename:
            return declared
        raise ValueError(f"{filename!r} must use one of {declared.output_types}")

    def filename_for(
        self,
        source_name: str,
        reporting_period: date | ReportPeriod | None = None,
        *,
        variant: str | None = None,
    ) -> str:
        if self.api:
            return f"{identifier(source_name)}.json"
        if self.addon:
            raise ValueError("Use the published artifact for a source add-on")
        if self.attachment:
            if reporting_period is None:
                return self.attachment.saved_filename
            _, saved = self.attachment.resolved_filenames(
                reporting_period, variant=variant
            )
            return saved
        if self.filename_mode == "original":
            assert self.path is not None
            path = (
                resolve_period_path(self.path, reporting_period, variant=variant)
                if reporting_period is not None
                else self.path
            )
            filename = Path(path).name
        elif self.filename_mode == "custom":
            assert self.output_filename is not None
            filename = self.output_filename
        else:
            filename = source_name + Path(self.path or "").suffix.lower()
        if Path(filename).suffix.lower() not in {".xls", ".xlsx"}:
            raise ValueError("Expected a plain .xls or .xlsx source filename")
        if (
            self.path
            and "{{" not in self.path
            and Path(filename).suffix.lower() != Path(self.path).suffix.lower()
        ):
            raise ValueError(
                "The original and saved workbook must have the same extension"
            )
        return validate_source_filename(filename)

    def fetch(
        self,
        workspace: ReportWorkspace,
        source_name: str,
        base_path: Path = PROJECT_ROOT,
    ) -> dict[str, str | int]:
        workspace.create()
        assert self.path is not None
        original = project_path(
            resolve_period_path(self.path, workspace.period, variant=workspace.variant),
            base_path,
        )
        snapshot = workspace.source_path(
            source_name,
            self.filename_for(source_name, workspace.period, variant=workspace.variant),
        )
        copy_source(original, snapshot, workspace, "source:" + source_name)
        return {
            "original_path": str(original),
            "artifact_type": snapshot.suffix[1:].lower(),
            "source_path": str(snapshot),
            "size_bytes": snapshot.stat().st_size,
        }


def source_original_path_templates(settings: dict) -> tuple[str, ...]:
    if attachment := settings.get("attachment"):
        fallback = attachment.get("fallback_path")
        return (fallback,) if fallback and PureWindowsPath(fallback).drive else ()
    return (settings["path"],) if settings.get("path") else ()


def configured_source_filenames(
    name: str, settings: dict, period: ReportPeriod, *, variant: str | None = None
) -> tuple[str, ...]:
    if settings.get("api"):
        return (f"{identifier(name)}.json",)
    # A provider's declared types do not predict its published basename.
    if settings.get("outlook") or settings.get("addon"):
        return ()
    if attachment := settings.get("attachment"):
        # Output checks read raw YAML before Dagster supplies scoped values.
        names = dict(attachment)
        for key in ("filename", "output_filename"):
            if value := names.get(key):
                names[key] = resolve_raw_period_path(value, period, variant=variant)
        saved = AttachmentSettings.model_validate(names).saved_filename
        return (validate_attachment_filename(saved),)
    source = ReportSource.model_validate(
        {
            **settings,
            "path": resolve_raw_period_path(settings["path"], period, variant=variant),
        }
    )
    return (source.filename_for(name),)
