"""Process ownership, build identity, and local discovery for the analyst app."""

import json
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.request import ProxyHandler, build_opener
from uuid import uuid4

from report_workbench.addons import CONFIG_ENV, HASH_ENV, AddOnRegistry, load_registry

_LOOPBACK_HTTP = build_opener(ProxyHandler({}))


class SandboxBusy(RuntimeError):
    """A live application process already owns this sandbox."""


def read_build(executable: Path | None = None) -> dict:
    root = (executable or Path(sys.executable)).resolve().parent.parent
    metadata = root / "release.json"
    if not metadata.is_file():
        return {"build_id": "development", "packaged": False}
    result = json.loads(metadata.read_text(encoding="utf-8"))
    if result.get("schema") != 1 or not isinstance(result.get("build_id"), str):
        raise ValueError("Invalid packaged release metadata")
    return {"build_id": result["build_id"], "packaged": True}


def runtime_environment(
    packaged: bool | None = None, *, addons: AddOnRegistry | None = None
) -> dict[str, str]:
    if packaged is None:
        packaged = read_build()["packaged"]
    registry = addons if addons is not None else load_registry()
    registry.assert_current()
    env = dict(os.environ)
    for key in (CONFIG_ENV, HASH_ENV):
        env.pop(key, None)
    if registry.path is not None and registry.digest is not None:
        env.update({CONFIG_ENV: str(registry.path), HASH_ENV: registry.digest})
    if packaged:
        env = {
            key: value
            for key, value in env.items()
            if not key.upper().startswith("PYTHON")
        }
        env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
        system = Path(env.get("SYSTEMROOT", env.get("SystemRoot", r"C:\Windows")))
        env["PATH"] = os.pathsep.join(
            (str(Path(sys.executable).parent), str(system / "System32"), str(system))
        )
    return env


def worker_command(mode: str, *arguments: str) -> list[str]:
    flags = ["-I", "-B", "-X", "utf8"] if read_build()["packaged"] else []
    return [
        sys.executable,
        *flags,
        "-m",
        "report_workbench.ui_worker",
        mode,
        *arguments,
    ]


@dataclass
class RuntimeSession:
    root: Path
    build_id: str
    instance_id: str
    port: int | None = None

    @property
    def endpoint_path(self) -> Path:
        return self.root / ".workbench-endpoint.json"

    def health(self) -> dict:
        return {
            "status": "ready" if self.port is not None else "starting",
            "build_id": self.build_id,
            "sandbox": str(self.root),
            "pid": os.getpid(),
            "instance_id": self.instance_id,
        }

    def publish(self, port: int) -> None:
        self.port = port
        temporary = self.root / f".endpoint-{self.instance_id}.tmp"
        try:
            temporary.write_text(
                json.dumps({"schema": 1, "port": port, **self.health()}),
                encoding="utf-8",
            )
            temporary.replace(self.endpoint_path)
        finally:
            temporary.unlink(missing_ok=True)


@contextmanager
def sandbox_session(root: Path) -> Iterator[RuntimeSession]:
    """Acquire ownership before workspace initialization can touch run records."""
    root = root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".workbench-process.lock").open("a+b") as handle:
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
            raise SandboxBusy("This sandbox is already starting or running") from error
        session = RuntimeSession(root, read_build()["build_id"], uuid4().hex)
        session.endpoint_path.unlink(missing_ok=True)
        try:
            yield session
        finally:
            session.endpoint_path.unlink(missing_ok=True)


def find_running(root: Path) -> str | None:
    """Return a loopback UI only when its process identity matches the record."""
    root = root.expanduser().resolve()
    try:
        endpoint = json.loads(
            (root / ".workbench-endpoint.json").read_text(encoding="utf-8")
        )
        port = endpoint["port"]
        if (
            endpoint.get("schema") != 1
            or type(port) is not int
            or not 1 <= port <= 65535
        ):
            return None
        url = f"http://127.0.0.1:{port}"
        with _LOOPBACK_HTTP.open(url + "/api/health", timeout=1) as response:
            health = json.load(response)
        expected = {
            name: endpoint[name]
            for name in ("pid", "instance_id", "build_id", "sandbox")
        }
        if health.get("status") != "ready" or any(
            health.get(name) != value for name, value in expected.items()
        ):
            return None
        if Path(health["sandbox"]).resolve() != root:
            return None
        return url
    except (OSError, ValueError, KeyError, TypeError):
        return None
