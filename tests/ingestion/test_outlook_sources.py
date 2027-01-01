import asyncio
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

from report_workbench.execution.context import ReportWorkspace
from report_workbench.execution.issues import describe_failure
from report_workbench.ingestion.outlook import mailbox as outlook_mailbox
from report_workbench.ingestion.outlook.mailbox import (
    ClassicOutlookMailbox,
    MailboxMessage,
    NoMatchingOutlookEmail,
)
from report_workbench.ingestion.outlook.publication import (
    _pin_mail_result,
    fetch_attachment,
    fetch_outlook_mail,
    fetched_attachment,
)
from report_workbench.ingestion.sources import (
    AttachmentSettings,
    OutlookMailSettings,
    configured_source_filenames,
)
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.downloads import workbook_response
from report_workbench.outputs.layout import OutputPolicy
from tests.support.definitions import load_report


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
        self.adapter.capture_message.side_effect = self.capture
        self.names = ["sales_1031.xlsx", "briefing.pdf", "extra.pdf"]
        self.body = b"<html><table><tr><td>Sales</td></tr></table></html>"
        provider = patch(
            "report_workbench.ingestion.outlook.capture.load_outlook_adapter",
            return_value=self.adapter,
        )
        provider.start()
        self.addCleanup(provider.stop)

    @staticmethod
    def message(value, hour, subject="Sales close"):
        return MailboxMessage(
            value, datetime(2026, 10, 31, hour, tzinfo=UTC), subject=subject
        )

    def capture(self, message, directory, requested):
        if self.body:
            (directory / "body.html").write_bytes(self.body)
        for i, name in enumerate(self.names):
            if name not in requested or self.names.count(name) != 1:
                continue
            target = directory / f"attachment-{i}"
            if name.endswith(".pdf"):
                target.write_bytes(b"%PDF-1.7\n%%EOF\n")
            else:
                write_workbook(target, message.handle)
        return {
            "metadata": {
                "subject": message.subject,
                "sender": {"name": "Sales", "email": "sales@example.com"},
                "to": [],
                "sent_at": "2026-10-31T08:00:00+00:00",
                "attachments": self.names,
            },
            "errors": [],
        }

    def acquire(self, workspace=None, **kwargs):
        return fetch_outlook_mail(
            workspace or self.workspace,
            "close_mail",
            self.mail,
            attachments=[self.sales, self.briefing],
            **kwargs,
        )

    def test_cancel_after_search_never_starts_capture_for_shared_or_variant_mail(self):
        journal = self.root / "runs/first.json"
        journal.parent.mkdir()
        for shared in (True, False):
            with self.subTest(shared=shared):
                workspace = replace(
                    self.workspace, shared=shared, variant=None if shared else "A"
                )
                workspace.create()
                journal.write_text('{"max_concurrent_outlook": 1}')

                def cancel(**filters):
                    journal.write_text('{"cancel_requested": true}')
                    return [self.message(17, 10)]

                self.adapter.find_messages.side_effect = cancel
                with self.assertRaisesRegex(RuntimeError, "canceled"):
                    self.acquire(workspace)
                self.adapter.capture_message.assert_not_called()

    def test_cached_match_does_not_request_an_outlook_slot(self):
        self.acquire()
        with patch.object(outlook_mailbox, "outlook_slot", side_effect=AssertionError):
            result = self.acquire(
                replace(self.workspace, run_id="new", launch_id="next")
            )
        self.assertTrue(result["cached"])
        self.adapter.find_messages.assert_called_once()

    def test_preview_uses_saved_html_and_identifies_repeated_matches(self):
        from fastapi.testclient import TestClient

        from report_workbench.api.app import create_app

        self.workspace = replace(self.workspace, root=self.root / "workspaces")
        self.body = b"""<table><tr><td>Banner</td></tr></table>
            <table><tr><th>Region</th><th>Sales</th></tr>
            <tr><td><script>bad()</script>East</td><td>42</td></tr></table>
            <table><tr><th>REGION</th><th>Sales</th></tr>
            <tr><td>West</td><td>1</td></tr></table>"""
        self.acquire()
        client = TestClient(create_app(Mock(root=self.root)))
        request = {"report_id": "report", "month": "2026-10", "source": "close_mail"}
        response = client.post("/api/email-tables", json=request)
        self.assertEqual(response.status_code, 200, response.text)
        tables = response.json()
        self.assertEqual(tables[1]["sample"], [["East", "42"]])
        self.assertEqual(tables[1]["row_count"], 1)
        self.assertEqual(tables[2]["headers"], ["REGION", "Sales"])
        self.assertEqual(tables[2]["occurrence"], 2)
        ranged = client.post(
            "/api/email-tables", json={**request, "header_row": 1, "header_row_end": 2}
        )
        self.assertEqual(ranged.json()[0]["headers"], ["Region_East", "Sales_42"])
        self.assertEqual(
            client.post(
                "/api/email-tables",
                json={**request, "header_row": 2, "header_row_end": 1},
            ).status_code,
            422,
        )
        self.assertNotIn("bad()", response.text)
        self.assertFalse(self.workspace.database_path.exists())
        self.assertEqual(
            client.post(
                "/api/email-tables", json={**request, "variant": "UK"}
            ).status_code,
            400,
        )
        self.adapter.find_messages.assert_called_once()

    def test_table_import_pins_html_and_preserves_output_on_failure(self):
        from report_workbench.components.email_table import EmailTableStep
        from report_workbench.domain.artifacts import Artifact
        from report_workbench.ingestion.outlook.publication import saved_mail_body

        self.body = b"""<table><tr><td colspan="2">Heading</td></tr>
            <tr><td>Region</td><td>Sales  1031</td></tr>
            <tr><td>East</td><td>42</td></tr></table>"""
        self.acquire()
        later = replace(self.workspace, run_id="new", launch_id="second")
        self.body = self.body.replace(b"42", b"oops")
        self.acquire(later, refresh=True)

        def run(workspace):
            body = saved_mail_body(workspace, "close_mail", self.mail)
            step = EmailTableStep(
                depends_on=["source:close_mail"],
                header_row=1,
                header_row_end=2,
                required_headers=[
                    "Heading_region",
                    "Heading_Sales {{ reporting_period.calendar_end:MMDD }}",
                ],
                mappings=[
                    {
                        "source": "Heading_sales 1031",
                        "output": "amount",
                        "data_type": "INTEGER",
                    }
                ],
                target_table="inputs.sales",
            )
            return step.run(
                replace(
                    workspace, inputs={"source:close_mail": Artifact("mail", body)}
                ),
                "sales",
            )

        result = run(self.workspace)
        preview = Path(result["preview_path"])
        original = preview.read_bytes()
        with self.assertRaisesRegex(ValueError, "INTEGER"):
            run(later)
        self.assertEqual(preview.read_bytes(), original)
        with duckdb.connect(str(self.workspace.database_path)) as db:
            self.assertEqual(
                db.execute("select * from inputs.sales").fetchall(), [(42,)]
            )
            self.assertEqual(db.description[0][0], "amount")
        self.body = None
        empty = replace(later, run_id="empty", launch_id="empty")
        self.acquire(empty, refresh=True)
        with self.assertRaisesRegex(ValueError, "HTML"):
            run(empty)

    def test_email_headers_from_preview_are_never_interpreted_as_dagster_templates(
        self,
    ):
        from report_workbench.components.email_table import EmailTableStep
        from report_workbench.components.report import _resolve_steps

        header = "Value {{ 2 + 3 }}"
        step = _resolve_steps(
            dg.ResolutionContext.default(),
            {
                "sales": {
                    "type": "email_table",
                    "depends_on": ["source:mail"],
                    "target_table": "inputs.sales",
                    "required_headers": [header],
                    "mappings": [{"source": header}],
                }
            },
        )["sales"]
        assert isinstance(step, EmailTableStep) and step.mappings
        self.assertEqual(step.required_headers, [header])
        self.assertEqual(step.mappings[0].source, header)

    def test_matched_publishes_only_metadata_and_html_and_reuses_requested_files(self):
        self.adapter.find_messages.return_value = [
            self.message(11, 9),
            self.message(18, 11, "RE: Sales"),
        ]
        result = self.acquire()
        metadata = Path(result["metadata_path"])
        self.assertEqual(metadata.name, "RE - Sales.json")
        self.assertEqual(
            set(json.loads(metadata.read_text())),
            {"subject", "sender", "to", "sent_at", "attachments"},
        )
        self.assertEqual(Path(result["body_path"]).read_bytes(), self.body)
        self.assertFalse(list(self.workspace.sources_dir.glob("*.msg")))
        store = ArtifactStore(self.root)
        files = store.outputs("report", "2026-10")
        self.assertEqual({f["artifact_type"] for f in files}, {"mail", "html"})
        self.assertEqual({f["mail_revision"] for f in files}, {result["mail_revision"]})
        for file in files:
            response = workbook_response(store.download(file["id"]))
            self.assertIn(response.media_type, ("application/json", "text/html"))
            assert response.background is not None
            asyncio.run(response.background())
        later = replace(self.workspace, run_id="later", launch_id="second")
        self.adapter.find_messages.side_effect = RuntimeError("offline")
        self.assertTrue(self.acquire(later)["cached"])
        attachment = fetch_attachment(later, "sales", self.sales, self.mail)
        self.assertTrue(attachment["cached"])
        self.assertEqual(attachment["mail_revision"], result["mail_revision"])
        self.adapter.find_messages.assert_called_once()
        self.adapter.capture_message.assert_called_once()
        self.assertEqual(
            set(self.adapter.capture_message.call_args.args[2]),
            {"sales_1031.xlsx", "briefing.pdf"},
        )
        self.adapter.save_message_as_msg.assert_not_called()

    def test_saved_attachment_names_match_publication_and_output_checks(self):
        workspace = replace(self.workspace, variant="UK")
        self.names = ["UK - Sales.xlsx", "Sales.xlsx"]
        cases = [
            ("{{ run.variant }} - Sales.xlsx", "", "UK - Sales.xlsx"),
            ("{{ run.variant }} - Sales.xlsx", "   ", "UK - Sales.xlsx"),
            ("{{ run.variant }} - Sales.xlsx", None, "UK - Sales.xlsx"),
            ("Sales.xlsx", "Report.xlsx", "Report.xlsx"),
            ("Sales.xlsx", "{{ run.variant }} - Sales.xlsx", "UK - Sales.xlsx"),
            (
                "Sales.xlsx",
                'Sales_{{ run.previous_quarter.key }}_{{ run.period.calendar_end | date("MMM D, YYYY") }}.xlsx',
                "Sales_2026-Q3_Oct 31, 2026.xlsx",
            ),
            (
                "Sales.xlsx",
                "Sales_{{ (reporting_period - 1M).calendar_end:YYYY-MM-DD }}.xlsx",
                "Sales_2026-09-30.xlsx",
            ),
        ]
        for index, (filename, saved, expected) in enumerate(cases):
            with self.subTest(saved=saved):
                config = {"mail": "close_mail", "filename": filename}
                if saved is not None:
                    config["output_filename"] = saved
                settings = AttachmentSettings.model_validate(config)
                name = f"sales_{index}"
                run = replace(workspace, run_id=name, launch_id=name)
                fetch_outlook_mail(run, "close_mail", self.mail, attachments=[settings])
                result = fetch_attachment(run, name, settings)
                path = Path(str(result["attachment_path"]))
                self.assertEqual(path.name, expected)
                self.assertEqual(run.fetched_attachment_path(name, expected), path)
                self.assertEqual(
                    configured_source_filenames(
                        name, {"attachment": config}, run.period, variant="UK"
                    ),
                    (expected,),
                )

    def test_attachment_publication_and_download_at_windows_path_limit(self):
        self.acquire()
        directory = self.workspace.sources_dir
        legacy = directory / "_attachments" / "sales" / ("0" * 32) / "sales.xlsx"
        padding = 259 - len(str(legacy).encode("utf-16-le")) // 2
        for extra in (0, 1):
            with self.subTest(extra=extra):
                saved = "s" * (padding + extra) + "sales.xlsx"
                settings = self.sales.model_copy(update={"output_filename": saved})
                result = fetch_attachment(self.workspace, "sales", settings)
                path = Path(str(result["attachment_path"]))
                self.assertEqual(path.name, saved)
                self.assertLess(len(str(path).encode("utf-16-le")) // 2, 260)
                if extra:
                    self.assertEqual(path.parent.parent, directory)
                else:
                    self.assertEqual(
                        path.parent.parent, directory / "_attachments/sales"
                    )
                self.assertEqual(
                    self.workspace.fetched_attachment_path("sales", saved), path
                )
                self.assertTrue(path.is_file())
        self.assertFalse(list(directory.glob(".*.xlsx")))

    def test_output_checks_preserve_scoped_outlook_attachment_names(self):
        config = {
            "attachment": {
                "mail": "close_mail",
                "filename": "{{ region }} Sales.xlsx",
                "output_filename": "Sales_{{ reporting_period.calendar_end:MMDD }}.xlsx",
            }
        }
        self.assertEqual(
            configured_source_filenames("sales", config, self.workspace.period),
            ("Sales_1031.xlsx",),
        )

    def test_saved_attachment_name_is_validated_after_resolution(self):
        self.acquire()
        for saved, error in [
            (
                "Sales_{{ reporting_period.calendar_end:YYYY/MM/DD }}.xlsx",
                "Invalid Windows",
            ),
            ("Sales_{{ reporting_period.calendar_end:MM }}.pdf", "same extension"),
            ("Sales_{{ run.variant }}.xlsx", "requires a selected variant"),
        ]:
            with self.subTest(saved=saved):
                settings = AttachmentSettings(
                    mail="close_mail",
                    filename=self.sales.filename,
                    output_filename=saved,
                )
                with self.assertRaisesRegex(ValueError, error):
                    fetch_attachment(self.workspace, "sales", settings)

    def test_corrupt_revision_requires_refresh(self):
        initial = self.acquire()
        archive = (
            self.workspace.email_archive_directory("close_mail")
            / initial["mail_revision"]
        )
        self.assertFalse((archive / "attachment-2").exists())
        (archive / "attachment-0").write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "corrupt"):
            fetch_attachment(self.workspace, "sales", self.sales)
        fetch_attachment(self.workspace, "briefing", self.briefing)
        later = replace(self.workspace, run_id="later", launch_id="later")
        with self.assertRaisesRegex(ValueError, "corrupt"):
            self.acquire(later)
        result = self.acquire(later, refresh=True)
        self.assertFalse(result["cached"])
        self.assertNotEqual(result["mail_revision"], initial["mail_revision"])
        (
            self.workspace.email_archive_directory("close_mail")
            / result["mail_revision"]
            / "body.html"
        ).unlink()
        with self.assertRaisesRegex(ValueError, "corrupt"):
            fetch_attachment(later, "sales", self.sales)

    def test_manual_msg_is_scoped_and_changed_bytes_invalidate_reuse(self):
        config = {
            **self.mail.model_dump(),
            "manual_overrides": [{"period": "2026-10", "filename": "archive.msg"}],
        }
        settings = OutlookMailSettings.model_validate(config)
        manual = self.workspace.sources_dir / "archive.msg"
        manual.write_bytes(b"original")

        def capture(path, directory, requested):
            self.assertEqual(path, manual)
            return self.capture(self.message(23, 12), directory, requested)

        with (
            patch("email_handler.capture.capture_msg", side_effect=capture) as read,
            patch.object(outlook_mailbox, "outlook_slot", side_effect=AssertionError),
        ):
            first = fetch_outlook_mail(
                self.workspace, "close_mail", settings, attachments=[self.sales]
            )
            self.assertEqual(first["source_origin"], "manual_msg")
            self.assertEqual(
                fetch_attachment(self.workspace, "sales", self.sales, settings)[
                    "source_origin"
                ],
                "manual_msg",
            )
            manual.write_bytes(b"changed")
            later = replace(self.workspace, run_id="later", launch_id="later")
            second = fetch_outlook_mail(
                later, "close_mail", settings, attachments=[self.sales]
            )
            self.assertNotEqual(first["mail_revision"], second["mail_revision"])
            self.assertEqual(read.call_count, 2)
        self.adapter.find_messages.assert_not_called()
        other = replace(self.workspace, variant="A", run_id="other", launch_id="other")
        self.assertEqual(
            fetch_outlook_mail(other, "close_mail", settings)["source_origin"],
            "outlook",
        )

    def test_manual_only_configuration_never_runs_an_unfiltered_search(self):
        settings = OutlookMailSettings.model_validate(
            {"manual_overrides": [{"period": "2026-07", "filename": "July.msg"}]}
        )
        with self.assertRaisesRegex(ValueError, "subject"):
            fetch_outlook_mail(self.workspace, "close_mail", settings)
        self.adapter.find_messages.assert_not_called()

    def test_distinguishes_previous_outputs_from_current_mail(self):
        from report_workbench.ingestion.outlook.publication import annotate_mail_outputs

        self.acquire()
        fetch_attachment(self.workspace, "sales", self.sales)
        store = ArtifactStore(self.root)
        self.adapter.find_messages.return_value = [self.message(30, 11)]
        self.acquire(
            replace(self.workspace, run_id="later", launch_id="second"), refresh=True
        )
        files = store.outputs("report", "2026-10")
        annotate_mail_outputs(self.workspace.directory, files)
        sales = next(item for item in files if item["asset_id"] == "source:sales")
        self.assertEqual(sales["mail_status"], "superseded")
        self.adapter.find_messages.return_value = []
        self.acquire(
            replace(self.workspace, run_id="last", launch_id="third"), refresh=True
        )
        files = store.outputs("report", "2026-10")
        annotate_mail_outputs(self.workspace.directory, files)
        self.assertTrue(all(file.get("mail_status") == "no_match" for file in files))

    def test_incomplete_search_result_never_counts_as_an_empty_search(self):
        self.adapter.find_messages.return_value = None
        with self.assertRaisesRegex(RuntimeError, "search failed"):
            self.acquire()
        with (
            patch(
                "report_workbench.ingestion.outlook.attachments._fallback_file"
            ) as fallback,
            self.assertRaisesRegex(ValueError, "successfully"),
        ):
            fetch_attachment(self.workspace, "sales", self.sales)
        fallback.assert_not_called()

    def test_in_progress_refresh_does_not_report_a_failed_attempt(self):
        from report_workbench.ingestion.outlook.publication import annotate_mail_outputs

        self.acquire()
        states = []

        def search(**filters):
            files = ArtifactStore(self.root).outputs("report", "2026-10")
            annotate_mail_outputs(self.workspace.directory, files)
            states.extend(item.get("mail_status") for item in files)
            raise PermissionError()

        self.adapter.find_messages.side_effect = search
        with self.assertRaisesRegex(RuntimeError, "denied"):
            self.acquire(
                replace(self.workspace, run_id="next", launch_id="second"), refresh=True
            )
        self.assertNotIn("failed", states)
        files = ArtifactStore(self.root).outputs("report", "2026-10")
        annotate_mail_outputs(self.workspace.directory, files)
        self.assertTrue(all(file.get("mail_status") == "failed" for file in files))

    def test_invalid_manual_msg_blocks_search_and_fallback(self):
        path = self.workspace.sources_dir / "bad.msg"
        path.write_bytes(b"not a message")
        settings = OutlookMailSettings.model_validate(
            {
                **self.mail.model_dump(),
                "manual_overrides": [{"period": "2026-10", "filename": "bad.msg"}],
            }
        )
        with self.assertRaisesRegex(ValueError, "manual MSG") as caught:
            fetch_outlook_mail(self.workspace, "close_mail", settings)
        issue = describe_failure(caught.exception)
        self.assertEqual(issue.code, "outlook.manual_msg")
        self.assertNotIn("bad.msg", str(issue))
        self.adapter.find_messages.assert_not_called()
        with self.assertRaisesRegex(ValueError, "successfully"):
            fetch_attachment(self.workspace, "sales", self.sales)
        with self.assertRaises(ValueError):
            OutlookMailSettings.model_validate(
                {
                    **self.mail.model_dump(),
                    "manual_overrides": [
                        {"period": "2026-10", "filename": "../bad.msg"}
                    ],
                }
            )

    def test_missing_body_and_duplicate_attachment_leave_sibling_usable(self):
        self.names.append("briefing.pdf")
        self.body = None
        result = self.acquire()
        self.assertNotIn("body_path", result)
        fetch_attachment(self.workspace, "sales", self.sales)
        with self.assertRaisesRegex(ValueError, "contained 2 matches"):
            fetch_attachment(self.workspace, "briefing", self.briefing)

    def test_change_of_search_or_requested_files_reacquires(self):
        self.acquire()
        later = replace(self.workspace, run_id="later", launch_id="second")
        fetch_outlook_mail(later, "close_mail", self.mail, attachments=[self.sales])
        fetch_outlook_mail(
            replace(later, run_id="last", launch_id="third"),
            "close_mail",
            self.mail.model_copy(update={"folder": "Other"}),
            attachments=[self.sales],
        )
        self.assertEqual(self.adapter.find_messages.call_count, 3)

    def test_local_fallback_is_read_from_sources_only_after_zero_matches(self):
        self.adapter.find_messages.return_value = []
        self.acquire()
        write_workbook(self.workspace.sources_dir / "backup.xlsx", 17)
        settings = AttachmentSettings.model_validate(
            {**self.sales.model_dump(), "fallback_path": "backup.xlsx"}
        )
        result = fetch_attachment(self.workspace, "sales", settings)
        self.assertEqual(result["source_origin"], "network_fallback")

        self.assertEqual(result["fallback_location"], "sources")

    def test_failed_attachment_capture_is_independent_and_does_not_use_fallback(self):
        def partial(message, directory, requested):
            data = self.capture(message, directory, requested)
            (directory / "attachment-0").unlink()
            data["errors"] = ["sales_1031.xlsx"]
            return data

        self.adapter.capture_message.side_effect = partial
        self.acquire()
        with (
            patch(
                "report_workbench.ingestion.outlook.attachments._fallback_file"
            ) as fallback,
            self.assertRaisesRegex(ValueError, "Could not capture attachment"),
        ):
            fetch_attachment(self.workspace, "sales", self.sales)
        fallback.assert_not_called()
        fetch_attachment(self.workspace, "briefing", self.briefing)

    def test_damaged_pdf_on_refresh_keeps_previous_and_blocks_stale_import(self):
        self.acquire()
        first = fetch_attachment(self.workspace, "briefing", self.briefing)
        later = replace(self.workspace, run_id="refresh", launch_id="second")

        def broken(message, directory, requested):
            data = self.capture(message, directory, requested)
            (directory / "attachment-1").write_bytes(b"broken PDF")
            return data

        self.adapter.capture_message.side_effect = broken
        self.acquire(later, refresh=True)
        with self.assertRaisesRegex(ValueError, "readable .pdf"):
            fetch_attachment(later, "briefing", self.briefing)
        self.assertTrue(Path(str(first["attachment_path"])).is_file())
        with self.assertRaises(FileNotFoundError):
            later.fetched_attachment_path("briefing")
        fetch_attachment(later, "sales", self.sales)

    def test_capture_failure_does_not_expose_private_data_or_allow_fallback(self):
        self.adapter.capture_message.side_effect = RuntimeError("private token")
        with self.assertRaisesRegex(RuntimeError, "selected message") as caught:
            self.acquire()
        self.assertNotIn("private", str(caught.exception))
        with (
            patch(
                "report_workbench.ingestion.outlook.attachments._fallback_file"
            ) as fallback,
            self.assertRaisesRegex(ValueError, "successfully"),
        ):
            fetch_attachment(self.workspace, "sales", self.sales)
        fallback.assert_not_called()

    def test_replaced_body_is_retired_when_missing_and_modified_files_are_preserved(
        self,
    ):
        first = self.acquire()
        old = Path(first["metadata_path"])
        old.write_bytes(b"user file")
        self.body = None
        second = self.acquire(
            replace(self.workspace, run_id="second", launch_id="second"), refresh=True
        )
        self.assertEqual(old.read_bytes(), b"user file")
        self.assertNotEqual(second["metadata_path"], str(old))
        self.assertFalse(Path(first["body_path"]).exists())
        files = ArtifactStore(self.root).outputs("report", "2026-10")
        self.assertEqual([f["artifact_type"] for f in files], ["mail"])

    def test_receipt_failure_restores_publication_and_blocks_downstream(self):
        from report_workbench.runtime.filesystem import atomic_text

        metadata = self.acquire()
        path = Path(str(metadata["metadata_path"]))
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
                "report_workbench.ingestion.outlook.revisions.atomic_text",
                side_effect=fail_success,
            ),
            self.assertRaises(OSError),
        ):
            self.acquire(later, refresh=True)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(store.entries(), previous)
        with self.assertRaisesRegex(ValueError, "successfully"):
            fetch_attachment(later, "sales", self.sales)
        self.adapter.extract_attachment.assert_not_called()

    def test_partial_run_pins_one_revision_and_blocks_stale_attachments(self):
        self.acquire()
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
        self.acquire(later, refresh=True)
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
        self.acquire()
        receipt = next(
            (self.workspace.directory / "mail-results/close_mail").glob("*.json")
        )
        record = json.loads(receipt.read_text())
        record["scope"]["location"] = "shared"
        receipt.write_text(json.dumps(record))
        with (
            patch(
                "report_workbench.ingestion.outlook.attachments._fallback_file"
            ) as fallback,
            self.assertRaisesRegex(ValueError, "different"),
        ):
            fetch_attachment(self.workspace, "sales", self.sales)
        fallback.assert_not_called()

    def test_corrupt_success_cannot_be_reinterpreted_as_a_zero_match(self):
        self.acquire()
        receipt = next(
            (self.workspace.directory / "mail-results/close_mail").glob("*.json")
        )
        record = json.loads(receipt.read_text())
        record["mail_outcome"] = "no_match"
        receipt.write_text(json.dumps(record))
        with (
            patch(
                "report_workbench.ingestion.outlook.attachments._fallback_file"
            ) as fallback,
            self.assertRaisesRegex(ValueError, "corrupt"),
        ):
            fetch_attachment(self.workspace, "sales", self.sales)
        fallback.assert_not_called()

    def test_invalid_receipt_blocks_reuse_but_allows_reacquisition(self):
        self.acquire()
        receipt = next(
            (self.workspace.directory / "mail-results/close_mail").glob("*.json")
        )
        receipt.write_text("{")
        later = replace(self.workspace, run_id="later", launch_id="second")
        with self.assertRaisesRegex(ValueError, "corrupt"):
            fetch_attachment(later, "sales", self.sales)
        self.acquire(later, refresh=True)
        fetch_attachment(later, "sales", self.sales)

    def test_group_commit_failure_restores_renamed_message_and_receipt(self):
        from report_workbench.runtime.filesystem import atomic_text

        metadata = self.acquire()
        earlier = Path(str(metadata["metadata_path"]))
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
                "report_workbench.outputs.registration.atomic_text",
                side_effect=fail_commit,
            ),
            self.assertRaises(OSError),
        ):
            self.acquire(later, refresh=True)
        self.assertEqual(earlier.read_bytes(), previous)
        self.assertFalse((earlier.parent / "New title.json").exists())
        self.assertEqual(store.entries(), records)
        with self.assertRaisesRegex(ValueError, "successfully"):
            fetch_attachment(later, "sales", self.sales)

    def test_saved_dagster_override_reads_real_msg_in_prepopulated_sources(self):
        import shutil

        fixture = (
            Path(__file__).resolve().parents[3]
            / "email-handler/tests/fixtures/table_message.msg"
        )
        policy = OutputPolicy(self.root / "manual")
        sources = policy.directory("report", "2026-07", "sources", "local")
        sources.mkdir(parents=True)
        shutil.copyfile(fixture, sources / "approved.msg")
        settings = {
            "manual_overrides": [{"period": "2026-07", "filename": "approved.msg"}],
        }
        defs = load_report(
            self.root / "manual-report",
            storage_path=None,
            report_id="report",
            sources={"close_mail": {"outlook": settings}},
            steps={
                "amounts": {
                    "type": "email_table",
                    "depends_on": ["source:close_mail"],
                    "required_headers": ["Account", "Amount"],
                    "mappings": [
                        {
                            "source": "Amount",
                            "output": "total",
                            "data_type": "DECIMAL(10,2)",
                        },
                        {"source": "Account"},
                    ],
                    "target_table": "inputs.amounts",
                }
            },
        )
        with patch.dict(
            os.environ,
            {
                "REPORT_WORKSPACE_ROOT": str(self.root / "dagster"),
                "REPORT_OUTPUT_POLICY": json.dumps(policy.as_dict()),
                "REPORT_SANDBOX_ROOT": str(self.root),
                "REPORT_LOCATION": "local",
            },
        ):
            result = dg.materialize(
                defs.assets,
                partition_key="2026-07-01",
                tags={"analyst_launch": "manual"},
            )
        self.assertTrue(result.success)
        self.adapter.find_messages.assert_not_called()
        self.assertIn(
            b"<table", (sources / "Synthetic table fixture.html").read_bytes()
        )
        self.assertTrue((sources / "approved.msg").is_file())
        with duckdb.connect(
            str(self.root / "dagster/report/2026-07/data.duckdb")
        ) as db:
            self.assertEqual(
                db.execute(
                    "select total::varchar, Account from inputs.amounts"
                ).fetchall(),
                [("125.50", "A-100")],
            )
        self.assertTrue(
            (
                policy.directory("report", "2026-07", "inputs", "local")
                / "amounts.xlsx"
            ).is_file()
        )

    def test_refresh_request_from_journal_bypasses_cache(self):
        self.acquire()
        later = replace(self.workspace, run_id="later", launch_id="second")
        (self.root / "runs").mkdir()
        (self.root / "runs/second.json").write_text(
            json.dumps({"asset_id": "source:close_mail", "refresh_mail": True})
        )
        self.assertFalse(self.acquire(later)["cached"])
        self.assertEqual(self.adapter.find_messages.call_count, 2)

    def test_shared_preparation_verifies_mail_and_attachment_together(self):
        from report_workbench.dagster_backend.freshness import shared_selection

        shared = replace(self.workspace, root=self.root / "workspaces", shared=True)
        shared.create()
        self.acquire(shared)
        fetch_attachment(shared, "sales", self.sales)
        scope = {"report_location": "local", "report_id": "report", "month": "2026-10"}
        assert shared.output_policy is not None
        mail, sales = "source:close_mail", "source:sales"
        versions = {mail: "m1", sales: "a1"}
        context = {
            "configuration": {
                "sources": {
                    "close_mail": {
                        "scope": "shared",
                        "outlook": self.mail.model_dump(),
                    },
                    "sales": {"scope": "shared", "attachment": self.sales.model_dump()},
                }
            },
            "node_revisions": dict.fromkeys(versions, "original"),
            "output_policy": shared.output_policy.as_dict(),
        }
        state = {
            "nodes": dict.fromkeys(versions, "SUCCESS"),
            "validated": {
                name: {
                    "revision": "original",
                    "version": version,
                    "inputs": {mail: "m1"} if name == sales else {},
                }
                for name, version in versions.items()
            },
        }

        def rebuild():
            selection, _ = shared_selection(
                self.root, scope, state, context, refresh=False, prepare_only=True
            )
            return selection.asset_ids

        self.assertEqual(rebuild(), ())
        later = replace(shared, run_id="later", launch_id="second")
        self.acquire(later, refresh=True)
        # The old file still passes its own checksum, but belongs to different mail.
        self.assertEqual(rebuild(), (sales,))
        fetch_attachment(later, "sales", self.sales)
        self.assertEqual(rebuild(), ())
        store = ArtifactStore(self.root)
        receipt = next(
            item
            for item in store.entries()
            if item["run_id"] == "second" and item.get("mail_role") == "metadata"
        )
        (store.folder / (receipt["id"] + ".json")).unlink()
        self.assertEqual(rebuild(), (mail, sales))
        self.assertEqual(self.adapter.find_messages.call_count, 2)

    def test_aborted_local_attachment_restores_previous_receipt(self):
        from report_workbench.outputs.transactions import publication_transaction

        local = replace(self.workspace, output_policy=None, sandbox_path=None)
        local.create()
        self.acquire(local)
        fetch_attachment(local, "sales", self.sales)
        previous = fetched_attachment(local, "sales")
        with self.assertRaisesRegex(OSError, "aborted"), publication_transaction():
            new = fetch_attachment(local, "sales", self.sales)
            raise OSError("aborted")
        self.assertFalse(Path(str(new["attachment_path"])).exists())
        self.assertEqual(fetched_attachment(local, "sales"), previous)

    def test_shared_preparation_refresh_bypasses_only_the_shared_mail_cache(self):
        shared = replace(self.workspace, shared=True)
        shared.create()
        self.acquire(shared)
        later = replace(shared, run_id="later", launch_id="second")
        (self.root / "runs").mkdir()
        (self.root / "runs/second.json").write_text(
            json.dumps(
                {
                    "variant": "_shared",
                    "shared_preparation": True,
                    "refresh_shared": True,
                }
            )
        )
        self.assertFalse(self.acquire(later)["cached"])
        consumer = replace(later, run_id="consumer", launch_id="third")
        self.assertTrue(self.acquire(consumer)["cached"])
        self.assertEqual(self.adapter.find_messages.call_count, 2)

    def test_logical_mail_resolves_metadata_without_exposing_body_as_an_input(self):
        result = self.acquire()
        store = ArtifactStore(self.root)
        artifact = store.published_file(self.workspace, "source:close_mail", "sources")
        self.assertEqual(artifact.type, "mail")
        self.assertEqual(str(artifact.path), result["metadata_path"])

    def test_duplicate_subjects_leave_other_files_and_nodes_intact(self):
        existing = self.workspace.sources_dir / "Sales close.html"
        existing.write_bytes(b"unrelated")
        self.acquire()
        self.adapter.find_messages.return_value = [self.message(18, 11)]
        fetch_outlook_mail(self.workspace, "other", self.mail)
        self.assertEqual(existing.read_bytes(), b"unrelated")
        files = ArtifactStore(self.root).outputs("report", "2026-10")
        self.assertEqual(
            {file["name"] for file in files},
            {
                f"Sales close ({number}).{extension}"
                for number in (2, 3)
                for extension in ("json", "html")
            },
        )

    def test_subjects_are_safe_windows_basenames_for_both_outputs(self):
        for subject, expected in [
            ("Hello sending you invite", "Hello sending you invite"),
            ("Sales Report 10/31/2026", "Sales Report 10-31-2026"),
            ("CON", "_CON"),
            ("   ", "(No subject)"),
            ("Re: Summary... ", "Re - Summary"),
            (chr(0x1F600) * 200, None),
        ]:
            with self.subTest(subject=subject):
                self.adapter.find_messages.return_value = [
                    self.message(17, 10, subject)
                ]
                result = self.acquire(refresh=True)
                for key, ext in [("metadata_path", "json"), ("body_path", "html")]:
                    path = Path(str(result[key]))
                    self.assertTrue(path.is_file())
                    self.assertEqual(path.parent, self.workspace.sources_dir)
                    self.assertLess(len(str(path).encode("utf-16-le")) // 2, 260)
                    if expected:
                        self.assertEqual(path.name, expected + "." + ext)

    def test_worker_captures_one_item_and_diagnoses_a_stale_library(self):
        from types import SimpleNamespace

        from email_handler.providers.outlook import MessageReference

        fake = SimpleNamespace(namespace=SimpleNamespace(Offline=False))
        request = {
            "operation": "capture",
            "directory": str(self.root),
            "requested": ["sales.xlsx"],
            "entry_id": "private",
            "store_id": "other",
            "received_at": "2026-07-01T00:00:00+00:00",
            "subject": "Sales",
        }
        with patch("email_handler.providers.OutlookProvider", return_value=fake):
            with self.assertRaisesRegex(RuntimeError, "email-handler"):
                outlook_mailbox.run_operation(request)
            fake.capture_message_by_id = Mock(return_value={"metadata": {}})
            self.assertEqual(outlook_mailbox.run_operation(request), {"metadata": {}})
            fake.capture_message_by_id.assert_called_once_with(
                MessageReference(
                    "private", "other", datetime(2026, 7, 1, tzinfo=UTC), "Sales"
                ),
                str(self.root),
                ["sales.xlsx"],
            )
            fake.capture_message_by_id.side_effect = RuntimeError("private")
            with self.assertRaisesRegex(RuntimeError, "selected message") as caught:
                outlook_mailbox.run_operation(request)
            self.assertNotIn("private", str(caught.exception))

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

    def test_failed_fallback_identifies_the_correct_file_setting(self):
        self.adapter.find_messages.return_value = []
        self.acquire()
        settings = self.sales.model_copy(update={"fallback_path": "private.xlsx"})
        with self.assertRaises(FileNotFoundError) as caught:
            fetch_attachment(self.workspace, "sales", settings)
        issue = describe_failure(caught.exception)
        self.assertEqual(issue.code, "outlook.fallback_missing")
        self.assertEqual(issue.field_path, "attachment.fallback_path")
        self.assertNotIn("private.xlsx", str(issue))

    def test_no_match_allows_independent_fallback_and_history_keeps_origin(self):
        fallback = self.root / "fallback.xlsx"
        write_workbook(fallback, 1)
        self.adapter.find_messages.return_value = []
        self.assertEqual(
            self.acquire()["mail_outcome"],
            "no_match",
        )
        with patch(
            "report_workbench.ingestion.outlook.attachments._fallback_file",
            return_value=fallback,
        ):
            sales = fetch_attachment(self.workspace, "sales", self.sales)
        self.assertEqual(sales["source_origin"], "network_fallback")
        with self.assertRaisesRegex(FileNotFoundError, "fallback is disabled") as miss:
            fetch_attachment(self.workspace, "briefing", self.briefing)
        self.assertIn("search completed", str(miss.exception))
        self.assertIn("subject", str(miss.exception))
        self.adapter.find_messages.return_value = [self.message(17, 10)]
        later = replace(self.workspace, run_id="native-new", launch_id="second")
        self.acquire(later, refresh=True)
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
        result = fetch_outlook_mail(alpha, "close_mail", mail, attachments=[settings])
        self.assertTrue(
            Path(str(result["metadata_path"])).is_relative_to(alpha.sources_dir)
        )
        fetch_attachment(alpha, "sales", settings)
        with self.assertRaisesRegex(FileNotFoundError, "Outlook Mail"):
            fetch_attachment(beta, "sales", settings)

        self.adapter.find_messages.return_value = []
        fetch_outlook_mail(beta, "close_mail", mail)
        fallback = self.root / "fallback.xlsx"
        write_workbook(fallback, 2)
        with patch(
            "report_workbench.ingestion.outlook.attachments._fallback_file",
            return_value=fallback,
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
            self.acquire()
        self.assertIsNone(failure.exception.__context__)

    def test_provider_failure_is_not_a_fallback_and_preserves_published_attachment(
        self,
    ):
        self.acquire()
        attachment = fetch_attachment(self.workspace, "sales", self.sales)
        assert isinstance(attachment["attachment_path"], str)
        old_file = Path(attachment["attachment_path"])
        old_bytes = old_file.read_bytes()
        later = replace(self.workspace, run_id="native-new", launch_id="second")
        self.adapter.find_messages.side_effect = RuntimeError("private provider token")
        with self.assertRaisesRegex(RuntimeError, "Outlook search failed") as error:
            self.acquire(later, refresh=True)
        self.assertIsNone(error.exception.__context__)
        with (
            patch(
                "report_workbench.ingestion.outlook.attachments._fallback_file"
            ) as fallback,
            self.assertRaisesRegex(ValueError, "successfully"),
        ):
            fetch_attachment(later, "sales", self.sales)
        fallback.assert_not_called()
        with self.assertRaisesRegex(ValueError, "successfully"):
            later.fetched_attachment_path("sales")
        self.assertEqual(old_file.read_bytes(), old_bytes)

    def test_missing_attachment_does_not_use_fallback(self):
        self.acquire()
        missing = self.sales.model_copy(update={"filename": "missing.xlsx"})
        with (
            patch(
                "report_workbench.ingestion.outlook.attachments._fallback_file"
            ) as fallback,
            self.assertRaisesRegex(ValueError, "contained 0 matches") as caught,
        ):
            fetch_attachment(self.workspace, "sales", missing)
        issue = describe_failure(caught.exception)
        self.assertEqual(issue.code, "outlook.attachment_missing")
        self.assertNotIn("missing.xlsx", str(issue))
        fallback.assert_not_called()

    def test_attachment_requires_a_refresh_after_mail_search_changes(self):
        self.acquire()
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
                "report_workbench.ingestion.outlook.attachments._fallback_file",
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

    def test_required_miss_fails_and_blocks_reuse_even_with_attachment_fallback(self):
        first = self.acquire()
        earlier = Path(str(first["metadata_path"]))
        original = earlier.read_bytes()
        later = replace(self.workspace, run_id="new", launch_id="second")
        self.adapter.find_messages.return_value = []
        required = self.mail.model_copy(update={"require_match": True})
        with self.assertRaisesRegex(
            NoMatchingOutlookEmail, "No matching Outlook email.*Fail the mail node"
        ):
            fetch_outlook_mail(
                later, "close_mail", required, attachments=[self.sales], refresh=True
            )
        self.assertEqual(earlier.read_bytes(), original)
        self.assertEqual(
            ArtifactStore(self.root).outputs("report", "2026-10", run_id="second"), []
        )
        with self.assertRaisesRegex(ValueError, "successfully"):
            fetch_attachment(later, "sales", self.sales, required)

    def test_require_match_blocks_partial_fallback_after_optional_miss(self):
        self.adapter.find_messages.return_value = []
        self.assertEqual(self.acquire()["mail_outcome"], "no_match")
        required = self.mail.model_copy(update={"require_match": True})
        with (
            patch(
                "report_workbench.ingestion.outlook.attachments._fallback_file"
            ) as fallback,
            self.assertRaisesRegex(NoMatchingOutlookEmail, "No matching Outlook email"),
        ):
            fetch_attachment(self.workspace, "sales", self.sales, required)
        fallback.assert_not_called()

    def test_new_requirement_still_reuses_a_verified_match(self):
        self.acquire()
        later = replace(self.workspace, run_id="new", launch_id="second")
        required = self.mail.model_copy(update={"require_match": True})
        result = fetch_outlook_mail(
            later, "close_mail", required, attachments=[self.sales, self.briefing]
        )
        self.assertTrue(result["cached"])
        self.adapter.find_messages.assert_called_once()

    def test_run_log_distinguishes_access_failure_from_completed_search(self):
        defs = load_report(
            self.root / "mail-only",
            report_id="report",
            sources={
                "close_mail": {
                    "outlook": {**self.mail.model_dump(), "require_match": True}
                },
                "sales": {"attachment": self.sales.model_dump()},
            },
            steps={},
        )
        self.adapter.find_messages.side_effect = [PermissionError("private token"), []]
        with (
            patch.dict(os.environ, {"REPORT_WORKSPACE_ROOT": str(self.root / "runs")}),
            dg.DagsterInstance.ephemeral() as instance,
        ):
            for expected in ["access denied", "search completed"]:
                with self.subTest(expected=expected):
                    result = dg.materialize(
                        defs.assets,
                        instance=instance,
                        partition_key="2026-10-01",
                        raise_on_error=False,
                    )
                    self.assertFalse(result.success)
                    self.assertTrue(
                        result.is_node_failed("report__sources__close_mail")
                    )
                    # A failed dependency prevents the step from starting. Dagster
                    # does not emit STEP_SKIPPED for this case.
                    self.assertFalse(
                        any(
                            event.step_key == "report__sources__sales"
                            and event.is_step_start
                            for event in result.all_events
                        )
                    )
                    messages = "\n".join(
                        event.message for event in instance.all_logs(result.run_id)
                    )
                    self.assertIn(expected, messages)
                    self.assertNotIn("private token", messages)

    def test_newest_rejects_a_tie(self):
        self.adapter.find_messages.return_value = [
            self.message(9, 10),
            self.message(10, 10),
        ]
        with self.assertRaisesRegex(ValueError, "most recent Outlook"):
            self.acquire()
        self.adapter.save_message_as_msg.assert_not_called()

    def test_real_dagster_graph_allows_an_independent_attachment_and_import(self):
        self.body = b"""<table><tr><th>UK</th><th rowspan="2">Region</th></tr>
            <tr><th>Sales 1031</th></tr>
            <tr><td>007</td><td>North</td></tr>
            <tr><td></td><td>South</td></tr></table>"""
        defs = load_report(
            self.root / "report",
            report_id="report",
            variants=["UK"],
            sources={
                "close_mail": {"outlook": self.mail.model_dump()},
                "sales": {
                    "attachment": {
                        **self.sales.model_dump(),
                        "output_filename": "{{ run.variant }} - Sales_{{ reporting_period.calendar_end:MMDD }}.xlsx",
                    }
                },
                "briefing": {"attachment": self.briefing.model_dump()},
            },
            steps={
                "body_sales": {
                    "type": "email_table",
                    "depends_on": ["source:close_mail"],
                    "header_row": 1,
                    "header_row_end": 2,
                    "required_headers": [
                        "Region",
                        "{{ run.variant }}_Sales {{ reporting_period.calendar_end:MMDD }}",
                    ],
                    "target_table": "inputs.body_sales",
                },
                "raw": {
                    "type": "excel_table",
                    "source": "sales",
                    "sheet": "Data",
                    "columns": ["quantity"],
                    "target_table": "inputs.sales",
                },
            },
        )
        partition = dg.MultiPartitionKey({"period": "2026-10-01", "variant": "UK"})
        with patch.dict(
            os.environ, {"REPORT_WORKSPACE_ROOT": str(self.root / "dagster")}
        ):
            self.assertTrue(
                dg.materialize(
                    defs.assets,
                    selection=[dg.AssetKey(["report", "sources", "close_mail"])],
                    partition_key=partition,
                ).success
            )
            self.assertTrue(
                dg.materialize(
                    defs.assets,
                    selection=[
                        dg.AssetKey(["report", "sources", "sales"]),
                        dg.AssetKey(["report", "raw"]),
                        dg.AssetKey(["report", "body_sales"]),
                    ],
                    partition_key=partition,
                ).success
            )
        self.adapter.find_messages.assert_called_once()
        self.adapter.capture_message.assert_called_once()
        with duckdb.connect(
            str(self.root / "dagster/report/2026-10/UK/data.duckdb"),
            read_only=True,
        ) as db:
            self.assertEqual(
                db.execute("select quantity from inputs.sales").fetchone(), (17,)
            )
            self.assertEqual(
                db.execute(
                    "select * from inputs.body_sales order by Region"
                ).fetchall(),
                [("North", "007"), ("South", None)],
            )
            self.assertEqual(
                [column[0] for column in db.description], ["Region", "UK_Sales 1031"]
            )
