"""Resolve published workbook paths without depending on directory ordering."""

import hashlib
import os
import re
from dataclasses import InitVar, dataclass
from pathlib import Path

from report_workbench.domain.filenames import RESERVED_DEVICES, validate_segment
from report_workbench.domain.periods import ReportPeriod
from report_workbench.domain.variants import variant_segment

DEFAULT_TEMPLATE = "{report}/{period}/{stage}"
STAGES = ("sources", "inputs", "processed", "reports")
_TOKENS = {"{report}", "{period}", "{stage}"}


def _windows_length(path: Path) -> int:
    """Windows counts UTF-16 code units, including both halves of surrogate pairs."""
    return len(str(path).encode("utf-16-le")) // 2


def message_filename(
    subject: str, directory: Path, number: int = 1, *, extension: str = ".msg"
) -> str:
    """Keep the subject readable within Windows component and full path limits."""
    stem = re.sub(r"\s*:\s*", " - ", subject)
    stem = re.sub(r'[<>"/\\|?*\x00-\x1f]+', "-", stem).strip(" .")
    stem = stem or "(No subject)"
    if RESERVED_DEVICES.match(stem) or stem.startswith("~$"):
        stem = "_" + stem
    suffix = extension if number == 1 else f" ({number}){extension}"
    budget = min(255, 259 - _windows_length(directory) - 1) - len(suffix)
    if budget < 2:
        raise ValueError("Output folder is too long for an Outlook message filename")
    stem = (
        stem.encode("utf-16-le")[: budget * 2]
        .decode("utf-16-le", errors="ignore")
        .rstrip(" .")
    )
    if RESERVED_DEVICES.match(stem):
        stem = "_" + stem[:-1]
    name = stem + suffix
    validate_segment(name)
    return name


def validate_workbook_filename(filename: str) -> str:
    """Require one safe workbook basename for a published output."""
    validate_segment(filename)
    if not filename.lower().endswith(".xlsx") or filename.startswith((".", "~$")):
        raise ValueError("Expected a plain .xlsx output filename")
    return filename


def validate_source_filename(filename: str, *, processed: bool = False) -> str:
    """Validate one basename independently of the asset's logical identifier."""
    validate_segment(filename)
    suffix = Path(filename).suffix
    if filename.startswith((".", "~$")) or not re.fullmatch(r"\.[a-zA-Z0-9]+", suffix):
        raise ValueError("Expected a plain source filename with a file extension")
    if (
        processed
        and suffix.lower() not in {".xls", ".xlsx"}
        and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.[a-z0-9]+", filename)
    ):
        raise ValueError("Expected a source identifier and plain file extension")
    return filename


