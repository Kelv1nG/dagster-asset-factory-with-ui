import io
import traceback
import unittest
from decimal import Decimal
from unittest.mock import patch

import requests

from report_workbench.api_client import fetch_json, origin, validate_url

URL = "https://sales.example.com/v1/orders"


def response(body=b'[{"price":3.25}]', status=200, **headers):
    reply = requests.Response()
    reply.status_code = status
    reply.raw = io.BytesIO(body)
    reply.headers.update(headers)
    return reply


class ClientTests(unittest.TestCase):
    def test_existing_auth_reaches_prepared_request(self):
        calls = []

        def auth(req):
            calls.append(req)
            req.headers["X-Example"] = "test"
            return req

        with patch(
            "requests.adapters.HTTPAdapter.send", side_effect=[response(), response()]
        ) as send:
            for url in (URL, URL + "/pending"):
                self.assertEqual(
                    fetch_json(url, {"a": "hello world"}, auth=auth),
                    [{"price": Decimal("3.25")}],
                )
                req = send.call_args.args[0]
                self.assertIs(req, calls[-1])
                self.assertEqual(req.headers["X-Example"], "test")
                self.assertEqual(req.url, url + "?a=hello+world")
                self.assertEqual(send.call_args.kwargs["timeout"], (5, 30))
                self.assertTrue(send.call_args.kwargs["verify"])
        self.assertEqual(len(calls), 2)

    def test_credential_pair(self):
        with patch(
            "requests.adapters.HTTPAdapter.send", return_value=response()
        ) as send:
            fetch_json(URL, {}, auth=("a", "b"))
            self.assertEqual(
                send.call_args.args[0].headers["Authorization"], "Basic YTpi"
            )

    def test_auth_cannot_change_destination(self):
        def rewrite(req):
            req.url = "https://elsewhere.test/path"
            return req

        with patch(
            "requests.adapters.HTTPAdapter.send", return_value=response()
        ) as send:
            with self.assertRaises(ValueError):
                fetch_json(URL, {}, auth=rewrite)
            send.assert_not_called()

    def test_redirect_body_is_never_buffered(self):
        reply = response(status=302, Location="/more")
        with (
            patch.object(reply.raw, "read", wraps=reply.raw.read) as read,
            patch("requests.adapters.HTTPAdapter.send", return_value=reply),
            self.assertRaisesRegex(ValueError, "302"),
        ):
            fetch_json(URL, {}, auth=("u", "p"))
        read.assert_not_called()
        self.assertTrue(reply.raw.closed)

    def test_auth_errors_are_sanitized(self):
        def broken(req):
            raise RuntimeError("sentinel-secret")

        with patch("requests.adapters.HTTPAdapter.send") as send:
            try:
                fetch_json(URL, {}, auth=broken)
            except ValueError:
                self.assertNotIn("sentinel-secret", traceback.format_exc())
            else:
                self.fail("Missing error")
            send.assert_not_called()

    def test_full_url_is_owned_by_node(self):
        self.assertEqual(
            origin("https://SALES.example.com:443/path"), "https://sales.example.com"
        )
        self.assertEqual(
            origin("https://sales.example.com:8443/path"),
            "https://sales.example.com:8443",
        )
        for url in (
            "orders",
            "//other.com",
            "http://test",
            "https://",
            "https://a:b@test/",
            URL + "?x=1",
            URL + "#a",
            URL + " ",
            URL + "\\",
            "https://test:65536",
            "https://test:0",
            "https://{{ a }}/",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_url(url)

    def test_reject_incomplete_or_invalid_responses(self):
        for result in (
            response(status=302, Location="https://elsewhere.test/"),
            *(response(status=s) for s in (204, 206, 401, 429, 500)),
            response(b'{"x":1,"x":2}'),
            response(b"not-json"),
            response(b"NaN"),
            response(b'{"next":"secret"}'),
            response(b'{"next_cursor":"v"}'),
            response(b'{"has_more":true}'),
            response(Link='<https://example.com/next>; rel="next"'),
            response(Link='</p2>; rel="next alternate"'),
            response(Link='</p2>; rel="Next"'),
            response(b"x" * (10 * 1024 * 1024 + 1)),
            requests.Timeout("sentinel-secret"),
        ):
            with (
                self.subTest(result=result),
                patch(
                    "requests.adapters.HTTPAdapter.send", side_effect=[result]
                ) as send,
            ):
                with self.assertRaises(ValueError) as caught:
                    fetch_json(URL, {}, auth=("u", "p"))
                self.assertEqual(send.call_count, 1)
                self.assertNotIn("secret", str(caught.exception))
                self.assertIsNone(caught.exception.__context__)
