"""A packaged report must run dbt through its own interpreter after relocation."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import duckdb

from my_project.dbt_cli import run_model
from tests.report_helpers import BUNDLE, raw_component, workspace


class DbtCliTest(unittest.TestCase):
    def test_packaged_cli_entry_runs_dbt_once_without_runpy_warnings(self):
        result = subprocess.run(
            [sys.executable, "-m", "my_project.dbt_cli", "--version"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Core:", result.stdout)
        self.assertIn("duckdb", result.stdout)
        self.assertNotIn("RuntimeWarning", result.stderr)

    def test_real_model_runs_without_a_dbt_executable_on_path(self):
        with tempfile.TemporaryDirectory(prefix="report runtime ") as directory:
            root = Path(directory)
            project = root / "relocated project"
            shutil.copytree(BUNDLE / "dbt", project)
            target = workspace(root)
            raw_component().run(target, "raw")
            artifacts = root / "separate artifacts"
            with patch.dict(os.environ, {"PATH": str(root / "empty-path")}):
                manifest, results = run_model(
                    project,
                    artifacts,
                    "summary",
                    {
                        "duckdb_path": str(target.database_path),
                        "partition_start": "2026-10-01",
                        "partition_end": "2026-11-01",
                    },
                )
            self.assertEqual(results["results"][0]["status"], "success")
            model = manifest["nodes"][results["results"][0]["unique_id"]]
            self.assertEqual(model["alias"], "regional_sales")
            with duckdb.connect(str(target.database_path), read_only=True) as db:
                self.assertEqual(
                    db.execute(
                        "select sum(sales_amount) from processed.regional_sales"
                    ).fetchone(),
                    (1400,),
                )
            self.assertTrue((artifacts / "manifest.json").is_file())
            self.assertTrue((artifacts / "logs/dbt.log").is_file())
            self.assertFalse((project / "target").exists())
            self.assertFalse((project / "logs").exists())


if __name__ == "__main__":
    unittest.main()
