"""Publication changes a small pointer while existing release files stay immutable."""

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZIP_STORED, ZipFile

from report_workbench.distribution.artifacts import archive_release
from report_workbench.releases import (
    initialize_feed,
    publication_lock,
    publish_release,
    select_release,
)


class ReleasePublicationTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.feed = self.root / "deployment share"

    def test_feed_initialization_copies_stable_bootstrap_without_publishing(self):
        result = initialize_feed(self.feed, r"\\server\TeamReports")
        self.assertEqual(
            result["deployment"]["shared_reports_path"], r"\\server\TeamReports"
        )
        for name in ("Open Workbench.cmd", "launcher.ps1", "Workbench.psm1"):
            self.assertTrue((self.feed / name).is_file())
        self.assertFalse((self.feed / "current.json").exists())
        original = (self.feed / "launcher.ps1").read_bytes()
        initialize_feed(self.feed, r"\\server\TeamReports")
        self.assertEqual((self.feed / "launcher.ps1").read_bytes(), original)

    def test_feed_initialization_does_not_replace_an_existing_bootstrap(self):
        self.feed.mkdir()
        old = self.feed / "launcher.ps1"
        old.write_text("existing bootstrap")
        with self.assertRaises(FileExistsError):
            initialize_feed(self.feed)
        self.assertEqual(old.read_text(), "existing bootstrap")
        self.assertFalse((self.feed / "Open Workbench.cmd").exists())

    def release(self, build_id, accepted=True):
        payload = self.root / build_id
        (payload / "python").mkdir(parents=True)
        (payload / "python/python.exe").write_bytes(b"runtime fixture")
        metadata = {
            "schema": 1,
            "platform": "win-x64",
            "build_id": build_id,
            "runtime": {"python_version": "3.12.16"},
            "acceptance": {
                "build_id": build_id,
                "native_windows": accepted,
                "report": "passed",
                "report_total": 1400,
                "output_workbooks": 6,
                "payload_unchanged": True,
                "python_version": "3.12.16",
            },
        }
        (payload / "release.json").write_text(json.dumps(metadata))
        archive = payload.parent / (build_id + ".zip")
        archive_release(payload, archive)
        return archive

    def pointer(self):
        return json.loads((self.feed / "current.json").read_text())

    def test_publishing_while_previous_release_is_open_preserves_it_and_sandbox_data(
        self,
    ):
        first = self.release("0.1.0-a")
        publish_release(first, self.feed)
        old = self.feed / "releases/0.1.0-a/workbench-win-x64.zip"
        original = old.read_bytes()
        sandbox = self.root / "analyst sandbox"
        sandbox.mkdir()
        (sandbox / "settings.json").write_text('{"default_location":"local"}')
        with old.open("rb") as running_version:
            result = publish_release(self.release("0.1.0-b"), self.feed)
            self.assertEqual(running_version.read(), original)
        self.assertEqual(self.pointer()["build_id"], "0.1.0-b")
        self.assertEqual(result, self.pointer())
        self.assertEqual(old.read_bytes(), original)
        self.assertEqual(
            (sandbox / "settings.json").read_text(), '{"default_location":"local"}'
        )

    def test_duplicate_build_id_never_replaces_a_release(self):
        archive = self.release("0.1.0-a")
        publish_release(archive, self.feed)
        before = self.pointer()
        with self.assertRaises(FileExistsError):
            publish_release(archive, self.feed)
        self.assertEqual(self.pointer(), before)

    def test_interrupted_upload_leaves_previous_pointer_and_removes_partial_release(
        self,
    ):
        publish_release(self.release("0.1.0-a"), self.feed)
        new = self.release("0.1.0-b")

        def interrupted(source, destination):
            destination.write(b"partial")
            raise OSError("transfer interrupted")

        with (
            patch("report_workbench.releases.shutil.copyfileobj", interrupted),
            self.assertRaises(OSError),
        ):
            publish_release(new, self.feed)
        self.assertEqual(self.pointer()["build_id"], "0.1.0-a")
        self.assertFalse((self.feed / "releases/0.1.0-b").exists())

    def test_corrupt_copy_never_becomes_current(self):
        publish_release(self.release("0.1.0-a"), self.feed)
        new = self.release("0.1.0-b")

        def corrupted(source, destination):
            destination.write(source.read() + b"corrupt")

        with (
            patch("report_workbench.releases.shutil.copyfileobj", corrupted),
            self.assertRaisesRegex(ValueError, "checksum"),
        ):
            publish_release(new, self.feed)
        self.assertEqual(self.pointer()["build_id"], "0.1.0-a")

    def test_corrupt_runtime_member_is_rejected_even_when_release_metadata_is_readable(
        self,
    ):
        publish_release(self.release("0.1.0-a"), self.feed)
        original = self.release("0.1.0-b")
        damaged = self.root / "damaged.zip"
        with (
            ZipFile(original) as source,
            ZipFile(damaged, "w", compression=ZIP_STORED) as target,
        ):
            for name in source.namelist():
                target.writestr(name, source.read(name))
        data = bytearray(damaged.read_bytes())
        with ZipFile(damaged) as package:
            offset = package.getinfo("python/python.exe").header_offset
        filename_length, extra_length = struct.unpack_from("<HH", data, offset + 26)
        data[offset + 30 + filename_length + extra_length] ^= 1
        damaged.write_bytes(data)
        with self.assertRaises(ValueError):
            publish_release(damaged, self.feed)
        self.assertEqual(self.pointer()["build_id"], "0.1.0-a")

    def test_rollback_verifies_the_retained_archive_before_switching(self):
        publish_release(self.release("0.1.0-a"), self.feed)
        publish_release(self.release("0.1.0-b"), self.feed)
        old = self.feed / "releases/0.1.0-a/workbench-win-x64.zip"
        original = old.read_bytes()
        old.write_bytes(b"damaged")
        with self.assertRaises(ValueError):
            select_release("0.1.0-a", self.feed)
        self.assertEqual(self.pointer()["build_id"], "0.1.0-b")
        old.write_bytes(original)
        selected = select_release("0.1.0-a", self.feed)
        self.assertEqual(selected, self.pointer())
        self.assertEqual(selected["build_id"], "0.1.0-a")

    def test_another_publication_is_rejected_while_the_feed_lock_is_held(self):
        self.feed.mkdir()
        archive = self.release("0.1.0-a")
        with (
            publication_lock(self.feed),
            self.assertRaisesRegex(ValueError, "publication"),
        ):
            publish_release(archive, self.feed)
        self.assertFalse((self.feed / "current.json").exists())

    def test_native_acceptance_is_required_before_publication(self):
        with self.assertRaisesRegex(ValueError, "acceptance"):
            publish_release(self.release("0.1.0-a", accepted=False), self.feed)
        self.assertFalse((self.feed / "current.json").exists())

    def test_unsafe_archive_members_are_rejected_before_publication(self):
        archive = self.release("0.1.0-a")
        with ZipFile(archive, "a") as package:
            package.writestr("../escape.txt", b"outside")
        with self.assertRaises(ValueError):
            publish_release(archive, self.feed)
        self.assertFalse((self.feed / "current.json").exists())
