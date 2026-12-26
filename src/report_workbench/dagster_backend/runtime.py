"""Start one private native Dagster service deployment for an owned sandbox."""

import json
import os
import re
import socket
import sys
import time
from pathlib import Path
from uuid import uuid4

import psutil
import yaml

from report_workbench.addons import AddOnRegistry
from report_workbench.dagster_backend.graphql import DagsterApi
from report_workbench.dagster_backend.models import EngineUnavailable
from report_workbench.dagster_backend.owned_process import OwnedProcessTree
from report_workbench.runtime.filesystem import atomic_text
from report_workbench.runtime.session import read_build, runtime_environment

# Start with an empty repository even if the last report now references
# unavailable components. SnapshotCatalog.activate installs the report loader.
BOOTSTRAP = """import dagster as dg
defs = dg.Definitions()
"""


def dagster_environment(
    state: Path, addons: AddOnRegistry | None = None
) -> dict[str, str]:
    """Build the private service environment without changing the app's settings."""
    env = {
        **runtime_environment(addons=addons),
        "DAGSTER_HOME": str(state),
        "PYTHONUTF8": "1",
    }
    # Native code locations use local gRPC as well as HTTP. Preserve proxy
    # settings for external data, but never proxy this private deployment.
    for name in ("no_proxy", "no_grpc_proxy"):
        existing = [value for key, value in env.items() if key.lower() == name]
        env = {key: value for key, value in env.items() if key.lower() != name}
        env[name] = ",".join([*existing, "127.0.0.1", "localhost", "::1"])
    if os.name == "nt":
        env["PYTHONLEGACYWINDOWSSTDIO"] = "1"
        # grpcio's Windows event engine can crash the webserver with
        # STATUS_INVALID_HANDLE during local code-location calls.
        env.setdefault(
            "GRPC_EXPERIMENTS", "-event_engine_client,-event_engine_listener"
        )
    return env


class DagsterRuntime:
    def __init__(
        self,
        root: Path,
        *,
        startup_timeout: float = 75,
        addons: AddOnRegistry | None = None,
    ):
        self.root = root.expanduser().resolve()
        self.startup_timeout = startup_timeout
        self.addons = addons
        self.process: OwnedProcessTree | None = None
        self.api: DagsterApi | None = None
        self.log = None
        self.closed = False
        self.generation_id = uuid4().hex
        self.session_record: dict | None = None

    def alive(self) -> bool:
        return (
            self.process is not None and self.process.poll() is None and not self.closed
        )

    def start(self) -> DagsterApi:
        if self.closed:
            raise RuntimeError("This report engine has been closed")
        if self.api is not None:
            return self.api
        folder = self.root / "execution"
        folder.mkdir(parents=True, exist_ok=True)
        state = self.root / "state"
        state.mkdir(parents=True, exist_ok=True)
        config = state / "dagster.yaml"
        settings = (
            yaml.safe_load(config.read_text(encoding="utf-8"))
            if config.exists()
            else {}
        )
        settings = settings or {}
        settings["telemetry"] = {"enabled": False}
        settings.setdefault(
            "run_coordinator",
            {
                "module": "dagster.core.run_coordinator",
                "class": "DefaultRunCoordinator",
            },
        )
        if settings["run_coordinator"]["class"] != "DefaultRunCoordinator":
            raise ValueError(
                "This local app requires direct report execution, without a queued run coordinator"
            )
        settings.setdefault(
            "run_launcher",
            {"module": "dagster", "class": "DefaultRunLauncher"},
        )
        if settings["run_launcher"]["class"] != "DefaultRunLauncher":
            raise ValueError("This local app requires the local DefaultRunLauncher")
        config.write_text(yaml.safe_dump(settings), encoding="utf-8")
        atomic_text(folder / "code_location.py", BOOTSTRAP)
        workspace = folder / "workspace.yaml"
        workspace.write_text(
            yaml.safe_dump(
                {
                    "load_from": [
                        {
                            "python_file": {
                                "relative_path": "code_location.py",
                                "attribute": "defs",
                                "location_name": "workbench",
                                "working_directory": str(folder),
                                "executable_path": sys.executable,
                            }
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        with socket.create_server(("127.0.0.1", 0)) as listener:
            port = listener.getsockname()[1]
        flags = ["-I", "-B", "-X", "utf8"] if read_build()["packaged"] else []
        env = dagster_environment(state, self.addons)
        private_prefix = "/engine-" + uuid4().hex
        self.log = (folder / "service.log").open("a", encoding="utf-8")
        try:
            self.process = OwnedProcessTree.start(
                [
                    sys.executable,
                    *flags,
                    "-m",
                    "dagster_webserver",
                    "-h",
                    "127.0.0.1",
                    "-p",
                    str(port),
                    "-w",
                    str(workspace),
                    "--path-prefix",
                    private_prefix,
                ],
                cwd=folder,
                env=env,
                stdout=self.log,
            )
            identity_path = folder / "workspace-id"
            if not identity_path.exists():
                identity_path.write_text(uuid4().hex, encoding="utf-8")
            api = DagsterApi(
                port,
                workspace_id=identity_path.read_text(encoding="utf-8").strip(),
                path_prefix=private_prefix,
                generation_id=self.generation_id,
            )
            self.session_record = {
                "generation": self.generation_id,
                "workspace_id": api.workspace_id,
                "owner_pid": os.getpid(),
                "owner_created": psutil.Process().create_time(),
                "job_name": self.process.job.name
                if self.process.job is not None
                else None,
                "group_pid": self.process.pid,
                "closed": False,
            }
            self.save_session()
            deadline = time.monotonic() + self.startup_timeout
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise RuntimeError("The report engine exited while starting")
                try:
                    if api.ready():
                        self.api = api
                        return api
                except EngineUnavailable:
                    pass
                time.sleep(0.1)
            raise RuntimeError("The report engine timed out while starting")
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            if self.process:
                self.process.close()
        finally:
            if self.log:
                self.log.close()
            if self.session_record is not None:
                self.session_record["closed"] = True
                self.save_session()

    def save_session(self) -> None:
        folder = self.root / "execution/sessions"
        folder.mkdir(parents=True, exist_ok=True)
        atomic_text(
            folder / (self.generation_id + ".json"), json.dumps(self.session_record)
        )

    def generation_stopped(self, generation_id: str) -> bool:
        if (
            not re.fullmatch(r"[a-f0-9]{32}", generation_id)
            or generation_id == self.generation_id
        ):
            return False
        path = self.root / "execution/sessions" / (generation_id + ".json")
        if not path.exists() or self.api is None:
            return False
        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("workspace_id") != self.api.workspace_id:
            return False
        if not record.get("closed"):
            try:
                owner = psutil.Process(record["owner_pid"])
                if (
                    abs(owner.create_time() - record["owner_created"]) < 0.001
                    and owner.is_running()
                ):
                    return False
            except psutil.NoSuchProcess:
                pass
            except psutil.AccessDenied:
                return False
        if os.name == "nt":
            from report_workbench.dagster_backend.windows_job import job_is_empty

            name = record.get("job_name")
            return bool(name) and job_is_empty(name)
        try:
            os.killpg(record["group_pid"], 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            pass
        return False
