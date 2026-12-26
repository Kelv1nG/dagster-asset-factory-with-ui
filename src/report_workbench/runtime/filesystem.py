"""Resolve authored paths and replace individual text files atomically."""

import shutil
import time
from pathlib import Path
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def project_path(value: str, base: Path = PROJECT_ROOT) -> Path:
    """Resolve a configured path independently of the working directory.

    Args:
        value: An absolute path or a path relative to base.
        base: The report configuration folder, or project root for runtime helpers.
    """
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (base / path).resolve()


def reference_path(folder: Path, value: str) -> Path:
    """Resolve authored paths using the same home expansion as execution."""
    return (folder / Path(value).expanduser()).resolve()


def atomic_text(path: Path, content: str, *, create_parent: bool = True) -> None:
    """Replace a single authored file without exposing a partially written file."""
    if create_parent:
        path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".workbench-{uuid4().hex}.tmp")
    try:
        temporary.write_text(content, encoding="utf-8")
        if path.exists():
            shutil.copymode(path, temporary)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_runtime_state(path: Path, content: str) -> None:
    """Replace a journal or receipt that another process may be polling."""
    # An open Windows reader can briefly prevent atomic replacement.
    for delay in (0.01, 0.02, 0.04, 0.08, 0.16, 0):
        try:
            atomic_text(path, content)
            return
        except PermissionError as error:
            if not delay or getattr(error, "winerror", None) not in {5, 32}:
                raise
            time.sleep(delay)
