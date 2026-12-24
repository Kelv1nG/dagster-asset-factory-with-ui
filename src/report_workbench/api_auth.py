"""Optional deployment-owned Requests authentication, executed only in a worker."""

import hashlib
import inspect
import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from requests import PreparedRequest

type RequestAuth = Callable[[PreparedRequest], PreparedRequest] | tuple[str, str]
_UNAVAILABLE = "API authentication is unavailable. Check the local setup."


def private_directory() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    folder = root / "ReportWorkbench"
    if not root.is_absolute() or folder.is_symlink() or folder.is_junction():
        raise ValueError("Invalid local API settings directory.")
    return folder


def _source() -> bytes | None:
    try:
        file = private_directory() / "authenticator.py"
        try:
            mode = file.lstat().st_mode
        except FileNotFoundError:
            return None
        if stat.S_ISREG(mode):
            return file.read_bytes()
    except (ValueError, OSError):
        pass
    raise ValueError(_UNAVAILABLE)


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
        raise ValueError("API authentication changed. Start a new run.")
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
    raise ValueError(_UNAVAILABLE)
