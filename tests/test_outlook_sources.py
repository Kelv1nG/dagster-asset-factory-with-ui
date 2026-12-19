import asyncio
import errno
import json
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
from report_workbench.outlook_mailbox import (
    ClassicOutlookMailbox,
    MailboxMessage,
    OutlookExportError,
)
from report_workbench.outlook_publication import (
    _pin_mail_result,
    fetch_attachment,
    fetch_outlook_mail,
    fetched_attachment,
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
            folder="Inbox",
            subject=["Close {{ reporting_period.calendar_end:YYYY-MM-DD }}"],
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
    def message(value, hour, subject="Sales close"):
        return MailboxMessage(
            value, datetime(2026, 10, 31, hour, tzinfo=UTC), subject=subject
        )

    @staticmethod
    def extract(archive, name, path):
        if name == "briefing.pdf":
            path.write_bytes(b"%PDF-1.7\n%%EOF\n")
        elif name == "sales_1031.xlsx":
            write_workbook(path, int(archive.read_bytes()[8:]))
        else:
            return 0
        return 1

    def test_corrupt_archive_blocks_extraction_and_is_repaired_on_refresh(self):
        metadata = fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        archive = Path(str(metadata["email_archive_path"]))
        original = archive.read_bytes()
        archive.write_bytes(original[:8] + b"12")
        with self.assertRaisesRegex(ValueError, "corrupt"):
            fetch_attachment(self.workspace, "sales", self.sales)
        self.adapter.extract_attachment.assert_not_called()
        fetch_outlook_mail(
            replace(self.workspace, run_id="later", launch_id="second"),
            "close_mail",
            self.mail,
        )
        self.assertEqual(archive.read_bytes(), original)

    def test_receipt_failure_restores_publication_and_blocks_downstream(self):
        from report_workbench.report_library import atomic_text

        metadata = fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        path = Path(str(metadata["message_path"]))
        original = path.read_bytes()
        store = ArtifactStore(self.root)
        previous = store.entries()
        later = replace(self.workspace, run_id="later", launch_id="second")
        self.adapter.find_messages.return_value = [self.message(21, 11)]

        def fail_success(file, data):
            if json.loads(data).get("mail_outcome") == "matched":
                raise OSError("disk full")
            atomic_text(file, data)

        with (
            patch(
                "report_workbench.outlook_publication.atomic_text",
                side_effect=fail_success,
            ),
            self.assertRaises((OSError, OutlookExportError)),
        ):
            fetch_outlook_mail(later, "close_mail", self.mail)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(store.entries(), previous)
        with self.assertRaisesRegex(ValueError, "successfully"):
            fetch_attachment(later, "sales", self.sales)
        self.adapter.extract_attachment.assert_not_called()

    def test_partial_run_pins_one_revision_and_blocks_stale_attachments(self):
        fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        first = fetch_attachment(self.workspace, "sales", self.sales)
        branch = replace(self.workspace, run_id="branch", launch_id="branch")

        def read(workspace, settings=self.sales):
            return fetched_attachment(
                workspace,
                "sales",
                "sales.xlsx",
                settings=settings,
                mail_settings=self.mail,
            )

        self.assertEqual(str(read(branch)), first["attachment_path"])
        later = replace(self.workspace, run_id="later", launch_id="second")
        self.adapter.find_messages.return_value = [self.message(22, 11)]
        fetch_outlook_mail(later, "close_mail", self.mail)
        with self.assertRaisesRegex(FileNotFoundError, "Attachment"):
            read(later)
        second = fetch_attachment(later, "sales", self.sales)
        self.assertEqual(str(read(later)), second["attachment_path"])
        self.assertEqual(str(read(branch)), first["attachment_path"])
        self.assertEqual(
            str(branch.fetched_attachment_path("sales")), first["attachment_path"]
        )
        with self.assertRaisesRegex(ValueError, "settings"):
            read(later, self.sales.model_copy(update={"filename": "changed.xlsx"}))
        read(later).write_bytes(b"damaged")
        with self.assertRaises(FileNotFoundError):
            read(later)

    def test_forged_no_match_from_a_different_scope_cannot_trigger_fallback(self):
        self.adapter.find_messages.return_value = []
        fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        receipt = next(
            (self.workspace.directory / "mail-results/close_mail").glob("*.json")
        )
        record = json.loads(receipt.read_text())
        record["scope"]["location"] = "shared"
        receipt.write_text(json.dumps(record))
        with (
            patch("report_workbench.outlook_publication._fallback_file") as fallback,
            self.assertRaisesRegex(ValueError, "different"),
        ):
            fetch_attachment(self.workspace, "sales", self.sales)
        fallback.assert_not_called()

    def test_corrupt_success_cannot_be_reinterpreted_as_a_zero_match(self):
        fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        receipt = next(
            (self.workspace.directory / "mail-results/close_mail").glob("*.json")
        )
        record = json.loads(receipt.read_text())
        record["mail_outcome"] = "no_match"
        receipt.write_text(json.dumps(record))
        with (
            patch("report_workbench.outlook_publication._fallback_file") as fallback,
            self.assertRaisesRegex(ValueError, "corrupt"),
        ):
            fetch_attachment(self.workspace, "sales", self.sales)
        fallback.assert_not_called()

    def test_invalid_receipt_blocks_reuse_but_allows_reacquisition(self):
        fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        receipt = next(
            (self.workspace.directory / "mail-results/close_mail").glob("*.json")
        )
        receipt.write_text("{")
        later = replace(self.workspace, run_id="later", launch_id="second")
        with self.assertRaisesRegex(ValueError, "corrupt"):
            fetch_attachment(later, "sales", self.sales)
        fetch_outlook_mail(later, "close_mail", self.mail)
        fetch_attachment(later, "sales", self.sales)

    def test_group_commit_failure_restores_renamed_message_and_receipt(self):
        from report_workbench.report_library import atomic_text

        metadata = fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        earlier = Path(str(metadata["message_path"]))
        previous = earlier.read_bytes()
        store = ArtifactStore(self.root)
        records = store.entries()
        later = replace(self.workspace, run_id="later", launch_id="second")
        self.adapter.find_messages.return_value = [self.message(25, 11, "New title")]

        def fail_commit(file, data):
            if file.parent.name == "committed":
                self.assertEqual(store.entries(), records)
                raise OSError("disk full")
            atomic_text(file, data)

        with (
            patch(
                "report_workbench.output_artifacts.atomic_text", side_effect=fail_commit
            ),
            self.assertRaises(OSError),
        ):
            fetch_outlook_mail(later, "close_mail", self.mail)
        self.assertEqual(earlier.read_bytes(), previous)
        self.assertFalse((earlier.parent / "New title.msg").exists())
        self.assertEqual(store.entries(), records)
        with self.assertRaisesRegex(ValueError, "successfully"):
            fetch_attachment(later, "sales", self.sales)

    def test_legacy_msg_remains_downloadable(self):
        import hashlib

        path = self.workspace.sources_dir / "RE - archive.msg"
        path.write_bytes(b"original")
        store = ArtifactStore(self.root)
        assert self.workspace.output_policy is not None
        [entry] = store.publish(
            self.workspace.output_policy,
            "report",
            "2026-10",
            "local",
            "source:close_mail",
            "legacy",
            [("sources", path)],
            mail_digest=hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        self.assertEqual(store.download(entry["id"]), path)
        self.assertEqual(store.outputs("report", "2026-10")[0]["artifact_type"], "mail")

    def test_concurrent_branches_cannot_replace_pinned_mail_outcome(self):
        path = self.root / "pins" / "mail.txt"
        simultaneous = Barrier(2)

        def claim(result):
            simultaneous.wait(timeout=5)
            return _pin_mail_result(path, result)

        with ThreadPoolExecutor(2) as workers:
            first, second = workers.map(claim, ("a" * 32, "b" * 32))
        self.assertEqual(first, second)

    def test_outlook_saves_directly_in_configured_sources_before_publication(self):
        workspace = replace(
            self.workspace,
            output_policy=OutputPolicy(
                self.root / "external", "{period}/{stage}/{report}"
            ),
            report_location="shared",
            variant="North",
        )
        workspace.create()
        folder = workspace.sources_dir
        destinations = []

        def save(message, path):
            destinations.append(path)
            if path.parent != folder or path.exists():
                raise PermissionError("Only new files in Sources are allowed")
            path.write_bytes(bytes.fromhex("D0CF11E0A1B11AE1") + b"message")

        self.adapter.save_message_as_msg.side_effect = save
        for _ in range(2):
            result = fetch_outlook_mail(workspace, "close_mail", self.mail)
            published = Path(str(result["message_path"]))
            archive = Path(str(result["email_archive_path"]))
            self.assertEqual(published, folder / "Sales close.msg")
            self.assertEqual(
                archive.parent, workspace.email_archive_directory("close_mail")
            )
            self.assertEqual(archive.read_bytes(), published.read_bytes())
            self.assertEqual(list(folder.glob("*.msg")), [published])
        self.assertEqual(len(set(destinations)), 2)
        for path in destinations:
            self.assertEqual(path.suffix, ".msg")
            self.assertFalse(path.exists())

    def test_partial_save_is_removed_and_keeps_previous_source(self):
        fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        published = self.workspace.sources_dir / "Sales close.msg"
        original = published.read_bytes()

        def fail_after_write(message, path):
            path.write_bytes(b"incomplete")
            raise PermissionError("private")

        self.adapter.save_message_as_msg.side_effect = fail_after_write
        with self.assertRaisesRegex(OutlookExportError, "Access denied") as caught:
            fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        attempted = self.adapter.save_message_as_msg.call_args.args[1]
        self.assertEqual(attempted.parent, self.workspace.sources_dir)
        self.assertIn(str(attempted), str(caught.exception))
        self.assertFalse(attempted.exists())
        self.assertEqual(published.read_bytes(), original)

    def test_failed_archive_copy_removes_temporary_source(self):
        with (
            patch(
                "report_workbench.outlook_publication.shutil.copyfile",
                side_effect=PermissionError("private"),
            ),
            self.assertRaisesRegex(
                OutlookExportError, "internal .msg archive"
            ) as caught,
        ):
            fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        self.assertIn(
            str(self.workspace.email_archive_directory("close_mail")),
            str(caught.exception),
        )
        self.assertEqual(list(self.workspace.sources_dir.glob("*.msg")), [])
        self.assertEqual(ArtifactStore(self.root).outputs("report", "2026-10"), [])

    def test_newest_email_is_saved_once_and_each_attachment_is_its_own_asset(self):
        self.adapter.find_messages.return_value = [
            self.message(20, 9),
            self.message(30, 10),
        ]
        selected = OutlookMailSettings(
            folder="Inbox",
            subject=[*self.mail.subject, "Revised"],
            date_from="{{ reporting_period.calendar_start:YYYY-MM-DD }}",
            date_to="{{ (reporting_period + 1M).business_start:YYYY-MM-DD }}",
        )
        mail_result = fetch_outlook_mail(self.workspace, "close_mail", selected)
        assert isinstance(mail_result["email_archive_path"], str)
        archive = Path(mail_result["email_archive_path"])
        self.assertTrue(archive.read_bytes().endswith(b"30"))
        self.adapter.find_messages.assert_called_once_with(
            folder="Inbox",
            subjects=["Close 2026-10-31", "Revised"],
            exact_match=True,
            date_from=datetime.fromisoformat("2026-10-01T00:00:00"),
            date_to=datetime.fromisoformat("2026-11-02T23:59:59.999999"),
            sender=None,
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
            {file["asset_id"] for file in results},
            {"source:sales", "source:briefing", "source:close_mail"},
        )
        self.assertEqual({file["source_origin"] for file in results}, {"outlook"})
        file = next(file for file in results if file["name"].endswith(".pdf"))
        self.assertEqual(store.download(file["id"]).read_bytes(), b"%PDF-1.7\n%%EOF\n")
        response = workbook_response(store.download(file["id"]))
        self.assertEqual(response.media_type, "application/pdf")
        assert response.background is not None
        asyncio.run(response.background())

    def test_partial_match_publishes_actual_subject_with_open_and_download(self):
        from fastapi.testclient import TestClient

        from report_workbench.api.app import create_app
        from report_workbench.workspace import Workspace

        self.adapter.find_messages.return_value = [
            self.message(17, 10, "RE: Meeting at 3PM / 10/31")
        ]
        settings = OutlookMailSettings(
            folder="Inbox", subject=["Meeting"], exact_match=False
        )
        result = fetch_outlook_mail(self.workspace, "close_mail", settings)
        published = self.workspace.sources_dir / "RE - Meeting at 3PM - 10-31.msg"
        archive = Path(str(result["email_archive_path"]))
        self.assertEqual(published.read_bytes(), archive.read_bytes())
        self.assertNotEqual(published, archive)
        workspace = Workspace(self.root)
        self.addCleanup(workspace.close)
        origin = "http://127.0.0.1:8765"
        with (
            TestClient(create_app(workspace), base_url=origin) as client,
            patch("os.startfile", create=True) as start,
        ):
            (file,) = client.get("/api/outputs?report=report&month=2026-10").json()
            self.assertEqual(file["asset_id"], "source:close_mail")
            self.assertEqual(file["name"], published.name)
            self.assertEqual(file["path"], str(published))
            response = client.get(file["url"])
            self.assertEqual(response.content, archive.read_bytes())
            self.assertEqual(
                response.headers["Content-Type"], "application/vnd.ms-outlook"
            )
            self.assertEqual(client.post(file["open_url"]).status_code, 403)
            self.assertEqual(
                client.post(file["open_url"], headers={"Origin": origin}).status_code,
                200,
            )
            start.assert_called_once_with(str(published))
        published.unlink()
        fetch_attachment(self.workspace, "sales", self.sales)
        self.assertEqual(self.adapter.extract_attachment.call_args.args[0], archive)

    def test_reruns_replace_only_the_owned_copy_and_keep_archives(self):
        store = ArtifactStore(self.root)
        first = fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        original = Path(str(first["email_archive_path"]))
        published = self.workspace.sources_dir / "Sales close.msg"
        (file,) = store.outputs("report", "2026-10")
        self.adapter.find_messages.return_value = [self.message(18, 11)]
        next_run = replace(self.workspace, run_id="new", launch_id="second")
        fetch_outlook_mail(next_run, "close_mail", self.mail)
        self.assertTrue(published.read_bytes().endswith(b"18"))
        self.assertTrue(original.read_bytes().endswith(b"17"))
        with self.assertRaises(FileNotFoundError):
            store.download(file["id"])
        self.adapter.find_messages.return_value = [
            self.message(19, 12, "FW: Sales close")
        ]
        fetch_outlook_mail(
            replace(next_run, run_id="later", launch_id="third"),
            "close_mail",
            self.mail,
        )
        self.assertFalse(published.exists())
        (latest,) = store.outputs("report", "2026-10")
        self.assertEqual(latest["name"], "FW - Sales close.msg")
        self.assertTrue(store.download(latest["id"]).read_bytes().endswith(b"19"))
        self.assertFalse(
            store.outputs("report", "2026-10", run_id="first")[0]["available"]
        )

    def test_duplicate_subjects_leave_other_files_and_nodes_intact(self):
        existing = self.workspace.sources_dir / "Sales close.msg"
        existing.write_bytes(b"unrelated")
        fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        self.adapter.find_messages.return_value = [self.message(18, 11)]
        fetch_outlook_mail(self.workspace, "other", self.mail)
        self.assertEqual(existing.read_bytes(), b"unrelated")
        store = ArtifactStore(self.root)
        files = store.outputs("report", "2026-10")
        self.assertEqual(
            [file["name"] for file in files],
            ["Sales close (2).msg", "Sales close (3).msg"],
        )
        self.assertEqual(
            [store.download(file["id"]).read_bytes()[-2:] for file in files],
            [b"17", b"18"],
        )

    def test_subjects_are_safe_windows_basenames(self):
        for subject, expected in [
            ("Hello sending you invite", "Hello sending you invite.msg"),
            ("Sales Report 10/31/2026", "Sales Report 10-31-2026.msg"),
            ("CON", "_CON.msg"),
            ("   ", "(No subject).msg"),
            ("Re: Summary... ", "Re - Summary.msg"),
        ]:
            with self.subTest(subject=subject):
                self.adapter.find_messages.return_value = [
                    self.message(17, 10, subject)
                ]
                fetch_outlook_mail(self.workspace, "close_mail", self.mail)
                self.assertTrue((self.workspace.sources_dir / expected).is_file())
        for subject in [r'..\\..\\a<"b": c?|*/', chr(0x1F600) * 200]:
            self.adapter.find_messages.return_value = [self.message(17, 10, subject)]
            fetch_outlook_mail(self.workspace, "close_mail", self.mail)
            (file,) = ArtifactStore(self.root).outputs("report", "2026-10")
            path = Path(file["path"])
            self.assertEqual(path.parent, self.workspace.sources_dir)
            self.assertTrue(path.is_file())
            self.assertLess(len(str(path).encode("utf-16-le")) // 2, 260)

    @unittest.skipUnless(os.name == "nt", "Windows locks open files")
    def test_subject_change_cannot_publish_if_previous_message_is_locked(self):
        fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        previous = self.workspace.sources_dir / "Sales close.msg"
        self.adapter.find_messages.return_value = [self.message(18, 11, "New subject")]
        later = replace(self.workspace, run_id="native-new", launch_id="second")
        with (
            previous.open("rb"),
            self.assertRaisesRegex(OutlookExportError, "publish") as caught,
        ):
            fetch_outlook_mail(later, "close_mail", self.mail)
        self.assertIn(str(previous), str(caught.exception))
        self.assertTrue(previous.read_bytes().endswith(b"17"))
        self.assertFalse((self.workspace.sources_dir / "New subject.msg").exists())
        self.assertEqual(
            ArtifactStore(self.root).outputs("report", "2026-10", run_id="second"), []
        )

    def test_modified_source_is_preserved_on_rerun(self):
        fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        previous = self.workspace.sources_dir / "Sales close.msg"
        previous.write_bytes(b"user replacement")
        self.adapter.find_messages.return_value = [self.message(18, 11)]
        fetch_outlook_mail(
            replace(self.workspace, run_id="native-new", launch_id="second"),
            "close_mail",
            self.mail,
        )
        self.assertEqual(previous.read_bytes(), b"user replacement")
        (latest,) = ArtifactStore(self.root).outputs("report", "2026-10")
        self.assertEqual(latest["name"], "Sales close (2).msg")

    def test_failed_registration_preserves_previous_message(self):
        fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        self.adapter.find_messages.return_value = [self.message(18, 11)]
        with (
            patch.object(ArtifactStore, "publish", side_effect=OSError("disk full")),
            self.assertRaisesRegex(OutlookExportError, "register"),
        ):
            fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        published = self.workspace.sources_dir / "Sales close.msg"
        self.assertTrue(published.read_bytes().endswith(b"17"))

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
        mail = self.mail.model_copy(update={"subject": ["Close {{ run.variant }}"]})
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
                call.kwargs["subjects"]
                for call in self.adapter.find_messages.call_args_list
            ],
            [["Close A"], ["Close B"]],
        )
        store = ArtifactStore(self.root)
        alpha_files = store.outputs("report", "2026-10", variant="A")
        self.assertEqual(
            {entry["asset_id"] for entry in alpha_files},
            {"source:close_mail", "source:sales"},
        )
        first = next(
            entry for entry in alpha_files if entry["asset_id"] == "source:sales"
        )
        (second,) = store.outputs("report", "2026-10", variant="B")
        self.assertEqual((first["variant"], first["source_origin"]), ("A", "outlook"))
        self.assertEqual(
            (second["variant"], second["source_origin"]), ("B", "network_fallback")
        )
        self.assertNotEqual(first["path"], second["path"])
        self.assertEqual(
            store.outputs("report", "2026-10", run_id="alpha"), alpha_files
        )

    def test_partial_subjects_and_literal_date_in_dagster(self):
        settings = {
            "folder": "Inbox",
            "subject": ["Report {{ reporting_period.calendar_end:MMDD }}", "Revised"],
            "exact_match": False,
            "date_from": "2026-10-03",
            "date_to": "{{ reporting_period.calendar_end:YYYY-MM-DD }}",
        }
        defs = load_report(
            self.root / "multi",
            report_id="report",
            sources={"close_mail": {"outlook": settings}},
            steps={},
        )
        with patch.dict(os.environ, {"REPORT_WORKSPACE_ROOT": str(self.root / "runs")}):
            self.assertTrue(
                dg.materialize(defs.assets, partition_key="2026-10-01").success
            )
        self.adapter.find_messages.assert_called_once_with(
            folder="Inbox",
            subjects=["Report 1031", "Revised"],
            exact_match=False,
            sender=None,
            date_from=datetime.fromisoformat("2026-10-03T00:00:00"),
            date_to=datetime.fromisoformat("2026-10-31T23:59:59.999999"),
        )

    def test_legacy_subject_is_preserved_without_an_account_filter(self):
        settings = OutlookMailSettings.model_validate(
            {
                "mailbox": "old@example.com",
                "on_multiple": "error",
                "folder": "Inbox",
                "subject": "Close {{ reporting_period.calendar_end:MMDD }}",
            }
        )
        self.assertNotIn("mailbox", settings.model_dump())
        self.assertNotIn("on_multiple", settings.model_dump())
        fetch_outlook_mail(self.workspace, "close_mail", settings)
        self.adapter.find_messages.assert_called_once_with(
            folder="Inbox",
            subjects=["Close 1031"],
            date_from=None,
            date_to=None,
            sender=None,
            exact_match=True,
        )

    def test_invalid_literal_dates_are_rejected_when_loading_settings(self):
        for changes in [
            {"date_from": "2026-02-30"},
            {"date_from": "2026-12-01", "date_to": "2026-11-30"},
        ]:
            with (
                self.subTest(changes=changes),
                self.assertRaisesRegex(ValueError, "Outlook"),
            ):
                OutlookMailSettings.model_validate(
                    {**self.mail.model_dump(), **changes}
                )

    def test_bad_filters_never_trigger_search(self):
        for changes in [
            {"subject": []},
            {"subject": ["A", " "]},
            {"date_from": "2026-02-30"},
            {
                "date_from": "2026-12-01",
                "date_to": "{{ reporting_period.calendar_end:YYYY-MM-DD }}",
            },
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                settings = OutlookMailSettings.model_validate(
                    {**self.mail.model_dump(), **changes}
                )
                fetch_outlook_mail(self.workspace, "close_mail", settings)
        self.adapter.find_messages.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Uses the Windows adapter")
    def test_classic_outlook_distinguishes_search_failures_from_empty_folder(self):
        from types import SimpleNamespace

        from email_handler.exceptions import FolderNotFoundError
        from email_handler.providers import OutlookProvider
        from email_handler.providers.outlook import MessageReference

        fake = object.__new__(OutlookProvider)
        fake.namespace = SimpleNamespace(Offline=False)
        request = {
            "operation": "search",
            "folder": "Inbox",
            "subjects": ["Sales"],
            "exact_match": True,
            "date_from": "2026-10-01T00:00:00",
            "date_to": None,
            "sender": None,
        }
        received = datetime(2026, 10, 31, 10, tzinfo=UTC)
        with (
            patch("email_handler.providers.OutlookProvider", return_value=fake),
            patch.object(
                fake,
                "latest_messages",
                return_value=[
                    MessageReference("a", "b", received, subject="Re: Sales")
                ],
            ) as search,
        ):
            result = outlook_mailbox.run_operation(request)
            self.assertEqual(result[0]["entry_id"], "a")
            with patch.object(ClassicOutlookMailbox, "_invoke", return_value=result):
                (message,) = ClassicOutlookMailbox().find_messages()
                self.assertEqual(message.subject, "Re: Sales")
            self.assertEqual(
                search.call_args.kwargs["date_from"],
                datetime.fromisoformat("2026-10-01T00:00:00"),
            )
            for problem, hint in [
                (PermissionError("private"), "access denied"),
                (FolderNotFoundError("private"), "folder path"),
                (RuntimeError("private"), "reading messages"),
            ]:
                search.side_effect = problem
                with self.assertRaisesRegex(RuntimeError, hint) as caught:
                    outlook_mailbox.run_operation(request)
                self.assertNotIn("private", str(caught.exception))
            search.side_effect = None
            search.return_value = []
            self.assertEqual(outlook_mailbox.run_operation(request), [])
            fake.namespace.Offline = True
            with self.assertRaisesRegex(RuntimeError, "offline"):
                outlook_mailbox.run_operation(request)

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

    def test_export_failures_identify_destination_and_block_fallback(self):
        for problem, hint in [
            (PermissionError("private"), "access denied"),
            (OSError(errno.ENOSPC, "private"), "disk space"),
            (subprocess.TimeoutExpired("private", 120), "timed out"),
            (RuntimeError("private"), "export"),
            (None, "did not create"),
        ]:
            with self.subTest(hint=hint):
                self.adapter.save_message_as_msg.side_effect = problem
                with self.assertRaises(RuntimeError) as caught:
                    fetch_outlook_mail(self.workspace, "close_mail", self.mail)
                message = str(caught.exception)
                self.assertIn(hint, message.lower())
                self.assertIn(
                    str(self.adapter.save_message_as_msg.call_args.args[1]), message
                )
                self.assertNotIn("private", message)
                with self.assertRaisesRegex(ValueError, "successfully"):
                    fetch_attachment(self.workspace, "sales", self.sales)

    @unittest.skipUnless(os.name == "nt", "Uses the Windows adapter")
    def test_export_worker_distinguishes_reopen_and_save_errors(self):
        from types import SimpleNamespace

        from email_handler.providers import OutlookProvider

        provider = object.__new__(OutlookProvider)
        provider.namespace = Mock(Offline=False)
        item = Mock()
        provider.namespace.GetItemFromID.return_value = item
        destination = self.root / "message.msg"
        request = {
            "operation": "message",
            "entry_id": "private",
            "store_id": "private",
            "received_at": "2026-10-31T10:00:00+00:00",
            "subject": "private",
            "destination": str(destination),
        }
        from pywintypes import com_error

        denied = com_error(
            -2147352567,
            "private",
            (None, None, "private", None, None, -2147024891),
            None,
        )
        with patch("email_handler.providers.OutlookProvider", return_value=provider):
            for lookup, save, hint in [
                (RuntimeError("private"), None, "reopen"),
                (PermissionError("private"), None, "read access"),
                (None, RuntimeError("private"), "SaveAs"),
                (None, denied, "0x80070005"),
                (None, PermissionError("private"), "Access denied"),
                (None, AttributeError("private"), "SaveAs is unavailable"),
                (AttributeError("private"), None, "GetItemFromID"),
                (None, com_error(-2147024864, "private", None, None), "locked"),
            ]:
                with self.subTest(hint=hint):
                    provider.namespace.GetItemFromID.side_effect = lookup
                    item.SaveAs.side_effect = save
                    with self.assertRaises(OutlookExportError) as caught:
                        outlook_mailbox.run_operation(request)
                    error = caught.exception
                    self.assertIn(hint, str(error))
                    self.assertNotIn("private", str(error))
                    reply = subprocess.CompletedProcess(
                        [], 1, stdout=b"", stderr=error.diagnostic.encode()
                    )
                    with (
                        patch.object(subprocess, "run", return_value=reply),
                        self.assertRaises(RuntimeError) as parent,
                    ):
                        ClassicOutlookMailbox()._invoke(**request)
                    self.assertEqual(str(parent.exception), str(error))
                    if save is denied:
                        self.assertIn("access denied", str(error).lower())
                        self.assertIn(str(destination), str(error))
            provider.namespace = SimpleNamespace(Offline=True)
            with self.assertRaisesRegex(RuntimeError, "offline"):
                outlook_mailbox.run_operation(request)

    def test_export_rejects_invalid_output_and_private_worker_errors(self):
        self.adapter.save_message_as_msg.side_effect = lambda _, path: path.write_bytes(
            b"private"
        )
        with self.assertRaisesRegex(OutlookExportError, "invalid or incomplete"):
            fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        error = OutlookExportError.from_worker(
            "private traceback", self.root / "message.msg"
        )
        self.assertNotIn("private", str(error))
        self.assertIn("worker", str(error))

    def test_failed_publication_identifies_sources_and_keeps_archive(self):
        with (
            patch(
                "pathlib.Path.rename" if os.name == "nt" else "os.link",
                side_effect=PermissionError("private"),
            ),
            self.assertRaisesRegex(OutlookExportError, "publish") as caught,
        ):
            fetch_outlook_mail(self.workspace, "close_mail", self.mail)
        self.assertIn(str(self.workspace.sources_dir), str(caught.exception))
        self.assertIn("Access denied", str(caught.exception))
        self.assertNotIn("private", str(caught.exception))
        self.assertTrue(
            list(self.workspace.email_archive_directory("close_mail").glob("*.msg"))
        )
        self.assertEqual(ArtifactStore(self.root).outputs("report", "2026-10"), [])

    def test_run_log_names_the_msg_save_path_without_provider_payload(self):
        defs = load_report(
            self.root / "mail-only",
            report_id="report",
            sources={"close_mail": {"outlook": self.mail.model_dump()}},
            steps={},
        )
        self.adapter.save_message_as_msg.side_effect = PermissionError("private token")
        with (
            patch.dict(os.environ, {"REPORT_WORKSPACE_ROOT": str(self.root / "runs")}),
            dg.DagsterInstance.ephemeral() as instance,
        ):
            result = dg.materialize(
                defs.assets,
                instance=instance,
                partition_key="2026-10-01",
                raise_on_error=False,
            )
            self.assertFalse(result.success)
            messages = "\n".join(
                event.message for event in instance.all_logs(result.run_id)
            )
            self.assertIn("close_mail: ", messages)
            self.assertIn("access denied", messages.lower())
            self.assertIn(
                str(self.adapter.save_message_as_msg.call_args.args[1]), messages
            )
            self.assertNotIn("private token", messages)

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
        with self.assertRaisesRegex(ValueError, "successfully"):
            later.fetched_attachment_path("sales")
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
        revised = self.mail.model_copy(update={"subject": ["Different report"]})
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

    def test_newest_rejects_a_tie(self):
        self.adapter.find_messages.return_value = [
            self.message(9, 10),
            self.message(10, 10),
        ]
        with self.assertRaisesRegex(ValueError, "most recent Outlook"):
            fetch_outlook_mail(self.workspace, "close_mail", self.mail)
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
