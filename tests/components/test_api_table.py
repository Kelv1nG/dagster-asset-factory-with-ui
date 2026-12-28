import json
import tempfile
import traceback
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import duckdb
from openpyxl import load_workbook

from report_workbench.components.json_table import JsonTableStep
from report_workbench.domain.artifacts import Artifact
from report_workbench.execution.context import ReportWorkspace
from report_workbench.ingestion.json_records import json_frame, select_records
from report_workbench.ingestion.sources import ApiSource
from tests.support.http_source import URL, response

ORDERS = [
    {
        "id": "001",
        "data": {"a": {"b": 1}},
        "items": [{"sku": "x"}, {"sku": "x"}],
        "tags": ["a", "b"],
    },
    {"id": "002", "data": {}, "items": [], "tags": None},
]


class ApiTableTests(unittest.TestCase):
    def test_json_frame(self):
        for wrapper in (
            ORDERS,
            {"data": ORDERS},
            {"items": ORDERS},
            {"results": ORDERS},
            {"value": ORDERS},
            {"data": {"items": ORDERS}},
        ):
            with self.subTest(wrapper=wrapper):
                frame = json_frame(wrapper, "", None)
                self.assertEqual(frame.frame["id"].to_list(), ["001", "002"])
                self.assertEqual(frame.json_columns, ("data", "items", "tags"))
        self.assertEqual(select_records(ORDERS[0], "$"), [ORDERS[0]])
        payload = {
            "data": {
                "orders": [{"id": "A1", "units": 2}, {"id": "A2", "units": 5}],
                "customers": [{}],
            }
        }
        self.assertEqual(
            json_frame(payload, "data.orders", None).frame.rows(),
            [("A1", 2), ("A2", 5)],
        )
        result = json_frame(
            [{"x": 1}, {"x": Decimal("2.5"), "ok": False, "none": None}], "", None
        )
        self.assertEqual(result.frame.rows(), [(1.0, None, None), (2.5, False, None)])
        value = Decimal("123456789012345.1234")
        projected = json_frame(
            [{"x": value, "obj": {"y": value}, "skip": []}],
            "",
            {"obj": "JSON", "x": "DECIMAL(19,4)"},
        )
        self.assertEqual(projected.frame.row(0), ('{"y":123456789012345.1234}', value))

    def test_json_frame_rejects_ambiguous_rows(self):
        for data, path, fields in (
            ({"items": [], "results": []}, "", None),
            ({"data": []}, "missing", None),
            ([{"x": 1}], "", {"z": "VARCHAR"}),
            ([1], "", None),
            ([{}], "", None),
            ([{"x": []}, {"x": 2}], "", None),
            ([{"x": True}, {"x": 2}], "", None),
            ([{"x": 1, "X": 2}], "", None),
            ([{"x": {}}], "", {"x": "INTEGER"}),
            ([], "", None),
            ([{"x": 2**64}], "", None),
            ([{"x": 1}], "", {"x": "JSON"}),
            ([{"x": "sentinel-secret"}], "", {"x": "INTEGER"}),
            ([{"x": "sentinel-secret\x01"}], "", None),
            ([{"sentinel-secret\ufffe": "x"}], "", None),
            ([{"x": Decimal("1e-999")}], "", None),
            ([{"x": "a" * 32768}], "", None),
        ):
            with self.subTest(data=data):
                try:
                    json_frame(data, path, fields)
                except ValueError:
                    self.assertNotIn("sentinel-secret", traceback.format_exc())
                else:
                    self.fail("Expected invalid input to fail")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.local = root / "checkout"
        self.local.mkdir()
        self.enterContext(
            patch(
                "report_workbench.ingestion.http.authentication.private_directory",
                return_value=self.local,
            )
        )
        (self.local / "api_authenticator.py").write_text("AUTH=('test','local')")
        self.workspace = ReportWorkspace(
            root,
            "sales",
            datetime(2026, 12, 1, tzinfo=UTC),
            datetime(2027, 1, 1, tzinfo=UTC),
            storage_path=root / "out",
            variant="East",
        )
        self.workspace.create()
        self.step = JsonTableStep(
            depends_on=["source:feed"], target_table="inputs.orders"
        )
        self.source = ApiSource(
            url=URL,
            params={
                "from": "{{ reporting_period.calendar_start:YYYY-MM-DD }}",
                "to": "{{ reporting_period.calendar_end:YYYY-MM-DD }}",
                "region": "{{ run.variant }}",
            },
        )

    def fetch_and_extract(self):
        result = self.source.fetch(self.workspace, "feed")
        artifact = Artifact("json", Path(str(result["source_path"])))
        return self.step.run(
            replace(self.workspace, inputs={"source:feed": artifact}), "orders"
        )

    def run_data(self, data):
        with patch(
            "requests.adapters.HTTPAdapter.send",
            return_value=response(json.dumps(data).encode()),
        ) as send:
            meta = self.fetch_and_extract()
            self.assertEqual(
                send.call_args.args[0].url,
                self.source.url + "?from=2026-12-01&to=2026-12-31&region=East",
            )
            return meta

    def test_api_source_resolves_quarter_end_and_variant_before_fetch(self):
        workspace = replace(
            self.workspace,
            period_type="quarterly",
            partition_start=datetime(2026, 7, 1, tzinfo=UTC),
            partition_end=datetime(2026, 10, 1, tzinfo=UTC),
        )
        workspace.create()
        source = ApiSource(
            url=URL,
            params={
                "account": "{{ run.variant }}",
                "endDate": "{{ run.period.calendar_end }}",
                "quarter": "{{ run.quarter.key }}",
                "month": '{{ run.quarter.calendar_end | date("MMM") }}',
            },
        )
        with patch(
            "requests.adapters.HTTPAdapter.send",
            return_value=response(json.dumps(ORDERS).encode()),
        ) as send:
            source.fetch(workspace, "feed")
        self.assertEqual(
            send.call_args.args[0].url,
            URL + "?account=East&endDate=2026-09-30&quarter=2026-Q3&month=Sep",
        )

    def test_configured_url_is_used_immediately(self):
        for url in (URL, "https://elsewhere.example.com:8443/v2/orders"):
            with self.subTest(url=url):
                self.source = self.source.model_copy(update={"url": url})
                self.assertEqual(self.run_data(ORDERS)["row_count"], 2)
        self.assertEqual(
            list(self.local.iterdir()), [self.local / "api_authenticator.py"]
        )

    def test_independent_projections_and_expansion(self):
        file = self.workspace.sources_dir / "feed.json"
        self.run_data(ORDERS)
        original = file.read_bytes()

        def extract(**settings):
            return JsonTableStep.model_validate(
                {
                    "target_table": "inputs.detail",
                    "depends_on": ["source:feed"],
                    **settings,
                }
            ).extract(file)

        with patch("requests.adapters.HTTPAdapter.send") as send:
            result = extract(
                fields={
                    "renamed": {"path": ["data", "a", "b"], "type": "INTEGER"},
                    "id": "VARCHAR",
                }
            )
            self.assertEqual(result.frame.rows(), [(1, "001"), (None, "002")])
            fields = {"id": "VARCHAR", "product": {"path": ["items", "sku"]}}
            expanded = extract(expand=["items"], fields=fields)
            self.assertEqual(
                expanded.frame.rows(), [("001", "x"), ("001", "x"), ("002", None)]
            )
            self.assertEqual(expanded.input_rows, 2)
            self.assertEqual(expanded.repeated_bytes, 5)
            self.assertEqual(
                extract(
                    expand=["items"], fields=fields, keep_empty=False, row_limit=2
                ).frame.height,
                2,
            )
            with self.assertRaisesRegex(ValueError, "limit"):
                extract(expand=["items"], fields=fields, row_limit=2)
            self.assertEqual(
                extract(
                    expand=["tags"], fields={"tag": {"path": ["tags"]}}
                ).frame.rows(),
                [("a",), ("b",), (None,)],
            )
            self.assertEqual(extract().json_columns, ("data", "items", "tags"))
            for options in (
                {"expand": ["id"], "fields": {"id": "VARCHAR"}},
                {"expand": ["items"], "fields": {"id": "VARCHAR"}},
                {"fields": {"ID": "VARCHAR", "id": "VARCHAR"}},
            ):
                with self.assertRaises(ValueError):
                    extract(**options)
            with (
                patch("report_workbench.ingestion.json_records.MAX_REPEATED_BYTES", 4),
                self.assertRaisesRegex(ValueError, "parent values"),
            ):
                extract(expand=["items"], fields=fields)
            send.assert_not_called()
        self.assertEqual(file.read_bytes(), original)

    def test_snapshot_preserves_bytes_on_failed_refresh(self):
        body = b'{"accounts":[], "extra": 123456789.0123456789}'
        with patch(
            "requests.adapters.HTTPAdapter.send",
            side_effect=[response(body), response(b'{"bad":1,"bad":2}')],
        ):
            self.source.fetch(self.workspace, "feed")
            with self.assertRaises(ValueError):
                self.source.fetch(self.workspace, "feed")
        self.assertEqual((self.workspace.sources_dir / "feed.json").read_bytes(), body)

    def test_only_one_array_expands_and_literal_keys_survive(self):
        payload = [
            {
                "raw.id": "a",
                "lots": [{"item": {"qty": 1}}, {"item": {"qty": 2}}],
                "tags": ["a", "b"],
            },
            {"raw.id": "b"},
            {"raw.id": "c", "lots": None},
        ]
        self.run_data(payload)
        step = JsonTableStep.model_validate(
            {
                "depends_on": ["source:feed"],
                "target_table": "inputs.lots",
                "expand": ["lots"],
                "fields": {
                    "id": {"path": ["raw.id"]},
                    "units": {"path": ["lots", "item", "qty"], "type": "INTEGER"},
                    "tags": "JSON",
                },
            }
        )
        file = self.workspace.sources_dir / "feed.json"
        self.assertEqual(
            step.extract(file).frame.rows(),
            [
                ("a", 1, '["a","b"]'),
                ("a", 2, '["a","b"]'),
                ("b", None, None),
                ("c", None, None),
            ],
        )
        with (
            patch("report_workbench.ingestion.json_records.MAX_CELLS", 11),
            self.assertRaisesRegex(ValueError, "limit"),
        ):
            step.extract(file)
        with patch("report_workbench.ingestion.json_records.MAX_CELLS", 12):
            self.assertEqual(step.extract(file).frame.height, 4)

    def test_export_failure_does_not_replace_table(self):
        self.run_data(ORDERS)
        with (
            patch(
                "report_workbench.ingestion.tables.export_table",
                side_effect=PermissionError,
            ),
            self.assertRaises(ValueError),
        ):
            self.run_data([{"id": "wrong"}])
        with duckdb.connect(str(self.workspace.database_path)) as db:
            self.assertEqual(
                db.sql("select count(*) from inputs.orders").fetchone(), (2,)
            )

    def test_nested_json_round_trip(self):
        meta = self.run_data(ORDERS)
        self.assertEqual(meta["row_count"], 2)
        with duckdb.connect(str(self.workspace.database_path)) as db:
            self.assertEqual(
                db.sql(
                    "select typeof(items),json_extract_string(data,'$.a.b') from inputs.orders order by id"
                ).fetchall(),
                [("JSON", "1"), ("JSON", None)],
            )
        book = load_workbook(str(meta["preview_path"]))
        rows = list(book.active.values)
        self.assertEqual(json.loads(rows[1][2]), ORDERS[0]["items"])
        self.assertEqual(rows[2], ("002", "{}", "[]", None))
        book.close()

    def test_nested_output_limits(self):
        for data in (
            [{str(i): i} for i in range(1001)],
            [dict.fromkeys(map(str, range(16385)), 1)],
        ):
            with self.assertRaisesRegex(ValueError, "limit"):
                json_frame(data, "", None)
        data = [{"nested": ["x" * size]} for size in (32763, 32764)]
        meta = self.run_data(data)
        self.assertEqual(meta["oversized_json_cells"], 1)
        book = load_workbook(str(meta["preview_path"]))
        self.assertEqual(len(book.active["A2"].value), 32767)
        self.assertIn("DuckDB", book.active["A3"].value)
        book.close()
        with duckdb.connect(str(self.workspace.database_path)) as db:
            self.assertEqual(
                db.sql(
                    "select max(length(nested::varchar)) from inputs.orders"
                ).fetchone(),
                (32768,),
            )

    def test_publisher_errors_exclude_cell_data(self):
        with patch(
            "report_workbench.components.json_table.publish_input",
            side_effect=ValueError("sentinel-secret"),
        ):
            with self.assertRaisesRegex(ValueError, "publish") as caught:
                self.run_data(ORDERS)
            self.assertIsNone(caught.exception.__context__)

    def test_run_preserves_previous_input(self):
        file = Path(self.run_data(ORDERS)["preview_path"])
        original = file.read_bytes()
        for result in (
            response(Link='</p2>; rel="Next alternate"'),
            response(b'[{"a":1e-999}]'),
            response(b'[{"a":"bad\\u0001"}]'),
        ):
            with (
                patch("requests.adapters.HTTPAdapter.send", return_value=result),
                self.assertRaises(ValueError),
            ):
                self.fetch_and_extract()
        for bad in ([], {"items": [], "results": []}, [{"x": 1}, {"x": "text"}]):
            with self.assertRaises(ValueError):
                self.run_data(bad)
        with (
            patch(
                "requests.adapters.HTTPAdapter.send", return_value=response(status=401)
            ),
            self.assertRaisesRegex(ValueError, "401"),
        ):
            self.fetch_and_extract()
        self.assertEqual(file.read_bytes(), original)
        with duckdb.connect(str(self.workspace.database_path)) as db:
            self.assertEqual(
                db.sql("select count(*) from inputs.orders").fetchone(), (2,)
            )
        self.step = self.step.model_copy(update={"fields": {"items": "JSON"}})
        self.assertEqual(self.run_data([])["row_count"], 0)
        book = load_workbook(file)
        self.assertEqual(list(book.active.values), [("items",)])
        book.close()
