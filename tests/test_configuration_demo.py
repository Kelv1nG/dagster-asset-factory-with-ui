"""Demonstrate a runnable report alongside every blocked configuration state."""

import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from report_workbench.workspace import Workspace
from tools.demo_configuration import create_demo


class ConfigurationDemoTest(unittest.TestCase):
    def test_demo_is_isolated_and_keeps_outputs_when_a_definition_becomes_incompatible(
        self,
    ):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "demo"
        create_demo(root)
        with self.assertRaises(FileExistsError):
            create_demo(root)
        app = Workspace(root)
        self.addCleanup(app.close)
        before = {p: p.read_bytes() for p in (root / "reports").glob("*/defs.yaml")}
        self.assertCountEqual(
            [report["compatibility"]["status"] for report in app.overview()["reports"]],
            ["current", "older", "newer", "unversioned", "invalid"],
        )
        launch = app.launch("monthly_sales", "2026-10")
        run = app.wait_for_run(launch["id"], timeout=180)
        self.assertEqual(run["status"], "SUCCESS", run.get("console"))
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        path = root / "reports/monthly_sales/defs.yaml"
        path.write_text("attributes: [")
        self.assertEqual(app.runs()[0]["status"], "SUCCESS")
        output = next(
            f
            for f in app.outputs("monthly_sales", "2026-10")
            if f["stage"] == "reports"
        )
        self.assertTrue(output["available"])
        book = load_workbook(output["path"], data_only=True)
        self.addCleanup(book.close)
        self.assertEqual(book.active.cell(book.active.max_row, 2).value, 1400)
