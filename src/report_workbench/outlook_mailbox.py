"""Read messages through the signed-in Classic Outlook desktop profile."""

import json
import os
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from importlib import import_module
from pathlib import Path
from typing import ClassVar, Protocol

NO_MATCH_MESSAGE = (
    "No matching Outlook email. The search completed successfully. "
    "Check the folder, exact subject (including capitalization) and any sender filter."
)


class NoMatchingOutlookEmail(FileNotFoundError):
    """An attachment needs a matching email and has no network fallback."""


class OutlookSearchError(RuntimeError):
    """Expose only known search diagnostics, never raw Outlook errors."""

    MESSAGES: ClassVar[dict[str, str]] = {
        "profile": "Could not open the Classic Outlook profile. Open Classic Outlook and sign in.",
        "offline": "Classic Outlook is offline. Reconnect and retry the search.",
        "mailbox": "Outlook could not resolve the mailbox. Check the mailbox address in Classic Outlook.",
        "shared": "Outlook could not open the shared inbox. Check that you can open it in Classic Outlook.",
        "folder": (
            "Outlook could not open the folder. Check the folder path and your read permissions. "
            r"Use a backslash for subfolders, for example Inbox\ORT."
        ),
        "denied": "Outlook access denied. Check that your account has permission to read the mailbox and folder.",
        "read": "Outlook opened the folder but could not finish reading messages. Check folder access and retry.",
        "sender": "Outlook could not verify a sender address. Check the sender filter and Outlook address book.",
        "timeout": "Outlook search timed out. Check the connection and try a smaller folder.",
        "unknown": "Outlook search failed before it could finish. Check the Outlook connection and retry.",
    }

    def __init__(self, code: str):
        self.code = code if code in self.MESSAGES else "unknown"
        super().__init__(self.MESSAGES[self.code])


@dataclass(frozen=True)
class MailboxMessage:
    handle: object
    received_at: datetime | None = None


class OutlookMailbox(Protocol):
    def find_messages(
        self,
        *,
        mailbox: str,
        folder: str,
        subject: str,
        sender: str | None = None,
        max_matches: int | None = None,
    ) -> Sequence[MailboxMessage]: ...

    def save_message_as_msg(
        self, message: MailboxMessage, destination: Path
    ) -> None: ...

    def extract_attachment(
        self, archive: Path, name: str, destination: Path
    ) -> int: ...


_OUTLOOK = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
$stage = 'profile'
trap {
    if ($request.operation -eq 'search') {
        # COM errors can be wrapped by PowerShell method invocations.
        $cause = $_.Exception
        while ($cause) {
            if ($cause.HResult -eq 0x80070005) { $stage = 'denied'; break }
            $cause = $cause.InnerException
        }
        [Console]::Error.Write($stage)
    }
    exit 1
}
$app = New-Object -ComObject Outlook.Application
$session = $app.GetNamespace('MAPI')
if (-not $session) { throw 'No Outlook session' }
if ($request.operation -eq 'attachment') {
    $item = $session.OpenSharedItem($request.archive)
    $matches = @($item.Attachments | Where-Object { $_.FileName -ieq $request.name })
    if ($matches.Count -eq 1) { $matches[0].SaveAsFile($request.destination) }
    Write-Output $matches.Count
    return
}
if ($session.Offline) { $stage = 'offline'; throw 'The Outlook profile is offline' }
if ($request.operation -eq 'message') {
    $item = $session.GetItemFromID($request.handle.entry, $request.handle.store)
    $item.SaveAs($request.destination, 9)
    return
}
$stage = 'mailbox'
$account = $null
foreach ($candidate in $session.Accounts) {
    if ($candidate.SmtpAddress -ieq $request.mailbox) { $account = $candidate; break }
}
$parts = $request.folder.Split('\')
if (-not $account) {
    $recipient = $session.CreateRecipient($request.mailbox)
    if (-not $recipient.Resolve()) { throw 'Mailbox could not be resolved' }
    $stage = 'shared'
    $inbox = $session.GetSharedDefaultFolder($recipient, 6)
    if (-not $inbox) { throw 'No shared inbox' }
}
$stage = 'folder'
if ($parts[0] -ieq 'Inbox') {
    if ($account) { $folder = $account.DeliveryStore.GetDefaultFolder(6) } else { $folder = $inbox }
    $parts = @($parts | Select-Object -Skip 1)
} else {
    if ($account) { $folder = $account.DeliveryStore.GetRootFolder() } else { $folder = $inbox.Parent }
}
foreach ($part in $parts) { $folder = $folder.Folders.Item($part) }
if (-not $folder) { throw 'Folder unavailable' }
$stage = 'read'
$items = $folder.Items
if ($null -eq $items) { throw 'Messages unavailable' }
$results = [System.Collections.Generic.List[object]]::new()
foreach ($item in $items) {
    if ($item.Class -ne 43 -or ([string]$item.Subject).Trim() -cne $request.subject) { continue }
    if ($request.sender) {
        $stage = 'sender'
        $sender = $item.SenderEmailAddress
        if ($item.SenderEmailType -eq 'EX') {
            $address = $item.Sender
            $exchange = $address.GetExchangeUser()
            if ($exchange) { $sender = $exchange.PrimarySmtpAddress }
            else {
                $list = $address.GetExchangeDistributionList()
                if ($list) { $sender = $list.PrimarySmtpAddress }
                else { throw 'Sender address could not be resolved' }
            }
        }
        $stage = 'read'
        if (([string]$sender).Trim() -ine $request.sender) { continue }
    }
    $results.Add(@{
        entry = $item.EntryID; store = $folder.StoreID
        received_at = ([datetime]$item.ReceivedTime).ToUniversalTime().ToString('o')
    })
    if ($request.max_matches -and $results.Count -ge $request.max_matches) { break }
}
ConvertTo-Json -InputObject ($results.ToArray()) -Depth 5 -Compress
"""


class ClassicOutlookMailbox:
    def _invoke(self, operation: str, **args):
        if os.name != "nt":
            raise RuntimeError("Classic Outlook requires a Windows desktop profile")
        powershell = (
            Path(os.environ.get("SystemRoot", r"C:\Windows"))
            / "System32/WindowsPowerShell/v1.0/powershell.exe"
        )
        # ASCII JSON avoids PowerShell's locale-dependent stdin decoding.
        result = subprocess.run(
            [
                str(powershell),
                "-NoProfile",
                "-NonInteractive",
                "-STA",
                "-Command",
                _OUTLOOK,
            ],
            input=json.dumps({"operation": operation, **args}).encode("ascii"),
            capture_output=True,
            timeout=120,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
        )
        if result.returncode:
            if operation == "search":
                raise OutlookSearchError(
                    result.stderr.decode("utf-8", errors="replace").strip()
                )
            raise RuntimeError("Classic Outlook could not complete the request")
        return (
            json.loads(result.stdout.decode("utf-8"))
            if operation != "message"
            else None
        )

    def find_messages(self, **settings) -> list[MailboxMessage]:
        messages = []
        for row in self._invoke("search", **settings):
            handle = {key: row[key] for key in ("entry", "store")}
            messages.append(
                MailboxMessage(
                    handle,
                    datetime.fromisoformat(row["received_at"]),
                )
            )
        return messages

    def save_message_as_msg(self, message: MailboxMessage, destination: Path) -> None:
        self._invoke("message", handle=message.handle, destination=str(destination))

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
