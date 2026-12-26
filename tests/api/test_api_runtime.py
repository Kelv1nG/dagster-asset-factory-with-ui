"""Exercise the real Uvicorn CLI, not only the in-process ASGI test client."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

import psutil


class ApiRuntimeTest(unittest.TestCase):
    def test_ephemeral_servers_publish_identity_and_duplicate_launch_reuses_owner(self):
        opener = build_opener(ProxyHandler({}))
        with tempfile.TemporaryDirectory(prefix="fastapi runtime ") as directory:
            root = Path(directory)
            processes = []

            def command(sandbox):
                return [
                    sys.executable,
                    "-m",
                    "report_workbench.ui",
                    "--workspace",
                    str(sandbox),
                    "--port",
                    "0",
                    "--no-browser",
                ]

            def start(name):
                sandbox = root / name
                log = (root / (name + ".log")).open("w", encoding="utf-8")
                process = subprocess.Popen(
                    command(sandbox),
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    creationflags=(
                        subprocess.CREATE_NEW_PROCESS_GROUP
                        | subprocess.CREATE_NO_WINDOW
                    )
                    if os.name == "nt"
                    else 0,
                    start_new_session=os.name != "nt",
                )
                processes.append((process, log))
                deadline = time.monotonic() + 30
                endpoint = sandbox / ".workbench-endpoint.json"
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        self.fail((root / (name + ".log")).read_text(encoding="utf-8"))
                    if endpoint.exists():
                        record = json.loads(endpoint.read_text(encoding="utf-8"))
                        url = f"http://127.0.0.1:{record['port']}"
                        with opener.open(url + "/api/health", timeout=2) as response:
                            health = json.loads(response.read())
                        self.assertEqual(health["instance_id"], record["instance_id"])
                        self.assertEqual(health["pid"], record["pid"])
                        self.assertEqual(health["sandbox"], str(sandbox.resolve()))
                        return sandbox, url, health
                    time.sleep(0.05)
                self.fail("The Uvicorn server did not publish readiness")

            try:
                sandbox, url, first = start("first sandbox")
                with opener.open(url + "/docs", timeout=5) as response:
                    self.assertIn(b"/docs-assets/swagger-ui-bundle.js", response.read())
                # Use the real HTTP parser: some TestClient/httpx combinations
                # decode a URL twice before constructing the ASGI scope.
                output = sandbox / "output/monthly_sales/2026-10/reports"
                output.mkdir(parents=True)
                for name in ("test%20file.xlsx", "test file.xlsx"):
                    (output / name).write_bytes(name.encode())
                with opener.open(
                    url + "/api/outputs?month=2026-10", timeout=5
                ) as response:
                    files = json.loads(response.read())
                for item in files:
                    with (
                        self.subTest(name=item["name"]),
                        opener.open(url + item["url"], timeout=5) as response,
                    ):
                        self.assertEqual(response.read(), item["name"].encode())
                duplicate = subprocess.run(
                    command(sandbox),
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                self.assertEqual(duplicate.returncode, 0, duplicate.stderr)
                self.assertIn("already running", duplicate.stdout)
                with opener.open(url + "/api/health", timeout=2) as response:
                    self.assertEqual(
                        json.loads(response.read())["instance_id"], first["instance_id"]
                    )
                _, other_url, other = start("second sandbox")
                self.assertNotEqual(url, other_url)
                self.assertNotEqual(first["pid"], other["pid"])
            finally:
                for process, log in processes:
                    try:
                        if process.poll() is None:
                            try:
                                descendants = psutil.Process(process.pid).children(
                                    recursive=True
                                )
                            except psutil.NoSuchProcess:
                                descendants = []
                            if os.name == "nt":
                                subprocess.run(
                                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                    capture_output=True,
                                    check=False,
                                )
                            else:
                                os.killpg(process.pid, signal.SIGTERM)
                            process.wait(timeout=10)
                            _, alive = psutil.wait_procs(descendants, timeout=10)
                            self.assertFalse(
                                alive, "A test-owned service survived forced cleanup"
                            )
                    finally:
                        log.close()
