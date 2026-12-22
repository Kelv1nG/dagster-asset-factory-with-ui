"""The sole deployment-owned Requests authenticator, loaded only in a worker."""

import hashlib
import inspect
import json
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from requests import PreparedRequest

type RequestAuth = Callable[[PreparedRequest], PreparedRequest] | tuple[str, str]
_settings_lock = threading.Lock()


def private_directory() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    folder = root / "ReportWorkbench"
    if not root.is_absolute() or folder.is_symlink() or folder.is_junction():
        raise ValueError("Invalid local API settings directory.")
    return folder


def trusted_origins() -> list[str]:
    try:
        path = private_directory() / "trusted-api-origins.json"
        if path.is_file() and not path.is_symlink():
            values = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(values, list) and all(isinstance(v, str) for v in values):
                return values
    except (ValueError, OSError):
        pass
    return []


def trust_origin(value: str) -> None:
    from report_workbench.api_client import origin
    from report_workbench.report_library import atomic_text

    if value != origin(value):
        raise ValueError("Confirm the exact HTTPS origin without a path.")
    with _settings_lock:
        approved = sorted({*trusted_origins(), value})
        atomic_text(
            private_directory() / "trusted-api-origins.json", json.dumps(approved)
        )


def require_trusted_origin(url: str) -> None:
    from report_workbench.api_client import origin

    if origin(url) not in trusted_origins():
        raise ValueError("Trust the destination in the API node before running.")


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
