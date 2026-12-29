import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from report_workbench.outputs.layout import STAGES, OutputPolicy
from report_workbench.outputs.monitoring import write_summary
from tests.report_helpers import directory_link


class MonitoringOutputTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.policy = OutputPolicy(self.root / "output")
        self.folder = self.policy.root / "sales" / "2026-10" / "monitoring"
        self.latest = self.folder / "latest_asset_checks.json"

    def write(self, index=1, **changes):
        summary = {
            "schema_version": 1,
            "launch_id": f"{index:032x}",
            "report_id": "sales",
            "period": "2026-10",
            "location": "local",
            "variant": None,
            "scope": "full",
            "execution": {"submitted_at": f"2026-10-0{index}T09:00:00Z"},
            "checks": [{"name": "total"}],
        }
        summary.update(changes)
        write_summary(self.root, self.policy, summary, latest=True)

    def test_latest_full_attempt(self):
        self.write(2)
        before = self.latest.read_bytes()
        for i, scope in enumerate(["check", "asset", "selected"], 3):
            self.write(i, scope=scope)
        self.write(1)
        self.assertEqual(len(list((self.folder / "history").glob("*.json"))), 5)
        self.assertEqual(before, self.latest.read_bytes())
        self.assertIn(b'  "launch_id":', before)
        with patch("report_workbench.outputs.monitoring.write_runtime_state") as writer:
            self.write(2)
            writer.assert_not_called()
        self.write(6, checks=[])
        self.assertFalse(self.latest.exists())
        self.assertEqual(len(list((self.folder / "history").glob("*.json"))), 5)

    def test_no_checks_or_foreign_file(self):
        self.write(checks=[])
        self.assertFalse(self.folder.exists())
        self.folder.mkdir(parents=True)
        self.latest.write_text("personal file")
        with self.assertRaises(ValueError):
            self.write()
        self.assertEqual(self.latest.read_text(), "personal file")

    def test_modified_file_preserved_on_cleanup(self):
        self.write()
        self.latest.write_text("{}")
        with self.assertRaises(ValueError):
            self.write(2, checks=[])
        self.assertEqual(self.latest.read_text(), "{}")

    def test_another_sandbox_cannot_clear_or_replace_summary(self):
        self.write()
        original = self.latest.read_bytes()
        self.root = self.root / "another"
        with self.assertRaisesRegex(ValueError, "another sandbox"):
            self.write(2, checks=[])
        with self.assertRaisesRegex(ValueError, "another sandbox"):
            self.write(2)
        self.assertEqual(self.latest.read_bytes(), original)

    def test_history_length_checked_before_creating_files(self):
        self.policy = OutputPolicy(self.root / ("a" * (215 - len(str(self.root)))))
        with self.assertRaisesRegex(ValueError, "too long"):
            self.write()
        self.assertFalse(self.policy.root.exists())

    def test_shared_and_variant_layout(self):
        self.policy = OutputPolicy(self.root / "output", "{period}/{stage}/{report}")
        self.assertNotIn("monitoring", STAGES)
        for variant in ("North", "South"):
            self.write(location="shared", variant=variant)
            path = (
                self.policy.root
                / "shared"
                / "2026-10"
                / f"variant={variant}"
                / "monitoring"
                / "sales"
                / self.latest.name
            )
            self.assertEqual(json.loads(path.read_text())["variant"], variant)
        self.assertFalse(self.latest.exists())

    def test_redirected_history(self):
        dest = self.root / "foreign"
        dest.mkdir()
        self.folder.mkdir(parents=True)
        directory_link(self.folder / "history", dest)
        with self.assertRaises(ValueError):
            self.write()
        self.assertEqual(list(dest.iterdir()), [])
