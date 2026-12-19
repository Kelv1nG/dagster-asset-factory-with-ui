"""Capture Outlook mail outcomes and independently publish their attachments."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

from openpyxl import load_workbook

from report_workbench.inspection_exports import atomic_output
from report_workbench.outlook_mailbox import (
    NO_MATCH_MESSAGE,
    MailboxMessage,
    NoMatchingOutlookEmail,
    OutlookExportError,
    OutlookSearchError,
    load_outlook_adapter,
)
from report_workbench.output_artifacts import ArtifactStore
from report_workbench.output_layout import (
    exact_path,
    message_filename,
    validate_attachment_filename,
)
from report_workbench.period_headers import resolve_period_path
from report_workbench.publication import checksum, publication_transaction
from report_workbench.report_library import atomic_text
from report_workbench.report_sources import (
    AttachmentSettings,
    OutlookMailSettings,
    unc_attachment,
)
from report_workbench.report_workspace import ReportWorkspace, identifier

_COMPOUND_FILE = bytes.fromhex("D0CF11E0A1B11AE1")


def _outlook_call(operation, diagnostic: str, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except Exception:  # noqa: BLE001, S110 - Discard private adapter payloads before raising.
        pass
    raise RuntimeError(diagnostic)


def _search_messages(adapter, **filters):
    try:
        return adapter.find_messages(**filters)
    except OutlookSearchError as error:
        code = error.code
    except PermissionError:
        code = "denied"
    except (TimeoutError, subprocess.TimeoutExpired):
        code = "timeout"
    except Exception:  # noqa: BLE001 - Never expose provider details in the run log.
        code = "unknown"
    raise OutlookSearchError(code)


def _received(message: MailboxMessage) -> datetime | None:
    received = message.received_at
    return (
        received.astimezone(UTC)
        if received and received.utcoffset() is not None
        else None
    )


def _mail_results(workspace: ReportWorkspace, name: str) -> Path:
    return exact_path(workspace.directory / "mail-results" / identifier(name))


def _mail_fingerprint(settings: OutlookMailSettings) -> str:
    return hashlib.sha256(settings.model_dump_json().encode("utf-8")).hexdigest()


def _export_message(mailbox, message, destination: Path) -> None:
    try:
        mailbox.save_message_as_msg(message, destination)
        return
    except OutlookExportError as error:
        failure = OutlookExportError.from_worker(error.diagnostic, destination)
    except Exception as error:  # noqa: BLE001 - Keep raw adapter errors out of Dagster logs.
        failure = OutlookExportError.from_failure("export", destination, error)
    raise failure


@contextmanager
def _staged_message(
    workspace: ReportWorkspace, mailbox, message: MailboxMessage
) -> Iterator[Path]:
    """Give Outlook an unused basename directly in the configured Sources folder."""
    folder = workspace.sources_dir
    try:
        folder.mkdir(parents=True, exist_ok=True)
        # SaveAs requires a path that does not already exist.
        while True:
            staged = exact_path(folder / message_filename(uuid4().hex[:16], folder))
            if not staged.exists():
                break
    except OSError as error:
        raise OutlookExportError.from_failure("export", folder, error) from None

    try:
        _export_message(mailbox, message, staged)
        if not staged.is_file():
            raise OutlookExportError("missing", staged)
        yield exact_path(staged)
    finally:
        staged.unlink(missing_ok=True)


def _archive_message(
    workspace: ReportWorkspace, source_name: str, staged: Path
) -> Path:
    directory = workspace.email_archive_directory(source_name)
    target = directory
    try:
        directory.mkdir(parents=True, exist_ok=True)
        # The output policy can put Sources on a different drive or share.
        # Copy into the archive filesystem before the atomic rename.
        with TemporaryDirectory(dir=directory) as temporary:
            copy = Path(temporary) / "message.msg"
            shutil.copyfile(staged, copy)
            with copy.open("rb") as stream:
                if stream.read(8) != _COMPOUND_FILE:
                    raise OutlookExportError("invalid", staged)
                stream.seek(0)
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            target = exact_path(directory / f"{digest}.msg")
            if not target.is_file() or checksum(target) != digest:
                copy.replace(target)
        return target
    except OSError as error:
        raise OutlookExportError.from_failure("archive", target, error) from None


def _read_result(path: Path) -> dict:
    """A damaged receipt blocks reuse until a later successful acquisition."""
    exact_path(path)
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        result = None
    if (
        isinstance(result, dict)
        and isinstance(result.get("published_at"), int)
        and "run_id" in result
        and result.get("mail_outcome") in ("matched", "no_match", "failed")
    ):
        if result["mail_outcome"] == "failed":
            return result
        if isinstance(result.get("settings_hash"), str) and (
            (
                result["mail_outcome"] == "matched"
                and isinstance(result.get("email_archive_path"), str)
                and isinstance(result.get("message_path"), str)
            )
            or (
                result["mail_outcome"] == "no_match"
                and not any(
                    result.get(key)
                    for key in ("email_archive_path", "message_path", "artifact_id")
                )
            )
        ):
            return result
    return {
        "run_id": None,
        "published_at": path.stat().st_mtime_ns,
        "mail_outcome": "corrupt",
    }


def _mail_entries(directory: Path) -> list[tuple[str, dict]]:
    return [
        (path.stem, _read_result(path))
        for path in directory.glob("*.json")
        if re.fullmatch(r"[0-9a-f]{32}", path.stem)
    ]


def _previous_message(workspace: ReportWorkspace, source: str) -> Path | None:
    """Only replace a file this node published and whose bytes are unchanged."""
    records = _mail_entries(_mail_results(workspace, source))
    previous = max(
        (entry for _, entry in records if entry.get("message_path")),
        key=lambda entry: entry["published_at"],
        default=None,
    )
    if not previous:
        return None
    path = Path(previous["message_path"])
    if (
        path.parent != workspace.sources_dir
        or path.suffix.casefold() != ".msg"
        or not exact_path(path).is_file()
    ):
        return None
    digest = checksum(path)
    if (
        Path(previous["email_archive_path"])
        != workspace.email_archive_directory(source) / f"{digest}.msg"
    ):
        return None
    return path


def _publish_message(
    workspace: ReportWorkspace,
    source: str,
    subject: str,
    archive: Path,
    staged: Path,
    revision: str,
) -> tuple[Path, str | None]:
    directory = staged.parent
    previous = _previous_message(workspace, source)
    with publication_transaction() as transaction:
        for number in count(1):
            path = exact_path(directory / message_filename(subject, directory, number))
            if path == previous:
                transaction.protect(path, staged=staged)
                break
            try:
                if os.name == "nt":
                    staged.rename(path)
                else:
                    os.link(staged, path)
            except FileExistsError:
                continue
            transaction.rollback.callback(path.unlink, missing_ok=True)
            break
        if previous and previous != path:
            transaction.retire(previous)
        if not workspace.sandbox_path or not workspace.output_policy:
            return path, None
        launch_id = workspace.launch_id or workspace.run_id
        if not launch_id:
            raise ValueError("Outlook Mail publication requires a report run")
        store = ArtifactStore(workspace.sandbox_path)
        try:
            [record] = store.publish(
                workspace.output_policy,
                workspace.report_name,
                workspace.period.key,
                workspace.report_location,
                f"source:{source}",
                launch_id,
                [("sources", path)],
                mail_digest=archive.stem,
                mail_revision=revision,
                variant=workspace.variant,
            )
        except OSError as error:
            raise OutlookExportError.from_failure(
                "register", store.folder, error
            ) from None
        return path, record["id"]


def _scope(workspace: ReportWorkspace, source: str) -> dict:
    return {
        "report": workspace.report_name,
        "location": workspace.report_location,
        "period": workspace.period.key,
        "variant": workspace.variant,
        "source": source,
    }


def fetch_outlook_mail(
    workspace: ReportWorkspace,
    source_name: str,
    settings: OutlookMailSettings,
) -> dict[str, str | int]:
    result_id = uuid4().hex
    receipt = _mail_results(workspace, source_name) / f"{result_id}.json"
    result: dict[str, str | int] = {"artifact_type": "mail"}
    identity = {
        "scope": _scope(workspace, source_name),
        "revision": result_id,
        "run_id": workspace.run_id,
        "settings_hash": _mail_fingerprint(settings),
    }
    # Fail closed even if a later write fails because the disk is full.
    atomic_text(
        receipt,
        json.dumps(
            {**identity, "published_at": time.time_ns(), "mail_outcome": "failed"}
        ),
    )
    artifact_id = None
    with publication_transaction() as transaction:
        filters = settings.search_filters(workspace.period, workspace.variant)
        mailbox = _outlook_call(
            load_outlook_adapter, "Check the Outlook adapter configuration"
        )
        messages = _search_messages(mailbox, **filters)
        if not messages:
            result["mail_outcome"] = "no_match"
        else:
            message = messages[0]
            if len(messages) > 1:
                timestamps = [_received(item) for item in messages]
                known = [stamp for stamp in timestamps if stamp is not None]
                if len(known) != len(timestamps) or known.count(max(known)) != 1:
                    raise ValueError(
                        "Could not determine the most recent Outlook email. Review received times or narrow the search."
                    )
                message = messages[timestamps.index(max(known))]
            with _staged_message(workspace, mailbox, message) as staged:
                archive = _archive_message(workspace, source_name, staged)
                try:
                    published, artifact_id = _publish_message(
                        workspace,
                        source_name,
                        message.subject,
                        archive,
                        staged,
                        result_id,
                    )
                except OSError as error:
                    folder = workspace.sources_dir
                    target = folder
                    for candidate in (error.filename2, error.filename):
                        if (
                            candidate
                            and Path(candidate).parent == folder
                            and Path(candidate).suffix.casefold() == ".msg"
                        ):
                            target = Path(candidate)
                            break
                    raise OutlookExportError.from_failure(
                        "publish", target, error
                    ) from None
            result.update(
                mail_outcome="matched",
                email_archive_path=str(archive),
                message_path=str(published),
            )
            if received := _received(message):
                result["email_received_at"] = received.isoformat()
        transaction.protect(receipt)
        atomic_text(
            receipt,
            json.dumps(
                {
                    **identity,
                    "published_at": time.time_ns(),
                    "artifact_id": artifact_id,
                    **result,
                }
            ),
        )
    return result


def _pin_mail_result(path: Path, result_id: str) -> str:
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent, prefix=".pin-") as temporary:
            staged = Path(temporary) / "receipt"
            staged.write_text(result_id, encoding="utf-8")
            try:
                if os.name == "nt":
                    staged.rename(path)
                else:
                    os.link(staged, path)
            except FileExistsError:
                pass
    return path.read_text(encoding="utf-8")


def _mail_for_run(workspace: ReportWorkspace, source_name: str) -> dict:
    directory = _mail_results(workspace, source_name)
    entries = _mail_entries(directory)
    if not entries:
        raise FileNotFoundError(f"Run Outlook Mail source {source_name!r} first")
    own = [
        (key, result)
        for key, result in entries
        if workspace.run_id and result["run_id"] == workspace.run_id
    ]
    result_id, result = max(
        own or entries, key=lambda item: (item[1]["published_at"], item[0])
    )
    if workspace.run_id and not (own and result["mail_outcome"] == "failed"):
        pin = exact_path(
            workspace.directory / "mail-pins" / workspace.run_id / f"{source_name}.txt"
        )
        if not pin.is_relative_to(workspace.directory):
            raise ValueError("Outlook Mail run pin escaped the report workspace")
        pinned = (
            _pin_mail_result(pin, result_id)
            if (pin.is_file() or result.get("mail_outcome") in {"matched", "no_match"})
            else result_id
        )
        if pinned != result_id:
            if not re.fullmatch(r"[0-9a-f]{32}", pinned):
                raise ValueError("Invalid Outlook Mail outcome")
            result_id = pinned
            result = _read_result(directory / f"{pinned}.json")
    if result.get("mail_outcome") == "corrupt":
        raise ValueError(
            f"Saved Outlook Mail receipt is corrupt. Run source {source_name!r} again"
        )
    if result.get("mail_outcome") not in {"matched", "no_match"}:
        raise ValueError(
            f"Run Outlook Mail source {source_name!r} successfully before fetching attachments"
        )
    if "revision" in result and (
        result["revision"] != result_id
        or result.get("scope") != _scope(workspace, source_name)
    ):
        raise ValueError(
            "Outlook Mail receipt belongs to a different source or reporting period"
        )
    if result["mail_outcome"] == "matched":
        archive = exact_path(Path(result["email_archive_path"]))
        if (
            archive.parent != workspace.email_archive_directory(source_name)
            or not re.fullmatch(r"[0-9a-f]{64}\.msg", archive.name)
            or not archive.is_file()
        ):
            raise FileNotFoundError(
                f"Run Outlook Mail source {source_name!r} to refresh its saved message"
            )
        if checksum(archive) != archive.stem:
            raise ValueError(
                f"Saved Outlook message is corrupt. Run Outlook Mail source {source_name!r} again"
            )
        if workspace.sandbox_path and workspace.output_policy and "revision" in result:
            record = ArtifactStore(workspace.sandbox_path).registration(
                result.get("artifact_id") or ""
            )
            if (
                record.get("mail_revision") != result_id
                or record.get("mail_digest") != archive.stem
                or record.get("path") != result.get("message_path")
                or (
                    record["report_id"],
                    record["location"],
                    record["period"],
                    record.get("variant"),
                    record["asset_id"],
                )
                != (
                    workspace.report_name,
                    workspace.report_location,
                    workspace.period.key,
                    workspace.variant,
                    f"source:{source_name}",
                )
            ):
                raise ValueError(
                    "Outlook Mail registration does not match the saved revision"
                )
    result["revision"] = result_id
    return result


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
        raise ValueError(
            f"Attachment is not a readable {suffix} file: {filename}"
        ) from None


def _attachment_path(workspace, name, revision, filename) -> Path:
    if workspace.output_policy:
        return workspace.output_policy.attachment_file_path(
            workspace.report_name,
            workspace.period.key,
            workspace.report_location,
            name,
            revision,
            filename,
            variant=workspace.variant,
        )
    if not re.fullmatch(r"[0-9a-f]{32}", revision):
        raise ValueError("Invalid attachment revision")
    return exact_path(
        workspace.sources_dir
        / "_attachments"
        / identifier(name)
        / revision
        / validate_attachment_filename(filename)
    )


def _attachment_receipt(workspace, name) -> Path:
    return exact_path(
        workspace.directory / "attachment-results" / f"{identifier(name)}.json"
    )


def _attachment_fingerprint(settings: AttachmentSettings) -> str:
    return hashlib.sha256(settings.model_dump_json().encode()).hexdigest()


def _configured_mail(
    workspace: ReportWorkspace,
    source_name: str,
    mail_settings: OutlookMailSettings | None,
) -> dict:
    result = _mail_for_run(workspace, source_name)
    if mail_settings and result.get("settings_hash") != _mail_fingerprint(
        mail_settings
    ):
        raise ValueError(
            f"Run Outlook Mail source {source_name!r} again after changing its search settings"
        )
    return result


def fetch_attachment(
    workspace: ReportWorkspace,
    source_name: str,
    settings: AttachmentSettings,
    mail_settings: OutlookMailSettings | None = None,
) -> dict[str, str | int]:
    result = _configured_mail(workspace, settings.mail, mail_settings)
    filename = settings.filename_for(workspace.period, variant=workspace.variant)
    revision = uuid4().hex
    destination = _attachment_path(
        workspace, source_name, revision, settings.output_filename
    )
    metadata: dict[str, str | int]
    with atomic_output(destination) as staged:
        if result["mail_outcome"] == "matched":
            archive = exact_path(Path(result["email_archive_path"]))
            mailbox = _outlook_call(
                load_outlook_adapter, "Check the Outlook adapter configuration"
            )
            count = _outlook_call(
                mailbox.extract_attachment,
                f"Could not extract {filename!r} from the saved Outlook message",
                archive,
                filename,
                staged,
            )
            if count != 1:
                raise ValueError(
                    f"Expected one attachment named {filename!r}; Outlook found {count}"
                )
            metadata = {"source_origin": "outlook", "email_archive_path": str(archive)}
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
            settings.check_filename(unc_attachment(value).name)
            try:
                original = _fallback_file(value)
                if any(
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
            except OSError as error:
                raise OSError(f"Network fallback is unavailable: {value}") from error
            metadata = {"source_origin": "network_fallback"}
        _validate_attachment(staged, settings.output_filename)

    metadata.update(
        mail_source=settings.mail,
        mail_revision=result["revision"],
        attachment_settings_hash=_attachment_fingerprint(settings),
        artifact_type=destination.suffix[1:].lower(),
        attachment_path=str(destination),
        size_bytes=destination.stat().st_size,
    )
    try:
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
                variant=workspace.variant,
            )
        else:
            atomic_text(
                _attachment_receipt(workspace, source_name),
                json.dumps(
                    {
                        "revision": revision,
                        "filename": destination.name,
                        "sha256": checksum(destination),
                        "mail_source": settings.mail,
                        "mail_revision": result["revision"],
                        "attachment_settings_hash": metadata[
                            "attachment_settings_hash"
                        ],
                    }
                ),
            )
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return metadata


def fetched_attachment(
    workspace: ReportWorkspace,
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
            variant=workspace.variant,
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
    result = _configured_mail(workspace, mail_source, mail_settings)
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
