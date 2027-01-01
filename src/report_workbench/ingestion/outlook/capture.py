"""Search Outlook or read a manual MSG into a new immutable archive."""

import json
import shutil
import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import uuid4

from report_workbench.domain.issues import IssueError
from report_workbench.ingestion.outlook.mailbox import (
    MailboxMessage,
    OutlookSearchError,
    load_outlook_adapter,
    mailbox_operation,
)
from report_workbench.ingestion.outlook.revisions import (
    MANUAL_MSG_ISSUE,
    check_required_match,
    mail_identity,
)
from report_workbench.outputs.layout import exact_path
from report_workbench.outputs.transactions import checksum, publication_transaction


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


def capture_message(workspace, source, settings, requested, identity) -> dict:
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
            check_required_match(settings)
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
                    MANUAL_MSG_ISSUE,
                ) from None
            if identity != mail_identity(workspace, source, settings):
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
