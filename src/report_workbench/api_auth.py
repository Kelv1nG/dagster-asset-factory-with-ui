"""The sole deployment-owned Requests authenticator, loaded only in a worker."""

import hashlib
import inspect
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from requests import PreparedRequest

type RequestAuth = Callable[[PreparedRequest], PreparedRequest] | tuple[str, str]


def private_directory() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    folder = root / "ReportWorkbench"
    if not root.is_absolute() or folder.is_symlink() or folder.is_junction():
        raise ValueError("Invalid local API settings directory.")
    return folder


def _source() -> bytes | None:
    try:
        file = private_directory() / "authenticator.py"
        if file.is_file() and not file.is_symlink():
            return file.read_bytes()
    except (ValueError, OSError):
        pass
    return None


def authenticator_digest() -> str | None:
    source = _source()
    return hashlib.sha256(source).hexdigest() if source is not None else None


def load_authenticator(expected_digest: str | None) -> RequestAuth:
    source = _source()
    if source is not None and expected_digest:
        if hashlib.sha256(source).hexdigest() != expected_digest:
            raise ValueError("API authentication changed. Start a new run.")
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
    raise ValueError("API authentication is unavailable. Check the local setup.")
