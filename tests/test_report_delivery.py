"""Delivery copies the registered report and preserves existing workbooks."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from report_workbench.output_artifacts import ArtifactStore
from report_workbench.output_layout import OutputPolicy
from report_workbench.report_delivery import DeliveryStore, resolve_delivery_path
from report_workbench.report_library import write_configuration


class ReportDeliveryTest(unittest.TestCase):
    def test_unavailable_folder_can_be_retried_from_the_registered_workbook(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            root = Path(directory)
            policy = OutputPolicy(root / "output")
            workbook = policy.file_path("sales", "2026-12", "reports", "sales.xlsx")
            workbook.parent.mkdir(parents=True)
            workbook.write_bytes(b"completed workbook")
            launch_id = "a" * 32
            (artifact,) = ArtifactStore(root).publish(
                policy,
                "sales",
                "2026-12",
                "local",
                "report",
                launch_id,
                [("reports", workbook)],
            )
            destination = resolve_delivery_path(
                str(root / "share" / "{period}"), "2026-12", "sales.xlsx"
            )
            store = DeliveryStore(root)
            receipt = store.deliver(artifact, destination, create_period=True)
            self.assertEqual(receipt["status"], "failed")
            self.assertTrue(workbook.exists())
            destination.parent.parent.mkdir()
            self.assertEqual(store.retry(launch_id, "report")["status"], "delivered")
            self.assertEqual(destination.read_bytes(), b"completed workbook")

    def test_relative_delivery_path_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "absolute"):
            resolve_delivery_path("relative", "2026-12", "sales.xlsx")

    @unittest.skipUnless(os.name == "nt", "UNC paths use Windows path semantics")
    def test_windows_unc_destination_expands_only_a_final_period_folder(self):
        self.assertEqual(
            str(
                resolve_delivery_path(
                    r"\\server\finance\monthly\{period}", "2026-12", "sales.xlsx"
                )
            ),
            r"\\server\finance\monthly\2026-12\sales.xlsx",
        )
        for folder in (
            r"\\server\{period}\reports",
            r"\\server\bad?share\reports",
            r"\\?\C:\finance",
        ):
            with self.subTest(folder=folder), self.assertRaises(ValueError):
                resolve_delivery_path(folder, "2026-12", "sales.xlsx")

    def test_delivery_does_not_occupy_another_months_future_managed_folder(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            root = Path(directory)
            policy = OutputPolicy(root / "output")
            definition = root / "reports/sales"
            definition.mkdir(parents=True)
            write_configuration(definition, {"report_id": "sales", "steps": {}})
            workbook = policy.file_path("sales", "2026-12", "reports", "sales.xlsx")
            workbook.parent.mkdir(parents=True)
            workbook.write_bytes(b"completed workbook")
            (artifact,) = ArtifactStore(root).publish(
                policy,
                "sales",
                "2026-12",
                "local",
                "report",
                "a" * 32,
                [("reports", workbook)],
            )
            destination = policy.file_path("sales", "2027-01", "reports", "sales.xlsx")
            destination.parent.mkdir(parents=True)
            result = DeliveryStore(root).deliver(artifact, destination)
            self.assertEqual(result["status"], "failed")
            self.assertIn("managed output folders", result["error"])
            self.assertFalse(destination.exists())

    def test_unopened_source_retains_a_failed_delivery_result_and_can_be_retried(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            import hashlib

            root = Path(directory)
            policy = OutputPolicy(root / "output")
            workbook = policy.file_path("sales", "2026-12", "reports", "sales.xlsx")
            workbook.parent.mkdir(parents=True)
            contents = b"published workbook"
            workbook.write_bytes(contents)
            (artifact,) = ArtifactStore(root).publish(
                policy,
                "sales",
                "2026-12",
                "local",
                "report",
                "a" * 32,
                [("reports", workbook)],
                report_fingerprint=hashlib.sha256(contents).hexdigest(),
            )
            workbook.unlink()
            destination = root / "delivered.xlsx"
            store = DeliveryStore(root)
            plans = {"report": {"path": str(destination), "create_period": False}}
            self.assertEqual(
                store.statuses("a" * 32, plans, terminal=True)[0]["status"],
                "interrupted",
            )
            self.assertEqual(store.deliver(artifact, destination)["status"], "failed")
            workbook.write_bytes(contents)
            self.assertEqual(store.retry("a" * 32, "report")["status"], "delivered")
            self.assertEqual(destination.read_bytes(), contents)

    def test_delivery_replaces_its_own_period_but_protects_other_workbooks(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            root = Path(directory)
            policy = OutputPolicy(root / "output")
            store = DeliveryStore(root)
            destination = root / "sales.xlsx"

            def publish(period, run_id, contents):
                workbook = policy.file_path("sales", period, "reports", "sales.xlsx")
                workbook.parent.mkdir(parents=True, exist_ok=True)
                workbook.write_bytes(contents)
                (artifact,) = ArtifactStore(root).publish(
                    policy,
                    "sales",
                    period,
                    "local",
                    "report",
                    run_id * 32,
                    [("reports", workbook)],
                )
                return store.deliver(artifact, destination)

            destination.write_bytes(b"original workbook")
            self.assertEqual(publish("2026-11", "a", b"november")["status"], "failed")
            self.assertEqual(destination.read_bytes(), b"original workbook")
            destination.unlink()
            self.assertEqual(
                publish("2026-11", "b", b"november")["status"], "delivered"
            )
            self.assertEqual(
                publish("2026-11", "c", b"revised november")["status"], "delivered"
            )
            self.assertEqual(publish("2026-12", "d", b"december")["status"], "failed")
            self.assertEqual(destination.read_bytes(), b"revised november")
            with self.assertRaisesRegex(ValueError, "replaced"):
                store.retry("a" * 32, "report")

            rename = type(destination).rename

            def save_during_replacement(path, target):
                if path == destination and Path(target).suffix == ".bak":
                    path.write_bytes(b"another user saved an edit")
                return rename(path, target)

            with patch.object(type(destination), "rename", save_during_replacement):
                outcome = publish("2026-11", "e", b"another report")
            self.assertEqual(outcome["status"], "failed")
            self.assertIn("changed while it was being replaced", outcome["error"])
            self.assertEqual(destination.read_bytes(), b"another user saved an edit")
