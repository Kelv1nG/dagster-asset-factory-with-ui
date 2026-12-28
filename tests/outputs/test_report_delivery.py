"""Delivery copies the registered report and preserves existing workbooks."""

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from report_workbench.outputs import delivery as report_delivery
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.delivery import DeliveryStore, resolve_delivery_path
from report_workbench.outputs.layout import OutputPolicy
from report_workbench.reports.library import write_configuration


class ReportDeliveryTest(unittest.TestCase):
    def test_reader_cannot_leave_a_completed_delivery_marked_interrupted(self):
        with tempfile.TemporaryDirectory() as directory:
            store = DeliveryStore(Path(directory))
            run_id = "a" * 32
            receipt = {
                "run_id": run_id,
                "asset_id": "report",
                "path": str(Path(directory) / "sales.xlsx"),
                "status": "copying",
            }
            store._write(receipt)
            path = store._receipt_path(run_id, "report")
            replace = Path.replace
            with path.open("rb") as reader:

                def replace_during_poll(source, target):
                    try:
                        return replace(source, target)
                    finally:
                        # Release the reader after the first replacement attempt.
                        reader.close()

                with patch.object(Path, "replace", replace_during_poll):
                    store._write({**receipt, "status": "delivered"})
            results = store.statuses(run_id, {"report": {}}, terminal=True)
            self.assertEqual([item["status"] for item in results], ["delivered"])

    @unittest.skipUnless(os.name == "nt", "Windows network paths")
    def test_network_alias_verified_by_directory_identity_without_dfs_cache(self):
        configured_folder = Path(r"\\namespace\team\Accounts")
        resolved_folder = Path(r"\\fileserver\shares\fs1245\Accounts")
        requested = configured_folder / "report.xlsx"
        resolved = resolved_folder / "report.xlsx"
        directory = SimpleNamespace(st_mode=stat.S_IFDIR, st_dev=17, st_ino=42)
        identities = {configured_folder: directory, resolved_folder: directory}

        with (
            patch.object(report_delivery, "cached_dfs_targets", return_value=()),
            patch.object(
                Path,
                "resolve",
                autospec=True,
                side_effect=lambda path: resolved if path == requested else path,
            ),
            patch.object(
                Path, "stat", autospec=True, side_effect=lambda path: identities[path]
            ),
        ):
            self.assertEqual(
                report_delivery._checked_delivery_path(requested), resolved
            )
            identities[resolved_folder] = SimpleNamespace(
                st_mode=stat.S_IFDIR, st_dev=17, st_ino=43
            )
            with self.assertRaisesRegex(ValueError, "redirects to"):
                report_delivery._checked_delivery_path(requested)

    @unittest.skipUnless(os.name == "nt", "Windows network paths")
    def test_verified_network_folder_does_not_allow_redirecting_generated_month(self):
        configured = Path(r"\\namespace\team\Accounts")
        resolved = Path(r"\\fileserver\shares\fs1245\Accounts")
        requested = configured / "2026-12" / "report.xlsx"
        paths = {requested: resolved / "2026-12" / "report.xlsx"}
        directory = SimpleNamespace(st_mode=stat.S_IFDIR, st_dev=17, st_ino=42)
        with (
            patch.object(report_delivery, "cached_dfs_targets", return_value=()),
            patch.object(
                Path,
                "resolve",
                autospec=True,
                side_effect=lambda path: paths.get(path, path),
            ),
            patch.object(Path, "stat", autospec=True, return_value=directory),
        ):
            self.assertEqual(
                report_delivery._checked_delivery_path(requested, create_period=True),
                resolved / "2026-12" / "report.xlsx",
            )
            paths[requested] = resolved / "2027-01" / "report.xlsx"
            with self.assertRaisesRegex(ValueError, "redirects to"):
                report_delivery._checked_delivery_path(requested, create_period=True)
            paths[requested] = resolved / "2026-12" / "other.xlsx"
            with self.assertRaisesRegex(ValueError, "redirects to"):
                report_delivery._checked_delivery_path(requested, create_period=True)

    @unittest.skipUnless(os.name == "nt", "Windows network paths")
    def test_missing_directory_ids_require_strict_resolution_of_both_folders(self):
        configured = Path(r"\\namespace\team\Accounts")
        resolved = Path(r"\\fileserver\shares\fs1245\Accounts")
        requested = configured / "report.xlsx"
        destination = resolved / "report.xlsx"
        known = {requested: destination, configured: resolved}
        incomplete = SimpleNamespace(st_mode=stat.S_IFDIR, st_dev=0, st_ino=0)
        with (
            patch.object(report_delivery, "cached_dfs_targets", return_value=()),
            patch.object(
                Path,
                "resolve",
                autospec=True,
                side_effect=lambda path, **kwargs: known.get(path, path),
            ),
            patch.object(Path, "stat", autospec=True, return_value=incomplete),
        ):
            self.assertEqual(
                report_delivery._checked_delivery_path(requested), destination
            )
            known[configured] = Path(r"\\fileserver\shares\Other")
            with self.assertRaisesRegex(ValueError, "redirects to"):
                report_delivery._checked_delivery_path(requested)

    @unittest.skipUnless(os.name == "nt", "Windows network paths")
    def test_mapped_destination_uses_the_share_without_relaxing_path_checks(self):
        mapped_root = Path(r"\\shared\reports\finance")
        requested = Path(r"N:\Accounts\sales.xlsx")
        destination = mapped_root / "Accounts" / "sales.xlsx"
        with (
            patch.object(
                report_delivery,
                "_mapped_network_folder",
                return_value=mapped_root,
                create=True,
            ),
            patch.object(
                Path,
                "resolve",
                autospec=True,
                side_effect=lambda path: destination if path == requested else path,
            ),
        ):
            self.assertEqual(
                report_delivery._checked_delivery_path(requested), destination
            )

        with (
            patch.object(
                report_delivery,
                "_mapped_network_folder",
                return_value=mapped_root,
                create=True,
            ),
            patch.object(report_delivery, "cached_dfs_targets", return_value=()),
            patch.object(Path, "stat", side_effect=FileNotFoundError),
            patch.object(
                Path,
                "resolve",
                autospec=True,
                side_effect=lambda path: (
                    mapped_root / "other" / "sales.xlsx"
                    if path == destination
                    else path
                ),
            ),
            self.assertRaisesRegex(ValueError, "redirect"),
        ):
            report_delivery._checked_delivery_path(requested)

    @unittest.skipUnless(os.name == "nt", "Windows network paths")
    def test_unc_root_alias_preserves_the_configured_relative_folder(self):
        share = Path(r"\\shared\reports")
        canonical = Path(r"\\fileserver\finance")
        relative = Path(r"Accounts\sales.xlsx")
        paths = {share: canonical, share / relative: canonical / relative}
        with patch.object(
            Path,
            "resolve",
            autospec=True,
            side_effect=lambda path: paths.get(path, path),
        ):
            self.assertEqual(
                report_delivery._checked_delivery_path(share / relative),
                canonical / relative,
            )

    @unittest.skipUnless(os.name == "nt", "Windows network paths")
    def test_mapped_destination_accepts_a_verified_dfs_folder_target(self):
        mapped_root = Path(r"\\namespace\team")
        link = mapped_root / "Shared"
        target = Path(r"\\fileserver\shares\fs1245")
        suffix = Path(r"Accounts\Financials for prelim reporting events\report.xlsx")
        requested = Path("N:/Shared") / suffix
        paths = {link / suffix: target / suffix}
        with (
            patch.object(
                report_delivery, "_mapped_network_folder", return_value=mapped_root
            ),
            patch.object(
                report_delivery,
                "cached_dfs_targets",
                side_effect=lambda path: (target,) if path == link else (),
                create=True,
            ),
            patch.object(Path, "stat", side_effect=FileNotFoundError),
            patch.object(
                Path,
                "resolve",
                autospec=True,
                side_effect=lambda path: paths.get(path, path),
            ),
        ):
            self.assertEqual(
                report_delivery._checked_delivery_path(requested), target / suffix
            )

            paths[link / suffix] = target / "Other Accounts" / suffix.name
            with self.assertRaisesRegex(ValueError, "redirects"):
                report_delivery._checked_delivery_path(requested)

    def test_partial_delivery_is_forbidden_even_on_retry_without_explicit_opt_in(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy = OutputPolicy(root / "output")
            workbook = policy.file_path(
                "sales", "2026-12", "reports", "sales.partial.xlsx"
            )
            workbook.parent.mkdir(parents=True)
            workbook.write_bytes(b"incomplete")
            launch_id = "a" * 32
            (artifact,) = ArtifactStore(root).publish(
                policy,
                "sales",
                "2026-12",
                "local",
                "report",
                launch_id,
                [("reports", workbook)],
                partial=True,
            )
            store = DeliveryStore(root)
            destination = root / "sales.xlsx"
            destination.write_bytes(b"complete")
            plans = {"report": {"path": str(destination), "create_period": False}}
            (root / "runs").mkdir(exist_ok=True)
            (root / "runs" / (launch_id + ".json")).write_text(
                json.dumps({"delivery_plans": plans})
            )
            self.assertEqual(store.statuses(launch_id, plans, terminal=True), [])
            with self.assertRaisesRegex(ValueError, "Partial delivery"):
                store.deliver(artifact, destination)
            with self.assertRaisesRegex(ValueError, "Partial delivery"):
                store.retry(launch_id, "report")
            self.assertEqual(destination.read_bytes(), b"complete")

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

    @unittest.skipUnless(os.name == "nt", "Windows network paths")
    def test_verified_dfs_links_can_lead_through_another_namespace(self):
        first = Path(r"\\server\share\Shared")
        second = Path(r"\\company.test\shares\fs1245")
        final = Path(r"\\fileserver\finance")
        suffix = Path(r"Accounts\Financials\report.xlsx")
        requested = first / suffix
        resolved = final / suffix
        referrals = {first: (second,), second: (final,)}
        with (
            patch.object(
                report_delivery,
                "cached_dfs_targets",
                side_effect=lambda path: referrals.get(path, ()),
            ),
            patch.object(Path, "stat", side_effect=FileNotFoundError),
            patch.object(
                Path,
                "resolve",
                autospec=True,
                side_effect=lambda path: resolved if path == requested else path,
            ),
        ):
            self.assertEqual(
                report_delivery._checked_delivery_path(requested), resolved
            )
            referrals[second] = (first,)
            with self.assertRaisesRegex(ValueError, "redirects to"):
                report_delivery._checked_delivery_path(requested)

    @unittest.skipUnless(os.name == "nt", "Windows network paths")
    def test_extended_unc_result_is_the_same_network_destination(self):
        root = Path(r"\\fileserver\finance")
        destination = root / "Accounts" / "report.xlsx"

        def resolve(path):
            return Path(r"\\?\UNC" + "\\" + str(path)[2:])

        with patch.object(Path, "resolve", autospec=True, side_effect=resolve):
            self.assertEqual(
                report_delivery._checked_delivery_path(destination), destination
            )
            self.assertEqual(
                report_delivery._check_pinned_delivery_path(destination), destination
            )

    @unittest.skipUnless(os.name == "nt", "Windows network paths")
    def test_delivery_checks_the_workbook_path_when_share_root_looks_local(self):
        first = Path(r"\\server\share")
        target = Path(r"\\fileserver\finance")
        suffix = Path(r"Accounts\report.xlsx")
        requested = first / suffix
        paths = {first: Path(r"C:\local-share"), requested: target / suffix}
        with (
            patch.object(
                report_delivery,
                "cached_dfs_targets",
                side_effect=lambda path: (target,) if path == first else (),
            ),
            patch.object(
                Path,
                "resolve",
                autospec=True,
                side_effect=lambda path: paths.get(path, path),
            ),
        ):
            self.assertEqual(
                report_delivery._checked_delivery_path(requested), target / suffix
            )
            paths[requested] = Path(r"C:\local-share") / suffix
            with self.assertRaisesRegex(
                ValueError, r"outside the network to C:\\local-share"
            ):
                report_delivery._checked_delivery_path(requested)

    @unittest.skipUnless(os.name == "nt", "Windows mapped drive paths")
    def test_delivery_retry_keeps_the_resolved_target_if_the_drive_is_remapped(self):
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
            requested = Path(r"N:\Accounts\sales.xlsx")
            destination = root / "share" / "sales.xlsx"
            alternate = root / "wrong share" / "sales.xlsx"
            store = DeliveryStore(root)
            with patch.object(
                report_delivery, "_checked_delivery_path", return_value=destination
            ):
                receipt = store.deliver(artifact, requested)
            self.assertEqual(receipt["status"], "failed")
            self.assertEqual(receipt["path"], str(destination))

            destination.parent.mkdir()
            alternate.parent.mkdir()
            with patch.object(
                report_delivery,
                "_checked_delivery_path",
                side_effect=lambda path, **kwargs: (
                    alternate if path == requested else path
                ),
            ):
                self.assertEqual(
                    store.retry(launch_id, "report")["status"], "delivered"
                )
            self.assertEqual(destination.read_bytes(), b"completed workbook")
            self.assertFalse(alternate.exists())

    def test_relative_delivery_path_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "absolute"):
            resolve_delivery_path("relative", "2026-12", "sales.xlsx")

    def test_quarterly_output_directory_is_managed(self):
        with tempfile.TemporaryDirectory() as directory:
            policy = OutputPolicy(Path(directory))
            path = policy.file_path("sales", "2027-Q1", "reports", "sales.xlsx")
            self.assertTrue(
                report_delivery._is_managed_stage(path, policy, "sales", "local")
            )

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
            write_configuration(
                definition, {"schema_version": "0.1", "report_id": "sales", "steps": {}}
            )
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
            failed = store.deliver(artifact, destination)
            self.assertEqual(failed["status"], "failed")
            self.assertEqual(failed["issue"]["severity"], "warning")
            self.assertNotIn(str(root), str(failed["issue"]))
            status = store.statuses("a" * 32, plans, terminal=True)[0]
            self.assertEqual(status["issue"], failed["issue"])
            self.assertEqual(status["error"], failed["issue"]["message"])
            workbook.write_bytes(contents)
            retried = store.retry("a" * 32, "report")
            self.assertEqual(retried["status"], "delivered")
            self.assertNotIn("issue", retried)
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
            failed = publish("2026-11", "a", b"november")
            self.assertEqual(failed["status"], "failed")
            self.assertEqual(failed["issue"]["code"], "delivery.conflict")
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
