"""Lock, fingerprint and atomically replace files in a shared report bundle."""

import hashlib
import os
import shutil
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from report_workbench.reports.configuration import read_configuration
from report_workbench.runtime.filesystem import atomic_text, reference_path

IGNORED = {"target", "logs", "__pycache__", ".git"}


class ReportConflict(ValueError):
    """The report changed after it was opened or another writer is saving it."""


@contextmanager
def report_lock(folder: Path) -> Iterator[None]:
    """Serialize app saves; the OS releases the lock if a process exits."""
    with (folder / ".workbench-save.lock").open("a+b") as handle:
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
            raise ReportConflict(
                "Another analyst is saving this report. Reload and try again."
            ) from error
        # Closing the handle releases its lock on both supported platforms.
        yield


@contextmanager
def report_read_lock(folder: Path) -> Iterator[None]:
    """Avoid opening a bundle halfway through a save, including on read-only shares."""
    path = folder / ".workbench-save.lock"
    if not path.exists():
        yield
        # The first save creates this permanent marker before editing any files.
        if path.exists():
            raise ReportConflict("The report is being saved. Reload and try again.")
        return
    with path.open("rb") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBRLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError as error:
            raise ReportConflict(
                "The report is being saved. Reload and try again."
            ) from error
        yield


def bundle_files(folder: Path) -> Iterator[Path]:
    """Skip runtime artifacts and editor lock files when copying a report."""

    def walk(directory: Path, ancestors: set[Path]) -> Iterator[Path]:
        resolved = directory.resolve()
        if resolved in ancestors:
            raise ValueError("Report dependencies contain a directory link cycle")
        for path in sorted(directory.iterdir()):
            relative = path.relative_to(folder)
            if (
                path.name in IGNORED
                or path.name.startswith((".~", "~$", ".workbench-"))
                or path.name.endswith(".tmp")
            ):
                continue
            if (
                not path.resolve().is_relative_to(folder.resolve())
                and "dbt_packages" not in relative.parts
            ):
                raise ValueError(
                    "Use configured external paths instead of symlinks out of a report folder"
                )
            if path.is_dir():
                yield from walk(path, ancestors | {resolved})
            elif path.is_file():
                yield path

    yield from walk(folder, set())


def revision(folder: Path) -> str:
    """Fingerprint the bundle and any externally referenced templates/projects."""
    files = {str(path.relative_to(folder)): path for path in bundle_files(folder)}
    configuration = read_configuration(folder)
    for step in configuration["steps"].values():
        if step["type"] == "excel_report":
            path = reference_path(folder, step["template_path"])
            if not path.is_relative_to(folder.resolve()):
                files[f"template:{path}"] = path
        elif step["type"] == "dbt_table":
            project = reference_path(folder, step.get("project_dir", "dbt"))
            if not project.is_relative_to(folder.resolve()) and project.is_dir():
                for path in bundle_files(project):
                    files[f"project:{path}"] = path
    digest = hashlib.sha256()
    for name, path in sorted(files.items()):
        digest.update(name.encode())
        digest.update(b"\0")
        if path.exists():
            with path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
        else:
            digest.update(b"missing")
    return digest.hexdigest()


def check_revision(folder: Path, expected: str | None) -> None:
    if not expected or revision(folder) != expected:
        raise ReportConflict(
            "This report changed since you opened it. Reload it or save your draft as a local copy."
        )


def write_reversible(
    files: list[tuple[Path, str | None]],
    *,
    create_only: Sequence[tuple[Path, str]] = (),
) -> None:
    """Publish new files first, restoring prior bytes on any later failure."""
    before = {path: path.read_bytes() if path.exists() else None for path, _ in files}
    written = []
    try:
        for path, content in create_only:
            if path.exists():
                raise ReportConflict(
                    "The dbt project changed while this report was open"
                )
            atomic_text(path, content)
            written.append(path)
        for path, content in files:
            if content is None:
                path.unlink(missing_ok=True)
            else:
                atomic_text(path, content)
            written.append(path)
    except Exception:
        for path in reversed(written):
            previous = before.get(path)
            if previous is None:
                path.unlink(missing_ok=True)
                continue
            temporary = path.with_name(f".workbench-{uuid4().hex}.tmp")
            try:
                temporary.write_bytes(previous)
                if path.exists():
                    shutil.copymode(path, temporary)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        raise


def write_scaffold(files: list[tuple[Path, str]]) -> None:
    """Publish a new project pair without replacing existing files."""
    write_reversible([], create_only=files)
