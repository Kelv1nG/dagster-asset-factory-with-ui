"""Read messages through the signed-in Classic Outlook desktop profile."""

import errno
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager, suppress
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
        "timeout": "Outlook operation timed out. Check for other mailbox activity, check the connection and try a narrower date range.",
        "canceled": "Outlook operation canceled before accessing the mailbox.",
        "capacity": "Could not reserve an Outlook slot. Check workspace access and retry.",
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


def _lock_slot(fd: int) -> bool:
    # Both systems allow locking past EOF. Keep the files in place so every
    # worker, including a restarted application, contends on the same file.
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return False
        raise OutlookSearchError("capacity") from None
    return True


def _wait_path(root: Path, launch_id: str) -> Path:
    return root / "state" / "outlook-slots" / f"waiting-{launch_id}.lock"


def outlook_waiting(root: Path, launch_id: str) -> bool:
    """A dead worker can leave a file behind, but cannot keep its lock."""
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", launch_id):
        return False
    try:
        with _wait_path(root, launch_id).open("r+b") as marker:
            return not _lock_slot(marker.fileno())
    except (OSError, OutlookSearchError):
        return False


def _register_wait(notice: ExitStack, root: Path, launch_id: str) -> bool:
    # Monitoring is best effort. Never prevent a search if a notice cannot be written.
    path = _wait_path(root, launch_id)

    def cleanup():
        with suppress(OSError):
            path.unlink()

    with suppress(OSError, OutlookSearchError):
        marker = path.open("a+b")
        notice.callback(cleanup)
        notice.enter_context(marker)
        marker.seek(0)
        if _lock_slot(marker.fileno()):
            return True
    # A history poll can briefly hold the marker. Retry on the next wait cycle.
    notice.close()
    return False


@contextmanager
def outlook_slot(
    root: Path,
    launch_id: str | None,
    *,
    timeout: float = 120,
    worker_pid: int | None = None,
) -> Iterator[None]:
    """Hold one workspace permit in the process that actually accesses Outlook."""
    if launch_id and not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", launch_id):
        raise OutlookSearchError("capacity")
    journal = root / "runs" / f"{launch_id}.json" if launch_id else None
    if journal and not journal.exists():
        # Standalone materializations may have no Workbench launch journal.
        journal = None

    def check_launch() -> dict:
        if worker_pid is not None:
            import psutil

            if not psutil.pid_exists(worker_pid):
                raise OutlookSearchError("canceled")
        if journal is None:
            return {}
        try:
            entry = json.loads(journal.read_bytes())
        except (OSError, ValueError):
            raise OutlookSearchError("capacity") from None
        if not isinstance(entry, dict):
            raise OutlookSearchError("capacity")
        if entry.get("cancel_requested") or entry.get("status", "RUNNING") not in {
            "RUNNING",
            "QUEUED",
        }:
            raise OutlookSearchError("canceled")
        return entry

    limit = check_launch().get("max_concurrent_outlook", 1)
    if type(limit) is not int or not 1 <= limit <= 8:
        raise OutlookSearchError("capacity")
    directory = root / "state" / "outlook-slots"
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise OutlookSearchError("capacity") from None
    deadline = time.monotonic() + timeout
    waiting = False
    with ExitStack() as notice:
        while True:
            for index in range(limit):
                try:
                    handle = (directory / f"{index}.lock").open("a+b")
                except OSError:
                    raise OutlookSearchError("capacity") from None
                with handle:
                    handle.seek(0)
                    if _lock_slot(handle.fileno()):
                        notice.close()
                        check_launch()
                        yield
                        return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise OutlookSearchError("timeout")
            if launch_id and not waiting:
                waiting = _register_wait(notice, root, launch_id)
            time.sleep(min(remaining, 0.1))
            check_launch()
            if time.monotonic() >= deadline:
                raise OutlookSearchError("timeout")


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


@dataclass
class ClassicOutlookMailbox:
    sandbox: Path | None = None
    launch_id: str | None = None

    def _invoke(self, operation: str, **args):
        if os.name != "nt":
            raise RuntimeError("Classic Outlook requires a Windows desktop profile")
        request = {"operation": operation, **args}
        if self.sandbox:
            request["workspace"] = [str(self.sandbox), self.launch_id]
            request["worker_pid"] = os.getpid()
        result = subprocess.run(
            [sys.executable, "-m", "report_workbench.ingestion.outlook.mailbox"],
            input=json.dumps(request).encode("ascii"),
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


@contextmanager
def mailbox_operation(
    adapter: OutlookMailbox, sandbox: Path | None, launch_id: str | None
) -> Iterator[OutlookMailbox]:
    if sandbox is None:
        yield adapter
    elif type(adapter) is ClassicOutlookMailbox:
        # The COM subprocess can outlive a killed Dagster worker. It must own
        # its own permit until the call returns or the subprocess is killed.
        yield ClassicOutlookMailbox(sandbox, launch_id)
    else:
        with outlook_slot(sandbox, launch_id):
            yield adapter


def _execute_request(request: dict) -> Any:
    workspace = request.pop("workspace", None)
    if workspace is None:
        return run_operation(request)
    sandbox, launch_id = workspace
    with outlook_slot(
        Path(sandbox), launch_id, worker_pid=request.pop("worker_pid", None)
    ):
        return run_operation(request)


def main() -> None:
    try:
        payload = _execute_request(json.load(sys.stdin.buffer))
    except OutlookSearchError as error:
        sys.stderr.write(error.code)
        sys.exit(1)
    print(json.dumps(payload))


if __name__ == "__main__":
    main()
