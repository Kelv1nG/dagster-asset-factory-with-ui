"""Sandbox ownership must survive duplicate launches and recover after crashes."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from http.client import HTTPMessage
from pathlib import Path
from unittest.mock import patch
from urllib.response import addinfourl

from report_workbench.cli import build_parser
from report_workbench.runtime.session import (
    SandboxBusy,
    find_running,
    runtime_environment,
    sandbox_session,
)
from report_workbench.ui import Workspace, apply_deployment_defaults, main
from tests.support.api import http


class AppRuntimeTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "sandbox with spaces"

    def test_package_help_lists_launch_options_without_opening_a_sandbox(self):
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "report_workbench",
                "--workspace",
                str(self.root),
                "--help",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for option in (
            "--workspace",
            "--port",
            "--no-browser",
            "--shared-reports",
            "--deployment",
            "--static-root",
            "--startup-log",
        ):
            self.assertIn(option, result.stdout)
        self.assertFalse(self.root.exists())

    def test_worker_and_code_location_use_the_same_report_loader(self):
        from report_workbench import ui_worker
        from report_workbench.dagster_backend import definitions, loader

        self.assertIs(ui_worker.load_report, loader.load_report)
        self.assertIs(definitions.load_report, loader.load_report)

    def test_source_and_packaged_launch_defaults_allow_explicit_overrides(self):
        with patch("report_workbench.cli.read_build", return_value={"packaged": False}):
            source = build_parser().parse_args([])
        self.assertEqual(
            (source.workspace, source.port), (Path("analyst-sandbox"), 8765)
        )

        with (
            patch("report_workbench.cli.read_build", return_value={"packaged": True}),
            patch.dict(os.environ, LOCALAPPDATA=str(self.root)),
        ):
            parser = build_parser()
            packaged = parser.parse_args([])
            override = parser.parse_args(["--workspace", "custom", "--port", "9234"])
        self.assertEqual(packaged.workspace, self.root / "ReportWorkbench/Sandbox")
        self.assertEqual(packaged.port, 0)
        self.assertEqual((override.workspace, override.port), (Path("custom"), 9234))

    def test_legacy_recovery_leaves_native_running_records_for_reconciliation(self):
        runs = self.root / "runs"
        runs.mkdir(parents=True)
        native = runs / "native.json"
        original = json.dumps({"backend": "dagster-api", "status": "RUNNING"})
        native.write_text(original)
        workspace = Workspace(self.root)
        self.addCleanup(workspace.close)
        self.assertEqual(native.read_text(), original)
        self.assertIsNone(workspace.execution.api)

    def test_startup_failure_writes_diagnostics_and_releases_ownership(self):
        log = self.root.parent / "startup logs/failure.log"
        with (
            patch.object(
                sys,
                "argv",
                [
                    "ui",
                    "--workspace",
                    str(self.root),
                    "--no-browser",
                    "--startup-log",
                    str(log),
                ],
            ),
            patch(
                "report_workbench.application.socket.create_server",
                side_effect=OSError("bind failed"),
            ),
            self.assertRaisesRegex(OSError, "bind failed"),
        ):
            main()
        self.assertIn("bind failed", log.read_text())
        with sandbox_session(self.root):
            pass

    def test_packaged_environment_ignores_user_python_paths_and_retains_system_location(
        self,
    ):
        with patch.dict(
            os.environ,
            {
                "PYTHONPATH": "unrelated-checkout",
                "PYTHONHOME": "other-python",
                "PATH": "developer-tools",
                "SYSTEMROOT": r"Q:\Windows",
            },
            clear=True,
        ):
            env = runtime_environment(packaged=True)
        self.assertNotIn("PYTHONPATH", env)
        self.assertNotIn("PYTHONHOME", env)
        self.assertNotIn("developer-tools", env["PATH"])
        self.assertIn(r"Q:\Windows", env["PATH"])
        self.assertEqual(env["PYTHONNOUSERSITE"], "1")

    def test_deployment_defaults_preserve_an_existing_local_preference(self):
        app = Workspace(self.root)
        self.addCleanup(app.close)
        original = app.configure_reports(
            {"shared_reports_path": None, "default_location": "local"}
        )
        deployment = self.root.parent / "deployment.json"
        deployment.write_text(json.dumps({"shared_reports_path": "unavailable-share"}))
        apply_deployment_defaults(app, deployment)
        self.assertEqual(app.library.describe(), original)
        self.assertEqual(app.startup_warnings, [])

    def test_unavailable_or_malformed_deployment_defaults_leave_local_reports_usable(
        self,
    ):
        for data in ({"shared_reports_path": "unavailable-share"}, []):
            with self.subTest(data=data):
                app = Workspace(self.root, seed_examples=True)
                self.addCleanup(app.close)
                deployment = self.root.parent / "deployment.json"
                deployment.write_text(json.dumps(data))
                apply_deployment_defaults(app, deployment)
                overview = app.overview()
                self.assertEqual(overview["reports"][0]["location"], "local")
                self.assertTrue(overview["warnings"])

    def test_another_process_cannot_take_an_owned_sandbox(self):
        code = (
            "import sys; from pathlib import Path; "
            "from report_workbench.runtime.session import sandbox_session,SandboxBusy\n"
            "try:\n with sandbox_session(Path(sys.argv[1])): pass\n"
            "except SandboxBusy:\n sys.exit(42)\n"
        )
        with sandbox_session(self.root):
            result = subprocess.run(
                [sys.executable, "-c", code, str(self.root)], check=False
            )
            self.assertEqual(result.returncode, 42)
        with sandbox_session(self.root):
            pass

    def test_duplicate_ui_launch_never_marks_a_live_run_interrupted(self):
        with sandbox_session(self.root):
            (self.root / "runs").mkdir()
            record = self.root / "runs/live.json"
            record.write_text(json.dumps({"id": "live", "status": "RUNNING"}))
            with (
                patch.object(
                    sys, "argv", ["ui", "--workspace", str(self.root), "--no-browser"]
                ),
                self.assertRaises(SystemExit) as failure,
            ):
                main()
            self.assertEqual(failure.exception.code, 1)
            self.assertEqual(json.loads(record.read_text())["status"], "RUNNING")
            self.assertFalse((self.root / "reports").exists())

    def test_endpoint_is_removed_after_shutdown_and_crash_does_not_keep_lock(self):
        code = (
            "import sys,os; from pathlib import Path; "
            "from report_workbench.runtime.session import sandbox_session\n"
            "with sandbox_session(Path(sys.argv[1])) as session:\n"
            " session.publish(8765)\n os._exit(0)\n"
        )
        subprocess.run([sys.executable, "-c", code, str(self.root)], check=True)
        endpoint = self.root / ".workbench-endpoint.json"
        self.assertTrue(endpoint.exists())
        with sandbox_session(self.root) as session:
            self.assertFalse(endpoint.exists())
            session.publish(8766)
            data = json.loads(endpoint.read_text())
            self.assertEqual(data["port"], 8766)
            self.assertEqual(data["pid"], os.getpid())
        self.assertFalse(endpoint.exists())

    def test_reopening_requires_the_endpoint_to_match_the_actual_health_response(self):
        with sandbox_session(self.root) as session:
            app = Workspace(self.root, session=session)
            self.addCleanup(app.close)
            session.publish(8765)
            status, body = http(app, "/api/health")
            self.assertEqual(status, 200)
            health = json.loads(body)
            self.assertEqual(health["sandbox"], str(self.root.resolve()))
            with patch(
                "report_workbench.runtime.session._LOOPBACK_HTTP.open",
                return_value=io.BytesIO(body),
            ):
                self.assertEqual(find_running(self.root), "http://127.0.0.1:8765")
            health["instance_id"] = "wrong-process"
            with patch(
                "report_workbench.runtime.session._LOOPBACK_HTTP.open",
                return_value=io.BytesIO(json.dumps(health).encode()),
            ):
                self.assertIsNone(find_running(self.root))

    def test_loopback_discovery_bypasses_an_analysts_http_proxy(self):
        with sandbox_session(self.root) as session:
            app = Workspace(self.root, session=session)
            self.addCleanup(app.close)
            session.publish(8765)
            _, body = http(app, "/api/health")

            class MemoryHTTPResponse(addinfourl):
                msg = "OK"

            def transport(handler, request):
                if request.host != "127.0.0.1:8765":
                    raise OSError("Readiness was sent to the proxy")
                return MemoryHTTPResponse(
                    io.BytesIO(body), HTTPMessage(), request.full_url, 200
                )

            with (
                patch.dict(
                    os.environ, {"HTTP_PROXY": "http://proxy.example:8080"}, clear=True
                ),
                patch("urllib.request.HTTPHandler.http_open", transport),
            ):
                self.assertEqual(find_running(self.root), "http://127.0.0.1:8765")

    def test_two_sandboxes_have_independent_ownership_and_endpoint_records(self):
        other = self.root.parent / "other"
        with sandbox_session(self.root) as first, sandbox_session(other) as second:
            first.publish(8765)
            second.publish(8766)
            self.assertNotEqual(first.instance_id, second.instance_id)
            self.assertEqual(
                json.loads((other / ".workbench-endpoint.json").read_text())["port"],
                8766,
            )
            with self.assertRaises(SandboxBusy), sandbox_session(self.root):
                pass


if __name__ == "__main__":
    unittest.main()
