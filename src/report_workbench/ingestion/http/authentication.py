"""Optional deployment-owned Requests authentication, executed only in a worker."""

import hashlib
import inspect
import stat
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from requests import PreparedRequest

from report_workbench.domain.issues import IssueError, WorkbenchIssue

type RequestAuth = Callable[[PreparedRequest], PreparedRequest] | tuple[str, str]
_UNAVAILABLE = WorkbenchIssue(
    "api.authentication",
    "API authentication unavailable",
    "API authentication is unavailable. Check the local setup.",
    "Ask the administrator to verify the local API authenticator before running the import again.",
)


def private_directory() -> Path:
    """Anchor lookup to the installed code, never a report or worker directory."""
    package_parent = Path(__file__).resolve().parents[3]
    if package_parent.name == "src":
        return package_parent.parent

    # The Windows launcher keeps releases in Cache/<version>/python.
    release = Path(sys.executable).resolve().parent.parent
    if release.parent.name == "Cache" and (release / "release.json").is_file():
        launcher = release.parent.parent / "Launcher"
        if launcher.is_symlink() or launcher.is_junction():
            raise ValueError("Invalid local launcher directory.")
        return launcher
    return package_parent


def _source() -> bytes | None:
    try:
        file = private_directory() / "api_authenticator.py"
        try:
            mode = file.lstat().st_mode
        except FileNotFoundError:
            return None
        if stat.S_ISREG(mode):
            return file.read_bytes()
    except (ValueError, OSError):
        pass
    raise IssueError.public(_UNAVAILABLE)


def authenticator_digest() -> str | None:
    try:
        source = _source()
    except ValueError:
        # Keep unrelated assets runnable without reusing an anonymous import.
        return "unavailable"
    return hashlib.sha256(source).hexdigest() if source is not None else None


def load_authenticator(expected_digest: str | None) -> RequestAuth | None:
    source = _source()
    if source is None and expected_digest is None:
        return None
    if source is None or hashlib.sha256(source).hexdigest() != expected_digest:
        raise IssueError.public(
            WorkbenchIssue(
                "api.authentication_changed",
                "API authentication changed",
                "API authentication changed. Start a new run.",
                "Verify the local setup before rerunning the import.",
                retryable=True,
            )
        )
    return _execute(source)


def _execute(source: bytes) -> RequestAuth:
    try:
        namespace: dict[str, Any] = {"__name__": "_workbench_private_auth"}
        exec(compile(source, "<local authentication>", "exec"), namespace)  # noqa: S102 - pinned private file only
        auth = namespace["AUTH"]
        if (
            isinstance(auth, tuple)
            and len(auth) == 2
            and all(isinstance(v, str) for v in auth)
        ):
            return auth
        if (
            callable(auth)
            and not isinstance(auth, type)
            and not (
                inspect.iscoroutinefunction(auth)
                or inspect.iscoroutinefunction(auth.__call__)
            )
            and auth
        ):
            return cast(RequestAuth, auth)
    except Exception:  # noqa: BLE001, S110
        # Never chain Python, import or credential errors into Dagster history.
        pass
    raise IssueError.public(_UNAVAILABLE)
