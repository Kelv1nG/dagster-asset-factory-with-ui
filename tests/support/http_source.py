"""HTTP responses for external source ingestion tests."""

import io

import requests

URL = "https://sales.example.com/v1/orders"


def response(body=b'[{"price":3.25}]', status=200, **headers):
    reply = requests.Response()
    reply.status_code = status
    reply.raw = io.BytesIO(body)
    reply.headers.update(headers)
    return reply
