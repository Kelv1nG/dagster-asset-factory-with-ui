"""Public, actionable descriptions, kept separate from technical exceptions."""

from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True)
class WorkbenchIssue:
    code: str
    title: str
    message: str
    suggestion: str
    severity: Literal["error", "warning", "info"] = "error"
    asset_id: str | None = None
    field_path: str | None = None
    context: dict[str, str | int | list[str]] = field(default_factory=dict)
    retryable: bool = False
    diagnostic_id: str | None = None


class MissingFileIssue(FileNotFoundError):
    """Preserve missing-file handling while identifying the configured input."""

    def __init__(self, diagnostic: str, issue: WorkbenchIssue):
        super().__init__(diagnostic)
        self.issue = issue


class IssueError(ValueError):
    """Carry a safe explanation alongside the original diagnostic text."""

    def __init__(self, diagnostic: str, issue: WorkbenchIssue):
        super().__init__(diagnostic)
        self.issue = issue

    @classmethod
    def public(cls, issue: WorkbenchIssue) -> "IssueError":
        """Use the same safe explanation for the exception and the UI."""
        return cls(issue.message, issue)
