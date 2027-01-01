"""Resolve current publications and verify ownership, exact paths and content."""

from pathlib import Path

from report_workbench.outputs.layout import OutputPolicy
from report_workbench.outputs.ownership import (
    MARKER,
    check_directory,
    output_identity,
)
from report_workbench.outputs.transactions import checksum


def registered_path(sandbox: Path, entry: dict) -> Path:
    policy = OutputPolicy.from_dict(entry["policy"])
    variant = entry.get("variant")
    if revision := entry.get("attachment_revision"):
        if entry["stage"] != "sources" or not entry["asset_id"].startswith("source:"):
            raise ValueError("Invalid attachment registration")
        path = policy.attachment_file_path(
            entry["report_id"],
            entry["period"],
            entry["location"],
            entry["asset_id"].removeprefix("source:"),
            revision,
            entry["name"],
            variant=variant,
        )
        directory = policy.directory(
            entry["report_id"],
            entry["period"],
            "sources",
            entry["location"],
            variant=variant,
        )
    else:
        path = policy.file_path(
            entry["report_id"],
            entry["period"],
            entry["stage"],
            entry["name"],
            entry["location"],
            variant=variant,
        )
        directory = path.parent
    if path != Path(entry["path"]):
        raise ValueError("Artifact path does not match its registered output policy")
    if (directory / MARKER).exists():
        check_directory(
            sandbox,
            directory,
            output_identity(
                entry["report_id"],
                entry["location"],
                entry["period"],
                entry["stage"],
                variant,
            ),
            set(),
        )
    return path


def current_ids(entries: list[dict]) -> set[str]:
    # A new filename retires the asset's previous output. A different
    # asset can also take ownership of the very same destination.
    slots = {}
    paths = {}
    versions = set()
    for item in sorted(entries, key=lambda e: (e["published_at"], e["id"])):
        paths[Path(item["path"])] = item["id"]
        if item.get("attachment_revision"):
            versions.add(item["id"])
        else:
            slot = (
                item["report_id"],
                item["location"],
                item["period"],
                item.get("variant"),
                item["stage"],
                item["asset_id"],
                item.get("partial", False),
            )
            # The JSON and optional HTML belong to one replaceable publication.
            group = item.get("publication_group", item["id"])
            if slot not in slots or slots[slot][0] != group:
                slots[slot] = (group, set())
            slots[slot][1].add(item["id"])
    for _, ids in slots.values():
        versions.update(ids)
    return versions & set(paths.values())


def download_target(
    sandbox: Path, entry: dict, current: set[str]
) -> tuple[Path, str | None]:
    if entry["id"] not in current:
        raise FileNotFoundError("This publication was replaced by a newer output")
    path = registered_path(sandbox, entry)
    if not path.is_file():
        raise FileNotFoundError(f"Published file is unavailable: {path}")
    expected = entry.get("sha256", entry.get("mail_digest", entry.get("fingerprint")))
    if entry.get("mail_role") and not expected:
        raise FileNotFoundError("Missing Outlook capture checksum")
    if (
        entry.get("artifact_type") == "mail"
        and not entry.get("mail_role")
        and (not expected or expected != entry.get("mail_digest"))
    ):
        raise FileNotFoundError("Missing or inconsistent Outlook message checksum")
    return path, expected


def verified_path(sandbox: Path, entry: dict, current: set[str]) -> Path:
    path, expected = download_target(sandbox, entry, current)
    if expected is not None and checksum(path) != expected:
        raise FileNotFoundError(f"Published file was replaced or is corrupt: {path}")
    return path
