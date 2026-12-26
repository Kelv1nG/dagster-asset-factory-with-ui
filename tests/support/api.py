"""Send an in-process request to the local Workbench API."""

from fastapi.testclient import TestClient

from report_workbench.api.app import create_app


def http(workspace, path, method="GET", data=None, origin=None):
    with TestClient(
        create_app(workspace),
        base_url="http://127.0.0.1:8765",
        raise_server_exceptions=False,
    ) as client:
        response = client.request(
            method,
            path,
            headers={"Origin": origin} if origin else {},
            **({"json": data} if data is not None else {}),
        )
    return response.status_code, response.content
