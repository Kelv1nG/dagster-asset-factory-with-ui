"""Read, validate and pin Outlook outcomes for body and attachment consumers."""

import hashlib
import json
import os
import re
import time
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from report_workbench.domain.identifiers import identifier
from report_workbench.domain.issues import IssueError, WorkbenchIssue
from report_workbench.domain.report_graph import source_asset_id
from report_workbench.ingestion.outlook.mailbox import (
    NO_MATCH_MESSAGE,
    NoMatchingOutlookEmail,
)
from report_workbench.ingestion.sources import OutlookMailSettings
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.layout import exact_path
from report_workbench.outputs.transactions import checksum
from report_workbench.runtime.filesystem import atomic_text

if TYPE_CHECKING:
    from report_workbench.execution.context import ReportWorkspace


def results_directory(workspace: "ReportWorkspace", name: str) -> Path:
    return exact_path(workspace.directory / "mail-results" / identifier(name))


def mail_scope(workspace: "ReportWorkspace", source: str) -> dict:
    return {
        "report": workspace.report_name,
        "period": workspace.period.key,
        "variant": workspace.variant,
        "location": workspace.report_location,
        "source": source,
    }


def _digest(record: dict) -> str:
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()


MANUAL_MSG_ISSUE = WorkbenchIssue(
    "outlook.manual_msg",
    "Saved email unavailable",
    "Workbench could not read the manual MSG for this period.",
    "Check that the filename matches a readable Outlook MSG in the Sources folder, then choose Reread MSG.",
    field_path="outlook.manual_overrides",
)


def mail_identity(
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
                MANUAL_MSG_ISSUE,
            ) from error
    return {
        "scope": mail_scope(workspace, source),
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


def mail_entries(directory: Path) -> list[tuple[str, dict]]:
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
                    (record for _, record in mail_entries(folder)),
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


def write_result(path: Path, workspace: "ReportWorkspace", **fields) -> None:
    record = {
        "run_id": workspace.run_id,
        "attempt": path.stem,
        "published_at": time.time_ns(),
        **fields,
    }
    atomic_text(path, json.dumps({**record, "receipt_digest": _digest(record)}))


def check_required_match(settings: OutlookMailSettings) -> None:
    if settings.require_match:
        raise NoMatchingOutlookEmail(
            f"{NO_MATCH_MESSAGE} The selected action is 'Fail the mail node'. "
            "Select Manual MSG for this period or adjust the search and run Outlook Mail again."
        )


def archive_directory(workspace, source, record):
    revision = record.get("revision", "")
    if not re.fullmatch("[0-9a-f]{32}", revision):
        raise ValueError("Saved mail revision is corrupt. Refresh Outlook Mail.")
    return exact_path(workspace.email_archive_directory(source) / revision)


def verified_file(directory: Path, record: dict, name: str) -> Path:
    path = exact_path(directory / name)
    if not path.is_file() or checksum(path) != record["hashes"].get(name):
        raise ValueError(
            f"Saved mail content is missing or corrupt ({name}). Refresh Outlook Mail."
        )
    return path


def _validate_revision(workspace, source, record, *, all_files=False):
    directory = archive_directory(workspace, source, record)
    metadata = json.loads(
        verified_file(directory, record, "metadata.json").read_text(encoding="utf-8")
    )
    if "body.html" in record["hashes"]:
        verified_file(directory, record, "body.html")
    if all_files:
        for key in record["hashes"]:
            if re.fullmatch("attachment-[0-9]+", key):
                verified_file(directory, record, key)
    if workspace.output_policy and workspace.sandbox_path:
        store = ArtifactStore(workspace.sandbox_path)
        for name, artifact_id in record["registrations"].items():
            entry = store.registration(artifact_id)
            if (
                entry.get("mail_revision") != record["revision"]
                or entry.get("sha256") != record["hashes"][name]
                or entry["path"] != record["published"][name]
                or entry["asset_id"] != source_asset_id(source)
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
                run.get("asset_id") == source_asset_id(source)
                and run.get("refresh_mail") is True
            )
    return False


def record_failure(path: Path, workspace: "ReportWorkspace") -> None:
    # If the disk is full, the pending receipt still prevents reuse.
    with suppress(OSError):
        write_result(path, workspace, mail_outcome="failed")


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


def _mail_for_run(
    workspace: "ReportWorkspace", source_name: str, *, all_files: bool = False
) -> dict:
    directory = results_directory(workspace, source_name)
    entries = mail_entries(directory)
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
    if result.get("scope") != mail_scope(workspace, source_name):
        raise ValueError(
            "Saved Outlook Mail belongs to a different source or reporting period"
        )
    if result["mail_outcome"] == "matched":
        result["metadata"] = _validate_revision(
            workspace, source_name, result, all_files=all_files
        )
    elif result.get("source_origin") != "outlook" or "published" in result:
        raise ValueError("Invalid search miss. Refresh Outlook Mail.")
    return result


def verify_saved_mail(workspace: "ReportWorkspace", source: str) -> None:
    """Check the stored outcome and all requested files before sharing across runs."""
    _mail_for_run(workspace, source, all_files=True)


def configured_mail(
    workspace: "ReportWorkspace",
    source_name: str,
    mail_settings: OutlookMailSettings | None,
) -> dict:
    result = _mail_for_run(workspace, source_name)
    if mail_settings and result["mail_outcome"] == "no_match":
        check_required_match(mail_settings)
    if (
        mail_settings
        and result.get("settings_hash")
        != mail_identity(workspace, source_name, mail_settings)["settings_hash"]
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
    result = configured_mail(workspace, source_name, mail_settings)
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
    return exact_path(archive_directory(workspace, source_name, result) / "body.html")


def cached_revision(
    workspace: "ReportWorkspace",
    source_name: str,
    entries: list[tuple[str, dict]],
    identity: dict,
    requested: list[str],
    *,
    refresh: bool,
) -> dict | None:
    """Only reuse the most recent matching capture, including every requested file."""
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
        return {
            key: value
            for key, value in latest.items()
            if key not in {"run_id", "attempt", "published_at"}
        }
    return None
