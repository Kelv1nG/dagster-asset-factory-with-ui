"""Read messages through the signed-in Classic Outlook desktop profile."""

import errno
import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from typing import Any, ClassVar, Protocol

NO_MATCH_MESSAGE = (
    "No matching Outlook email. The search completed successfully. "
    "Check the folder, subject text and capitalization, received dates and sender filter."
)


class NoMatchingOutlookEmail(FileNotFoundError):
    """An attachment needs a matching email and has no network fallback."""


class OutlookSearchError(RuntimeError):
    """Expose only known search diagnostics, never raw Outlook errors."""

    MESSAGES: ClassVar[dict[str, str]] = {
        "profile": "Could not open the Classic Outlook profile. Open Classic Outlook and sign in.",
        "offline": "Classic Outlook is offline. Reconnect and retry the search.",
        "folder": (
            "Outlook could not open the folder. Check the folder path and your read permissions. "
            r"Use a backslash for subfolders, for example Inbox\ORT."
        ),
        "denied": "Outlook access denied. Check that your account has permission to read the folder.",
        "read": "Outlook opened the folder but could not finish reading messages. Check folder access and retry.",
        "sender": "Outlook could not verify a sender address. Check the sender filter and Outlook address book.",
        "timeout": "Outlook search timed out. Check the connection and try a narrower date range.",
        "unknown": "Outlook search failed before it could finish. Check the Outlook connection and retry.",
    }

    def __init__(self, code: str):
        self.code = code if code in self.MESSAGES else "unknown"
        super().__init__(self.MESSAGES[self.code])


