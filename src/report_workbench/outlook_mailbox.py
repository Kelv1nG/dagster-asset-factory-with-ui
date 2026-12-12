"""Read messages through the signed-in Classic Outlook desktop profile."""

import json
import os
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from importlib import import_module
from pathlib import Path
from typing import Protocol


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
$app = New-Object -ComObject Outlook.Application
$session = $app.GetNamespace('MAPI')
if ($request.operation -eq 'attachment') {
    $item = $session.OpenSharedItem($request.archive)
    $matches = @($item.Attachments | Where-Object { $_.FileName -ieq $request.name })
    if ($matches.Count -eq 1) { $matches[0].SaveAsFile($request.destination) }
    Write-Output $matches.Count
    return
}
if ($session.Offline) { throw 'The Outlook profile is offline' }
if ($request.operation -eq 'message') {
    $item = $session.GetItemFromID($request.handle.entry, $request.handle.store)
    $item.SaveAs($request.destination, 9)
    return
}
$account = $null
foreach ($candidate in $session.Accounts) {
    if ($candidate.SmtpAddress -ieq $request.mailbox) { $account = $candidate; break }
}
$parts = $request.folder.Split('\')
if (-not $account) {
    $recipient = $session.CreateRecipient($request.mailbox)
    if (-not $recipient.Resolve()) { throw 'Mailbox could not be resolved' }
    $inbox = $session.GetSharedDefaultFolder($recipient, 6)
}
if ($parts[0] -ieq 'Inbox') {
    if ($account) { $folder = $account.DeliveryStore.GetDefaultFolder(6) } else { $folder = $inbox }
    $parts = @($parts | Select-Object -Skip 1)
} else {
    if ($account) { $folder = $account.DeliveryStore.GetRootFolder() } else { $folder = $inbox.Parent }
}
foreach ($part in $parts) { $folder = $folder.Folders.Item($part) }
$results = [System.Collections.Generic.List[object]]::new()
foreach ($item in $folder.Items) {
    if ($item.Class -ne 43 -or ([string]$item.Subject).Trim() -cne $request.subject) { continue }
    if ($request.sender) {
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
