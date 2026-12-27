"""Translate asset errors without forwarding exception text or input data."""

from report_workbench.domain.issues import IssueError, WorkbenchIssue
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
        if isinstance(error, IssueError):
            return error.issue
        if isinstance(error, OutlookSearchError):
            return WorkbenchIssue(
                "outlook." + error.code,
                "Outlook search failed",
                OutlookSearchError.MESSAGES[error.code],
                "Run the mail source again after correcting the problem.",
            )
        if isinstance(error, NoMatchingOutlookEmail):
            return WorkbenchIssue(
                "outlook.no_match",
                "No matching email",
                "This step requires a message that the search could not find.",
                "Check the folder, subject, date range and sender filters.",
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
        if error.__cause__ is None:
            break
        error = error.__cause__
    return UNKNOWN_FAILURE
