import json
import tempfile
import traceback
import unittest
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import duckdb
from openpyxl import load_workbook

from report_workbench.components.api_table import ApiTableStep
from report_workbench.execution.context import ReportWorkspace
from report_workbench.ingestion.http.records import api_frame, select_records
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
    def test_api_frame(self):
        for wrapper in (
            ORDERS,
            {"data": ORDERS},
            {"items": ORDERS},
            {"results": ORDERS},
            {"value": ORDERS},
            {"data": {"items": ORDERS}},
        ):
            with self.subTest(wrapper=wrapper):
                frame = api_frame(wrapper, "", None)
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
            api_frame(payload, "data.orders", None).frame.rows(), [("A1", 2), ("A2", 5)]
        )
        result = api_frame(
            [{"x": 1}, {"x": Decimal("2.5"), "ok": False, "none": None}], "", None
        )
        self.assertEqual(result.frame.rows(), [(1.0, None, None), (2.5, False, None)])
        value = Decimal("123456789012345.1234")
        projected = api_frame(
            [{"x": value, "obj": {"y": value}, "skip": []}],
            "",
            {"obj": "JSON", "x": "DECIMAL(19,4)"},
        )
        self.assertEqual(projected.frame.row(0), ('{"y":123456789012345.1234}', value))

    def test_api_frame_rejects_ambiguous_rows(self):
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
                    api_frame(data, path, fields)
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
        self.step = ApiTableStep(
            url=URL,
            target_table="inputs.orders",
            params={
                "from": "{{ reporting_period.calendar_start:YYYY-MM-DD }}",
                "to": "{{ reporting_period.calendar_end:YYYY-MM-DD }}",
                "region": "{{ run.variant }}",
            },
        )

    def run_data(self, data):
        with patch(
            "requests.adapters.HTTPAdapter.send",
            return_value=response(json.dumps(data).encode()),
        ) as send:
            meta = self.step.run(self.workspace, "orders")
            self.assertEqual(
                send.call_args.args[0].url,
                self.step.url + "?from=2026-12-01&to=2026-12-31&region=East",
            )
            return meta

    def test_configured_url_is_used_immediately(self):
        for url in (URL, "https://elsewhere.example.com:8443/v2/orders"):
            with self.subTest(url=url):
                self.step = self.step.model_copy(update={"url": url})
                self.assertEqual(self.run_data(ORDERS)["row_count"], 2)
        self.assertEqual(
            list(self.local.iterdir()), [self.local / "api_authenticator.py"]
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
                api_frame(data, "", None)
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
            "report_workbench.components.api_table.publish_input",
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
                self.step.run(self.workspace, "orders")
        for bad in ([], {"items": [], "results": []}, [{"x": 1}, {"x": "text"}]):
            with self.assertRaises(ValueError):
                self.run_data(bad)
        with (
            patch(
                "requests.adapters.HTTPAdapter.send", return_value=response(status=401)
            ),
            self.assertRaisesRegex(ValueError, "401"),
        ):
            self.step.run(self.workspace, "orders")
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
