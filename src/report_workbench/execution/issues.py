"""Translate asset errors without forwarding exception text or input data."""

import errno

from report_workbench.domain.issues import (
    IssueError,
    MissingFileIssue,
    WorkbenchIssue,
)
from report_workbench.ingestion.outlook.mailbox import (
    NoMatchingOutlookEmail,
    OutlookSearchError,
)

UNKNOWN_FAILURE = WorkbenchIssue(
    "execution.unexpected",
    "Step failed",
    "Workbench could not complete this step.",
    "Check its inputs and settings. If the problem continues, share the run ID with support.",
)


def describe_failure(error: BaseException) -> WorkbenchIssue:
    # Components add technical context via 'raise ... from ...'. Only inspect
    # explicit causes and keep the outermost actionable explanation.
    seen = set()
    while id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, (IssueError, MissingFileIssue)):
            return error.issue
        if isinstance(error, OutlookSearchError):
            return WorkbenchIssue(
                "outlook." + error.code,
                "Outlook search failed",
                OutlookSearchError.MESSAGES[error.code],
                "Run the mail source again after correcting the problem.",
                retryable=error.code in {"timeout", "offline", "read", "capture"},
                field_path="outlook.folder" if error.code == "folder" else None,
            )
        if isinstance(error, NoMatchingOutlookEmail):
            return WorkbenchIssue(
                "outlook.no_match",
                "No matching email",
                "This step requires a message that the search could not find.",
                "Check the folder, subject, date range and sender filters.",
            )
        if isinstance(error, OSError) and error.errno == errno.ENOSPC:
            return WorkbenchIssue(
                "file.disk_full",
                "Not enough disk space",
                "There was not enough space to finish writing the report files.",
                "Free space on the working drive and destination, then run the step again.",
                retryable=True,
            )
        if isinstance(error, PermissionError):
            return WorkbenchIssue(
                "file.access_denied",
                "File access denied",
                "Workbench could not read or write a required file.",
                "Close any open copy in Excel and check folder permissions.",
            )
        if isinstance(error, FileNotFoundError):
            return WorkbenchIssue(
                "file.missing",
                "Required file unavailable",
                "Workbench could not find a file needed by this step.",
                "Check the configured path, network connection and upstream outputs.",
            )
        # Keep worker-only dependencies out of API startup and file errors.
        from report_workbench.execution.worker_issues import worker_issue

        if issue := worker_issue(error):
            return issue
        if error.__cause__ is None:
            break
        error = error.__cause__
    return UNKNOWN_FAILURE
