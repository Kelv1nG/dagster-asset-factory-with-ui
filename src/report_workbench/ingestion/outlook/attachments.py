"""Extract and verify attachments against the pinned message or its explicit fallback."""

import hashlib
import json
import shutil
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4
from zipfile import ZipFile

from openpyxl import load_workbook

from report_workbench.domain.identifiers import identifier
from report_workbench.domain.issues import IssueError, MissingFileIssue, WorkbenchIssue
from report_workbench.domain.report_graph import source_asset_id
from report_workbench.ingestion.outlook.mailbox import (
    NO_MATCH_MESSAGE,
    NoMatchingOutlookEmail,
)
from report_workbench.ingestion.outlook.revisions import (
    archive_directory,
    configured_mail,
    verified_file,
)
from report_workbench.ingestion.sources import (
    AttachmentSettings,
    OutlookMailSettings,
    fallback_filename,
    unc_attachment,
)
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.inspection import atomic_output
from report_workbench.outputs.layout import (
    attachment_path,
    exact_path,
)
from report_workbench.outputs.transactions import (
    checksum,
    protect_output,
    publication_transaction,
)
from report_workbench.reports.period_headers import resolve_period_path
from report_workbench.runtime.filesystem import atomic_text

if TYPE_CHECKING:
    from report_workbench.execution.context import ReportWorkspace


_COMPOUND_FILE = bytes.fromhex("D0CF11E0A1B11AE1")


def _attachment_error(diagnostic: str) -> IssueError:
    return IssueError(
        diagnostic,
        WorkbenchIssue(
            "outlook.attachment_unavailable",
            "Attachment unavailable",
            "The selected attachment could not be retrieved from the saved email.",
            "Check attachment permissions, refresh Outlook Mail and rerun the attachment step.",
            retryable=True,
        ),
    )


def _fallback_file(value: str) -> Path:
    unc_attachment(value)
    return Path(value).resolve(strict=True)


def _validate_attachment(path: Path, filename: str) -> None:
    suffix = Path(filename).suffix.casefold()
    try:
        if suffix == ".xls":
            from excel_data_reader import ExcelReader

            with ExcelReader.open(path):
                pass
        elif suffix == ".xlsx":
            workbook = load_workbook(path)
            workbook.close()
        elif suffix == ".pptx":
            with ZipFile(path) as archive:
                if (
                    "ppt/presentation.xml" not in archive.namelist()
                    or archive.testzip()
                ):
                    raise ValueError("Invalid presentation package")
        elif suffix == ".pdf":
            with path.open("rb") as stream:
                if not stream.read(8).startswith(b"%PDF-"):
                    raise ValueError("Invalid PDF header")
        elif suffix == ".ppt":
            with path.open("rb") as stream:
                if stream.read(8) != _COMPOUND_FILE:
                    raise ValueError("Invalid PowerPoint compound file")
    except Exception:  # noqa: BLE001 - Parser errors can expose attachment content.
        raise IssueError(
            f"Attachment is not a readable {suffix} file: {filename}",
            WorkbenchIssue(
                "outlook.attachment_format",
                "Unreadable attachment",
                "The file does not match the expected attachment format or is damaged.",
                "Open the file in its original application and check its format and extension.",
            ),
        ) from None


def _attachment_path(workspace, name, revision, filename) -> Path:
    return attachment_path(workspace.sources_dir, identifier(name), revision, filename)


def _attachment_receipt(workspace, name) -> Path:
    return exact_path(
        workspace.directory / "attachment-results" / f"{identifier(name)}.json"
    )


def _attachment_fingerprint(settings: AttachmentSettings) -> str:
    return hashlib.sha256(settings.model_dump_json().encode()).hexdigest()


