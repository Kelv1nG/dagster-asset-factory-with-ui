"""Native Windows Dagster services, selection, reload, and real dbt cancellation."""

import json
import time
import unittest

from tests.dagster_harness import DagsterHarness


class DagsterFeasibilityTest(unittest.TestCase):
    def test_selected_runs_reuse_services_reload_and_cancel_real_dbt(self):
        with DagsterHarness() as service:
            initial_tags = service.job_tags()
            code_pid = initial_tags["fixture/code_pid"]
            first = service.launch("upstream")
            self.assertEqual(service.wait(first), "SUCCESS")
            for _ in range(2):
                run_id = service.launch("downstream")
                self.assertEqual(service.wait(run_id), "SUCCESS")
                self.assertEqual(service.job_tags()["fixture/code_pid"], code_pid)
                self.assertIsNone(service.process.poll())
            self.assertEqual(
                service.trace.read_text().splitlines(),
                ["upstream:1", "downstream:1", "downstream:1"],
            )
            self.assertEqual(
                service.run_tags(run_id)["dagster/partition"], "2026-10-01"
            )

            service.version.write_text("2", encoding="utf-8")
            service.reload()
            self.assertEqual(service.job_tags()["fixture/version"], "2")
            self.assertNotEqual(service.job_tags()["fixture/code_pid"], code_pid)
            self.assertEqual(service.wait(service.launch("downstream")), "SUCCESS")
            self.assertEqual(service.trace.read_text().splitlines()[-1], "downstream:2")

            slow = service.launch("slow_dbt")
            child = service.wait_for_dbt_query()
            started = time.monotonic()
            service.cancel(slow)
            self.assertEqual(service.wait(slow), "CANCELED")
            service.wait_process_exit(child)
            service.fast_dbt_model()
            final_run = service.launch("slow_dbt")
            self.assertEqual(service.wait(final_run), "SUCCESS")
            self.assertIn("Running with dbt", service.captured_text(final_run))
            service.receipt["cancel_and_rerun_seconds"] = round(
                time.monotonic() - started, 3
            )
            service.save_receipt()
            self.assertEqual(
                json.loads(service.receipt_path.read_text())["result"], "passed"
            )
