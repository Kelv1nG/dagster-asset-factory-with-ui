"""Real native reruns must survive changing the exported folder arrangement."""

import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from tests.report_helpers import SeededWorkspace as Workspace
from tests.support.api import http


class OutputNativeTest(unittest.TestCase):
    def test_report_override_and_failed_delivery_keep_the_registered_workbook(self):
        with tempfile.TemporaryDirectory(prefix="report delivery ") as directory:
            root = Path(directory)
            app = Workspace(root / "sandbox")
            self.addCleanup(app.close)
            try:
                exports = root / "managed"
                share = root / "delivery"
                draft = app.report("monthly_sales")
                draft["configuration"]["output_storage"] = {"root": str(exports)}
                draft["configuration"]["steps"]["report"]["delivery_folder"] = str(
                    share / "{period}"
                )
                draft["configuration"]["steps"]["report"]["output_filename"] = (
                    "Sales_{{ reporting_period.business_end:YYYY-MM-DD }}.xlsx"
                )
                filename = "Sales_2026-10-30.xlsx"
                app.save("monthly_sales", draft)
                run = app.launch("monthly_sales", "2026-10")
                result = app.wait_for_run(run["id"])
                self.assertEqual(result["status"], "SUCCESS", result.get("console"))
                self.assertEqual(
                    [item["status"] for item in result.get("deliveries", [])],
                    ["failed"],
                )
                output = exports / "monthly_sales/2026-10/reports" / filename
                files = app.outputs("monthly_sales", "2026-10", run_id=run["id"])
                (report,) = [file for file in files if file["stage"] == "reports"]
                self.assertEqual(Path(report["path"]), output)

                share.mkdir()
                status, body = http(
                    app, f"/api/runs/{run['id']}/deliveries/report/retry", "POST"
                )
                self.assertEqual(status, 200, body)
                self.assertEqual(json.loads(body)["status"], "delivered")
                self.assertEqual(
                    (share / "2026-10" / filename).read_bytes(),
                    output.read_bytes(),
                )
                self.assertEqual(
                    sorted(p.name for p in share.rglob("*.xlsx")),
                    [filename],
                )
                rerun = app.launch("monthly_sales", "2026-10", asset_id="report")
                completed = app.wait_for_run(rerun["id"])
                self.assertEqual(
                    completed["status"], "SUCCESS", completed.get("console")
                )
                self.assertEqual(
                    [item["status"] for item in completed["deliveries"]], ["delivered"]
                )
                self.assertEqual(
                    (share / "2026-10" / filename).read_bytes(),
                    output.read_bytes(),
                )
            finally:
                app.close()

    def test_custom_source_copy_is_published_and_used_by_an_extraction_only_run(self):
        with tempfile.TemporaryDirectory(prefix="named source ") as directory:
            app = Workspace(Path(directory) / "sandbox")
            try:
                draft = app.report("monthly_sales")
                draft["configuration"]["sources"]["sales_pack"].update(
                    {
                        "filename_mode": "custom",
                        "output_filename": "Network Orders.xlsx",
                    }
                )
                app.save("monthly_sales", draft)

                fetch = app.launch(
                    "monthly_sales", "2026-10", asset_id="source:sales_pack"
                )
                fetched = app.wait_for_run(fetch["id"])
                self.assertEqual(fetched["status"], "SUCCESS", fetched.get("console"))
                source_files = app.outputs(
                    "monthly_sales", "2026-10", run_id=fetch["id"]
                )
                self.assertEqual(
                    [(file["asset_id"], file["name"]) for file in source_files],
                    [("source:sales_pack", "Network Orders.xlsx")],
                )

                raw = app.launch("monthly_sales", "2026-10", asset_id="raw")
                extracted = app.wait_for_run(raw["id"])
                self.assertEqual(
                    extracted["status"], "SUCCESS", extracted.get("console")
                )
            finally:
                app.close()

    def test_layout_change_reuses_fetched_source_and_database_for_selected_assets(self):
        with tempfile.TemporaryDirectory(prefix="output rerun ") as directory:
            root = Path(directory)
            app = Workspace(root / "sandbox")
            try:
                seed = app.launch("monthly_sales", "2026-10")
                result = app.wait_for_run(seed["id"])
                self.assertEqual(result["status"], "SUCCESS", result.get("console"))
                original_report = (
                    app.root / "output/monthly_sales/2026-10/reports/monthly_sales.xlsx"
                )
                self.assertTrue(original_report.is_file())
                self.assertEqual(len(app.outputs("monthly_sales", "2026-10")), 9)
                self.assertEqual(
                    len(app.outputs("monthly_sales", "2026-10", run_id=seed["id"])), 9
                )
                database = app.root / "workspaces/monthly_sales/2026-10/data.duckdb"
                self.assertTrue(database.is_file())

                # A changed live source must not leak into extraction-only reruns.
                source = app.root / "reports/monthly_sales/source.xlsx"
                original_source = source.read_bytes()
                source.write_bytes(b"live source changed, not a valid workbook now")
                external = root / "custom exports"
                app.configure_reports(
                    {
                        "output_root": str(external),
                        "output_template": "{period}/{stage}/{report}",
                    }
                )
                raw = app.launch("monthly_sales", "2026-10", asset_id="raw")
                result = app.wait_for_run(raw["id"])
                self.assertEqual(result["status"], "SUCCESS", result.get("console"))
                self.assertEqual(result["nodes"], {"raw": "SUCCESS"})
                self.assertTrue(
                    (external / "2026-10/inputs/monthly_sales/raw.xlsx").is_file()
                )

                report = app.launch("monthly_sales", "2026-10", asset_id="report")
                result = app.wait_for_run(report["id"])
                self.assertEqual(result["status"], "SUCCESS", result.get("console"))
                self.assertEqual(result["nodes"], {"report": "SUCCESS"})
                new_report = (
                    external / "2026-10/reports/monthly_sales/monthly_sales.xlsx"
                )
                self.assertTrue(new_report.is_file())
                self.assertTrue(
                    original_report.is_file(),
                    "Changing preferences must not move old outputs",
                )
                self.assertEqual(
                    [
                        file["path"]
                        for file in app.outputs(
                            "monthly_sales", "2026-10", run_id=report["id"]
                        )
                    ],
                    [str(new_report)],
                )
                book = load_workbook(new_report, data_only=True)
                try:
                    self.assertEqual(
                        book.active.cell(book.active.max_row, 2).value, 1400
                    )
                finally:
                    book.close()
                journal = json.loads(
                    (app.root / "runs" / (report["id"] + ".json")).read_text()
                )
                self.assertEqual(journal["output_policy"]["root"], str(external))
                self.assertEqual(
                    journal["output_policy"]["template"], "{period}/{stage}/{report}"
                )

                source.write_bytes(original_source)
                fetched = app.launch(
                    "monthly_sales", "2026-10", asset_id="source:sales_pack"
                )
                result = app.wait_for_run(fetched["id"])
                self.assertEqual(result["status"], "SUCCESS", result.get("console"))
                self.assertEqual(result["nodes"], {"source:sales_pack": "SUCCESS"})
                self.assertEqual(
                    (
                        external / "2026-10/sources/monthly_sales/sales_pack.xlsx"
                    ).read_bytes(),
                    original_source,
                )

                # Restored receipts still point to old and new roots after reopening.
                app.close()
                reopened = Workspace(app.root)
                try:
                    files = reopened.outputs("monthly_sales", "2026-10")
                    self.assertEqual(len(files), 9)
                    self.assertEqual(
                        next(
                            file["path"] for file in files if file["stage"] == "reports"
                        ),
                        str(new_report),
                    )
                    self.assertTrue(all(file["available"] for file in files))
                finally:
                    reopened.close()
            finally:
                app.close()
