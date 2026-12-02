"""Generated paths must be predictable and confined on Windows."""

import tempfile
import unittest
from pathlib import Path

from report_workbench.output_layout import OutputPolicy
from tests.report_helpers import directory_link


class OutputLayoutTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_default_and_reordered_layouts_keep_explicit_stage_and_shared_scope(self):
        policy = OutputPolicy.from_settings(self.root, {})
        self.assertEqual(
            policy.directory("monthly_sales", "2026-12", "reports"),
            self.root / "output/monthly_sales/2026-12/reports",
        )
        custom = OutputPolicy(self.root / "custom", r"{period}\{report}\{stage}")
        self.assertEqual(
            custom.directory("quarterly_sales", "2026-12", "inputs", "shared"),
            self.root / "custom/shared/2026-12/quarterly_sales/inputs",
        )
        self.assertFalse(
            (self.root / "output").exists(), "Preview must not create folders"
        )

    def test_invalid_templates_and_windows_names_are_rejected(self):
        for template in (
            "",
            "{report}/{stage}",
            "{report}/{period}/{stage}/{report}",
            "{report}/{period}/{unknown}",
            "../{report}/{period}/{stage}",
            "/{report}/{period}/{stage}",
            r"C:\{report}\{period}\{stage}",
            "{report}//{period}/{stage}",
            "CON/{report}/{period}/{stage}",
            "exports. /{report}/{period}/{stage}",
            "{report}/{period}/prefix-{stage}",
            "bad:name/{report}/{period}/{stage}",
        ):
            with self.subTest(template=template), self.assertRaises(ValueError):
                OutputPolicy(self.root / "output", template)
        with self.assertRaises(ValueError):
            OutputPolicy.from_settings(self.root, {"output_root": "relative/folder"})

    def test_invalid_period_report_stage_and_location_are_rejected(self):
        policy = OutputPolicy.from_settings(self.root, {})
        for args in (
            ("../escape", "2026-12", "reports", "local"),
            ("CON", "2026-12", "reports", "local"),
            ("sales", "2026-13", "reports", "local"),
            ("sales", "2026-12", "../escape", "local"),
            ("sales", "2026-12", "reports", "outside"),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                policy.directory(*args)

    def test_junctions_cannot_redirect_output_to_a_different_period(self):
        policy = OutputPolicy.from_settings(self.root, {})
        target = self.root / "output/sales/2026-11"
        target.mkdir(parents=True)
        directory_link(self.root / "output/sales/2026-12", target)
        with self.assertRaisesRegex(ValueError, "redirect|escapes"):
            policy.directory("sales", "2026-12", "reports")

    def test_layout_leaves_room_for_windows_file_names(self):
        policy = OutputPolicy(
            self.root / "output", "a" * 240 + "/{report}/{period}/{stage}"
        )
        with self.assertRaisesRegex(ValueError, "long|length"):
            policy.directory("sales", "2026-12", "reports")