ATTACHMENT_TYPES = {
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pdf": "application/pdf",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


def validate_attachment_filename(filename: str) -> str:
    validate_segment(filename)
    if Path(filename).suffix.casefold() not in ATTACHMENT_TYPES or filename.startswith(
        (".", "~$")
    ):
        raise ValueError("Expected a plain .xls, .xlsx, .pdf, .ppt or .pptx filename")
    return filename


def validate_identity(report: str, period: str, location: str) -> None:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", report):
        raise ValueError("Invalid report identifier")
    validate_segment(report)
    ReportPeriod.parse(period)
    if location not in {"local", "shared"}:
        raise ValueError("Choose Shared or Local for the report location")


def exact_path(path: Path) -> Path:
    """Reject redirects, including links into a different otherwise valid period."""
    if path.resolve() != path:
        raise ValueError("Output directory redirect escapes its expected path")
    return path


def attachment_path(directory: Path, source: str, batch: str, filename: str) -> Path:
    """Keep the saved filename and isolate each revision within Sources."""
    validate_segment(source)
    validate_attachment_filename(filename)
    if not re.fullmatch(r"[0-9a-f]{32}", batch):
        raise ValueError("Invalid attachment revision")

    def fits(path: Path) -> bool:
        return _windows_length(path.parent) < 248 and _windows_length(path) < 260

    path = directory / "_attachments" / source / batch / filename
    if not fits(path):
        # The key must be reproducible for preflight, publication and downloads.
        key = hashlib.blake2s(f"{source}/{batch}".encode(), digest_size=12)
        path = directory / f"_a{key.hexdigest()}" / filename
        if not fits(path):
            raise ValueError(
                "Attachment path is too long even with a compact folder. "
                "Shorten the saved filename or the output root or layout."
            )
    return exact_path(path)


@dataclass(frozen=True)
class OutputPolicy:
    root: Path
    template: str = DEFAULT_TEMPLATE
    check_filesystem: InitVar[bool] = True

    def __post_init__(self, check_filesystem: bool):
        root = Path(self.root).expanduser()
        if not root.is_absolute():
            raise ValueError("Output folder must be an absolute path")
        root = Path(os.path.abspath(root))
        if check_filesystem:
            exact_path(root)
        for segment in root.parts[1:]:
            validate_segment(segment)
        if check_filesystem and root.exists() and not root.is_dir():
            raise ValueError("Output folder must be a directory")
        template = self.template.replace("\\", "/")
        parts = template.split("/")
        if any(parts.count(token) != 1 for token in _TOKENS):
            raise ValueError(
                "Folder layout must contain {report}, {period}, and {stage} exactly once"
            )
        for part in parts:
            if part not in _TOKENS:
                validate_segment(part, template=True)
        object.__setattr__(self, "root", root)
        object.__setattr__(self, "template", template)

    @classmethod
    def from_settings(cls, sandbox: Path, settings: dict) -> "OutputPolicy":
        value = settings.get("output_root")
        return cls(
            Path(value.strip()).expanduser()
            if value and value.strip()
            else sandbox.resolve() / "output",
            settings.get("output_template", DEFAULT_TEMPLATE),
        )

    @classmethod
    def from_dict(cls, data: dict) -> "OutputPolicy":
        return cls(Path(data["root"]), data["template"])

    def as_dict(self) -> dict:
        return {"root": str(self.root), "template": self.template}

    def directory(
        self,
        report: str,
        period: str,
        stage: str,
        location: str = "local",
        *,
        check_filesystem: bool = True,
        variant: str | None = None,
    ) -> Path:
        if stage not in STAGES:
            raise ValueError("Invalid output stage")
        return self._directory(
            report, period, stage, location, variant, check_filesystem
        )

    def monitoring_directory(
        self, report: str, period: str, location: str, *, variant: str | None = None
    ) -> Path:
        """Use the launch layout without introducing a downloadable workbook stage."""
        return self._directory(report, period, "monitoring", location, variant, True)

    def _directory(
        self,
        report: str,
        period: str,
        stage: str,
        location: str,
        variant: str | None,
        check_filesystem: bool,
    ) -> Path:
        validate_identity(report, period, location)
        scope = self.root / "shared" if location == "shared" else self.root
        stage_path = stage if variant is None else f"{variant_segment(variant)}/{stage}"
        relative = self.template.format(report=report, period=period, stage=stage_path)
        path = scope.joinpath(*relative.split("/"))
        if len(str(path)) >= 248:
            raise ValueError(
                "Output path is too long for the Windows runtime; choose a shorter root or layout"
            )
        if check_filesystem:
            exact_path(path)
            existing = path
            while not existing.exists() and existing != existing.parent:
                existing = existing.parent
            if not existing.is_dir():
                raise ValueError(
                    f"Output folder is unavailable or occupied by a file: {existing}"
                )
        if not path.is_relative_to(scope):
            raise ValueError("Output path escapes its root")
        return path

    def file_path(
        self,
        report: str,
        period: str,
        stage: str,
        filename: str,
        location: str = "local",
        *,
        variant: str | None = None,
    ) -> Path:
        if stage in {"sources", "processed"}:
            validate_source_filename(filename, processed=stage == "processed")
        else:
            validate_workbook_filename(filename)
        path = (
            self.directory(report, period, stage, location, variant=variant) / filename
        )
        if len(str(path)) >= 260:
            raise ValueError("Output filename makes the Windows path too long")
        if path.exists() and not path.is_file():
            raise ValueError(f"Workbook destination is occupied by a directory: {path}")
        return exact_path(path)

    def attachment_file_path(
        self,
        report,
        period,
        location,
        source,
        batch,
        filename,
        *,
        variant: str | None = None,
    ) -> Path:
        directory = self.directory(report, period, "sources", location, variant=variant)
        return attachment_path(directory, source, batch, filename)


def effective_output_policy(
    sandbox: Path,
    settings: dict,
    report_storage: dict | None = None,
    *,
    check_filesystem: bool = True,
) -> OutputPolicy:
    storage = report_storage or {}
    root = (storage.get("root") or "").strip() or (
        settings.get("output_root") or ""
    ).strip()
    layout = (storage.get("layout") or "").strip() or settings.get(
        "output_template", DEFAULT_TEMPLATE
    )
    return OutputPolicy(
        Path(root) if root else sandbox / "output",
        layout,
        check_filesystem=check_filesystem,
    )
