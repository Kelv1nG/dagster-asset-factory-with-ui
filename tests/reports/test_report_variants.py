"""Exercise variant execution through Dagster and the persisted workbench state."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dagster as dg
import duckdb
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from report_workbench.api.app import create_app
from report_workbench.dagster_backend.history import RunProjection
from report_workbench.dagster_backend.models import UpstreamRebuildRequired
from report_workbench.domain.periods import ReportPeriod
from report_workbench.domain.variants import validate_variants
from report_workbench.execution.context import native_partition_tags
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.delivery import DeliveryStore, resolve_delivery_path
from report_workbench.outputs.layout import OutputPolicy
from report_workbench.outputs.settings import validate_policy
from report_workbench.reports.period_headers import resolve_report_filename
from tests.report_helpers import SeededWorkspace
from tests.support.definitions import load_report


class ReportVariantsTest(unittest.TestCase):
    def test_variant_keys_and_native_partition_tags(self):
        self.assertEqual(
            validate_variants(["A", "eu-west", "v2_test"]), ("A", "eu-west", "v2_test")
        )
        for keys in (["A", "a"], ["../x"], ["A|B"], ["CON"], ["a" * 65], [42]):
            with self.subTest(keys=keys), self.assertRaises(ValueError):
                validate_variants(keys)
        self.assertEqual(
            native_partition_tags("2026-10"), {"dagster/partition": "2026-10-01"}
        )
        tags = native_partition_tags("2026-10", "A")
        self.assertEqual(tags["dagster/partition"], "2026-10-01|A")
        self.assertEqual(tags["dagster/partition/period"], "2026-10-01")
        self.assertEqual(tags["dagster/partition/variant"], "A")
        for period, start in (
            ("2026-10-03", "2026-10-03"),
            ("2026-Q4", "2026-10-01"),
            ("2026", "2026-01-01"),
        ):
            self.assertEqual(
                native_partition_tags(period, "B")["dagster/partition"], f"{start}|B"
            )

    def test_filename_resolves_variant_and_period_together(self):
        period = ReportPeriod.parse("2026-10")
        filename = "Sales_{{ run.variant }}_{{ reporting_period.calendar_end:YYYY-MM-DD }}.xlsx"
        self.assertEqual(
            resolve_report_filename(filename, period, variant="B"),
            "Sales_B_2026-10-31.xlsx",
        )
        with self.assertRaisesRegex(ValueError, "requires a selected variant"):
            resolve_report_filename(filename, period)
        with self.assertRaisesRegex(ValueError, "unsupported placeholder"):
            resolve_report_filename("Sales_{{ run.unknown }}.xlsx", period, variant="B")

    def test_native_assets_use_variant_inputs_database_and_report_bindings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def write_source(variant, value):
                book = Workbook()
                book.active.title = variant
                book.active.append(["quantity"])
                book.active.append([value])
                book.save(root / f"source-{variant}-Oct.xlsx")
                book.close()

            for variant, quantity in (("A", 10), ("B", 20)):
                write_source(variant, quantity)
            template = Workbook()
            template.active.append(
                [
                    "{{ run.variant }}",
                    "{{ inputs.sales[0].quantity }}",
                    "{{ run.quarter.label }}",
                ]
            )
            template.save(root / "template.xlsx")
            template.close()
            defs = load_report(
                root,
                report_id="sales",
                variants=["A", "B"],
                sources={
                    "pack": {
                        "path": 'source-{{ run.variant }}-{{ run.period.calendar_end | date("MMM") }}.xlsx'
                    }
                },
                steps={
                    "raw": {
                        "type": "excel_table",
                        "source": "pack",
                        "sheet": "{{ run.variant }}",
                        "columns": ["quantity"],
                        "target_table": "inputs.sales",
                    },
                    "report": {
                        "type": "excel_report",
                        "depends_on": ["raw"],
                        "template_path": "template.xlsx",
                        "output_filename": 'sales_{{ run.quarter.key }}_{{ run.period.business_end | date("YYYYMMDD") }}.xlsx',
                    },
                },
            )
            with patch.dict(
                os.environ, {"REPORT_WORKSPACE_ROOT": str(root / "workspaces")}
            ):
                for variant, assets in (
                    ("A", None),
                    ("B", None),
                    ("A", ["sales/report"]),
                ):
                    result = dg.materialize(
                        defs.assets,
                        selection=assets,
                        partition_key=dg.MultiPartitionKey(
                            {"period": "2026-10-01", "variant": variant}
                        ),
                    )
                    self.assertTrue(result.success)

            for variant, quantity in (("A", 10), ("B", 20)):
                database = (
                    root
                    / "workspaces"
                    / "sales"
                    / "2026-10"
                    / f"variant={variant}"
                    / "data.duckdb"
                )
                with duckdb.connect(str(database), read_only=True) as connection:
                    self.assertEqual(
                        connection.execute(
                            "select quantity from inputs.sales"
                        ).fetchone(),
                        (quantity,),
                    )
                output = (
                    root
                    / "storage"
                    / f"variant={variant}"
                    / "reports"
                    / "2026-10"
                    / "sales_2026-Q4_20261030.xlsx"
                )
                book = load_workbook(output, read_only=True)
                try:
                    self.assertEqual(
                        tuple(book.active.values), ((variant, quantity, "Q4 2026"),)
                    )
                finally:
                    book.close()
            self.assertFalse(
                (root / "workspaces" / "sales" / "2026-10" / "data.duckdb").exists()
            )

    def test_failed_variant_has_its_own_asset_status_and_rebuild_gate(self):
        config = {
            "steps": {
                "raw": {"type": "excel_table"},
                "report": {"type": "excel_report", "depends_on": ["raw"]},
            }
        }
        entry = {"report_id": "sales", "report_location": "local", "month": "2026-10"}
        with tempfile.TemporaryDirectory() as directory:
            projection = RunProjection(Path(directory))
            for variant, status in (("A", "SUCCESS"), ("B", "FAILURE")):
                projection.record(
                    {**entry, "variant": variant, "id": variant, "status": status},
                    [
                        {
                            "step_key": "sales__raw",
                            "event_type": f"STEP_{status}",
                            "time": 5,
                        }
                    ],
                )
            self.assertEqual(
                projection.nodes({**entry, "variant": "A"}), {"raw": "SUCCESS"}
            )
            self.assertEqual(
                projection.nodes({**entry, "variant": "B"}), {"raw": "FAILURE"}
            )
            projection.assert_reusable(
                "sales", "local", "2026-10", config, "report", variant="A"
            )
            with self.assertRaises(UpstreamRebuildRequired):
                projection.assert_reusable(
                    "sales", "local", "2026-10", config, "report", variant="B"
                )

    def test_stage_first_layout_and_deliveries_isolate_identical_filenames(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "share").mkdir()
            policy = OutputPolicy(root / "output", "{stage}/{report}/{period}")
            artifacts = ArtifactStore(root)
            delivery = DeliveryStore(root)
            for variant in (None, "A", "B"):
                path = policy.file_path(
                    "sales", "2026-10", "reports", "sales.xlsx", variant=variant
                )
                path.parent.mkdir(parents=True)
                path.write_bytes(str(variant).encode())
                launch_id = str(variant).encode().hex().ljust(32, "0")
                (receipt,) = artifacts.publish(
                    policy,
                    "sales",
                    "2026-10",
                    "local",
                    "report",
                    launch_id,
                    [("reports", path)],
                    variant=variant,
                )
                destination = resolve_delivery_path(
                    str(root / "share" / "{period}"),
                    "2026-10",
                    "sales.xlsx",
                    variant=variant,
                )
                result = delivery.deliver(receipt, destination, create_period=True)
                self.assertEqual(result["status"], "delivered", result.get("error"))
                self.assertEqual(destination.read_bytes(), str(variant).encode())
                self.assertEqual(
                    artifacts.outputs("sales", "2026-10", run_id=launch_id)[0]["path"],
                    str(path),
                )
            self.assertEqual((root / "share/2026-10/sales.xlsx").read_bytes(), b"None")
            self.assertEqual(
                (root / "share/2026-10/variant=A/sales.xlsx").read_bytes(), b"A"
            )
            self.assertEqual(
                (root / "share/2026-10/variant=B/sales.xlsx").read_bytes(), b"B"
            )
            self.assertEqual(len(artifacts.outputs("sales", "2026-10")), 1)

    def test_preflight_checks_the_selected_variants_concrete_folders(self):
        with tempfile.TemporaryDirectory(prefix="var-") as directory:
            root = Path(directory)
            workspace = SeededWorkspace(root)
            name, long_key = "monthly_sales", "B" * 64
            try:
                configuration = workspace.report(name)["configuration"]
                configuration["variants"] = ["A", long_key]
                output = root / ("x" * (190 - len(str(root))))
                settings = {**workspace.library.settings, "output_root": str(output)}
                options = {"focus": (name, "local"), "draft": configuration}
                validate_policy(
                    workspace.library, settings, ("2026-10",), **options, variant="A"
                )
                with self.assertRaisesRegex(ValueError, "too long"):
                    validate_policy(
                        workspace.library,
                        settings,
                        ("2026-10",),
                        **options,
                        variant=long_key,
                    )
            finally:
                workspace.close()

    def test_workbench_launch_and_archived_files_use_the_concrete_variant(self):
        with tempfile.TemporaryDirectory(prefix="var-") as directory:
            root = Path(directory)
            workspace = SeededWorkspace(root)
            report, period = "monthly_sales", "2026-10"
            try:
                draft = workspace.report(report)
                draft["configuration"]["variants"] = ["A", "B"]
                workspace.save(report, draft)
                with TestClient(
                    create_app(workspace), raise_server_exceptions=False
                ) as client:
                    request = {
                        "report_id": report,
                        "month": period,
                        "asset_id": "source:sales_pack",
                    }
                    invalid = client.post("/api/runs", json=request)
                    self.assertEqual(invalid.status_code, 400, invalid.text)
                    response = client.post(
                        "/api/runs", json={**request, "variant": "B"}
                    )
                    if response.status_code != 200:
                        log = root / "execution" / "service.log"
                        self.fail(
                            log.read_text(encoding="utf-8", errors="replace")[-6000:]
                            if log.is_file()
                            else response.text
                        )
                    launch = response.json()
                    run = workspace.wait_for_run(launch["id"])
                    self.assertEqual(run["status"], "SUCCESS", run.get("console"))
                    self.assertEqual(run["variant"], "B")
                    self.assertEqual(run["partition_key"], "2026-10-01|B")

                    query = {"report": report, "month": period}
                    files = client.get(
                        "/api/outputs", params={**query, "variant": "B"}
                    ).json()
                    self.assertEqual(len(files), 1)
                    self.assertEqual(files[0]["variant"], "B")
                    self.assertIn("variant=B", Path(files[0]["path"]).parts)
                    self.assertEqual(
                        client.get(
                            "/api/outputs", params={**query, "variant": "A"}
                        ).json(),
                        [],
                    )

                    draft = workspace.report(report)
                    draft["configuration"]["variants"] = ["A"]
                    workspace.save(report, draft)
                    history = client.get(
                        "/api/outputs", params={**query, "run_id": launch["id"]}
                    )
                    self.assertEqual(history.json(), files)
                    mismatch = client.get(
                        "/api/outputs",
                        params={
                            **query,
                            "run_id": launch["id"],
                            "variant": "A",
                        },
                    )
                    self.assertEqual(mismatch.status_code, 400)
            finally:
                workspace.close()
