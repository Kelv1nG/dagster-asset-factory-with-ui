"""Capture Outlook mail outcomes and independently publish their attachments."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Sequence
from contextlib import suppress
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from uuid import uuid4
from zipfile import ZipFile

from openpyxl import load_workbook

from report_workbench.domain.identifiers import identifier
from report_workbench.domain.issues import IssueError, MissingFileIssue, WorkbenchIssue
from report_workbench.ingestion.outlook.mailbox import (
    NO_MATCH_MESSAGE,
    MailboxMessage,
    NoMatchingOutlookEmail,
    OutlookSearchError,
    load_outlook_adapter,
    mailbox_operation,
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
    message_filename,
)
from report_workbench.outputs.transactions import checksum, publication_transaction
from report_workbench.reports.period_headers import resolve_period_path
from report_workbench.runtime.filesystem import atomic_text

if TYPE_CHECKING:
    from report_workbench.execution.context import ReportWorkspace


_COMPOUND_FILE = bytes.fromhex("D0CF11E0A1B11AE1")


def _outlook_call(operation, diagnostic: str, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except Exception:  # noqa: BLE001, S110 - Discard private adapter payloads before raising.
        pass
    raise RuntimeError(diagnostic)


def _search_messages(adapter, **filters):
    try:
        messages = adapter.find_messages(**filters)
        if not isinstance(messages, Sequence) or isinstance(messages, (str, bytes)):
            raise OutlookSearchError("unknown")
        return messages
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


def _mail_results(workspace: "ReportWorkspace", name: str) -> Path:
    return exact_path(workspace.directory / "mail-results" / identifier(name))


def _scope(workspace: "ReportWorkspace", source: str) -> dict:
    return {
        "report": workspace.report_name,
        "period": workspace.period.key,
        "variant": workspace.variant,
        "location": workspace.report_location,
        "source": source,
    }


def _digest(record: dict) -> str:
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()


_MANUAL_MSG = WorkbenchIssue(
    "outlook.manual_msg",
    "Saved email unavailable",
    "Workbench could not read the manual MSG for this period.",
    "Check that the filename matches a readable Outlook MSG in the Sources folder, then choose Reread MSG.",
    field_path="outlook.manual_overrides",
)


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


def _identity(
    workspace: "ReportWorkspace", source: str, settings: OutlookMailSettings
) -> dict:
    manual = settings.manual_filename(workspace.period, workspace.variant)
    # The requirement only changes how a miss is handled. Existing matches stay valid.
    fingerprint = settings.model_dump(exclude={"manual_overrides", "require_match"})
    if manual:
        path = exact_path(workspace.sources_dir / manual)
        try:
            fingerprint["manual"] = {"path": str(path), "sha256": checksum(path)}
        except OSError as error:
            raise IssueError(
                f"Cannot read manual MSG at {path}. Check the filename and permissions.",
                _MANUAL_MSG,
            ) from error
    return {
        "scope": _scope(workspace, source),
        "settings_hash": _digest(fingerprint),
        "source_origin": "manual_msg" if manual else "outlook",
    }


def _read_result(path: Path) -> dict:
    exact_path(path)
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        signature = record.pop("receipt_digest", None)
        if (
            isinstance(record.get("published_at"), int)
            and "run_id" in record
            and record.get("attempt") == path.stem
            and signature == _digest(record)
        ):
            return record
        if (
            not signature
            and "attempt" not in record
            and isinstance(record.get("published_at"), int)
        ):
            # A legacy MSG remains downloadable but has no captured revision.
            return {
                "published_at": record["published_at"],
                "run_id": record.get("run_id"),
                "mail_outcome": "legacy",
            }
    except (ValueError, AttributeError, TypeError):
        pass
    return {
        "published_at": path.stat().st_mtime_ns,
        "run_id": None,
        "mail_outcome": "corrupt",
    }


def _mail_entries(directory: Path) -> list[tuple[str, dict]]:
    return [
        (path.stem, _read_result(path))
        for path in directory.glob("*.json")
        if re.fullmatch("[0-9a-f]{32}", path.stem)
    ]


def annotate_mail_outputs(directory: Path, files: list[dict]) -> None:
    """Explain a prior publication in Assets without rewriting historical runs."""
    outcomes = {}
    for file in files:
        source = file.get("mail_source")
        if not source and (
            file.get("artifact_type") == "mail" or file.get("mail_role")
        ):
            source = file["asset_id"].removeprefix("source:")
        if not source:
            continue
        if source not in outcomes:
            try:
                folder = exact_path(directory / "mail-results" / identifier(source))
                outcomes[source] = max(
                    (record for _, record in _mail_entries(folder)),
                    key=lambda item: item["published_at"],
                    default={},
                )
            except (ValueError, OSError):
                outcomes[source] = {"mail_outcome": "corrupt"}
        latest = outcomes[source]
        if not latest or latest.get("mail_outcome") in {"legacy", "pending"}:
            continue
        if latest.get("mail_outcome") in {"failed", "corrupt"}:
            file["mail_status"] = latest["mail_outcome"]
        elif file.get("mail_revision") != latest.get("revision"):
            file["mail_status"] = (
                "no_match" if latest["mail_outcome"] == "no_match" else "superseded"
            )


def _write_result(path: Path, workspace: "ReportWorkspace", **fields) -> None:
    record = {
        "run_id": workspace.run_id,
        "attempt": path.stem,
        "published_at": time.time_ns(),
        **fields,
    }
    atomic_text(path, json.dumps({**record, "receipt_digest": _digest(record)}))


def _select(messages):
    if len(messages) == 1:
        return messages[0]
    timestamps = [_received(item) for item in messages]
    known = [stamp for stamp in timestamps if stamp is not None]
    if len(known) != len(messages) or known.count(max(known)) != 1:
        raise ValueError(
            "Could not determine the most recent Outlook email. Review received times or narrow the search."
        )
    return messages[timestamps.index(max(known))]


def _metadata(data: dict) -> dict:
    # Whitelist public fields even when a workplace adapter supplies extra data.
    def person(item):
        return {key: item[key] for key in ("name", "email")}

    try:
        result = {
            "subject": data["subject"],
            "sender": person(data["sender"]),
            "sent_at": data["sent_at"],
            "to": [person(item) for item in data["to"]],
            "attachments": data["attachments"],
        }
        if result["sent_at"] is not None:
            datetime.fromisoformat(result["sent_at"])
        if (
            not isinstance(result["subject"], str)
            or not isinstance(result["attachments"], list)
            or any(not isinstance(name, str) for name in result["attachments"])
            or any(
                not isinstance(value, str)
                for item in [result["sender"], *result["to"]]
                for value in item.values()
            )
        ):
            raise ValueError
        return result
    except (KeyError, TypeError, ValueError):
        raise ValueError("The selected email has invalid metadata") from None


def _check_required_match(settings: OutlookMailSettings) -> None:
    if settings.require_match:
        raise NoMatchingOutlookEmail(
            f"{NO_MATCH_MESSAGE} The selected action is 'Fail the mail node'. "
            "Select Manual MSG for this period or adjust the search and run Outlook Mail again."
        )


def _capture(workspace, source, settings, requested, identity) -> dict:
    manual = settings.manual_filename(workspace.period, workspace.variant)
    message = None
    if not manual:
        filters = settings.search_filters(workspace.period, workspace.variant)
        mailbox = _outlook_call(
            load_outlook_adapter, "Check the Outlook adapter configuration"
        )
        with mailbox_operation(
            mailbox, workspace.sandbox_path, workspace.launch_id
        ) as live:
            messages = _search_messages(live, **filters)
        if not messages:
            _check_required_match(settings)
            return {"mail_outcome": "no_match", "revision": uuid4().hex}
        message = _select(messages)
    revision = uuid4().hex
    directory = exact_path(workspace.email_archive_directory(source) / revision)
    with publication_transaction() as transaction:
        directory.mkdir(parents=True)
        transaction.rollback.callback(shutil.rmtree, directory, ignore_errors=True)
        if manual:
            try:
                from email_handler.capture import capture_msg
            except ImportError:
                raise OutlookSearchError("library") from None

            path = exact_path(workspace.sources_dir / manual)
            try:
                data = capture_msg(path, directory, requested)
            except (ValueError, OSError):
                raise IssueError(
                    f"Cannot read manual MSG at {path}. Check the file format and permissions.",
                    _MANUAL_MSG,
                ) from None
            if identity != _identity(workspace, source, settings):
                raise ValueError(
                    "The manual MSG changed while being read. Retry the acquisition."
                )
        else:
            assert message is not None
            try:
                with mailbox_operation(
                    mailbox, workspace.sandbox_path, workspace.launch_id
                ) as live:
                    data = live.capture_message(message, directory, requested)
            except OutlookSearchError:
                raise
            except (TimeoutError, subprocess.TimeoutExpired):
                raise OutlookSearchError("timeout") from None
            except Exception:  # noqa: BLE001 - avoid exposing provider data
                raise OutlookSearchError("capture") from None
        metadata = _metadata(data["metadata"])
        if message and message.subject != metadata["subject"]:
            raise ValueError(
                "Outlook returned a different message. Refresh Outlook Mail."
            )
        metadata_file = exact_path(directory / "metadata.json")
        metadata_file.write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        hashes = {"metadata.json": checksum(metadata_file)}
        body = exact_path(directory / "body.html")
        if body.is_file() and body.stat().st_size:
            hashes["body.html"] = checksum(body)
        names = [name.casefold() for name in metadata["attachments"]]
        errors = {name.casefold() for name in data.get("errors", [])}
        for name in requested:
            key = name.casefold()
            if names.count(key) != 1 or key in errors:
                continue
            path = exact_path(directory / f"attachment-{names.index(key)}")
            if path.is_file() and path.stat().st_size:
                hashes[path.name] = checksum(path)
            else:
                errors.add(key)
        record = {
            "revision": revision,
            "mail_outcome": "matched",
            "hashes": hashes,
            "attachment_errors": sorted(errors),
            "requested": requested,
        }
        if message and (received := _received(message)):
            record["email_received_at"] = received.isoformat()
        return record


def _archive(workspace, source, record):
    revision = record.get("revision", "")
    if not re.fullmatch("[0-9a-f]{32}", revision):
        raise ValueError("Saved mail revision is corrupt. Refresh Outlook Mail.")
    return exact_path(workspace.email_archive_directory(source) / revision)


def _verified(directory: Path, record: dict, name: str) -> Path:
    path = exact_path(directory / name)
    if not path.is_file() or checksum(path) != record["hashes"].get(name):
        raise ValueError(
            f"Saved mail content is missing or corrupt ({name}). Refresh Outlook Mail."
        )
    return path


def _validate_revision(workspace, source, record, *, all_files=False):
    directory = _archive(workspace, source, record)
    metadata = json.loads(
        _verified(directory, record, "metadata.json").read_text(encoding="utf-8")
    )
    if "body.html" in record["hashes"]:
        _verified(directory, record, "body.html")
    if all_files:
        for key in record["hashes"]:
            if re.fullmatch("attachment-[0-9]+", key):
                _verified(directory, record, key)
    if workspace.output_policy and workspace.sandbox_path:
        store = ArtifactStore(workspace.sandbox_path)
        for name, artifact_id in record["registrations"].items():
            entry = store.registration(artifact_id)
            if (
                entry.get("mail_revision") != record["revision"]
                or entry.get("sha256") != record["hashes"][name]
                or entry["path"] != record["published"][name]
                or entry["asset_id"] != f"source:{source}"
                or (
                    entry["report_id"],
                    entry["location"],
                    entry["period"],
                    entry.get("variant"),
                )
                != (
                    workspace.report_name,
                    workspace.report_location,
                    workspace.period.key,
                    workspace.storage_variant,
                )
            ):
                raise ValueError(
                    "Mail registration is inconsistent. Refresh Outlook Mail."
                )
    return metadata


def _owned_files(workspace, source, entries) -> set[Path]:
    previous = next(
        (
            item
            for _, item in entries
            if item.get("published") and item.get("scope") == _scope(workspace, source)
        ),
        None,
    )
    if not previous:
        return set()
    owned = set()
    for name, value in previous["published"].items():
        path = Path(value)
        if (
            path.parent == workspace.sources_dir
            and exact_path(path).is_file()
            and checksum(path) == previous["hashes"][name]
        ):
            owned.add(path)
    return owned


def _publish(workspace, source, record, entries):
    archive = _archive(workspace, source, record)
    metadata = json.loads(
        _verified(archive, record, "metadata.json").read_text(encoding="utf-8")
    )
    folder = workspace.sources_dir
    folder.mkdir(parents=True, exist_ok=True)
    previous = _owned_files(workspace, source, entries)
    keys = [name for name in ("metadata.json", "body.html") if name in record["hashes"]]
    with (
        publication_transaction() as transaction,
        TemporaryDirectory(dir=folder, prefix=".mail-") as temp,
    ):
        for number in count(1):
            base = message_filename(
                metadata["subject"], folder, number, extension=".json"
            )[:-5]
            targets = {
                name: exact_path(folder / (base + Path(name).suffix)) for name in keys
            }
            if all(path in previous or not path.exists() for path in targets.values()):
                break
        for name, target in targets.items():
            stage = Path(temp) / name
            shutil.copyfile(_verified(archive, record, name), stage)
            if checksum(stage) != record["hashes"][name]:
                raise ValueError("Email content changed during publication")
            if target in previous:
                transaction.protect(target, staged=stage)
            else:
                if os.name == "nt":
                    stage.rename(target)
                else:
                    os.link(stage, target)
                transaction.rollback.callback(target.unlink, missing_ok=True)
        for old in previous - set(targets.values()):
            transaction.retire(old)
        record["published"] = {key: str(value) for key, value in targets.items()}
        record["registrations"] = {}
        if workspace.sandbox_path and workspace.output_policy:
            launch_id = workspace.launch_id or workspace.run_id
            if not launch_id:
                raise ValueError("Outlook Mail publication requires a run")
            registered = ArtifactStore(workspace.sandbox_path).publish(
                workspace.output_policy,
                workspace.report_name,
                workspace.period.key,
                workspace.report_location,
                f"source:{source}",
                launch_id,
                [("sources", path) for path in targets.values()],
                mail_revision=record["revision"],
                source_origin=record["source_origin"],
                cached=record["cached"],
                mail_files={
                    path.name: record["hashes"][name] for name, path in targets.items()
                },
                email_received_at=record.get("email_received_at"),
                variant=workspace.storage_variant,
            )
            record["registrations"] = {
                key: item["id"] for key, item in zip(keys, registered, strict=True)
            }


def _refresh_requested(workspace: "ReportWorkspace", source: str) -> bool:
    if (
        workspace.sandbox_path
        and workspace.launch_id
        and re.fullmatch("[a-zA-Z0-9_-]{1,128}", workspace.launch_id)
    ):
        journal = exact_path(
            workspace.sandbox_path / "runs" / (workspace.launch_id + ".json")
        )
        if journal.is_file():
            run = json.loads(journal.read_text(encoding="utf-8"))
            return (workspace.shared and run.get("refresh_shared") is True) or (
                run.get("asset_id") == f"source:{source}"
                and run.get("refresh_mail") is True
            )
    return False


def _record_failure(path: Path, workspace: "ReportWorkspace") -> None:
    # If the disk is full, the pending receipt still prevents reuse.
    with suppress(OSError):
        _write_result(path, workspace, mail_outcome="failed")


def fetch_outlook_mail(
    workspace: "ReportWorkspace",
    source_name: str,
    settings: OutlookMailSettings,
    *,
    attachments: Sequence[AttachmentSettings] = (),
    attachment_variants: Sequence[str] = (),
    refresh: bool = False,
) -> dict[str, str | int]:
    folder = _mail_results(workspace, source_name)
    entries = sorted(
        _mail_entries(folder), key=lambda item: item[1]["published_at"], reverse=True
    )
    receipt = folder / f"{uuid4().hex}.json"
    with publication_transaction() as transaction:
        _write_result(receipt, workspace, mail_outcome="pending")
        transaction.rollback.callback(_record_failure, receipt, workspace)
        identity = _identity(workspace, source_name, settings)
        requested = sorted(
            {
                item.filename_for(workspace.period, variant=key)
                for item in attachments
                for key in (attachment_variants or (workspace.variant,))
                if item.mail == source_name
            },
            key=str.casefold,
        )
        latest = entries[0][1] if entries else {}
        cached = (
            not refresh
            and not _refresh_requested(workspace, source_name)
            and latest.get("mail_outcome") == "matched"
            and all(latest.get(key) == value for key, value in identity.items())
            and latest.get("requested") == requested
        )
        if cached:
            _validate_revision(workspace, source_name, latest, all_files=True)
            record = {
                key: value
                for key, value in latest.items()
                if key not in {"run_id", "attempt", "published_at"}
            }
        else:
            record = _capture(workspace, source_name, settings, requested, identity)
        record.update(identity, cached=cached)
        result = {
            "artifact_type": "mail",
            "mail_outcome": record["mail_outcome"],
            "mail_revision": record["revision"],
            "source_origin": record["source_origin"],
            "cached": cached,
        }
        try:
            if record["mail_outcome"] == "matched":
                _publish(workspace, source_name, record, entries)
                result["metadata_path"] = record["published"]["metadata.json"]
                if "body.html" in record["published"]:
                    result["body_path"] = record["published"]["body.html"]
                if "email_received_at" in record:
                    result["email_received_at"] = record["email_received_at"]
            transaction.protect(receipt)
            _write_result(receipt, workspace, **record)
        except OSError as error:
            raise OSError(
                f"Could not publish Outlook Mail for {source_name!r}. Check write access to {workspace.sources_dir} and {folder}. {error}"
            ) from error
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


def _mail_for_run(workspace: "ReportWorkspace", source_name: str) -> dict:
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
    if workspace.run_id and not (
        own and result["mail_outcome"] in {"failed", "pending"}
    ):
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
            f"Saved Outlook Mail receipt is corrupt or from a different source. Run source {source_name!r} again"
        )
    if result.get("mail_outcome") not in {"matched", "no_match"}:
        raise ValueError(
            f"Run Outlook Mail source {source_name!r} successfully before reading its contents"
        )
    if result.get("scope") != _scope(workspace, source_name):
        raise ValueError(
            "Saved Outlook Mail belongs to a different source or reporting period"
        )
    if result["mail_outcome"] == "matched":
        result["metadata"] = _validate_revision(workspace, source_name, result)
    elif result.get("source_origin") != "outlook" or "published" in result:
        raise ValueError("Invalid search miss. Refresh Outlook Mail.")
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


def verify_saved_mail(workspace: "ReportWorkspace", source: str) -> None:
    """Check the stored outcome and all requested files before sharing across runs."""
    result = _mail_for_run(workspace, source)
    if result["mail_outcome"] == "matched":
        _validate_revision(workspace, source, result, all_files=True)


def _configured_mail(
    workspace: "ReportWorkspace",
    source_name: str,
    mail_settings: OutlookMailSettings | None,
) -> dict:
    result = _mail_for_run(workspace, source_name)
    if mail_settings and result["mail_outcome"] == "no_match":
        _check_required_match(mail_settings)
    if (
        mail_settings
        and result.get("settings_hash")
        != _identity(workspace, source_name, mail_settings)["settings_hash"]
    ):
        raise ValueError(
            f"Run Outlook Mail source {source_name!r} again after changing its search settings"
        )
    return result


def saved_mail_body(
    workspace: "ReportWorkspace",
    source_name: str,
    mail_settings: OutlookMailSettings | None = None,
) -> Path:
    """Use the run's verified archive, even if a refresh replaced the public HTML."""
    result = _configured_mail(workspace, source_name, mail_settings)
    if result["mail_outcome"] != "matched":
        raise IssueError(
            f"No matching email for {source_name!r}. Run Outlook Mail again.",
            WorkbenchIssue(
                "outlook.no_match",
                "No matching email",
                "The email table needs a message, but the search found none.",
                "Check the Outlook Mail search filters and rerun the mail source.",
            ),
        )
    if "body.html" not in result["hashes"]:
        raise IssueError(
            f"Email from {source_name!r} has no HTML body.",
            WorkbenchIssue(
                "outlook.no_html",
                "Email has no HTML body",
                "The selected email has no HTML body to extract tables from.",
                "Check the selected message or use an attachment if the table is in a file.",
            ),
        )
    return exact_path(_archive(workspace, source_name, result) / "body.html")


def fetch_attachment(
    workspace: "ReportWorkspace",
    source_name: str,
    settings: AttachmentSettings,
    mail_settings: OutlookMailSettings | None = None,
) -> dict[str, str | int]:
    result = _configured_mail(
        workspace.for_asset("source:" + settings.mail), settings.mail, mail_settings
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
            archive = _archive(
                workspace.for_asset("source:" + settings.mail), settings.mail, result
            )
            shutil.copyfile(_verified(archive, result, key), staged)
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
                variant=workspace.storage_variant,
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
    result = _configured_mail(
        workspace.for_asset("source:" + mail_source), mail_source, mail_settings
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
