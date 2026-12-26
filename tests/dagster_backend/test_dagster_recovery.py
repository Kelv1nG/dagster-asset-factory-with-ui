"""A crashed app cannot leave live dbt processes or permanent RUNNING records."""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

import psutil

from report_workbench.dagster_backend.owned_process import OwnedProcessTree
from tests.report_helpers import SeededWorkspace as Workspace


@unittest.skipUnless(os.name == "nt", "Native Windows owner-crash acceptance")
class DagsterRecoveryTest(unittest.TestCase):
    def test_crashed_owner_is_reconciled_and_its_asset_can_run_again(self):
        with tempfile.TemporaryDirectory(prefix="native recovery ") as directory:
            root = Path(directory)
            fixture = Path(__file__).parents[1] / "fixtures/crashing_workbench.py"
            # The fixture imports tests.report_helpers from a temporary working directory.
            env = dict(os.environ)
            env["PYTHONPATH"] = os.pathsep.join(
                filter(None, (str(fixture.resolve().parents[2]), env.get("PYTHONPATH")))
            )
            with (root / "owner.log").open("w", encoding="utf-8") as log:
                owner = OwnedProcessTree.start(
                    [sys.executable, str(fixture), str(root)],
                    cwd=root,
                    env=env,
                    stdout=log,
                )
                try:
                    # Cold start, a full report, and a second launch with new SQL.
                    deadline = time.monotonic() + 240
                    record = None
                    child = None
                    while time.monotonic() < deadline:
                        if owner.poll() is not None:
                            self.fail(
                                (root / "owner.log").read_text(
                                    encoding="utf-8", errors="replace"
                                )[-8000:]
                            )
                        if (root / "owner-ready.json").exists():
                            record = json.loads((root / "owner-ready.json").read_text())
                            for process in psutil.Process(owner.pid).children(
                                recursive=True
                            ):
                                try:
                                    command = process.cmdline()
                                    if (
                                        "report_workbench.dbt_cli" not in command
                                        or "--log-path" not in command
                                    ):
                                        continue
                                    path = (
                                        Path(command[command.index("--log-path") + 1])
                                        / "dbt.log"
                                    )
                                    if (
                                        path.exists()
                                        and "range(10000000000)"
                                        in path.read_text(
                                            encoding="utf-8", errors="replace"
                                        )
                                    ):
                                        child = process
                                        break
                                except (psutil.NoSuchProcess, psutil.AccessDenied):
                                    continue
                            if child is not None:
                                break
                        time.sleep(0.1)
                    self.assertIsNotNone(
                        record, "App owner never published its native run"
                    )
                    self.assertIsNotNone(child, "Native dbt query never started")
                    (root / "exit-owner").touch()
                    self.assertEqual(owner.process.wait(timeout=15), 7)
                    assert child is not None and record is not None
                    child.wait(timeout=10)
                    reopened = Workspace(root)
                    try:
                        reopened.start_engine()
                        recovered = next(
                            run
                            for run in reopened.runs()
                            if run["id"] == record["launch_id"]
                        )
                        self.assertEqual(recovered["status"], "CANCELED")
                        self.assertTrue(recovered["interrupted_session"])
                        self.assertFalse(reopened.busy())
                        report = reopened.report("monthly_sales")
                        report["sql"]["summary"] = (root / "original.sql").read_text(
                            encoding="utf-8"
                        )
                        reopened.save("monthly_sales", report)
                        launch = reopened.launch(
                            "monthly_sales", "2026-10", asset_id="summary"
                        )
                        result = reopened.wait_for_run(launch["id"])
                        self.assertEqual(result["status"], "SUCCESS", result["console"])
                    finally:
                        reopened.close()
                finally:
                    owner.close()
