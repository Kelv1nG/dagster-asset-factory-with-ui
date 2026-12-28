"""One bounded HTTPS request. Never include transport or provider errors in run history."""

import json
from decimal import Decimal
from urllib.parse import urlsplit

import requests

from report_workbench.domain.issues import IssueError, WorkbenchIssue
from report_workbench.ingestion.http.authentication import RequestAuth

MAX_BYTES = 10 * 1024 * 1024

_PAGINATION = WorkbenchIssue(
    "api.pagination",
    "Incomplete API results",
    "API returned a page of results. Use a single-page endpoint.",
    "Choose a URL that returns all rows in one response.",
    field_path="url",
)


def _status_issue(status: int) -> WorkbenchIssue:
    message = (
        f"API request failed (HTTP {status}). Expected a complete HTTP 200 response."
    )
    if status in (401, 403):
        return WorkbenchIssue(
            "api.access_denied",
            "API access denied",
            message,
            "Check local authentication and ask the API owner to confirm access.",
        )
    if status == 429:
        return WorkbenchIssue(
            "api.rate_limit",
            "API request limit reached",
            message,
            "Wait for the service's request limit to reset, then rerun this import.",
            retryable=True,
        )
    temporary = status in (408, 425) or 500 <= status < 600
    return WorkbenchIssue(
        "api.http_status",
        "API did not return the requested data",
        message,
        "Retry later or check the service status."
        if temporary
        else "Check the URL and query parameters. Redirects and partial responses are not followed.",
        retryable=temporary,
        field_path=None if temporary else "url",
    )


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


class _ApiSession(requests.Session):
    def __init__(self, url: str):
        super().__init__()
        self._origin = origin(url)

    def send(self, request: requests.PreparedRequest, **kwargs) -> requests.Response:
        # Requests lets an authenticator replace the entire prepared request.
        if not request.url or origin(request.url.partition("?")[0]) != self._origin:
            raise ValueError("Unexpected API destination.")
        return super().send(request, **kwargs)

    def get_redirect_target(self, resp: requests.Response) -> None:
        # Even with redirects disabled, building Response.next buffers the body.
        return None


def _anonymous(request: requests.PreparedRequest) -> requests.PreparedRequest:
    # Passing auth=None would let Requests attach credentials from netrc.
    return request


def fetch_json(url: str, params: dict[str, str], *, auth: RequestAuth | None) -> object:
    url = validate_url(url)
    issue = WorkbenchIssue(
        "api.request",
        "API request failed",
        "The API request could not be completed.",
        "Check the endpoint and local authentication.",
        field_path="url",
    )
    try:
        with (
            _ApiSession(url) as session,
            session.get(
                url,
                params=params,
                auth=_anonymous if auth is None else auth,
                timeout=(5, 30),
                stream=True,
                allow_redirects=False,
            ) as response,
        ):
            if response.status_code != 200:
                issue = _status_issue(response.status_code)
            elif any(
                "next" in link.get("rel", "").lower().split()
                for link in response.links.values()
            ):
                issue = _PAGINATION
            else:
                data = bytearray()
                for chunk in response.iter_content(64 * 1024):
                    if len(data) + len(chunk) > MAX_BYTES:
                        issue = WorkbenchIssue(
                            "api.response_limit",
                            "API response too large",
                            "API response exceeds 10 MiB.",
                            "Use query parameters to request fewer rows or columns.",
                            field_path="params",
                        )
                        break
                    data.extend(chunk)
                else:
                    issue = WorkbenchIssue(
                        "api.invalid_json",
                        "Invalid API JSON",
                        "The response could not be read as JSON.",
                        "Check that the endpoint returns UTF-8 JSON with unique keys and valid numbers.",
                        field_path="url",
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
                        issue = _PAGINATION
                    else:
                        return payload
    except requests.Timeout:
        issue = WorkbenchIssue(
            "api.timeout",
            "API timeout",
            "API request timed out.",
            "Check the connection and rerun the import. If it keeps timing out, narrow the query.",
            retryable=True,
        )
    except requests.ConnectionError:
        issue = WorkbenchIssue(
            "api.connection",
            "API connection failed",
            "Workbench could not connect to the API.",
            "Check the endpoint, network connection and service availability, then rerun the import.",
            field_path="url",
            retryable=True,
        )
    except Exception:  # noqa: BLE001, S110
        # Includes private authenticator errors. Raise outside the handler so
        # Dagster cannot serialize the original exception's context.
        pass
    raise IssueError.public(issue)
