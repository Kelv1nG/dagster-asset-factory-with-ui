"""Read messages through the signed-in Classic Outlook desktop profile."""

import json
import os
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
    """A completed search found no message for a node that needs one."""


class OutlookSearchError(RuntimeError):
    """Expose only known search diagnostics, never raw Outlook errors."""

    MESSAGES: ClassVar[dict[str, str]] = {
        "profile": "Could not open the Classic Outlook profile. Open Classic Outlook and sign in.",
        "offline": "Classic Outlook is offline. Reconnect and retry the search.",
        "folder": (
            "Outlook could not open the folder. Check the folder path and your read permissions. "
            r"Use a backslash for subfolders, for example Inbox\Reports."
        ),
        "denied": "Outlook access denied. Check that your account has permission to read the folder.",
        "read": "Outlook opened the folder but could not finish reading messages. Check folder access and retry.",
        "sender": "Outlook could not verify a sender address. Check the sender filter and Outlook address book.",
        "timeout": "Outlook search timed out. Check the connection and try a narrower date range.",
        "library": "Update the email-handler checkout, reinstall email-extractor and restart Workbench to enable direct mail capture.",
        "capture": "Outlook could not read the selected message. Check its availability and permissions.",
        "unknown": "Outlook search failed before it could finish. Check the Outlook connection and retry.",
    }

    def __init__(self, code: str):
        self.code = code if code in self.MESSAGES else "unknown"
        super().__init__(self.MESSAGES[self.code])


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

    def capture_message(
        self, message: MailboxMessage, directory: Path, requested: list[str]
    ) -> dict: ...


def run_operation(request: dict[str, Any]) -> Any:
    """Run inside the worker process so a stalled COM call can time out."""
    from email_handler.exceptions import FolderNotFoundError
    from email_handler.providers import OutlookProvider
    from email_handler.providers.outlook import MessageReference, SenderLookupError

    stage = "profile"
    try:
        provider = OutlookProvider()
        operation = request["operation"]
        if provider.namespace.Offline:
            raise OutlookSearchError("offline")
        if operation == "capture":
            if not callable(getattr(provider, "capture_message_by_id", None)):
                raise OutlookSearchError("library")
            stage = "capture"
            reference = MessageReference(
                request["entry_id"],
                request["store_id"],
                datetime.fromisoformat(request["received_at"]),
                subject=request["subject"],
            )
            return provider.capture_message_by_id(
                reference, request["directory"], request["requested"]
            )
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
    except OutlookSearchError:
        raise
    except Exception as error:  # noqa: BLE001 - Never send raw COM exceptions to the parent.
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
            [sys.executable, "-m", "report_workbench.ingestion.outlook.mailbox"],
            input=json.dumps({"operation": operation, **args}).encode("ascii"),
            capture_output=True,
            timeout=120,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
        )
        if result.returncode:
            raise OutlookSearchError(
                result.stderr.decode("utf-8", errors="replace").strip()
            )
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

    def capture_message(
        self, message: MailboxMessage, directory: Path, requested: list[str]
    ) -> dict:
        assert isinstance(message.handle, dict)
        return self._invoke(
            "capture", **message.handle, directory=str(directory), requested=requested
        )


def load_outlook_adapter() -> OutlookMailbox:
    reference = os.environ.get("WORKBENCH_OUTLOOK_ADAPTER")
    if not reference:
        return ClassicOutlookMailbox()
    module, _, factory = reference.partition(":")
    if not module or not factory:
        raise ValueError("Expected an Outlook adapter as module:factory")
    return getattr(import_module(module), factory)()


def main() -> None:
    try:
        payload = run_operation(json.load(sys.stdin.buffer))
    except OutlookSearchError as error:
        sys.stderr.write(error.code)
        sys.exit(1)
    print(json.dumps(payload))


if __name__ == "__main__":
    main()
