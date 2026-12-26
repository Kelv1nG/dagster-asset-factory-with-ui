"""Keep a file publication reversible until all its receipts are durable."""

import hashlib
import os
import shutil
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from pathlib import Path
from tempfile import mkdtemp


def checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Publication:
    def __init__(self):
        self.rollback = ExitStack()
        self.cleanup = ExitStack()
        self.commits = ExitStack()
        self._retained: set[Path] = set()

    def retire(self, path: Path) -> None:
        backup = self._backup(path)
        path.replace(backup)
        self.rollback.callback(self._restore, backup, path)

    def protect(
        self,
        path: Path,
        *,
        staged: Path | None = None,
        create_only: bool = False,
        expected_digest: str | None = None,
    ) -> None:
        """Only undo an atomic replacement if the rename actually succeeded."""
        if create_only:
            assert staged is not None
            # Fail atomically if a competing writer created the destination.
            if os.name == "nt":
                staged.rename(path)
            else:
                os.link(staged, path)
            self.rollback.callback(path.unlink, missing_ok=True)
            return
        backup = None
        if path.exists():
            backup = self._backup(path)
            shutil.copy2(path, backup)
        if expected_digest is not None and (
            backup is None or checksum(path) != expected_digest
        ):
            raise ValueError(f"Source file changed since publication: {path}")
        if staged is not None:
            staged.replace(path)
        if backup:
            self.rollback.callback(self._restore, backup, path)
        else:
            self.rollback.callback(path.unlink, missing_ok=True)

    def _restore(self, backup: Path, path: Path) -> None:
        try:
            backup.replace(path)
        except OSError as error:
            self._retained.add(backup)
            raise OSError(
                f"Could not restore {path}. Previous file retained at {backup}"
            ) from error

    def _cleanup(self, backup: Path) -> None:
        if backup not in self._retained:
            shutil.rmtree(backup.parent, ignore_errors=True)

    def _backup(self, path: Path) -> Path:
        directory = Path(mkdtemp(dir=path.parent, prefix=".publication-"))
        backup = directory / "previous"
        self.cleanup.callback(self._cleanup, backup)
        return backup


_current: ContextVar[Publication | None] = ContextVar("publication", default=None)


def protect_output(path: Path, *, staged: Path | None = None) -> None:
    if publication := _current.get():
        publication.protect(path, staged=staged)
    elif staged is not None:
        staged.replace(path)


@contextmanager
def publication_transaction() -> Iterator[Publication]:
    """Nested writers participate in the same asset-level commit."""
    if current := _current.get():
        yield current
        return
    publication = Publication()
    token = _current.set(publication)
    try:
        with publication.cleanup, publication.rollback:
            yield publication
            publication.commits.close()
            publication.rollback.pop_all()
    finally:
        _current.reset(token)
