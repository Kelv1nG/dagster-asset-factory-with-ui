"""Native source selection and interruption of Python extraction/render assets."""

import tempfile
import time
import unittest
from pathlib import Path

from tests.report_helpers import SeededWorkspace as Workspace

# Test-only checkpoint at each real Python asset's entry. The run worker loads
# this through the same code-location entry; production modules stay unchanged.
CHECKPOINT = """
import time as _test_time
from pathlib import Path as _TestPath
from report_workbench.components.excel_table import ExcelTableStep as _TestTable
from report_workbench.components.excel_report import ExcelReportStep as _TestReport
_test_root = _TestPath(__file__).parent
def _test_gate(original):
    def run(self, *args, **kwargs):
        gate = _test_root / "test-gate"
        if gate.exists() and gate.read_text() == kwargs.get("asset_name"):
            (_test_root / "test-entered").write_text(kwargs["asset_name"])
            while gate.exists():
                _test_time.sleep(.05)
        return original(self, *args, **kwargs)
    return run
_TestTable.run = _test_gate(_TestTable.run)
_TestReport.run = _test_gate(_TestReport.run)
"""


class NativeAssetControlTest(unittest.TestCase):
    def test_source_only_and_cancel_extract_render_then_rerun(self):
        with tempfile.TemporaryDirectory(prefix="asset controls ") as directory:
            app = Workspace(Path(directory))
            try:
                seed = app.launch("monthly_sales", "2026-10")
                self.assertEqual(app.wait_for_run(seed["id"])["status"], "SUCCESS")
                source = app.launch(
                    "monthly_sales", "2026-10", asset_id="source:sales_pack"
                )
                result = app.wait_for_run(source["id"])
                self.assertEqual(result["nodes"], {"source:sales_pack": "SUCCESS"})

                folder = app.root / "execution"
                entry = folder / "code_location.py"
                entry.write_text(CHECKPOINT + entry.read_text(), encoding="utf-8")
                api = app.execution.api
                snapshot = app.execution.loaded_snapshot
                assert api is not None and snapshot is not None
                api.reload_location(snapshot)
                for asset in ("raw", "report"):
                    with self.subTest(asset=asset):
                        marker, gate = folder / "test-entered", folder / "test-gate"
                        marker.unlink(missing_ok=True)
                        gate.write_text(asset)
                        run = app.launch("monthly_sales", "2026-10", asset_id=asset)
                        deadline = time.monotonic() + 60
                        while not marker.exists() and time.monotonic() < deadline:
                            time.sleep(0.1)
                        self.assertTrue(
                            marker.exists(), "Python asset did not enter checkpoint"
                        )
                        app.cancel(run["id"])
                        result = app.wait_for_run(run["id"], timeout=30)
                        self.assertEqual(result["status"], "CANCELED")
                        gate.unlink()
                        rerun = app.launch("monthly_sales", "2026-10", asset_id=asset)
                        result = app.wait_for_run(rerun["id"])
                        self.assertEqual(result["status"], "SUCCESS", result["console"])
                        self.assertEqual(result["nodes"], {asset: "SUCCESS"})
            finally:
                app.close()
