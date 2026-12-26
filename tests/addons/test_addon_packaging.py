"""Check the isolated install paths shared by the Windows packager and app."""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from report_workbench.addons import CONFIG_ENV, HASH_ENV, load_registry
from report_workbench.ui import packaged_ui_root
from tools.build_release import workplace_wheels


class AddOnPackagingTest(unittest.TestCase):
    def test_bundled_manifest_is_loaded_and_verified_without_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "workplace-addons.json"
            manifest.write_text('{"version": 1, "addons": []}', encoding="utf-8")
            digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
            (root / "release.json").write_text(
                json.dumps(
                    {
                        "schema": 1,
                        "build_id": "fixture",
                        "addons_sha256": digest,
                    }
                ),
                encoding="utf-8",
            )
            static = root / "workplace-ui"
            static.mkdir()
            (static / "index.html").write_text("<wb-app></wb-app>", encoding="utf-8")
            with (
                patch("sys.executable", str(root / "python/python.exe")),
                patch.dict(os.environ),
            ):
                os.environ.pop(CONFIG_ENV, None)
                os.environ.pop(HASH_ENV, None)
                self.assertEqual(packaged_ui_root(), static.resolve())
                self.assertEqual(load_registry().path, manifest.resolve())
                self.assertEqual(load_registry().digest, digest)
                manifest.write_text('{"version": 1, "addons":[]}', encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "changed"):
                    load_registry()

    def test_workplace_wheels_cannot_replace_locked_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = root / "internal_example-0.0.1-py3-none-any.whl"
            core = root / "report_workbench-9.9.9-py3-none-any.whl"
            fixture.touch()
            core.touch()
            self.assertEqual(
                workplace_wheels((fixture,), {"report-workbench"}), (fixture.resolve(),)
            )
            with self.assertRaisesRegex(ValueError, "report-workbench"):
                workplace_wheels((core,), {"report-workbench"})
