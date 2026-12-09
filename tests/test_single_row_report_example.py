"""Exercise the small workbook-to-row-report example as shipped."""

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import yaml
from openpyxl import load_workbook

from report_workbench.components.dbt_table import DbtTableStep
from report_workbench.components.excel_report import ExcelReportStep
from report_workbench.components.excel_table import ExcelTableStep
from report_workbench.report_sources import ReportSource
from report_workbench.report_workspace import PROJECT_ROOT, ReportWorkspace

BUNDLE = PROJECT_ROOT / "src/report_workbench/examples/single_row_report"


class SingleRowReportExampleTest(unittest.TestCase):
    def test_template_has_one_row_binding_for_all_three_fields(self):
        config = yaml.safe_load((BUNDLE / "defs.yaml").read_text())["attributes"]
        template_path = BUNDLE / config["steps"]["report"]["template_path"]
        template = load_workbook(template_path, read_only=True)
        try:
            sheet = template["Region Snapshot"]
            self.assertEqual(
                [sheet[cell].value for cell in ("C6", "C7", "C8")],
                [
                    "{{ selected_region.actual_sales }}",
                    "{{ selected_region.sales_target }}",
                    "{{ selected_region.variance }}",
                ],
            )
        finally:
            template.close()

    def test_extract_filter_and_render_three_fields_from_one_row_binding(self):
        config = yaml.safe_load((BUNDLE / "defs.yaml").read_text())["attributes"]
        report_config = config["steps"]["report"]
        self.assertEqual(report_config["depends_on"], ["selected_region"])
        self.assertEqual(
            report_config["row_bindings"],
            {"selected_region": "SELECT * FROM processed.selected_region"},
        )
        self.assertFalse(report_config.get("table_bindings"))
        self.assertFalse(report_config.get("scalar_bindings"))
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT) as root:
            workspace = ReportWorkspace(
                Path(root),
                config["report_id"],
                datetime(2026, 10, 1, tzinfo=UTC),
                datetime(2026, 11, 1, tzinfo=UTC),
                storage_path=Path(root) / "published",
            )
            source_name, source_config = next(iter(config["sources"].items()))
            ReportSource.model_validate(source_config).fetch(
                workspace, source_name, base_path=BUNDLE
            )

            raw = ExcelTableStep.model_validate(config["steps"]["raw"])
            extracted = raw.run(workspace, "raw", base_path=BUNDLE)
            self.assertEqual(extracted["row_count"], 3)

            selected = DbtTableStep.model_validate(config["steps"]["selected_region"])
            transformed = selected.run(workspace, "selected_region", base_path=BUNDLE)
            self.assertEqual(transformed["row_count"], 1)
            with duckdb.connect(str(workspace.database_path), read_only=True) as db:
                self.assertEqual(
                    db.execute(
                        "SELECT region, actual_sales, sales_target, variance "
                        "FROM processed.selected_region"
                    ).fetchall(),
                    [("North", 1250, 1000, 250)],
                )

            report = ExcelReportStep.model_validate(report_config)
            report.run(workspace, "report", base_path=BUNDLE)
            output = load_workbook(
                workspace.report_path("region_snapshot.xlsx"), data_only=True
            )
            try:
                sheet = output["Region Snapshot"]
                self.assertEqual(
                    [sheet[cell].value for cell in ("C6", "C7", "C8")],
                    [1250, 1000, 250],
                )
            finally:
                output.close()


if __name__ == "__main__":
    unittest.main()
