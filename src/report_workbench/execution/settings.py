"""Sandbox-local limits captured when a new report batch is created."""

from pathlib import Path

from pydantic import BaseModel, Field

from report_workbench.runtime.filesystem import atomic_text


class ExecutionSettings(BaseModel, extra="forbid", frozen=True):
    max_concurrent_runs: int = Field(strict=True, ge=1, le=8)
    max_concurrent_outlook: int = Field(strict=True, ge=1, le=8)

    @classmethod
    def load(cls, path: Path) -> "ExecutionSettings":
        try:
            return cls.model_validate_json(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls(max_concurrent_runs=3, max_concurrent_outlook=1)

    def save(self, path: Path) -> None:
        atomic_text(path, self.model_dump_json(indent=2) + "\n")
