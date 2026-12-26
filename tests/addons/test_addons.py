"""The external workplace manifest is the only source of executable step types."""

import json
import os
import sys
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from report_workbench.addons import CONFIG_ENV, HASH_ENV, load_registry
from report_workbench.runtime.session import runtime_environment

STEP = """
from typing import Literal
from report_workbench.addons import AddOnStep

class FixtureStep(AddOnStep):
    type: Literal["fixture_transform"] = "fixture_transform"
    operation: str = "copy"

    def run(self, workspace, asset_name, base_path):
        return {"operation": self.operation}
"""


class AddOnRegistryTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="wb-addon-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config = self.root / "addons.json"
        package = self.root / "wb_fixture_registry.py"
        package.write_text(STEP, encoding="utf-8")
        self.addCleanup(sys.modules.pop, package.stem, None)
        env = patch.dict(os.environ, {CONFIG_ENV: str(self.config)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(HASH_ENV, None)
        sys.path.insert(0, str(self.root))
        self.addCleanup(sys.path.remove, str(self.root))
        self.addon: dict = {
            "id": "fixture_transform",
            "label": "Fixture transform",
            "backend": "wb_fixture_registry:FixtureStep",
            "settings": [
                {
                    "key": "operation",
                    "label": "Operation",
                    "kind": "select",
                    "required": True,
                    "default": "copy",
                    "options": ["copy", "sum"],
                },
            ],
        }

    def write(self, *entries):
        self.config.write_text(
            json.dumps({"version": 1, "addons": entries}), encoding="utf-8"
        )

    def test_core_can_run_without_configuration(self):
        del os.environ[CONFIG_ENV]
        registry = load_registry()
        self.assertEqual(registry.public(), [])
        self.assertIsNone(registry.digest)

    def test_registration_and_safe_public_descriptor(self):
        self.write(self.addon)
        registry = load_registry()
        transform = registry.resolve("fixture_transform")
        assert transform is not None
        self.assertEqual(transform.__name__, "FixtureStep")
        self.assertEqual(registry.public()[0]["settings"][0]["default"], "copy")
        self.assertNotIn("backend", registry.public()[0])
        self.assertNotIn(str(self.root), json.dumps(registry.public()))

    def test_invalid_entries_never_return_a_partial_registry(self):
        cases = [
            ([self.addon, {**self.addon, "id": "Fixture_Transform"}], "duplicate"),
            ([{**self.addon, "id": "excel_table"}], "reserved"),
            (
                [{**self.addon, "backend": "missing_workbench_fixture:FixtureStep"}],
                "fixture_transform",
            ),
            ([{**self.addon, "id": "different_id"}], "different_id"),
            (
                [
                    {
                        **self.addon,
                        "settings": [{**self.addon["settings"][0], "key": "type"}],
                    }
                ],
                "fixture_transform",
            ),
        ]
        for entries, expected in cases:
            with self.subTest(entries=entries):
                self.write(*entries)
                with self.assertRaisesRegex(ValueError, expected):
                    load_registry()

    def test_worker_environment_pins_absolute_path_and_contents(self):
        self.write(self.addon)
        registry = load_registry()
        with chdir(self.root.parent):
            env = runtime_environment(packaged=False, addons=registry)
        self.assertEqual(Path(env[CONFIG_ENV]), self.config.resolve())
        self.assertEqual(env[HASH_ENV], registry.digest)
        self.write({**self.addon, "label": "Changed after launch"})
        with patch.dict(os.environ, env), self.assertRaisesRegex(ValueError, "changed"):
            load_registry()
        with self.assertRaisesRegex(ValueError, "changed"):
            runtime_environment(packaged=False, addons=registry)
