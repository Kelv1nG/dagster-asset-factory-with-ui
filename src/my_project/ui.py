"""Small local prototype: analyst workspace, report editing, and real runs."""

import argparse
import json
import mimetypes
import os
import re
import shutil
import signal
import subprocess
import threading
import traceback
import webbrowser
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse
from uuid import uuid4

import dagster as dg
import yaml

from my_project.app_runtime import (
    RuntimeSession,
    SandboxBusy,
    find_running,
    read_build,
    runtime_environment,
    sandbox_session,
    worker_command,
)
from my_project.report_library import ReportConflict, ReportLibrary, copy_bundle
from my_project.report_workspace import REPORT_PARTITIONS, identifier
from my_project.ui_worker import write_json

STATIC = Path(__file__).parent / "ui_static"
EXAMPLE = Path(__file__).parent / "defs/monthly_sales"
ACTIVE = {"QUEUED", "RUNNING"}


class Workspace:
    def __init__(self, root: Path, session: RuntimeSession | None = None):
        self.root = root.expanduser().resolve()
        self.session = session
        self.build_id = session.build_id if session else read_build()["build_id"]
        self.instance_id = session.instance_id if session else uuid4().hex
        self.startup_warnings: list[str] = []
        self.lock = threading.RLock()
        self.process: subprocess.Popen | None = None
        for name in ("reports", "resources", "workspaces", "state", "runs"):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        config = self.root / "state/dagster.yaml"
        if not config.exists():
            config.write_text("telemetry:\n  enabled: false\n", encoding="utf-8")
        if not list((self.root / "reports").glob("*/defs.yaml")):
            shutil.copytree(
                EXAMPLE,
                self.root / "reports/monthly_sales",
                ignore=shutil.ignore_patterns("__pycache__", "target", "logs"),
            )
        self.library = ReportLibrary(self.root)
        for path in (self.root / "runs").glob("*.json"):
            entry = json.loads(path.read_text(encoding="utf-8"))
            if entry["status"] in ACTIVE:
                entry["status"] = "INTERRUPTED"
                write_json(path, entry)

    def report_path(self, report_id: str, location: str = "local") -> Path:
        return self.library.folder(report_id, location)

    def overview(self) -> dict:
        reports, warnings = self.library.catalog()
        return {
            "path": str(self.root),
            "name": self.root.name,
            "reports": reports,
            "warnings": warnings + self.startup_warnings,
            "build_id": self.build_id,
            "report_settings": self.library.describe(),
        }

    def health(self) -> dict:
        if self.session:
            return self.session.health()
        return {
            "status": "ready",
            "build_id": self.build_id,
            "sandbox": str(self.root),
            "pid": os.getpid(),
            "instance_id": self.instance_id,
        }

    def report(self, report_id: str, location: str = "local") -> dict:
        return self.library.read(report_id, location)

    def configure_reports(self, data: dict) -> dict:
        with self.lock:
            if self.busy():
                raise ValueError(
                    "Wait for the active run to finish before changing report folders"
                )
            return self.library.configure(data)

    def busy(self) -> bool:
        return self.process is not None and self.process.poll() is None

    @staticmethod
    def validate(configuration: dict) -> None:
        document = {
            "type": "my_project.components.report.ReportComponent",
            "attributes": configuration,
        }
        result = subprocess.run(
            worker_command("validate"),
            input=yaml.safe_dump(document, sort_keys=False),
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
            env=runtime_environment(),
        )
        try:
            validation = json.loads(result.stdout)
        except ValueError as error:
            raise ValueError(
                result.stderr[-2000:] or "Could not validate report"
            ) from error
        if not validation["valid"]:
            raise ValueError(validation["error"])

    def save(self, report_id: str, data: dict, location: str = "local") -> dict:
        with self.lock:
            if self.busy():
                raise ValueError("Wait for the active run to finish before saving")
            return self.library.save(report_id, data, location, self.validate)

    def duplicate(
        self,
        report_id: str,
        copy_from: str,
        copy_from_location: str = "local",
        location: str = "local",
        draft: dict | None = None,
    ) -> dict:
        with self.lock:
            if self.busy():
                raise ValueError(
                    "Wait for the active run to finish before saving a copy"
                )
            identifier(report_id)
            source = self.report_path(copy_from, copy_from_location)
            destination = self.library.root(location) / report_id
            if destination.exists():
                raise ValueError(
                    "A report with that ID already exists in the destination folder"
                )
            data = draft or self.report(copy_from, copy_from_location)
            # Copy dictionaries without mutating the caller's unsaved draft.
            data = json.loads(json.dumps(data))
            data["configuration"]["report_id"] = report_id
            data["configuration"]["storage_path"] = None
            self.validate(data["configuration"])
            try:
                copy_bundle(source, destination, data)
            except FileExistsError as error:
                raise ValueError(
                    "A report with that ID already exists in the destination folder"
                ) from error
            return {"id": report_id, "location": location}

    def launch(
        self,
        report_id: str,
        month: str,
        location: str = "local",
        revision: str | None = None,
    ) -> dict:
        with self.lock:
            if self.busy():
                raise ValueError("A report is already running in this sandbox")
            source = self.report_path(report_id, location)
            if not re.fullmatch(r"\d{4}-\d{2}", month):
                raise ValueError("Choose a month as YYYY-MM")
            if month + "-01" not in REPORT_PARTITIONS.get_partition_keys():
                raise ValueError("Choose an available month from October 2026 onward")
            report = self.report(report_id, location)
            if revision is not None and report["revision"] != revision:
                raise ReportConflict(
                    "The report changed before the run started. Reload and try again."
                )
            configuration = report["configuration"]
            if configuration.get("storage_path") is not None:
                raise ValueError(
                    "Use the sandbox's default output storage in this prototype"
                )
            self.validate(configuration)
            launch_id = uuid4().hex
            snapshot = self.root / "runs" / launch_id / "report"
            configuration = copy_bundle(source, snapshot, report, report["revision"])
            entry = {
                "id": launch_id,
                "report_id": report_id,
                "report_location": location,
                "report_source": str(source),
                "source_revision": report["revision"],
                "snapshot_path": str(snapshot),
                "month": month,
                "status": "QUEUED",
                "created_at": datetime.now(UTC).isoformat(),
                "configuration": configuration,
                "build_id": self.build_id,
            }
            path = self.root / "runs" / (entry["id"] + ".json")
            write_json(path, entry)
            with path.with_suffix(".log").open("w", encoding="utf-8") as log:
                self.process = subprocess.Popen(
                    worker_command("run", str(self.root), str(path)),
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env=runtime_environment(),
                    start_new_session=os.name != "nt",
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP
                    if os.name == "nt"
                    else 0,
                )
            return entry

    def runs(self) -> list[dict]:
        with self.lock:
            entries = [
                json.loads(path.read_text(encoding="utf-8"))
                for path in (self.root / "runs").glob("*.json")
            ]
            entries.sort(key=lambda entry: entry["created_at"], reverse=True)
            with dg.DagsterInstance.from_config(str(self.root / "state")) as instance:
                records = {
                    record.dagster_run.tags.get("analyst_launch"): record
                    for record in instance.get_run_records(limit=100)
                }
                for entry in entries[:30]:
                    record = records.get(entry["id"])
                    statuses, logs = {}, []
                    if record:
                        entry["dagster_run_id"] = record.dagster_run.run_id
                        if entry["status"] != "INTERRUPTED":
                            status = record.dagster_run.status.value
                            entry["status"] = {
                                "STARTED": "RUNNING",
                                "STARTING": "RUNNING",
                                "NOT_STARTED": "QUEUED",
                                "CANCELED": "INTERRUPTED",
                            }.get(status, status)
                        events = instance.all_logs(record.dagster_run.run_id)
                        for event in events:
                            dagster_event = event.dagster_event
                            if dagster_event and dagster_event.step_key:
                                status = {
                                    "STEP_START": "RUNNING",
                                    "STEP_SUCCESS": "SUCCESS",
                                    "STEP_FAILURE": "FAILURE",
                                    "STEP_SKIPPED": "SKIPPED",
                                }.get(dagster_event.event_type_value)
                                if status:
                                    key = dagster_event.step_key.removeprefix(
                                        entry["report_id"] + "__"
                                    )
                                    statuses[key.replace("sources__", "source:", 1)] = (
                                        status
                                    )
                            logs.append(
                                {
                                    "message": event.message,
                                    "time": event.timestamp,
                                    "level": event.level,
                                }
                            )
                        if record.end_time:
                            entry["duration"] = round(
                                record.end_time
                                - (
                                    record.start_time
                                    or record.create_timestamp.timestamp()
                                ),
                                1,
                            )
                    if entry["status"] == "FAILURE":
                        # Dagster abandons steps blocked by failures without a
                        # STEP_SKIPPED event. Derive those from this run's graph.
                        steps = entry["configuration"]["steps"]
                        for _ in steps:
                            for name, step in steps.items():
                                parents = list(step.get("depends_on", []))
                                if step.get("source"):
                                    parents.append("source:" + step["source"])
                                if name not in statuses and any(
                                    statuses.get(parent) in {"FAILURE", "SKIPPED"}
                                    for parent in parents
                                ):
                                    statuses[name] = "SKIPPED"
                    if entry["status"] in ACTIVE and not self.busy():
                        entry["status"] = "INTERRUPTED"
                    if entry["status"] == "INTERRUPTED":
                        statuses = {
                            key: "INTERRUPTED" if value == "RUNNING" else value
                            for key, value in statuses.items()
                        }
                    entry["nodes"], entry["logs"] = statuses, logs[-100:]
                    log_path = self.root / "runs" / (entry["id"] + ".log")
                    entry["console"] = (
                        log_path.read_text(encoding="utf-8", errors="replace")[-24000:]
                        if log_path.exists()
                        else ""
                    )
                    entry.pop("configuration", None)
            return entries[:30]

    def outputs(
        self, report_id: str, month: str, location: str = "local"
    ) -> list[dict]:
        identifier(report_id)
        if location not in {"local", "shared"}:
            raise ValueError("Choose Shared or Local for the report location")
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            raise ValueError("Invalid month")
        root = self.root / "resources"
        if location == "shared":
            root = root / "shared"
        root = root / report_id
        return [
            {
                "name": path.name,
                "stage": path.parent.parent.name,
                "path": str(path.relative_to(self.root)),
                "url": "/files/"
                + quote(path.relative_to(self.root / "resources").as_posix()),
                "size": path.stat().st_size,
            }
            for path in sorted(root.glob(f"*/{month}/*.xlsx"))
            if path.resolve().is_relative_to(self.root / "resources")
        ]

    def close(self) -> None:
        if self.busy() and self.process is not None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(self.process.pid), "/T", "/F"],
                    check=False,
                    capture_output=True,
                )
            else:
                os.killpg(self.process.pid, signal.SIGTERM)
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


