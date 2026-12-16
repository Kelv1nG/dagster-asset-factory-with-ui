"""Report source definitions and original workbook copying."""

import shutil
import tempfile
from datetime import date
from pathlib import Path, PureWindowsPath
from typing import Annotated, Any, Literal, Self

import dagster as dg
from pydantic import Field, field_validator, model_validator

from report_workbench.addons import (
    ALLOW_UNAVAILABLE,
    IDENTIFIER,
    AddOnRegistry,
    SourceFormat,
    unavailable_message,
)
from report_workbench.inspection_exports import atomic_output
from report_workbench.output_layout import (
    validate_attachment_filename,
    validate_workbook_filename,
)
from report_workbench.period_headers import (
    resolve_path_template,
    resolve_period_header,
    resolve_period_path,
    resolve_raw_period_path,
)
from report_workbench.periods import ReportPeriod
from report_workbench.report_workspace import (
    PROJECT_ROOT,
    ReportWorkspace,
    identifier,
    project_path,
)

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


class OutlookMailSettings(dg.Model, dg.Resolvable):
    mailbox: str
    folder: str
    subject: PeriodText
    sender: str | None = None
    on_multiple: Literal["error", "most_recent"] = "error"

    @field_validator("mailbox", "folder", "subject")
    @classmethod
    def required_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError(
                "Enter a value for the Outlook mailbox, folder and subject"
            )
        return value.strip()

    @field_validator("sender")
    @classmethod
    def optional_sender(cls, value: str | None) -> str | None:
        return (value.strip() or None) if value else None


class AttachmentSettings(dg.Model, dg.Resolvable):
    mail: str
    filename: PeriodText
    output_filename: str
    fallback_path: OptionalPeriodText = None

    @field_validator("fallback_path", mode="before")
    @classmethod
    def blank_fallback(cls, value):
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def validate_attachment(self) -> Self:
        identifier(self.mail)
        validate_attachment_filename(self.output_filename)
        if "{{" not in self.filename:
            self.check_filename(self.filename)
        if self.fallback_path and "{{" not in self.fallback_path:
            self.check_filename(unc_attachment(self.fallback_path).name)
        return self

    def check_filename(self, filename: str) -> str:
        value = validate_attachment_filename(filename)
        if (
            Path(value).suffix.casefold()
            != Path(self.output_filename).suffix.casefold()
        ):
            raise ValueError(
                "The attachment, fallback and saved filenames must use the same extension"
            )
        return value

    def filename_for(self, period: ReportPeriod, *, variant: str | None = None) -> str:
        return self.check_filename(
            resolve_period_header(self.filename, period, variant=variant)
        )


def copy_source(source: Path, destination: Path) -> None:
    """Publish a complete workbook snapshot while preserving an existing copy on failure."""
    if not source.is_file():
        raise FileNotFoundError(f"Excel source does not exist: {source}")
    if source.suffix.lower() != ".xlsx":
        raise ValueError("The POC supports .xlsx sources")
    if source.resolve() == destination.resolve():
        raise ValueError(
            "The source original and snapshot destination must be different"
        )
    with atomic_output(destination) as temporary:
        shutil.copyfile(source, temporary)


class SourceAddOn(dg.Model, dg.Resolvable):
    id: Annotated[str, Field(pattern=IDENTIFIER)]
    output_format: SourceFormat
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
        if self.output_format != entry.descriptor.output_format:
            raise ValueError(
                f"Source {self.id!r} requires output format {entry.descriptor.output_format}"
            )
        return entry.provider, entry.descriptor.source_settings(self.settings)

    def fetch(
        self, workspace: ReportWorkspace, source_name: str, registry: AddOnRegistry
    ) -> dict[str, str | int]:
        bound = self.bind(registry)
        if not bound:
            raise ValueError(unavailable_message(self.id))
        provider, settings = bound
        destination = workspace.source_path(
            source_name, f"{source_name}.{self.output_format}"
        )
        # Publish only once the provider has finished and staging cleanup has succeeded.
        with (
            atomic_output(destination) as temporary,
            tempfile.TemporaryDirectory(dir=workspace.directory) as directory,
        ):
            staged = Path(directory) / destination.name
            provider(
                settings=settings,
                period=workspace.period,
                variant=workspace.variant,
                staging_path=staged,
            )
            if (
                staged.resolve() != staged
                or not staged.is_file()
                or not staged.stat().st_size
            ):
                raise ValueError(
                    f"Source {self.id!r} did not produce a complete {self.output_format} file"
                )
            shutil.copyfile(staged, temporary)
            size = temporary.stat().st_size
        return {
            "source_path": str(destination),
            "size_bytes": size,
        }


class ReportSource(dg.Model, dg.Resolvable):
    """A workbook, Outlook mail or attachment, or a registered file provider."""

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
                for value in (self.path, self.outlook, self.attachment, self.addon)
            )
            != 1
        ):
            raise ValueError(
                "Configure exactly one workbook path, Outlook Mail source, Attachment source or source add-on"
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

    @property
    def output_format(self) -> str | None:
        if self.addon:
            return self.addon.output_format
        if self.attachment:
            return Path(self.attachment.output_filename).suffix[1:].lower()
        return "xlsx" if self.path else None

    def filename_for(
        self,
        source_name: str,
        reporting_period: date | ReportPeriod | None = None,
        *,
        variant: str | None = None,
    ) -> str:
        if self.addon:
            return f"{source_name}.{self.addon.output_format}"
        if self.attachment:
            return self.attachment.output_filename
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
            filename = source_name + ".xlsx"
        return validate_workbook_filename(filename)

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
        copy_source(original, snapshot)
        return {
            "original_path": str(original),
            "source_path": str(snapshot),
            "size_bytes": snapshot.stat().st_size,
        }


def source_original_path_templates(settings: dict) -> tuple[str, ...]:
    if attachment := settings.get("attachment"):
        return (attachment["fallback_path"],) if attachment.get("fallback_path") else ()
    return (settings["path"],) if settings.get("path") else ()


def configured_source_filenames(
    name: str, settings: dict, period: ReportPeriod, *, variant: str | None = None
) -> tuple[str, ...]:
    if settings.get("outlook"):
        return ()
    if settings.get("addon"):
        return (ReportSource.model_validate(settings).filename_for(name),)
    if attachment := settings.get("attachment"):
        return (validate_attachment_filename(attachment["output_filename"]),)
    source = ReportSource.model_validate(
        {
            **settings,
            "path": resolve_raw_period_path(settings["path"], period, variant=variant),
        }
    )
    return (source.filename_for(name),)
