"""Exercise the COM helper boundary in separate processes without opening Outlook."""

import json
import multiprocessing
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from report_workbench.ingestion.outlook import mailbox
from report_workbench.runtime.filesystem import write_runtime_state


def _worker(root, launch, operation, waiting, entered, release, canceled):
    lock = mailbox._lock_slot

    def observed(fd):
        acquired = lock(fd)
        if not acquired:
            waiting.set()
        return acquired

    def live(request):
        assert request == {"operation": operation}
        entered.set()
        if not release.wait(30):
            raise TimeoutError

    with (
        patch.object(mailbox, "_lock_slot", observed),
        patch.object(mailbox, "run_operation", live),
    ):
        try:
            mailbox._execute_request(
                {"operation": operation, "workspace": [str(root), launch]}
            )
        except mailbox.OutlookSearchError as error:
            if error.code != "canceled":
                raise
            canceled.set()


class OutlookSlotTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "runs").mkdir()
        self.context = multiprocessing.get_context("spawn")

    def launch(self, name, operation, limit=1):
        journal = self.root / "runs" / f"{name}.json"
        write_runtime_state(journal, json.dumps({"max_concurrent_outlook": limit}))
        events = [self.context.Event() for _ in range(4)]
        process = self.context.Process(
            target=_worker, args=(self.root, name, operation, *events)
        )
        process.start()

        def cleanup():
            if process.is_alive():
                process.kill()
            process.join(10)
            process.close()

        self.addCleanup(cleanup)
        return process, *events

    def test_cancel_waiting_capture_while_another_process_owns_search(self):
        first, _, searching, finish, _ = self.launch("shared", "search")
        self.assertTrue(searching.wait(10))
        waiter, waiting, captured, _, canceled = self.launch("variant", "capture")
        self.assertTrue(waiting.wait(10))
        write_runtime_state(
            self.root / "runs/variant.json", '{"cancel_requested":true}'
        )
        self.assertTrue(canceled.wait(10))
        waiter.join(10)
        self.assertEqual(waiter.exitcode, 0)
        self.assertFalse(captured.is_set())
        finish.set()
        first.join(10)
        self.assertEqual(first.exitcode, 0)
        with mailbox.outlook_slot(self.root, "shared", timeout=0):
            pass

    def test_two_slots_survive_restart_and_worker_exit_releases_only_its_slot(self):
        from report_workbench.runtime.session import sandbox_session

        with sandbox_session(self.root):
            first, _, searching, _, _ = self.launch("a", "search", 2)
            self.assertTrue(searching.wait(10))
            second, _, capturing, finish, _ = self.launch("b", "capture", 2)
            self.assertTrue(capturing.wait(10))
        # Reopening the application must not clear a surviving worker's lock.
        with (
            sandbox_session(self.root),
            self.assertRaisesRegex(mailbox.OutlookSearchError, "timed out"),
            mailbox.outlook_slot(self.root, "a", timeout=0.1),
        ):
            self.fail("Exceeded the saved limit")
        with mailbox.outlook_slot(self.root / "another-workspace", None, timeout=0):
            pass
        first.kill()
        first.join(10)
        with (
            mailbox.outlook_slot(self.root, "a", timeout=0),
            self.assertRaisesRegex(mailbox.OutlookSearchError, "timed out"),
            mailbox.outlook_slot(self.root, "a", timeout=0),
        ):
            self.fail("Lost the surviving capture reservation")
        finish.set()
        second.join(10)
        self.assertEqual(second.exitcode, 0)
        with (
            mailbox.outlook_slot(self.root, "a", timeout=0),
            mailbox.outlook_slot(self.root, "b", timeout=0),
        ):
            pass

    def test_waiting_worker_can_proceed_when_a_slot_is_released(self):
        with mailbox.outlook_slot(self.root, None):
            worker, waiting, entered, finish, _ = self.launch("waiting", "search")
            self.assertTrue(waiting.wait(10))
            self.assertFalse(entered.is_set())
        self.assertTrue(entered.wait(10))
        finish.set()
        worker.join(10)
        self.assertEqual(worker.exitcode, 0)

    def test_timeout_or_adapter_failure_releases_capacity(self):
        for error in (subprocess.TimeoutExpired("adapter", 120), RuntimeError()):
            with (
                self.assertRaises(type(error)),
                mailbox.outlook_slot(self.root, None, timeout=0),
            ):
                raise error
            with mailbox.outlook_slot(self.root, None, timeout=0):
                pass

    def test_orphaned_helper_cannot_start_capture(self):
        with (
            patch("psutil.pid_exists", return_value=False),
            patch.object(mailbox, "run_operation") as live,
            self.assertRaisesRegex(mailbox.OutlookSearchError, "canceled"),
        ):
            mailbox._execute_request(
                {
                    "operation": "capture",
                    "workspace": [str(self.root), "test"],
                    "worker_pid": 1234,
                }
            )
        live.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Classic Outlook runs on Windows")
    def test_classic_helper_checks_cancellation_before_opening_the_profile(self):
        write_runtime_state(self.root / "runs/test.json", '{"cancel_requested":true}')
        with (
            mailbox.mailbox_operation(
                mailbox.ClassicOutlookMailbox(), self.root, "test"
            ) as live,
            self.assertRaisesRegex(mailbox.OutlookSearchError, "canceled"),
        ):
            live.find_messages(
                folder="Inbox",
                subjects=["Report"],
                exact_match=True,
                date_from=None,
                date_to=None,
            )
