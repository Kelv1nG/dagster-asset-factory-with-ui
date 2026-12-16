import asyncio
import os
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock, patch

import dagster as dg
import duckdb
from openpyxl import Workbook

from report_workbench import outlook_mailbox
from report_workbench.outlook_mailbox import ClassicOutlookMailbox, MailboxMessage
from report_workbench.outlook_publication import (
    _pin_mail_result,
    fetch_attachment,
    fetch_outlook_mail,
)
from report_workbench.output_artifacts import ArtifactStore
from report_workbench.output_downloads import workbook_response
from report_workbench.output_layout import OutputPolicy
from report_workbench.report_sources import AttachmentSettings, OutlookMailSettings
from report_workbench.report_workspace import ReportWorkspace
from tests.test_report_component import load_report


def write_workbook(path, value):
    book = Workbook()
    book.active.title = "Data"
    book.active.append(["quantity"])
    book.active.append([value])
    book.save(path)
    book.close()


class OutlookSourceTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.workspace = ReportWorkspace(
            self.root / "work",
            "report",
            datetime(2026, 10, 1, tzinfo=UTC),
            datetime(2026, 11, 1, tzinfo=UTC),
            output_policy=OutputPolicy(self.root / "output"),
            sandbox_path=self.root,
            run_id="native-old",
            launch_id="first",
        )
        self.workspace.create()
        self.mail = OutlookMailSettings(
            mailbox="reports@example.com",
            folder="Inbox",
            subject="Close {{ reporting_period.calendar_end:YYYY-MM-DD }}",
        )
        self.sales = AttachmentSettings(
            mail="close_mail",
            filename="sales_{{ reporting_period.calendar_end:MMDD }}.xlsx",
            output_filename="sales.xlsx",
            fallback_path=r"\\server\share\sales.xlsx",
        )
        self.briefing = AttachmentSettings(
            mail="close_mail",
            filename="briefing.pdf",
            output_filename="briefing.pdf",
        )
        self.adapter = Mock()
        self.adapter.find_messages.return_value = [self.message(17, 10)]
        self.adapter.save_message_as_msg.side_effect = lambda message, path: (
            path.write_bytes(
                bytes.fromhex("D0CF11E0A1B11AE1") + str(message.handle).encode()
            )
        )
        self.adapter.extract_attachment.side_effect = self.extract
        provider = patch(
            "report_workbench.outlook_publication.load_outlook_adapter",
            return_value=self.adapter,
        )
        provider.start()
        self.addCleanup(provider.stop)

    @staticmethod
    def message(value, hour):
        return MailboxMessage(value, datetime(2026, 10, 31, hour, tzinfo=UTC))

    @staticmethod
    def extract(archive, name, path):
        if name == "briefing.pdf":
            path.write_bytes(b"%PDF-1.7\n%%EOF\n")
        elif name == "sales_1031.xlsx":
            write_workbook(path, int(archive.read_bytes()[8:]))
        else:
            return 0
        return 1

    def test_concurrent_branches_cannot_replace_pinned_mail_outcome(self):
        path = self.root / "pins" / "mail.txt"
        simultaneous = Barrier(2)

        def claim(result):
            simultaneous.wait(timeout=5)
            return _pin_mail_result(path, result)

        with ThreadPoolExecutor(2) as workers:
            first, second = workers.map(claim, ("a" * 32, "b" * 32))
        self.assertEqual(first, second)

    def test_newest_email_is_saved_once_and_each_attachment_is_its_own_asset(self):
        self.adapter.find_messages.return_value = [
            self.message(20, 9),
            self.message(30, 10),
        ]
        selected = self.mail.model_copy(update={"on_multiple": "most_recent"})
        mail_result = fetch_outlook_mail(self.workspace, "close_mail", selected)
        assert isinstance(mail_result["email_archive_path"], str)
        archive = Path(mail_result["email_archive_path"])
        self.assertTrue(archive.read_bytes().endswith(b"30"))
        self.adapter.find_messages.assert_called_once_with(
            mailbox="reports@example.com",
            folder="Inbox",
            subject="Close 2026-10-31",
            sender=None,
            max_matches=None,
        )
        fetch_attachment(self.workspace, "sales", self.sales)
        fetch_attachment(self.workspace, "briefing", self.briefing)
        self.adapter.save_message_as_msg.assert_called_once()
        self.assertEqual(
            self.adapter.extract_attachment.call_args_list[0].args[0], archive
        )
        store = ArtifactStore(self.root)
        results = store.outputs("report", "2026-10", run_id="first")
        self.assertEqual(
            {file["asset_id"] for file in results}, {"source:sales", "source:briefing"}
        )
        self.assertEqual({file["source_origin"] for file in results}, {"outlook"})
        file = next(file for file in results if file["name"].endswith(".pdf"))
        self.assertEqual(store.download(file["id"]).read_bytes(), b"%PDF-1.7\n%%EOF\n")
        response = workbook_response(store.download(file["id"]))
        self.assertEqual(response.media_type, "application/pdf")
        assert response.background is not None
        asyncio.run(response.background())

    def test_no_match_allows_independent_fallback_and_history_keeps_origin(self):
        fallback = self.root / "fallback.xlsx"
        write_workbook(fallback, 1)
        self.adapter.find_messages.return_value = []
        self.assertEqual(
            fetch_outlook_mail(self.workspace, "close_mail", self.mail)["mail_outcome"],
            "no_match",
        )
        with patch(
            "report_workbench.outlook_publication._fallback_file", return_value=fallback
        ):
            sales = fetch_attachment(self.workspace, "sales", self.sales)
        self.assertEqual(sales["source_origin"], "network_fallback")
        with self.assertRaisesRegex(FileNotFoundError, "fallback is disabled") as miss:
            fetch_attachment(self.workspace, "briefing", self.briefing)
        self.assertIn("search completed", str(miss.exception))
        self.assertIn("subject", str(miss.exception))
        self.adapter.find_messages.return_value = [self.message(17, 10)]
        later = replace(self.workspace, run_id="native-new", launch_id="second")
        fetch_outlook_mail(later, "close_mail", self.mail)
        fetch_attachment(later, "sales", self.sales)
        store = ArtifactStore(self.root)
        self.assertEqual(
            store.outputs("report", "2026-10")[0]["source_origin"], "outlook"
        )
        self.assertEqual(
            store.outputs("report", "2026-10", run_id="first")[0]["source_origin"],
            "network_fallback",
        )

    def test_variant_mail_archive_and_fallback_do_not_cross_variants(self):
        alpha = replace(
            self.workspace, variant="A", run_id="native-a", launch_id="alpha"
        )
        beta = replace(self.workspace, variant="B", run_id="native-b", launch_id="beta")
        mail = self.mail.model_copy(update={"subject": "Close {{ run.variant }}"})
        settings = self.sales.model_copy(
            update={
                "fallback_path": r"\\server\share\{{ run.variant }}\sales.xlsx",
            }
        )
        result = fetch_outlook_mail(alpha, "close_mail", mail)
        archive = Path(str(result["email_archive_path"]))
        self.assertTrue(archive.is_relative_to(alpha.directory))
        fetch_attachment(alpha, "sales", settings)
        with self.assertRaisesRegex(FileNotFoundError, "Outlook Mail"):
            fetch_attachment(beta, "sales", settings)

        self.adapter.find_messages.return_value = []
        fetch_outlook_mail(beta, "close_mail", mail)
        fallback = self.root / "fallback.xlsx"
        write_workbook(fallback, 2)
        with patch(
            "report_workbench.outlook_publication._fallback_file", return_value=fallback
        ) as resolve:
            fetch_attachment(beta, "sales", settings)
        self.assertEqual(resolve.call_args.args[0], r"\\server\share\B\sales.xlsx")
        self.assertEqual(
            [
                call.kwargs["subject"]
                for call in self.adapter.find_messages.call_args_list
            ],
            ["Close A", "Close B"],
        )
        store = ArtifactStore(self.root)
        (first,) = store.outputs("report", "2026-10", variant="A")
        (second,) = store.outputs("report", "2026-10", variant="B")
        self.assertEqual((first["variant"], first["source_origin"]), ("A", "outlook"))
        self.assertEqual(
            (second["variant"], second["source_origin"]), ("B", "network_fallback")
        )
        self.assertNotEqual(first["path"], second["path"])
        self.assertEqual(store.outputs("report", "2026-10", run_id="alpha"), [first])

    @unittest.skipUnless(os.name == "nt", "Uses Windows PowerShell")
    def test_classic_outlook_distinguishes_search_failures_from_empty_folder(self):
        # Run the real search script with a local stand-in for Outlook's COM session.
        session = r"""
$store = [pscustomobject]@{}
$store | Add-Member ScriptMethod GetDefaultFolder {
    if ($request.folder -eq 'Inbox\Denied') {
        throw [UnauthorizedAccessException]::new('private provider token')
    }
    return [pscustomobject]@{ Items = @() }
}
$account = [pscustomobject]@{ SmtpAddress = 'reports@example.com'; DeliveryStore = $store }
$app = [pscustomobject]@{}
$app | Add-Member ScriptMethod GetNamespace {
    return [pscustomobject]@{ Offline = ($request.mailbox -eq 'offline'); Accounts = @($account) }
}
"""
        script = outlook_mailbox._OUTLOOK.replace(
            "$app = New-Object -ComObject Outlook.Application", session
        )
        self.assertNotIn("Outlook.Application", script)
        self.adapter.find_messages.side_effect = ClassicOutlookMailbox().find_messages
        with patch.object(outlook_mailbox, "_OUTLOOK", script):
            for changes, hint in [
                ({"mailbox": "offline"}, "offline"),
                ({"mailbox": "unknown"}, "mailbox address"),
                ({"folder": "Inbox/ORT"}, "Inbox\\"),
                ({"folder": r"Inbox\Missing"}, "folder path"),
                ({"folder": r"Inbox\Denied"}, "access denied"),
            ]:
                with self.subTest(changes=changes):
                    with self.assertRaises(RuntimeError) as failure:
                        fetch_outlook_mail(
                            self.workspace,
                            "close_mail",
                            self.mail.model_copy(update=changes),
                        )
                    message = str(failure.exception)
                    self.assertIn(hint.lower(), message.lower())
                    self.assertNotIn("private provider token", message)
                    self.assertIsNone(failure.exception.__context__)
                    with self.assertRaisesRegex(ValueError, "successfully"):
                        fetch_attachment(self.workspace, "sales", self.sales)
            result = fetch_outlook_mail(self.workspace, "close_mail", self.mail)
            self.assertEqual(result["mail_outcome"], "no_match")

    @unittest.skipUnless(os.name == "nt", "Uses the Windows adapter")
    def test_search_timeout_has_a_separate_diagnostic(self):
        self.adapter.find_messages.side_effect = ClassicOutlookMailbox().find_messages
        with (
            patch.object(
                subprocess, "run", side_effect=subprocess.TimeoutExpired("private", 120)
            ),
            self.assertRaisesRegex(RuntimeError, "timed out") as failure,
        ):
            fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        self.assertIsNone(failure.exception.__context__)

    def test_provider_failure_is_not_a_fallback_and_preserves_published_attachment(
        self,
    ):
        fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        attachment = fetch_attachment(self.workspace, "sales", self.sales)
        assert isinstance(attachment["attachment_path"], str)
        old_file = Path(attachment["attachment_path"])
        old_bytes = old_file.read_bytes()
        later = replace(self.workspace, run_id="native-new", launch_id="second")
        self.adapter.find_messages.side_effect = RuntimeError("private provider token")
        with self.assertRaisesRegex(RuntimeError, "Outlook search failed") as error:
            fetch_outlook_mail(later, "close_mail", self.mail)
        self.assertIsNone(error.exception.__context__)
        with (
            patch("report_workbench.outlook_publication._fallback_file") as fallback,
            self.assertRaisesRegex(ValueError, "successfully"),
        ):
            fetch_attachment(later, "sales", self.sales)
        fallback.assert_not_called()
        self.assertEqual(old_file.read_bytes(), old_bytes)

    def test_missing_attachment_does_not_use_fallback(self):
        fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        missing = self.sales.model_copy(update={"filename": "missing.xlsx"})
        with (
            patch("report_workbench.outlook_publication._fallback_file") as fallback,
            self.assertRaisesRegex(ValueError, "Outlook found 0"),
        ):
            fetch_attachment(self.workspace, "sales", missing)
        fallback.assert_not_called()

    def test_attachment_requires_a_refresh_after_mail_search_changes(self):
        fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        revised = self.mail.model_copy(update={"subject": "Different report"})
        with self.assertRaisesRegex(ValueError, "after changing its search settings"):
            fetch_attachment(self.workspace, "sales", self.sales, revised)
        self.adapter.extract_attachment.assert_not_called()

    def test_dagster_publishes_fallback_even_when_sibling_has_no_fallback(self):
        defs = load_report(
            self.root / "source-only",
            report_id="report",
            sources={
                "close_mail": {"outlook": self.mail.model_dump()},
                "sales": {"attachment": self.sales.model_dump()},
                "briefing": {"attachment": self.briefing.model_dump()},
            },
            steps={},
        )
        fallback = self.root / "fallback.xlsx"
        write_workbook(fallback, 1)
        self.adapter.find_messages.return_value = []
        with (
            patch.dict(
                os.environ, {"REPORT_WORKSPACE_ROOT": str(self.root / "dagster")}
            ),
            patch(
                "report_workbench.outlook_publication._fallback_file",
                return_value=fallback,
            ),
            dg.DagsterInstance.ephemeral() as instance,
        ):
            result = dg.materialize(
                defs.assets,
                instance=instance,
                partition_key="2026-10-01",
                raise_on_error=False,
            )
            self.assertTrue(
                any(
                    "fallback is disabled" in event.message
                    for event in instance.all_logs(result.run_id)
                )
            )
        self.assertFalse(result.success)
        self.assertTrue(result.is_node_success("report__sources__close_mail"))
        self.assertTrue(result.is_node_success("report__sources__sales"))
        self.assertTrue(result.is_node_failed("report__sources__briefing"))

    def test_run_log_distinguishes_access_failure_from_completed_search(self):
        defs = load_report(
            self.root / "mail-only",
            report_id="report",
            sources={"close_mail": {"outlook": self.mail.model_dump()}},
            steps={},
        )
        self.adapter.find_messages.side_effect = [PermissionError("private token"), []]
        with (
            patch.dict(os.environ, {"REPORT_WORKSPACE_ROOT": str(self.root / "runs")}),
            dg.DagsterInstance.ephemeral() as instance,
        ):
            for success, expected in [
                (False, "access denied"),
                (True, "search completed"),
            ]:
                with self.subTest(success=success):
                    result = dg.materialize(
                        defs.assets,
                        instance=instance,
                        partition_key="2026-10-01",
                        raise_on_error=False,
                    )
                    self.assertEqual(result.success, success)
                    messages = "\n".join(
                        event.message for event in instance.all_logs(result.run_id)
                    )
                    self.assertIn(expected, messages)
                    self.assertNotIn("private token", messages)

    def test_bad_attachment_refresh_preserves_last_published_file(self):
        fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        attachment = fetch_attachment(self.workspace, "briefing", self.briefing)
        assert isinstance(attachment["attachment_path"], str)
        previous = Path(attachment["attachment_path"])
        retry = replace(self.workspace, run_id="retry-native", launch_id="retry")

        def corrupt(_archive, _name, destination):
            destination.write_bytes(b"Truncated download")
            return 1

        self.adapter.extract_attachment.side_effect = corrupt
        with self.assertRaisesRegex(ValueError, "readable .pdf"):
            fetch_attachment(retry, "briefing", self.briefing)
        store = ArtifactStore(self.root)
        self.assertEqual(store.outputs("report", "2026-10", run_id="retry"), [])
        self.assertEqual(
            store.attachment("report", "2026-10", "local", "briefing"), previous
        )

    def test_default_rejects_multiple_and_most_recent_rejects_a_tie(self):
        self.adapter.find_messages.return_value = [
            self.message(9, 10),
            self.message(10, 10),
        ]
        for policy, error in [
            ("error", "Multiple Outlook"),
            ("most_recent", "most recent Outlook"),
        ]:
            with self.assertRaisesRegex(ValueError, error):
                fetch_outlook_mail(
                    self.workspace,
                    "close_mail",
                    self.mail.model_copy(update={"on_multiple": policy}),
                )
        self.adapter.save_message_as_msg.assert_not_called()

    def test_real_dagster_graph_allows_an_independent_attachment_and_import(self):
        defs = load_report(
            self.root / "report",
            report_id="report",
            sources={
                "close_mail": {"outlook": self.mail.model_dump()},
                "sales": {"attachment": self.sales.model_dump()},
                "briefing": {"attachment": self.briefing.model_dump()},
            },
            steps={
                "raw": {
                    "type": "excel_table",
                    "source": "sales",
                    "sheet": "Data",
                    "columns": ["quantity"],
                    "target_table": "inputs.sales",
                }
            },
        )
        with patch.dict(
            os.environ, {"REPORT_WORKSPACE_ROOT": str(self.root / "dagster")}
        ):
            self.assertTrue(
                dg.materialize(
                    defs.assets,
                    selection=[dg.AssetKey(["report", "sources", "close_mail"])],
                    partition_key="2026-10-01",
                ).success
            )
            self.assertTrue(
                dg.materialize(
                    defs.assets,
                    selection=[
                        dg.AssetKey(["report", "sources", "sales"]),
                        dg.AssetKey(["report", "raw"]),
                    ],
                    partition_key="2026-10-01",
                ).success
            )
        self.adapter.find_messages.assert_called_once()
        self.adapter.extract_attachment.assert_called_once()
        with duckdb.connect(
            str(self.root / "dagster/report/2026-10/data.duckdb"), read_only=True
        ) as db:
            self.assertEqual(
                db.execute("select quantity from inputs.sales").fetchone(), (17,)
            )
