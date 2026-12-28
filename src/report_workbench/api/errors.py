"""Translate request failures while retaining the original browser API fields."""

import errno
import logging
import subprocess
from dataclasses import asdict
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from report_workbench.dagster_backend.models import (
    EngineUnavailable,
    UpstreamRebuildRequired,
)
from report_workbench.domain.issues import IssueError, WorkbenchIssue
from report_workbench.execution.issues import describe_failure
from report_workbench.reports.transactions import ReportConflict

logger = logging.getLogger(__name__)


def issue_response(
    status: int, *issues: WorkbenchIssue, **extra: object
) -> JSONResponse:
    return JSONResponse(
        {
            "error": "; ".join(issue.message for issue in issues),
            "code": issues[0].code,
            "issues": [asdict(issue) for issue in issues],
            **extra,
        },
        status_code=status,
    )


def request_error(status: int, code: str, message: str) -> JSONResponse:
    if status == 413:
        return issue_response(
            status,
            WorkbenchIssue(
                "request.too_large",
                "Configuration too large",
                "Configuration is too large",
                "Reduce the configuration size and try again.",
            ),
        )
    return issue_response(
        status,
        WorkbenchIssue(
            code,
            "Request rejected",
            message,
            "Check the request and try again.",
        ),
    )


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(UpstreamRebuildRequired)
    async def rebuild_required(_request: Request, error: UpstreamRebuildRequired):
        return issue_response(
            409,
            WorkbenchIssue(
                "upstream_rebuild_required",
                "Inputs need to be rebuilt",
                str(error),
                "Add the missing inputs to your selection and run them together.",
                context={"asset_ids": error.asset_ids},
            ),
            asset_ids=error.asset_ids,
        )

    @app.exception_handler(EngineUnavailable)
    async def engine_unavailable(_request: Request, error: EngineUnavailable):
        # An interrupted submission may already have started in Dagster.
        return issue_response(
            503,
            WorkbenchIssue(
                "engine_unavailable",
                "Report engine unavailable",
                "Workbench could not confirm the report engine's status.",
                "Check run history before starting another run.",
            ),
        )

    @app.exception_handler(ReportConflict)
    async def conflict(_request: Request, error: ReportConflict):
        return issue_response(
            409,
            WorkbenchIssue(
                "report_conflict",
                "Report changed",
                str(error),
                "Review the latest saved version before saving your changes.",
            ),
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, error: RequestValidationError):
        issues = []
        for item in error.errors():
            location = [str(part) for part in item["loc"]]
            issues.append(
                WorkbenchIssue(
                    "request.validation",
                    "Invalid request field",
                    f"{'.'.join(location)}: {item['msg']}",
                    "Correct the field and try again.",
                    field_path=".".join(location[1:]) or None,
                )
            )
        return issue_response(422, *issues)

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, error: HTTPException):
        return request_error(
            error.status_code, f"http.{error.status_code}", str(error.detail)
        )

    async def invalid_operation(_request: Request, error: Exception):
        if isinstance(error, (IssueError, PermissionError, FileNotFoundError)) or (
            isinstance(error, OSError) and error.errno == errno.ENOSPC
        ):
            return issue_response(400, describe_failure(error))
        if isinstance(error, subprocess.TimeoutExpired):
            return request_error(400, "request.timeout", "The operation timed out.")
        if isinstance(error, OSError):
            return request_error(
                400,
                "file.unavailable",
                "Check access to the required files and folders.",
            )
        if isinstance(error, KeyError):
            return request_error(
                400, "configuration.missing", "A required setting is missing."
            )
        # Legacy configuration validators use ValueError for authored messages.
        return request_error(400, "configuration.invalid", str(error))

    for kind in (ValueError, KeyError, OSError, subprocess.TimeoutExpired):
        app.add_exception_handler(kind, invalid_operation)

    @app.exception_handler(Exception)
    async def unexpected_error(_request: Request, error: Exception):
        reference = uuid4().hex
        logger.exception(
            "Unexpected Workbench request failure %s", reference, exc_info=error
        )
        return issue_response(
            500,
            WorkbenchIssue(
                "request.unexpected",
                "Unexpected error",
                f"Workbench could not complete the request. Reference ID {reference}.",
                "Share the reference ID with support.",
                diagnostic_id=reference,
            ),
        )
