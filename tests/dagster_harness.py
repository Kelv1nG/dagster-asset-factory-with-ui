"""Real local Dagster test services with owned process cleanup and bounded waits."""

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

import psutil
import yaml
from dagster_graphql import DagsterGraphQLClient

REPOSITORY = "__repository__"
SELECTOR = '{repositoryLocationName:"workbench",repositoryName:"__repository__",pipelineName:"workbench_report"}'


class DagsterHarness:
    def __init__(self):
        self.directory = tempfile.TemporaryDirectory(prefix="Dagster trial ñ ")
        self.root = Path(self.directory.name)
        self.trace = self.root / "trace.txt"
        self.version = self.root / "version.txt"
        self.process = None
        self.log = None
        self.opener = build_opener(ProxyHandler({}))
        self.receipt = {}
        self.started = {}
        self.receipt_path = Path.cwd() / ".cache/dagster-feasibility.json"

    def __enter__(self):
        try:
            self.version.write_text("1", encoding="utf-8")
            shutil.copy2(
                Path(__file__).parent / "fixtures/dagster_api_report.py",
                self.root / "location.py",
            )
            state = self.root / "state"
            state.mkdir()
            (state / "dagster.yaml").write_text(
                "telemetry:\n  enabled: false\nrun_coordinator:\n  module: dagster.core.run_coordinator\n  class: DefaultRunCoordinator\n",
                encoding="utf-8",
            )
            config = self.root / "workspace.yaml"
            config.write_text(
                yaml.safe_dump(
                    {
                        "load_from": [
                            {
                                "python_file": {
                                    "relative_path": "location.py",
                                    "location_name": "workbench",
                                    "attribute": "defs",
                                    "executable_path": sys.executable,
                                    "working_directory": str(self.root),
                                }
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            project = self.root / "dbt"
            (project / "models").mkdir(parents=True)
            (project / "dbt_project.yml").write_text(
                "name: trial\nversion: '1.0'\nprofile: trial\nmodels:\n  trial:\n    +materialized: table\n",
                encoding="utf-8",
            )
            (project / "profiles.yml").write_text(
                "trial:\n  target: dev\n  outputs:\n    dev:\n      type: duckdb\n      path: \"{{ var('duckdb_path') }}\"\n      threads: 1\n",
                encoding="utf-8",
            )
            (project / "models/slow.sql").write_text(
                "select sum(sin(i)) as value from range(10000000000) as t(i)",
                encoding="utf-8",
            )
            with socket.create_server(("127.0.0.1", 0)) as listener:
                self.port = listener.getsockname()[1]
            self.url = f"http://127.0.0.1:{self.port}"
            self.log = (self.root / "service.log").open("w", encoding="utf-8")
            started = time.monotonic()
            self.process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "dagster_webserver",
                    "-h",
                    "127.0.0.1",
                    "-p",
                    str(self.port),
                    "-w",
                    str(config),
                ],
                env={
                    **os.environ,
                    "DAGSTER_HOME": str(state),
                    "PYTHONLEGACYWINDOWSSTDIO": "1",
                    "PYTHONUTF8": "1",
                },
                stdout=self.log,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP
                if os.name == "nt"
                else 0,
                start_new_session=os.name != "nt",
            )
            deadline = time.monotonic() + 75
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise RuntimeError(self.diagnostics())
                try:
                    tags = self.job_tags()
                    if tags.get("fixture/version") == "1":
                        break
                except (OSError, ValueError, KeyError, RuntimeError):
                    pass
                time.sleep(0.1)
            else:
                raise TimeoutError("Dagster readiness timed out\n" + self.diagnostics())
            self.receipt["service_ready_seconds"] = round(time.monotonic() - started, 3)
            self.client = DagsterGraphQLClient(
                "127.0.0.1", port_number=self.port, timeout=30
            )
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def query(self, query, variables=None):
        request = Request(
            self.url + "/graphql",
            data=json.dumps({"query": query, "variables": variables or {}}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with self.opener.open(request, timeout=5) as response:
            result = json.load(response)
        if result.get("errors"):
            raise RuntimeError(str(result["errors"]))
        return result["data"]

    def job_tags(self):
        result = self.query(
            "{pipelineOrError(params:"
            + SELECTOR
            + "){__typename ...on Pipeline{tags{key value}} ...on PythonError{message}}}"
        )["pipelineOrError"]
        if result["__typename"] != "Pipeline":
            raise RuntimeError(str(result))
        return {tag["key"]: tag["value"] for tag in result["tags"]}

    def launch(self, asset):
        started = time.monotonic()
        wall_started = time.time()
        run_id = self.client.submit_job_execution(
            "workbench_report",
            repository_location_name="workbench",
            repository_name=REPOSITORY,
            asset_selection=[asset],
            tags={"dagster/partition": "2026-10-01"},
            run_config={},
        )
        self.receipt.setdefault("submission_seconds", []).append(
            round(time.monotonic() - started, 3)
        )
        self.started[run_id] = wall_started
        return run_id

    def captured_text(self, run_id):
        events = self.query(
            "query($id:ID!){logsForRun(runId:$id){...on EventConnection{events{...on LogsCapturedEvent{logKey}}}}}",
            {"id": run_id},
        )["logsForRun"]["events"]
        text = ""
        for event in events:
            if "logKey" in event:
                logs = self.query(
                    "query($key:[String!]!){capturedLogs(logKey:$key){stdout stderr}}",
                    {"key": [run_id, "compute_logs", event["logKey"]]},
                )["capturedLogs"]
                text += (logs["stdout"] or "") + (logs["stderr"] or "")
        return text

    def run_tags(self, run_id):
        result = self.query(
            "query($id:ID!){runOrError(runId:$id){...on Run{tags{key value}}}}",
            {"id": run_id},
        )["runOrError"]
        return {tag["key"]: tag["value"] for tag in result["tags"]}

    def wait(self, run_id):
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            status = self.client.get_run_status(run_id).value
            if status in {"SUCCESS", "FAILURE", "CANCELED"}:
                events = self.query(
                    "query($id:ID!){logsForRun(runId:$id,limit:100){...on EventConnection{events{...on MessageEvent{eventType timestamp}}}}}",
                    {"id": run_id},
                )["logsForRun"]["events"]
                first = next(
                    (
                        event
                        for event in events
                        if event.get("eventType") == "STEP_START"
                    ),
                    None,
                )
                if first is not None:
                    self.receipt.setdefault("first_asset_seconds", []).append(
                        round(
                            float(first["timestamp"]) / 1000 - self.started[run_id], 3
                        )
                    )
                if status == "FAILURE":
                    print(self.diagnostics())
                return status
            time.sleep(0.15)
        raise TimeoutError(f"Run {run_id} did not finish\n{self.diagnostics()}")

    def reload(self):
        info = self.client.reload_repository_location("workbench")
        if info.status.value != "SUCCESS":
            raise RuntimeError(str(info))

    def cancel(self, run_id):
        self.client.terminate_run(run_id)

    def wait_for_dbt_query(self):
        assert self.process is not None
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            for process in psutil.Process(self.process.pid).children(recursive=True):
                try:
                    if "report_workbench.dbt_cli" not in process.cmdline():
                        continue
                    if any(
                        "On model.trial.slow"
                        in path.read_text(encoding="utf-8", errors="replace")
                        for path in (self.root / "artifacts").glob("*/logs/dbt.log")
                    ):
                        return process
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            time.sleep(0.1)
        raise TimeoutError("The real dbt query did not start\n" + self.diagnostics())

    @staticmethod
    def wait_process_exit(process):
        try:
            process.wait(timeout=15)
        except psutil.TimeoutExpired as error:
            raise AssertionError("Cancellation left the dbt child alive") from error

    def fast_dbt_model(self):
        (self.root / "dbt/models/slow.sql").write_text(
            "select 42 as value", encoding="utf-8"
        )

    def diagnostics(self):
        return (self.root / "service.log").read_text(
            encoding="utf-8", errors="replace"
        )[-12000:]

    def save_receipt(self):
        self.receipt_path.parent.mkdir(parents=True, exist_ok=True)
        self.receipt_path.write_text(
            json.dumps({"result": "passed", **self.receipt}, indent=2), encoding="utf-8"
        )

    def __exit__(self, *_):
        if self.process and self.process.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(self.process.pid), "/T", "/F"],
                    check=False,
                    capture_output=True,
                )
            else:
                os.killpg(self.process.pid, signal.SIGTERM)
            self.process.wait(timeout=15)
        if self.log:
            self.log.close()
            destination = Path.cwd() / ".cache/dagster-feasibility-service.log"
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.root / "service.log", destination)
        self.directory.cleanup()