@publication_transaction()
def fetch_attachment(
    workspace: "ReportWorkspace",
    source_name: str,
    settings: AttachmentSettings,
    mail_settings: OutlookMailSettings | None = None,
) -> dict[str, str | int]:
    result = configured_mail(
        workspace.for_asset(source_asset_id(settings.mail)),
        settings.mail,
        mail_settings,
    )
    filename, saved = settings.resolved_filenames(
        workspace.period, variant=workspace.variant
    )
    revision = uuid4().hex
    destination = _attachment_path(workspace, source_name, revision, saved)
    metadata: dict[str, str | int]
    # A temporary name inside the revision folder can exceed the Windows limit
    # even when the final name fits. Stage on the same volume, directly in Sources.
    with atomic_output(destination, staging_dir=workspace.sources_dir) as staged:
        if result["mail_outcome"] == "matched":
            names = [name.casefold() for name in result["metadata"]["attachments"]]
            matches = names.count(filename.casefold())
            if matches != 1:
                raise IssueError(
                    f"Expected one attachment named {filename!r}. The email contained {matches} matches",
                    WorkbenchIssue(
                        "outlook.attachment_ambiguous"
                        if matches
                        else "outlook.attachment_missing",
                        "Multiple matching attachments"
                        if matches
                        else "Attachment not found",
                        f"The selected email contains {matches} attachments with the configured filename.",
                        "Check the attachment filename for this period and verify that Outlook Mail selected the right message.",
                        field_path="attachment.filename",
                    ),
                )
            if filename.casefold() not in {
                name.casefold() for name in result["requested"]
            }:
                raise _attachment_error(
                    f"Run Outlook Mail again to capture the requested attachment {filename!r}"
                )
            if filename.casefold() in result["attachment_errors"]:
                raise _attachment_error(
                    f"Could not capture attachment {filename!r}. Refresh Outlook Mail and check permissions."
                )
            key = f"attachment-{names.index(filename.casefold())}"
            archive = archive_directory(
                workspace.for_asset(source_asset_id(settings.mail)),
                settings.mail,
                result,
            )
            shutil.copyfile(verified_file(archive, result, key), staged)
            if checksum(staged) != result["hashes"][key]:
                raise _attachment_error(
                    "The cached attachment is corrupt. Refresh Outlook Mail."
                )
            metadata = {
                "source_origin": result["source_origin"],
                "cached": result["cached"] or result["run_id"] != workspace.run_id,
            }
            if result.get("email_received_at"):
                metadata["email_received_at"] = result["email_received_at"]
        else:
            if not settings.fallback_path:
                raise NoMatchingOutlookEmail(
                    f"{NO_MATCH_MESSAGE} Network fallback is disabled for this attachment."
                )
            value = resolve_period_path(
                settings.fallback_path, workspace.period, variant=workspace.variant
            )
            fallback = fallback_filename(value)
            settings.check_extensions(fallback, saved)
            try:
                local = value == fallback
                original = (
                    exact_path(workspace.sources_dir / value)
                    if local
                    else _fallback_file(value)
                )
                if not local and any(
                    original.is_relative_to(directory)
                    for directory in (
                        workspace.sources_dir,
                        workspace.inputs_dir,
                        workspace.processed_dir,
                        workspace.reports_dir,
                    )
                ):
                    raise ValueError(
                        "Network fallback overlaps a managed output folder"
                    )
                shutil.copyfile(original, staged)
            except FileNotFoundError as error:
                raise MissingFileIssue(
                    f"Fallback file is unavailable at {workspace.sources_dir / value if local else value}",
                    WorkbenchIssue(
                        "outlook.fallback_missing",
                        "Fallback file not found",
                        "No email matched and the fallback file was unavailable.",
                        "Check the fallback filename in Sources or the shared folder for this period.",
                        field_path="attachment.fallback_path",
                    ),
                ) from error
            except OSError as error:
                raise OSError(
                    f"Fallback file is unavailable at {workspace.sources_dir / value if local else value}"
                ) from error
            metadata = {
                "source_origin": "network_fallback",
                "fallback_location": "sources" if local else "unc",
                "cached": False,
            }
        _validate_attachment(staged, saved)

    metadata.update(
        mail_source=settings.mail,
        mail_revision=result["revision"],
        attachment_settings_hash=_attachment_fingerprint(settings),
        artifact_type=destination.suffix[1:].lower(),
        attachment_path=str(destination),
        size_bytes=destination.stat().st_size,
    )
    if workspace.sandbox_path and workspace.output_policy:
        ArtifactStore(workspace.sandbox_path).publish_attachment(
            workspace.output_policy,
            workspace.report_name,
            workspace.period.key,
            workspace.report_location,
            source_name,
            workspace.launch_id or workspace.run_id,
            revision,
            destination,
            metadata,
            variant=workspace.storage_variant,
        )
    else:
        receipt = _attachment_receipt(workspace, source_name)
        protect_output(receipt)
        atomic_text(
            receipt,
            json.dumps(
                {
                    "revision": revision,
                    "filename": destination.name,
                    "sha256": checksum(destination),
                    "mail_source": settings.mail,
                    "mail_revision": result["revision"],
                    "attachment_settings_hash": metadata["attachment_settings_hash"],
                }
            ),
        )
    return metadata


def fetched_attachment(
    workspace: "ReportWorkspace",
    source_name: str,
    filename: str | None = None,
    *,
    settings: AttachmentSettings | None = None,
    mail_settings: OutlookMailSettings | None = None,
) -> Path:
    identifier(source_name)
    store = None
    if workspace.sandbox_path and workspace.output_policy:
        store = ArtifactStore(workspace.sandbox_path)
        records = store.attachment_records(
            workspace.report_name,
            workspace.period.key,
            workspace.report_location,
            source_name,
            variant=workspace.storage_variant,
        )
    else:
        receipt = _attachment_receipt(workspace, source_name)
        if not receipt.is_file():
            raise FileNotFoundError(f"Run Outlook Attachment {source_name!r} first")
        records = [json.loads(receipt.read_text(encoding="utf-8"))]

    missing = f"Run Outlook Attachment {source_name!r} again to fetch its file"
    mail_source = settings.mail if settings else records[0].get("mail_source")
    if not mail_source:
        raise FileNotFoundError(missing)
    result = configured_mail(
        workspace.for_asset(source_asset_id(mail_source)), mail_source, mail_settings
    )
    entry = next(
        (
            record
            for record in records
            if record.get("mail_source") == mail_source
            and record.get("mail_revision") == result["revision"]
        ),
        None,
    )
    if not entry:
        raise FileNotFoundError(missing)
    if settings and entry.get("attachment_settings_hash") != _attachment_fingerprint(
        settings
    ):
        raise ValueError(
            f"Run Outlook Attachment {source_name!r} again after changing its settings"
        )
    name = entry["name"] if store else entry["filename"]
    if filename is not None and name.casefold() != filename.casefold():
        raise FileNotFoundError(missing)
    if store:
        return store.download(entry["id"])
    path = _attachment_path(workspace, source_name, entry["revision"], name)
    if not path.is_file() or checksum(path) != entry.get("sha256"):
        raise FileNotFoundError(missing)
    return path
