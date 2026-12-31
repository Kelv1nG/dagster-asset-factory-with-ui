"""Arbitrate source snapshots and add-on files in a shared Sources directory."""

import hashlib
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from pydantic import BaseModel

from report_workbench.execution.context import ReportWorkspace
from report_workbench.outputs.inspection import atomic_output, staged_output
from report_workbench.outputs.layout import exact_path
from report_workbench.outputs.transactions import checksum, publication_transaction


class SourceOwner(BaseModel):
    asset_id: str
    sha256: str


@contextmanager
def _source_lock(workspace: ReportWorkspace) -> Iterator[None]:
    # Keep the lock outside Sources, like the other per-partition state.
    path = exact_path(workspace.directory / ".sources.lock")
    with path.open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError("Another source publication is in progress") from error
        yield


def _local_owner_path(workspace: ReportWorkspace, path: Path) -> Path:
    key = hashlib.blake2s(str(path).casefold().encode(), digest_size=12).hexdigest()
    return exact_path(workspace.directory / "artifacts/source-owners" / key)


def _owner(workspace: ReportWorkspace, path: Path) -> SourceOwner | None:
    if not workspace.sandbox_path:
        try:
            return SourceOwner.model_validate_json(
                _local_owner_path(workspace, path).read_bytes()
            )
        except FileNotFoundError:
            return None
    from report_workbench.outputs.artifacts import ArtifactStore

    # A previous filename may still belong to this asset after a format switch.
    latest = max(
        (
            item
            for item in ArtifactStore(workspace.sandbox_path).entries()
            if item["path"].casefold() == str(path).casefold()
        ),
        key=lambda item: (item["published_at"], item["id"]),
        default=None,
    )
    if latest and (
        latest["report_id"],
        latest["location"],
        latest["period"],
        latest.get("variant"),
        latest["stage"],
    ) == (
        workspace.report_name,
        workspace.report_location,
        workspace.period.key,
        workspace.storage_variant,
        "sources",
    ):
        return SourceOwner.model_validate(latest)
    return None


@contextmanager
def source_output(
    workspace: ReportWorkspace, asset_id: str, path: Path, *, addon: bool = False
) -> Iterator[Path]:
    """Allow a verified owner to refresh its file, or create a new file exclusively."""
    if path.parent != workspace.sources_dir:
        raise ValueError("Invalid source destination")
    if addon and str(path).casefold() in workspace.reserved_source_paths:
        raise ValueError(f"{path.name!r} conflicts with a reserved report path")
    exact_path(path)
    with (
        publication_transaction() as transaction,
        staged_output(path, staging_dir=path.parent) as temporary,
    ):
        yield temporary
        # Serialize only the final ownership decision, replacement and receipts.
        transaction.cleanup.enter_context(_source_lock(workspace))
        exact_path(path)
        owner = None
        aliases = [
            p
            for p in path.parent.iterdir()
            if p.name.casefold() == path.name.casefold()
        ]
        if aliases:
            owner = _owner(workspace, path)
            if owner is None:
                raise ValueError(f"{path.name!r} conflicts with an unowned file")
            if (
                owner.asset_id != asset_id
                or len(aliases) != 1
                or aliases[0].name != path.name
            ):
                raise ValueError(f"{path.name!r} conflicts with {owner.asset_id}")
        transaction.protect(
            path,
            staged=temporary,
            create_only=owner is None,
            expected_digest=owner.sha256 if owner else None,
        )
        if not workspace.sandbox_path:
            new_owner = SourceOwner(asset_id=asset_id, sha256=checksum(path))
            with atomic_output(_local_owner_path(workspace, path)) as saved:
                saved.write_text(new_owner.model_dump_json(), encoding="utf-8")
