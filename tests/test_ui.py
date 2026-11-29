"""Real sandbox configuration, execution, and HTTP routes without network sockets."""

import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from openpyxl import load_workbook

from my_project.ui import Workspace, handler_for


class MemoryConnection:
    def __init__(self, request):
        self.request = io.BytesIO(request)
        self.response = bytearray()

    def makefile(self, *args, **kwargs):
        return self.request

    def sendall(self, data):
        self.response.extend(data)


def http(workspace, path, method="GET", data=None, origin=None):
    body = json.dumps(data).encode() if data is not None else b""
    headers = f"{method} {path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\nContent-Length: {len(body)}\r\n"
    if origin:
        headers += f"Origin: {origin}\r\n"
    connection = MemoryConnection(headers.encode() + b"\r\n" + body)
    handler_for(workspace)(connection, ("127.0.0.1", 1), SimpleNamespace())
    head, payload = bytes(connection.response).split(b"\r\n\r\n", 1)
    return int(head.split()[1]), payload


class AnalystUITest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.workspace = Workspace(Path(self.directory.name) / "analyst")
        self.addCleanup(self.workspace.close)

    def test_sandboxes_have_independent_bundles_and_reopen_preserves_edits(self):
        other = Workspace(Path(self.directory.name) / "other")
        self.addCleanup(other.close)
        data = self.workspace.report("monthly_sales")
        data["configuration"]["steps"]["summary"]["depends_on"] = ["raw", "products"]
        data["layout"] = {"raw": {"x": 100, "y": 50}}
        self.workspace.save("monthly_sales", data)
        reopened = Workspace(self.workspace.root)
        self.assertEqual(reopened.report("monthly_sales")["layout"], data["layout"])
        self.assertEqual(
            other.report("monthly_sales")["configuration"]["steps"]["summary"][
                "depends_on"
            ],
            ["raw"],
        )
        status, payload = http(reopened, "/api/report?report=monthly_sales")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(payload)["configuration"], data["configuration"])

    def test_invalid_cycle_preserves_configuration_and_sql(self):
        before = self.workspace.report("monthly_sales")
        data = self.workspace.report("monthly_sales")
        data["configuration"]["steps"]["raw"]["depends_on"] = ["report"]
        data["sql"]["summary"] = "invalid sql"
        status, payload = http(
            self.workspace, "/api/report?report=monthly_sales", "PUT", data
        )
        self.assertEqual(status, 400, payload)
        self.assertIn("cycle", json.loads(payload)["error"])
        self.assertEqual(self.workspace.report("monthly_sales"), before)

    def test_duplicate_is_independent_and_path_traversal_is_rejected(self):
        self.workspace.duplicate("my_sales", "monthly_sales")
        copied = self.workspace.report("my_sales")
        self.assertEqual(copied["configuration"]["report_id"], "my_sales")
        with self.assertRaises(ValueError):
            self.workspace.report("../monthly_sales")
        self.assertEqual(
            http(self.workspace, "/files/../reports/monthly_sales/source.xlsx")[0], 404
        )
        self.assertEqual(
            http(self.workspace, "/api/runs", "POST", {}, "http://example.com")[0], 400
        )

    def test_static_ui_and_workbook_download(self):
        status, html = http(self.workspace, "/")
        self.assertEqual(status, 200)
        self.assertIn(b'id="app"', html)
        assets = re.findall(rb'(?:src|href)="(/assets/[^\"]+)"', html)
        self.assertGreaterEqual(len(assets), 2)
        for asset in assets:
            status, payload = http(self.workspace, asset.decode())
            self.assertEqual(status, 200)
            self.assertGreater(len(payload), 100)

    def test_compiled_frontend_assets_are_served_and_confined_to_static_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            static = Path(directory)
            (static / "assets").mkdir()
            (static / "assets/app-123.js").write_text("console.log('compiled app');")
            (static / "index.html").write_text(
                '<script src="/assets/app-123.js"></script>'
            )
            with patch("my_project.ui.STATIC", static):
                status, payload = http(self.workspace, "/assets/app-123.js")
                self.assertEqual(status, 200)
                self.assertIn(b"compiled app", payload)
                self.assertEqual(http(self.workspace, "/assets/../../ui.py")[0], 404)
                self.assertEqual(http(self.workspace, "/assets/missing.js")[0], 404)

    def test_reopening_marks_incomplete_launch_interrupted_without_rerunning(self):
        path = self.workspace.root / "runs/interrupted.json"
        path.write_text(
            json.dumps(
                {
                    "id": "interrupted",
                    "report_id": "monthly_sales",
                    "month": "2026-10",
                    "status": "RUNNING",
                    "created_at": "2026-11-28T00:00:00+00:00",
                    "configuration": self.workspace.report("monthly_sales")[
                        "configuration"
                    ],
                }
            )
        )
        reopened = Workspace(self.workspace.root)
        self.assertEqual(reopened.runs()[0]["status"], "INTERRUPTED")
        self.assertIsNone(reopened.process)
        self.assertFalse(reopened.outputs("monthly_sales", "2026-10"))

    def test_real_manual_run_output_history_failure_and_preserved_output(self):
        entry = self.workspace.launch("monthly_sales", "2026-10")
        self.assertIn(self.workspace.runs()[0]["status"], {"QUEUED", "RUNNING"})
        with self.assertRaisesRegex(ValueError, "already running"):
            self.workspace.launch("monthly_sales", "2026-11")
        assert self.workspace.process is not None
        self.workspace.process.wait(timeout=120)
        run = self.workspace.runs()[0]
        self.assertEqual(run["id"], entry["id"])
        self.assertEqual(run["status"], "SUCCESS", run["console"])
        self.assertEqual(set(run["nodes"].values()), {"SUCCESS"})
        self.assertEqual(len(run["nodes"]), 6)
        self.assertTrue(run["logs"])
        output = (
            self.workspace.root
            / "resources/monthly_sales/reports/2026-10/monthly_sales.xlsx"
        )
        original = output.read_bytes()
        book = load_workbook(output, data_only=True)
        self.assertEqual(book.active.cell(book.active.max_row, 2).value, 1400)
        book.close()
        files = self.workspace.outputs("monthly_sales", "2026-10")
        self.assertEqual(len(files), 6)
        status, payload = http(
            self.workspace, next(f["url"] for f in files if f["stage"] == "reports")
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload, original)
        self.assertEqual(Workspace(self.workspace.root).runs()[0]["status"], "SUCCESS")
        data = self.workspace.report("monthly_sales")
        data["sql"]["summary"] = "select * from missing_table"
        self.workspace.save("monthly_sales", data)
        self.workspace.launch("monthly_sales", "2026-10")
        assert self.workspace.process is not None
        self.workspace.process.wait(timeout=120)
        failed = self.workspace.runs()[0]
        self.assertEqual(failed["status"], "FAILURE", failed["console"])
        self.assertEqual(failed["nodes"]["summary"], "FAILURE")
        self.assertEqual(failed["nodes"]["report"], "SKIPPED")
        self.assertEqual(output.read_bytes(), original)
        self.assertEqual(len(self.workspace.runs()), 2)


if __name__ == "__main__":
    unittest.main()