def _windows_status(error: BaseException | None) -> int | None:
    """Read numeric codes only, including the inner status from COM Invoke."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        info = getattr(error, "excepinfo", None)
        inner = info[5] if isinstance(info, tuple) and len(info) > 5 else None
        for value in (
            inner,
            getattr(error, "hresult", None),
            getattr(error, "winerror", None),
        ):
            if isinstance(value, int) and value:
                return value & 0xFFFFFFFF
        error = error.__cause__
    return None


def _file_reason(error: BaseException, status: int | None) -> str:
    if status in {32, 33, 0x80070020, 0x80070021, 0x80030020, 0x80030021}:
        return "locked"
    if status in {5, 0x80070005, 0x80030005} or isinstance(error, PermissionError):
        return "denied"
    if (
        status in {39, 112, 0x80070070, 0x80030070}
        or getattr(error, "errno", None) == errno.ENOSPC
    ):
        return "full"
    if (
        status in {206, 0x800700CE}
        or getattr(error, "errno", None) == errno.ENAMETOOLONG
    ):
        return "long"
    if status in {2, 3, 53, 67, 123, 0x80070003, 0x80030003} or isinstance(
        error, FileNotFoundError
    ):
        return "path"
    if isinstance(error, (TimeoutError, subprocess.TimeoutExpired)):
        return "timeout"
    return "unknown"


class OutlookExportError(RuntimeError):
    """Pass only recognized stages and numeric status codes out of Outlook."""

    STAGES: ClassVar[dict[str, str]] = {
        "profile": "Could not connect to Classic Outlook for export. Open Outlook and check the signed-in profile.",
        "offline": "Classic Outlook went offline after the search. Reconnect and retry.",
        "reopen": "Outlook could not reopen the matched email by ID. Check whether it was moved or deleted and rerun Outlook Mail.",
        "read_denied": "Outlook denied read access when reopening the matched email. Check folder and message permissions.",
        "lookup_api": "Outlook GetItemFromID is unavailable when reopening the matched email. Check Classic Outlook and the installed email-handler package.",
        "save_api": "Outlook SaveAs is unavailable on the reopened item. Check the item in Classic Outlook.",
        "register": "Workbench could not register the .msg in Assets. Check write access to the sandbox state folder.",
        "save": "Outlook SaveAs failed while saving the temporary .msg.",
        "export": "The matched email could not be exported as a temporary .msg.",
        "missing": "Outlook finished exporting but did not create the .msg file.",
        "invalid": "Outlook produced an invalid or incomplete .msg file.",
        "archive": "Workbench could not store the internal .msg archive.",
        "publish": "The email was archived, but Workbench could not publish the .msg to Sources.",
        "worker": "The Outlook export worker failed without a recognized diagnostic. Check the installed email-handler package.",
    }
    REASONS: ClassVar[dict[str, str]] = {
        "denied": "Access denied. Check write permissions and whether the file is open or protected.",
        "locked": "The file is locked. Close it in Outlook or another app and retry.",
        "full": "Insufficient disk space. Free up space and retry.",
        "long": "The path is too long. Choose a shorter folder path.",
        "path": "The destination path is invalid or unavailable. Check the folder and drive connection.",
        "timeout": "The export timed out. Check for Outlook prompts or connection problems.",
    }

    def __init__(
        self,
        stage: str,
        destination: Path,
        reason: str = "unknown",
        status: int | None = None,
    ):
        self.stage = stage if stage in self.STAGES else "worker"
        self.reason = reason if reason in self.REASONS else "unknown"
        self.status = status
        self.diagnostic = f"{self.stage}:{self.reason}" + (
            f":{status:08X}" if status else ""
        )
        parts = [self.STAGES[self.stage]]
        if self.reason in self.REASONS:
            parts.append(self.REASONS[self.reason])
        elif self.stage in {"save", "export"}:
            parts.append(
                "Check whether Outlook allows saving this message and can write to the folder."
            )
        if status:
            parts.append(f"(0x{status:08X})")
        if self.stage not in {
            "profile",
            "offline",
            "reopen",
            "read_denied",
            "lookup_api",
        }:
            parts.append(f"Path: {destination}")
        super().__init__(" ".join(parts))

    @classmethod
    def from_worker(cls, diagnostic: str, destination: Path):
        match = re.fullmatch(r"([a-z_]+):([a-z_]+)(?::([A-F0-9]{8}))?", diagnostic)
        if not match:
            return cls("worker", destination)
        return cls(
            match[1], destination, match[2], int(match[3], 16) if match[3] else None
        )

    @classmethod
    def from_failure(cls, stage: str, destination: Path, error: BaseException):
        status = _windows_status(error)
        if stage == "save" and error.__cause__ is not None:
            error = error.__cause__
        if isinstance(error, AttributeError) and stage in {"save", "reopen"}:
            return cls("save_api" if stage == "save" else "lookup_api", destination)
        reason = _file_reason(error, status)
        if stage == "profile":
            reason = "unknown"
        if stage == "reopen":
            if reason == "denied":
                stage = "read_denied"
            reason = "unknown"
        return cls(stage, destination, reason, status)


@dataclass(frozen=True)
class MailboxMessage:
    handle: object
    received_at: datetime | None = None
    subject: str = ""


class OutlookMailbox(Protocol):
    def find_messages(
        self,
        *,
        folder: str,
        subjects: list[str],
        exact_match: bool,
        date_from: datetime | None,
        date_to: datetime | None,
        sender: str | None = None,
    ) -> Sequence[MailboxMessage]: ...

    def save_message_as_msg(
        self, message: MailboxMessage, destination: Path
    ) -> None: ...

    def extract_attachment(
        self, archive: Path, name: str, destination: Path
    ) -> int: ...


def run_operation(request: dict[str, Any]) -> Any:
    """Run inside the worker process so a stalled COM call can time out."""
    from email_handler.exceptions import (
        FolderNotFoundError,
        InvalidSavePathError,
        MessageSaveError,
    )
    from email_handler.providers import OutlookProvider
    from email_handler.providers.outlook import MessageReference, SenderLookupError

    stage = "profile"
    try:
        provider = OutlookProvider()
        operation = request["operation"]
        if operation == "attachment":
            return provider.extract_saved_attachment(
                request["archive"], request["name"], request["destination"]
            )
        if provider.namespace.Offline:
            if operation == "message":
                raise OutlookExportError("offline", Path(request["destination"]))
            raise OutlookSearchError("offline")
        if operation == "message":
            stage = "worker"
            reference = MessageReference(
                request["entry_id"],
                request["store_id"],
                datetime.fromisoformat(request["received_at"]),
                subject=request["subject"],
            )
            stage = "reopen"
            provider.save_message_by_id(reference, request["destination"])
            return None
        stage = "read"
        filters = {k: v for k, v in request.items() if k != "operation"}
        for key in ("date_from", "date_to"):
            if filters.get(key):
                filters[key] = datetime.fromisoformat(filters[key])
        return [
            {
                "subject": match.subject,
                "entry_id": match.entry_id,
                "store_id": match.store_id,
                "received_at": match.received_time.astimezone(UTC).isoformat(),
            }
            for match in provider.latest_messages(**filters)
        ]
    except (OutlookSearchError, OutlookExportError):
        raise
    except Exception as error:  # noqa: BLE001 - Never send raw COM exceptions to the parent.
        if request.get("operation") == "message":
            destination = Path(request["destination"])
            if isinstance(error, (InvalidSavePathError, FileExistsError)):
                raise OutlookExportError("export", destination, "path") from None
            if isinstance(error, MessageSaveError):
                stage = "save"
            raise OutlookExportError.from_failure(stage, destination, error) from None
        if isinstance(error, FolderNotFoundError):
            stage = "folder"
        if isinstance(error, SenderLookupError):
            stage = "sender"
        cause: BaseException | None = error
        while cause:
            if (
                isinstance(cause, PermissionError)
                or getattr(cause, "hresult", None) == -2147024891
            ):
                stage = "denied"
                break
            cause = cause.__cause__
    raise OutlookSearchError(stage)


class ClassicOutlookMailbox:
    def _invoke(self, operation: str, **args):
        if os.name != "nt":
            raise RuntimeError("Classic Outlook requires a Windows desktop profile")
        result = subprocess.run(
            [sys.executable, "-m", "report_workbench.outlook_mailbox"],
            input=json.dumps({"operation": operation, **args}).encode("ascii"),
            capture_output=True,
            timeout=120,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
        )
        if result.returncode:
            if operation == "message":
                raise OutlookExportError.from_worker(
                    result.stderr.decode("ascii", errors="replace").strip(),
                    Path(args["destination"]),
                )
            if operation == "search":
                raise OutlookSearchError(
                    result.stderr.decode("utf-8", errors="replace").strip()
                )
            raise RuntimeError("Classic Outlook could not complete the request")
        return json.loads(result.stdout)

    def find_messages(self, **settings) -> list[MailboxMessage]:
        for key in ("date_from", "date_to"):
            if settings.get(key):
                settings[key] = settings[key].isoformat()
        return [
            MailboxMessage(
                row, datetime.fromisoformat(row["received_at"]), row["subject"]
            )
            for row in self._invoke("search", **settings)
        ]

    def save_message_as_msg(self, message: MailboxMessage, destination: Path) -> None:
        assert isinstance(message.handle, dict)
        self._invoke("message", **message.handle, destination=str(destination))

    def extract_attachment(self, archive: Path, name: str, destination: Path) -> int:
        return self._invoke(
            "attachment", archive=str(archive), name=name, destination=str(destination)
        )


def load_outlook_adapter() -> OutlookMailbox:
    reference = os.environ.get("WORKBENCH_OUTLOOK_ADAPTER")
    if not reference:
        return ClassicOutlookMailbox()
    module, _, factory = reference.partition(":")
    if not module or not factory:
        raise ValueError("Expected an Outlook adapter as module:factory")
    return getattr(import_module(module), factory)()


if __name__ == "__main__":
    try:
        payload = run_operation(json.load(sys.stdin.buffer))
    except OutlookExportError as error:
        sys.stderr.write(error.diagnostic)
        sys.exit(1)
    except OutlookSearchError as error:
        sys.stderr.write(error.code)
        sys.exit(1)
    print(json.dumps(payload))
