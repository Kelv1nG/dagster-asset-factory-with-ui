"""FastAPI contract, interactive documentation, and local request boundaries."""

import errno
import io
import json
import re
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from report_workbench.api.app import create_app
from report_workbench.dagster_backend.models import EngineUnavailable
from report_workbench.domain.issues import IssueError, WorkbenchIssue
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.delivery import DeliveryStore
from report_workbench.outputs.layout import OutputPolicy
from tests.report_helpers import SeededWorkspace as Workspace
from tests.report_helpers import directory_link
from tests.support.api import http


class ApiTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workspace = Workspace(Path(directory.name) / "sandbox")
        self.addCleanup(self.workspace.close)

    def test_manual_check_definition_shows_upgrade_message_and_stays_intact(self):
        folder = Path(self.workspace.report("monthly_sales")["path"])
        path = folder / "defs.yaml"
        old = (
            path.read_text(encoding="utf-8")
            + """
  checks:
    summary:
      tie:
        compare_with: [targets]
        sql: select * from inputs.targets
"""
        )
        path.write_text(old, encoding="utf-8")
        inspection = self.workspace.library.inspect("monthly_sales", "local")
        self.assertEqual(inspection["compatibility"]["status"], "invalid")
        message = inspection["compatibility"]["message"]
        for part in ("summary.tie", "compare_with", "schema.table"):
            self.assertIn(part, message)
        self.assertEqual(path.read_text(encoding="utf-8"), old)

    def test_editor_returns_detected_inputs_without_persisting_them_as_manual(self):
        report = self.workspace.report("monthly_sales")
        rule = {
            "sql": """select region from processed.regional_sales
                      except select sales_region from inputs.targets""",
            "compare_with": ["products"],
        }
        report["configuration"]["checks"] = {"summary": {"compare": rule}}
        path = "/api/report?report=monthly_sales"
        status, body = http(self.workspace, path, "PUT", report)
        self.assertEqual(status, 400, body)
        self.assertIn("compare_with", json.loads(body)["error"])
        self.assertIn("schema.table", json.loads(body)["error"])
        del rule["compare_with"]
        status, body = http(self.workspace, path, "PUT", report)
        self.assertEqual(status, 200, body)
        expected = {"summary:compare": ["targets"]}
        self.assertEqual(json.loads(body)["inferred_check_inputs"], expected)
        status, body = http(self.workspace, path)
        self.assertEqual(status, 200, body)
        loaded = json.loads(body)
        self.assertEqual(loaded["inferred_check_inputs"], expected)
        self.assertEqual(
            loaded["configuration"]["checks"]["summary"]["compare"],
            {"sql": rule["sql"]},
        )
        self.assertNotIn(
            "compare_with", (Path(loaded["path"]) / "defs.yaml").read_text()
        )
        loaded["configuration"]["steps"]["targets"]["target_table"] = (
            "inputs.new_targets"
        )
        status, body = http(self.workspace, path, "PUT", loaded)
        self.assertEqual(status, 400, body)
        self.assertIn("summary.compare", json.loads(body)["error"])
        self.assertIn("inputs.targets", json.loads(body)["error"])
        self.assertEqual(
            self.workspace.report("monthly_sales")["revision"], loaded["revision"]
        )

    def test_draft_check_dependencies_need_no_materializations(self):
        status, body = http(
            self.workspace,
            "/api/checks/dependencies",
            "POST",
            {
                "tables": {"a": "inputs.source", "b": "processed.other"},
                "checks": {
                    "a:tie": "select * from processed.other",
                    "a:broken": "from inputs.missing",
                },
            },
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["inferred_check_inputs"], {"a:tie": ["b"]})
        self.assertIn("inputs.missing", json.loads(body)["check_errors"]["a:broken"])

    def test_openapi_describes_grouped_routes_and_run_request(self):
        status, body = http(self.workspace, "/openapi.json")
        self.assertEqual(status, 200, body)
        schema = json.loads(body)
        for path in (
            "/api/health",
            "/api/workspace",
            "/api/settings",
            "/api/report",
            "/api/reports",
            "/api/runs",
            "/api/outputs",
        ):
            self.assertIn(path, schema["paths"])
        operation = schema["paths"]["/api/runs"]["post"]
        self.assertEqual(operation["tags"], ["Runs"])
        reference = operation["requestBody"]["content"]["application/json"]["schema"][
            "$ref"
        ]
        model = schema["components"]["schemas"][reference.rsplit("/", 1)[1]]
        self.assertIn("report_id", model["required"])
        self.assertIn("month", model["required"])

    def test_docs_uses_only_bundled_assets(self):
        status, body = http(self.workspace, "/docs")
        self.assertEqual(status, 200, body)
        html = body.decode()
        self.assertIn("SwaggerUIBundle", html)
        assets = re.findall(r'(?:src|href)="([^"]+)"', html)
        self.assertTrue(assets)
        for asset in assets:
            self.assertTrue(asset.startswith("/"), asset)
            status, content = http(self.workspace, asset)
            self.assertEqual(status, 200, asset)
            self.assertTrue(content, asset)

    def test_invalid_run_body_has_field_errors_and_does_not_start_a_worker(self):
        status, body = http(self.workspace, "/api/runs", "POST", {})
        self.assertEqual(status, 422, body)
        self.assertIn("report_id", json.loads(body)["error"])
        self.assertIn("month", json.loads(body)["error"])
        issues = json.loads(body)["issues"]
        self.assertEqual({i["field_path"] for i in issues}, {"report_id", "month"})
        self.assertTrue(all(i["severity"] == "error" for i in issues))
        self.assertIsNone(self.workspace.execution.api)
        self.assertEqual(list((self.workspace.root / "runs").iterdir()), [])

    def test_api_issues_preserve_known_errors_and_hide_internal_details(self):
        issue = WorkbenchIssue(
            "excel.invalid_range",
            "Invalid range",
            "Search range is reversed.",
            "Enter the top left cell first.",
            field_path="within",
        )
        with TestClient(
            create_app(self.workspace), raise_server_exceptions=False
        ) as client:
            for error, status, code in [
                (IssueError("secret", issue), 400, issue.code),
                (EngineUnavailable("secret"), 503, "engine_unavailable"),
                (PermissionError("secret"), 400, "file.access_denied"),
                (OSError(errno.ENOSPC, "secret"), 400, "file.disk_full"),
                (RuntimeError("secret"), 500, "request.unexpected"),
            ]:
                with (
                    self.subTest(code=code),
                    patch.object(self.workspace, "runs", side_effect=error),
                ):
                    response = client.get("/api/runs")
                    self.assertEqual(response.status_code, status)
                    self.assertNotIn("secret", response.text)
                    body = response.json()
                    self.assertEqual(body["code"], code)
                    self.assertEqual(body["issues"][0]["code"], code)
                    self.assertTrue(body["error"])
                    if status == 500:
                        self.assertTrue(body["issues"][0]["diagnostic_id"])

    def test_unknown_location_is_rejected_with_a_json_error(self):
        status, body = http(self.workspace, "/api/report?location=unknown")
        self.assertEqual(status, 422, body)
        self.assertIn("location", json.loads(body)["error"])

    def test_validator_crash_does_not_return_subprocess_stderr(self):
        draft = self.workspace.report("monthly_sales")
        with patch("report_workbench.workspace.subprocess.run") as worker:
            worker.return_value.stdout = ""
            worker.return_value.stderr = "private diagnostic"
            status, body = http(self.workspace, "/api/report", "PUT", draft)
        self.assertEqual(status, 400, body)
        self.assertNotIn(b"private diagnostic", body)
        self.assertEqual(
            json.loads(body)["code"], "configuration.validation_unavailable"
        )

    def test_origin_guard_preserves_settings_and_accepts_same_origin_requests(self):
        before = self.workspace.library.describe()
        settings = {"shared_reports_path": None, "default_location": "local"}
        status, body = http(
            self.workspace, "/api/settings", "PUT", settings, "http://external.example"
        )
        self.assertEqual(status, 400, body)
        self.assertEqual(json.loads(body)["issues"][0]["code"], "request.origin")
        self.assertEqual(self.workspace.library.describe(), before)
        self.assertEqual(
            http(
                self.workspace,
                "/api/settings",
                "PUT",
                settings,
                "http://127.0.0.1:8765",
            )[0],
            200,
        )

    def test_oversized_json_and_chunked_bodies_are_bounded(self):
        def chunks():
            yield b'{"configuration":'
            yield b" " * 2_000_001
            yield b"{}}"

        with TestClient(create_app(self.workspace)) as client:
            for content in (b" " * 2_000_001, chunks()):
                with self.subTest(chunked=not isinstance(content, bytes)):
                    response = client.put(
                        "/api/report",
                        content=content,
                        headers={"Content-Type": "application/json"},
                    )
                    self.assertEqual(response.status_code, 413, response.text)
                    self.assertIn("error", response.json())
                    self.assertEqual(
                        response.json()["issues"][0]["code"], "request.too_large"
                    )

    def test_static_and_download_paths_cannot_escape_their_roots(self):
        for path in (
            "/assets/%2e%2e/%2e%2e/ui.py",
            "/docs-assets/%2e%2e/%2e%2e/ui.py",
            "/files/%2e%2e/reports/monthly_sales/source.xlsx",
        ):
            with self.subTest(path=path):
                self.assertEqual(http(self.workspace, path)[0], 404)
        output = (
            self.workspace.root / "resources/monthly_sales/reports/2026-10/test.xlsx"
        )
        output.parent.mkdir(parents=True)
        output.write_bytes(b"workbook download")
        with TestClient(create_app(self.workspace)) as client:
            response = client.get("/files/monthly_sales/reports/2026-10/test.xlsx")
            self.assertEqual(response.content, b"workbook download")
            self.assertIn("attachment", response.headers["content-disposition"])
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(response.headers["x-content-type-options"], "nosniff")

    def test_open_published_workbook_prefers_completed_delivery(self):
        policy = OutputPolicy(self.workspace.root / "output")
        report, month, stage, name = "monthly_sales", "2026-10", "reports", "test.xlsx"
        workbook = policy.file_path(report, month, stage, name)
        workbook.parent.mkdir(parents=True)
        workbook.write_bytes(b"workbook")
        [receipt] = ArtifactStore(self.workspace.root).publish(
            policy, report, month, "local", "report", "a" * 32, [(stage, workbook)]
        )
        origin = "http://127.0.0.1:8765"
        open_url = f"/api/output-files/{receipt['id']}/open"
        with (
            TestClient(create_app(self.workspace), base_url=origin) as client,
            patch("os.startfile", create=True) as startfile,
        ):
            headers = {"Origin": origin}
            self.assertEqual(client.post(open_url, headers=headers).status_code, 200)
            startfile.assert_called_once_with(str(workbook))
            startfile.reset_mock()

            folder = self.workspace.root.parent / "delivery"
            folder.mkdir()
            destination = folder / name
            delivery = DeliveryStore(self.workspace.root).deliver(receipt, destination)
            self.assertEqual(delivery["status"], "delivered", delivery)
            outputs_url = f"/api/outputs?report={report}&month={month}"
            self.assertEqual(
                client.get(outputs_url).json()[0]["open_path"], str(destination)
            )
            workbook.unlink()
            outputs = client.get(outputs_url).json()
            self.assertFalse(outputs[0]["available"])
            self.assertEqual(outputs[0]["open_url"], open_url)
            self.assertEqual(client.post(open_url, headers=headers).status_code, 200)
            startfile.assert_called_once_with(str(destination))

            destination.write_bytes(b"newer delivery")
            startfile.reset_mock()
            self.assertNotIn("open_url", client.get(outputs_url).json()[0])
            self.assertEqual(client.post(open_url, headers=headers).status_code, 404)
            startfile.assert_not_called()
            destination.unlink()
            startfile.reset_mock()
            response = client.post(open_url, headers=headers)
            self.assertEqual(response.status_code, 404, response.text)
            startfile.assert_not_called()

    def test_open_legacy_workbook_requires_a_local_origin_and_an_asset_path(self):
        origin = "http://127.0.0.1:8765"
        asset_url = "/files/monthly_sales/reports/2026-10/Report%20file.XLSX"
        workbook = (
            self.workspace.root
            / "resources/monthly_sales/reports/2026-10/Report file.XLSX"
        )
        workbook.parent.mkdir(parents=True)
        workbook.write_bytes(b"workbook")
        (self.workspace.root / "resources/private.xlsx").write_bytes(b"private")
        with (
            TestClient(create_app(self.workspace), base_url=origin) as client,
            patch("os.startfile", create=True) as startfile,
        ):
            for url, headers in (
                (asset_url, {}),
                (asset_url, {"Origin": "http://external.example"}),
                (
                    "http://external.example" + asset_url,
                    {"Origin": "http://external.example"},
                ),
                ("/files/private.xlsx", {"Origin": origin}),
            ):
                with self.subTest(url=url, headers=headers):
                    self.assertGreaterEqual(
                        client.post(url, headers=headers).status_code, 400
                    )
            startfile.assert_not_called()
            response = client.post(asset_url, headers={"Origin": origin})
            self.assertEqual(response.status_code, 200, response.text)
            startfile.assert_called_once_with(str(workbook))
            self.assertEqual(client.get(asset_url).content, b"workbook")

    def test_health_remains_responsive_during_a_blocking_report_operation(self):
        entered, release, finished = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )

        def slow_runs():
            entered.set()
            release.wait(timeout=5)
            finished.set()
            return []

        with (
            patch.object(self.workspace, "runs", slow_runs),
            TestClient(create_app(self.workspace)) as client,
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            request = pool.submit(client.get, "/api/runs")
            try:
                self.assertTrue(entered.wait(timeout=5))
                self.assertEqual(client.get("/api/health").status_code, 200)
                self.assertFalse(
                    finished.is_set(), "A blocking route stalled the server event loop"
                )
            finally:
                release.set()
            self.assertEqual(request.result(timeout=5).status_code, 200)

    def test_partial_folder_settings_keep_the_services_shared_default(self):
        shared = self.workspace.root.parent / "shared"
        shared.mkdir()
        status, body = http(
            self.workspace,
            "/api/settings",
            "PUT",
            {"shared_reports_path": str(shared)},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(
            self.workspace.library.describe()["default_location"], "shared"
        )

    def test_redirected_resources_cannot_download_external_workbooks(self):
        external = self.workspace.root.parent / "external"
        external.mkdir()
        (external / "private.xlsx").write_bytes(b"outside sandbox")
        resources = self.workspace.root / "resources"
        if resources.exists():
            resources.rmdir()
        directory_link(resources, external)
        try:
            self.assertEqual(http(self.workspace, "/files/private.xlsx")[0], 404)
        finally:
            if resources.is_symlink():
                resources.unlink()
            else:
                resources.rmdir()  # Remove only this test's Windows junction.
            resources.mkdir()

    def test_close_waits_for_preparation_and_prevents_late_workers(self):
        entered, release, closing = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )
        prepare = self.workspace.execution.catalog.prepare

        def paused_preparation(*args, **kwargs):
            entered.set()
            if not release.wait(timeout=10):
                raise TimeoutError("Test did not release preparation")
            return prepare(*args, **kwargs)

        def close():
            closing.set()
            self.workspace.close()

        try:
            with (
                patch.object(
                    self.workspace.execution.catalog, "prepare", paused_preparation
                ),
                patch.object(self.workspace.execution.runtime, "start") as start,
                ThreadPoolExecutor(max_workers=2) as pool,
            ):
                launch = pool.submit(self.workspace.launch, "monthly_sales", "2026-10")
                try:
                    self.assertTrue(entered.wait(timeout=5))
                    cleanup = pool.submit(close)
                    self.assertTrue(closing.wait(timeout=5))
                    with self.assertRaises(TimeoutError):
                        cleanup.result(timeout=0.2)
                finally:
                    release.set()
                with self.assertRaisesRegex(ValueError, "stopping"):
                    launch.result(timeout=30)
                cleanup.result(timeout=15)
            start.assert_not_called()
            self.assertFalse(self.workspace.execution.runtime.alive())
            with self.assertRaisesRegex(ValueError, "stopping"):
                self.workspace.launch("monthly_sales", "2026-10")
        finally:
            self.workspace.close()

    def test_run_endpoint_executes_dagster_and_downloads_the_real_report(self):
        status, body = http(
            self.workspace,
            "/api/runs",
            "POST",
            {"report_id": "monthly_sales", "month": "2026-10"},
        )
        self.assertEqual(status, 200, body)
        launch = json.loads(body)
        self.assertEqual(launch["status"], "QUEUED")
        self.assertIsNotNone(self.workspace.execution.api)
        self.workspace.wait_for_run(launch["id"], timeout=180)
        status, body = http(self.workspace, "/api/runs")
        self.assertEqual(status, 200, body)
        run = next(item for item in json.loads(body) if item["id"] == launch["id"])
        self.assertEqual(run["status"], "SUCCESS", run["console"])
        self.assertEqual(set(run["nodes"].values()), {"SUCCESS"})
        status, body = http(self.workspace, "/api/outputs?month=2026-10")
        self.assertEqual(status, 200, body)
        files = json.loads(body)
        self.assertEqual(len(files), 9)
        report = next(item for item in files if item["stage"] == "reports")
        status, workbook = http(self.workspace, report["url"])
        self.assertEqual(status, 200)
        book = load_workbook(io.BytesIO(workbook), data_only=True)
        try:
            self.assertEqual(book.active.cell(book.active.max_row, 2).value, 1400)
        finally:
            book.close()


if __name__ == "__main__":
    unittest.main()
