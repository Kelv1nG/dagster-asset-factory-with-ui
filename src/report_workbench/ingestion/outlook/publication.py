"""Coordinate Outlook acquisition, public files and the result receipt in one transaction."""

import json
import shutil
from collections.abc import Sequence
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from uuid import uuid4

from report_workbench.domain.report_graph import source_asset_id
from report_workbench.ingestion.outlook.attachments import (
    fetch_attachment,
    fetched_attachment,
)
from report_workbench.ingestion.outlook.capture import capture_message
from report_workbench.ingestion.outlook.revisions import (
    _pin_mail_result,
    annotate_mail_outputs,
    archive_directory,
    cached_revision,
    mail_entries,
    mail_identity,
    mail_scope,
    record_failure,
    results_directory,
    saved_mail_body,
    verified_file,
    verify_saved_mail,
    write_result,
)
from report_workbench.ingestion.sources import (
    AttachmentSettings,
    OutlookMailSettings,
)
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.layout import (
    exact_path,
    message_filename,
)
from report_workbench.outputs.transactions import checksum, publication_transaction

if TYPE_CHECKING:
    from report_workbench.execution.context import ReportWorkspace


__all__ = [
    "_pin_mail_result",
    "annotate_mail_outputs",
    "fetch_attachment",
    "fetch_outlook_mail",
    "fetched_attachment",
    "saved_mail_body",
    "verify_saved_mail",
]


def _owned_files(workspace, source, entries) -> set[Path]:
    previous = next(
        (
            item
            for _, item in entries
            if item.get("published")
            and item.get("scope") == mail_scope(workspace, source)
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
    archive = archive_directory(workspace, source, record)
    metadata = json.loads(
        verified_file(archive, record, "metadata.json").read_text(encoding="utf-8")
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
            shutil.copyfile(verified_file(archive, record, name), stage)
            if checksum(stage) != record["hashes"][name]:
                raise ValueError("Email content changed during publication")
            transaction.protect(
                target, staged=stage, create_only=target not in previous
            )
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
                source_asset_id(source),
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


def fetch_outlook_mail(
    workspace: "ReportWorkspace",
    source_name: str,
    settings: OutlookMailSettings,
    *,
    attachments: Sequence[AttachmentSettings] = (),
    attachment_variants: Sequence[str] = (),
    refresh: bool = False,
) -> dict[str, str | int]:
    folder = results_directory(workspace, source_name)
    entries = sorted(
        mail_entries(folder), key=lambda item: item[1]["published_at"], reverse=True
    )
    receipt = folder / f"{uuid4().hex}.json"
    with publication_transaction() as transaction:
        write_result(receipt, workspace, mail_outcome="pending")
        transaction.rollback.callback(record_failure, receipt, workspace)
        identity = mail_identity(workspace, source_name, settings)
        requested = sorted(
            {
                item.filename_for(workspace.period, variant=key)
                for item in attachments
                for key in (attachment_variants or (workspace.variant,))
                if item.mail == source_name
            },
            key=str.casefold,
        )
        record = cached_revision(
            workspace, source_name, entries, identity, requested, refresh=refresh
        )
        cached = record is not None
        if record is None:
            record = capture_message(
                workspace, source_name, settings, requested, identity
            )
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
            write_result(receipt, workspace, **record)
        except OSError as error:
            raise OSError(
                f"Could not publish Outlook Mail for {source_name!r}. Check write access to {workspace.sources_dir} and {folder}. {error}"
            ) from error
    return result
