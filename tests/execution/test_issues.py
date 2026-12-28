"""Public issues must be useful even when the original exception is private."""

import errno
import unittest
from dataclasses import asdict
from unittest.mock import patch

import duckdb
import requests
from dagster_dbt.errors import DagsterDbtCliRuntimeError

from report_workbench.components.email_table import select_table
from report_workbench.execution.issues import UNKNOWN_FAILURE, describe_failure
from report_workbench.ingestion.http.client import fetch_json
from report_workbench.ingestion.json_records import json_frame
from tests.support.http_source import URL, response


class FailureTranslationTest(unittest.TestCase):
    def test_wrapped_failure_uses_type_and_never_parses_private_text(self):
        for error, code in (
            (duckdb.CatalogException("secret"), "sql.catalog"),
            (duckdb.BinderException("secret"), "sql.binding"),
            (duckdb.ConversionException("secret"), "sql.conversion"),
            (duckdb.ParserException("secret"), "sql.syntax"),
            (DagsterDbtCliRuntimeError(description="secret"), "sql.dbt_failed"),
            (OSError(errno.ENOSPC, "secret"), "file.disk_full"),
        ):
            with self.subTest(code=code):
                wrapped = RuntimeError("secret")
                wrapped.__cause__ = error
                issue = describe_failure(wrapped)
                self.assertEqual(issue.code, code)
                self.assertTrue(issue.suggestion)
                self.assertNotIn("secret", str(asdict(issue)))
        unknown = ValueError("HTTP 401 SQL syntax error secret")
        unknown.__cause__ = unknown
        self.assertEqual(describe_failure(unknown), UNKNOWN_FAILURE)

    def test_api_transport_issues_do_not_expose_the_request_or_response(self):
        for result, code, retryable in (
            (requests.Timeout("secret"), "api.timeout", True),
            (requests.ConnectionError("secret"), "api.connection", True),
            (response(b"secret", status=401), "api.access_denied", False),
            (response(status=429), "api.rate_limit", True),
            (response(status=503), "api.http_status", True),
            (response(b"secret"), "api.invalid_json", False),
            (response(b'{"next":"secret"}'), "api.pagination", False),
        ):
            with (
                self.subTest(code=code),
                patch("requests.adapters.HTTPAdapter.send", side_effect=[result]),
                self.assertRaises(ValueError) as caught,
            ):
                fetch_json(URL, {"token": "secret"}, auth=None)
            issue = describe_failure(caught.exception)
            self.assertEqual(issue.code, code)
            self.assertEqual(issue.retryable, retryable)
            self.assertNotIn("secret", str(asdict(issue)))
            self.assertNotIn(URL, str(asdict(issue)))
            self.assertIsNone(caught.exception.__context__)

    def test_api_shape_and_conversion_issues_point_to_the_correct_control(self):
        for data, path, fields, code, target in (
            ({"secret": []}, "rows", None, "api.rows", "records_path"),
            ([], "", None, "api.empty", "fields"),
            ([{"secret": 2}], "", {"x": "INTEGER"}, "api.field_missing", "fields"),
            ([{"x": "secret"}], "", {"x": "INTEGER"}, "api.conversion", "fields"),
        ):
            with self.subTest(code=code), self.assertRaises(ValueError) as caught:
                json_frame(data, path, fields)
            issue = describe_failure(caught.exception)
            self.assertEqual((issue.code, issue.field_path), (code, target))
            self.assertNotIn("secret", str(asdict(issue)))

    def test_email_table_issues_do_not_include_headers_or_message_text(self):
        table = b"<table><tr><td>secret</td></tr><tr><td>1</td></tr></table>"
        for header, occurrence, code, field in (
            ("other", None, "email.table_missing", "required_headers"),
            ("secret", None, "email.table_ambiguous", "occurrence"),
            ("secret", 3, "email.occurrence", "occurrence"),
        ):
            with self.subTest(code=code), self.assertRaises(ValueError) as caught:
                select_table(table + table, [header], None, occurrence)
            issue = describe_failure(caught.exception)
            self.assertEqual((issue.code, issue.field_path), (code, field))
            self.assertNotIn("secret", str(asdict(issue)))