def handler_for(workspace: Workspace):
    class Handler(BaseHTTPRequestHandler):
        def respond(
            self, status: int, data: bytes, content_type: str = "application/json"
        ):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def dispatch(self):
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            report_id = query.get("report", ["monthly_sales"])[0]
            location = query.get("location", ["local"])[0]
            data = {}
            if self.command in {"POST", "PUT"}:
                # Browser mutations must originate from this local application.
                origin = self.headers.get("Origin")
                if origin and origin != "http://" + self.headers.get("Host", ""):
                    raise ValueError("Open the application on its local URL")
                size = int(self.headers.get("Content-Length", "0"))
                if size > 2_000_000:
                    raise ValueError("Configuration is too large")
                data = json.loads(self.rfile.read(size))
            route = (self.command, parsed.path)
            if route == ("GET", "/api/health"):
                result = workspace.health()
            elif route == ("GET", "/api/workspace"):
                result = workspace.overview()
            elif route == ("PUT", "/api/settings"):
                result = workspace.configure_reports(data)
            elif route == ("GET", "/api/report"):
                result = workspace.report(report_id, location)
            elif route == ("PUT", "/api/report"):
                result = workspace.save(report_id, data, location)
            elif route == ("POST", "/api/reports"):
                result = workspace.duplicate(
                    data["report_id"],
                    data["copy_from"],
                    data.get("copy_from_location", "local"),
                    data.get("location", "local"),
                    data.get("draft"),
                )
            elif route == ("POST", "/api/runs"):
                result = workspace.launch(
                    data["report_id"],
                    data["month"],
                    data.get("location", "local"),
                    data.get("revision"),
                )
            elif route == ("GET", "/api/runs"):
                result = workspace.runs()
            elif route == ("GET", "/api/outputs"):
                result = workspace.outputs(
                    report_id, query.get("month", [""])[0], location
                )
            elif self.command == "GET" and parsed.path.startswith("/files/"):
                root = workspace.root / "resources"
                file = (root / unquote(parsed.path.removeprefix("/files/"))).resolve()
                if (
                    not file.is_relative_to(root)
                    or file.suffix != ".xlsx"
                    or not file.is_file()
                ):
                    self.respond(404, b'{"error":"File not found"}')
                    return
                self.respond(
                    200,
                    file.read_bytes(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
                return
            elif self.command == "GET":
                relative = (
                    "index.html" if parsed.path == "/" else unquote(parsed.path[1:])
                )
                root = STATIC.resolve()
                file = (root / relative).resolve()
                if (
                    not file.is_relative_to(root)
                    or not file.is_file()
                    or file.suffix not in {".html", ".js", ".css", ".svg", ".ico"}
                ):
                    self.respond(404, b'{"error":"Not found"}')
                    return
                mime = mimetypes.guess_type(str(file))[0] or "text/javascript"
                self.respond(200, file.read_bytes(), mime + "; charset=utf-8")
                return
            else:
                self.respond(404, b'{"error":"Not found"}')
                return
            self.respond(200, json.dumps(result).encode())

        def do_GET(self):
            try:
                self.dispatch()
            except ReportConflict as error:
                self.respond(
                    409,
                    json.dumps(
                        {"error": str(error), "code": "report_conflict"}
                    ).encode(),
                )
            except (
                ValueError,
                KeyError,
                OSError,
                subprocess.TimeoutExpired,
            ) as error:
                self.respond(400, json.dumps({"error": str(error)}).encode())
            except Exception as error:  # noqa: BLE001 - report HTTP boundary failures
                self.log_error("Request failed: %s", error)
                self.respond(500, json.dumps({"error": str(error)}).encode())

        do_POST = do_GET
        do_PUT = do_GET

        def log_message(self, format, *args):
            if args and str(args[1] if len(args) > 1 else "").startswith("4"):
                super().log_message(format, *args)

    return Handler


def apply_deployment_defaults(workspace: Workspace, deployment_path: Path) -> None:
    """An initial shared location never replaces an analyst's saved preferences."""
    if workspace.library.settings_path.exists():
        return
    try:
        deployment = json.loads(deployment_path.read_text(encoding="utf-8"))
        if not isinstance(deployment, dict):
            raise TypeError("Deployment defaults must be a JSON object")
        if deployment.get("shared_reports_path"):
            workspace.configure_reports(
                {
                    "shared_reports_path": deployment["shared_reports_path"],
                    "default_location": "shared",
                }
            )
    except (OSError, ValueError, TypeError) as error:
        workspace.startup_warnings.append(
            f"Could not apply the initial shared folder: {error}"
        )


def serve_workspace(args: argparse.Namespace, session: RuntimeSession) -> None:
    workspace = Workspace(session.root, session=session)
    try:
        if args.shared_reports is not None:
            workspace.configure_reports(
                {
                    "shared_reports_path": str(args.shared_reports),
                    "default_location": "shared",
                }
            )
        elif args.deployment is not None:
            apply_deployment_defaults(workspace, args.deployment)
        with ThreadingHTTPServer(
            ("127.0.0.1", args.port), handler_for(workspace)
        ) as server:
            session.publish(server.server_port)
            url = f"http://127.0.0.1:{server.server_port}"
            print(
                f"Report Workbench: {url}\nBuild: {workspace.build_id}\nWorkspace: {workspace.root}\nKeep this console open. Ctrl+C stops the application.",
                flush=True,
            )
            if not args.no_browser:
                webbrowser.open(url)
            server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Report Workbench.")
    finally:
        workspace.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Open an analyst's local report sandbox"
    )
    parser.add_argument("--workspace", type=Path)
    parser.add_argument(
        "--shared-reports", type=Path, help="Set the default shared reports folder"
    )
    parser.add_argument(
        "--deployment",
        type=Path,
        help="Optional initial shared-folder defaults for a new sandbox",
    )
    parser.add_argument("--port", type=int)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument(
        "--startup-log",
        type=Path,
        help="Write unexpected startup failures to this local log",
    )
    args = parser.parse_args()
    packaged = read_build()["packaged"]
    if args.workspace is None:
        args.workspace = (
            Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
            / "ReportWorkbench/Sandbox"
            if packaged
            else Path("analyst-sandbox")
        )
    if args.port is None:
        args.port = 0 if packaged else 8765
    try:
        with sandbox_session(args.workspace) as session:
            serve_workspace(args, session)
    except SandboxBusy as error:
        running = find_running(args.workspace)
        if running is None:
            parser.exit(1, f"{error}. Try reopening after startup finishes.\n")
        print(
            f"This sandbox is already running at {running}. Updates apply after it closes."
        )
        if not args.no_browser:
            webbrowser.open(running)
    except Exception:
        if args.startup_log is not None:
            try:
                args.startup_log.parent.mkdir(parents=True, exist_ok=True)
                args.startup_log.write_text(traceback.format_exc(), encoding="utf-8")
            except OSError:
                pass  # Preserve the original failure if diagnostic storage also fails.
        raise


if __name__ == "__main__":
    main()
