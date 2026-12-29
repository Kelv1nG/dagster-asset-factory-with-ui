"""Source checkout launcher contract, independent of any local workplace packages."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.launch_ui import launch


class LocalAddonsTest(unittest.TestCase):
    def setUp(self):
        parent = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.checkout = parent / "workbench"
        self.checkout.mkdir()
        self.config = self.checkout / "addons.local.json"
        self.plugin = parent / "private plugin"
        self.plugin.mkdir()
        self.manifest = self.plugin / "addons.json"
        self.manifest.write_text('{"version": 1, "addons": []}')
        (self.plugin / "pyproject.toml").touch()
        self.settings: dict = {
            "manifest": "../private plugin/addons.json",
            "packages": ["../private plugin"],
        }
        self.enterContext(patch.dict(os.environ, {"PATH": "test"}, clear=True))
        self.run_process = self.enterContext(patch("tools.launch_ui.subprocess.run"))
        self.run_process.return_value.returncode = 7

    def test_sibling_packages_and_workspace_are_distinct_arguments(self):
        second = self.plugin / "another"
        second.mkdir()
        (second / "pyproject.toml").touch()
        self.settings["packages"].append(str(second))
        self.config.write_text(json.dumps(self.settings), encoding="utf-8-sig")
        args = ["--workspace", "my sandbox", "--no-browser"]
        self.assertEqual(launch(self.checkout, args), 7)
        self.run_process.assert_called_once_with(
            [
                "uv",
                "run",
                "--with-editable",
                str(self.plugin),
                "--with-editable",
                str(second),
                "python",
                "-m",
                "report_workbench",
                *args,
            ],
            cwd=self.checkout,
            env={"PATH": "test", "WORKBENCH_ADDONS_CONFIG": str(self.manifest)},
            check=False,
        )
        self.assertNotIn("WORKBENCH_ADDONS_CONFIG", os.environ)

    def test_absent_file_and_explicit_override_skip_local_setup(self):
        launch(self.checkout, [])
        self.run_process.assert_called_once_with(
            ["uv", "run", "python", "-m", "report_workbench"],
            cwd=self.checkout,
            env=dict(os.environ),
            check=False,
        )
        self.config.write_text("invalid")
        os.environ["WORKBENCH_ADDONS_CONFIG"] = str(self.manifest)
        os.environ["WORKBENCH_ADDONS_SHA256"] = "pinned"
        launch(self.checkout, [])
        self.assertEqual(self.run_process.call_args.kwargs["env"], dict(os.environ))
        self.assertNotIn("--with-editable", self.run_process.call_args.args[0])

    def test_reject_invalid_setup_before_running_uv(self):
        for content, message in [
            ("{", "addons.local.json"),
            ("[]", "addons.local.json"),
            ("{}", "manifest"),
            (json.dumps(dict(self.settings, manifest="absent.json")), "absent.json"),
            (json.dumps(dict(self.settings, packages="bad")), "packages"),
            (json.dumps(dict(self.settings, packages=["  "])), "packages"),
            (json.dumps(dict(self.settings, packages=["../missing"])), "missing"),
            (json.dumps(dict(self.settings, packages=["."])), "pyproject.toml"),
        ]:
            with self.subTest(content=content):
                self.config.write_text(content)
                with self.assertRaisesRegex((TypeError, ValueError), message):
                    launch(self.checkout, [])
        self.run_process.assert_not_called()
