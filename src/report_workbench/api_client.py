"""One bounded HTTPS request. Never include transport or provider errors in run history."""

import json
from decimal import Decimal
from urllib.parse import urlsplit

import requests

from report_workbench.api_auth import RequestAuth

MAX_BYTES = 10 * 1024 * 1024


def validate_url(url: str) -> str:
    try:
        if all(ord(c) > 32 and not c.isspace() and c not in "\\?#{}" for c in url):
            parts = urlsplit(url)
            if (
                parts.scheme == "https"
                and parts.hostname
                and "@" not in parts.netloc
                and "%" not in parts.netloc
                and parts.port != 0
                and not parts.netloc.endswith(":")
            ):
                normalized = requests.Request("GET", url).prepare().url
                if normalized:
                    return normalized
    except (ValueError, requests.RequestException):
        pass
    raise ValueError("Enter a full HTTPS URL without credentials, query or fragment.")


def origin(url: str) -> str:
    parts = urlsplit(validate_url(url))
    host = parts.hostname
    assert host
    if ":" in host:
        host = f"[{host}]"
    port = f":{parts.port}" if parts.port not in (None, 443) else ""
    return f"https://{host}{port}"


def _unique(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _invalid_number(_: str):
    raise ValueError


def fetch_json(url: str, params: dict[str, str], *, auth: RequestAuth) -> object:
    url = validate_url(url)
    error = "API request failed. Check the endpoint and local authentication."
    try:
        with (
            requests.Session() as session,
            session.get(
                url,
                params=params,
                auth=auth,
                timeout=(5, 30),
                stream=True,
                allow_redirects=False,
            ) as response,
        ):
            if response.status_code != 200:
                error = f"API request failed (HTTP {response.status_code}). Expected a complete HTTP 200 response."
            elif "next" in response.links:
                error = "API returned a page of results. Use a single-page endpoint."
            else:
                data = bytearray()
                for chunk in response.iter_content(64 * 1024):
                    if len(data) + len(chunk) > MAX_BYTES:
                        error = "API response exceeds 10 MiB."
                        break
                    data.extend(chunk)
                else:
                    error = (
                        "Invalid API JSON. Check encoding, duplicate keys and numbers."
                    )
                    payload = json.loads(
                        data.decode("utf-8-sig"),
                        parse_float=Decimal,
                        parse_constant=_invalid_number,
                        object_pairs_hook=_unique,
                    )
                    if isinstance(payload, dict) and (
                        payload.get("next")
                        or payload.get("next_cursor")
                        or payload.get("has_more") is True
                    ):
                        error = "API returned a page of results. Use a single-page endpoint."
                    else:
                        return payload
    except requests.Timeout:
        error = "API request timed out."
    except Exception:  # noqa: BLE001, S110
        # Includes private authenticator errors. Raise outside the handler so
        # Dagster cannot serialize the original exception's context.
        pass
    raise ValueError(error)
