"""Paths and monthly partition boundaries shared by report components."""

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import dagster as dg

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPORT_PARTITIONS = dg.MonthlyPartitionsDefinition(
    start_date="2026-10-01", end_offset=1
)


def identifier(value: str) -> str:
    """Validate a simple SQL, report, or asset identifier."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise ValueError(f"Invalid identifier: {value!r}")
    return value


def table_identifier(value: str) -> str:
    """Validate and quote a schema-qualified destination table."""
    parts = value.split(".")
    if len(parts) != 2:
        raise ValueError(f"Expected schema.table, got {value!r}")
    return ".".join(f'"{identifier(part)}"' for part in parts)


def project_path(value: str, base: Path = PROJECT_ROOT) -> Path:
    """Resolve a configured path independently of the working directory.

    Args:
        value: An absolute path or a path relative to base.
        base: The report configuration folder, or project root for runtime helpers.
    """
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (base / path).resolve()


@dataclass(frozen=True)
class ReportWorkspace:
    root: Path
    report_name: str
    partition_start: datetime
    partition_end: datetime
    storage_path: Path | None = None

    def __post_init__(self):
        identifier(self.report_name)
        object.__setattr__(self, "root", Path(self.root).resolve())
        if self.storage_path is not None:
            object.__setattr__(self, "storage_path", Path(self.storage_path).resolve())
        if self.partition_end <= self.partition_start:
            raise ValueError("Partition end must follow its start")
        if self.partition_start.day != 1:
            raise ValueError("Monthly partitions must begin on the first day")
        if not self.directory.resolve().is_relative_to(self.root):
            raise ValueError("Report workspace escapes its root")

    @property
    def directory(self) -> Path:
        return self.root / self.report_name / self.partition_start.strftime("%Y-%m")

    @property
    def database_path(self) -> Path:
        return self.directory / "data.duckdb"

    @property
    def storage_directory(self) -> Path:
        """Report folder containing published sources and workbook outputs."""
        return (
            self.storage_path
            if self.storage_path is not None
            else self.root / self.report_name
        )

    def _published_directory(self, stage: str) -> Path:
        """Keep a generated stage at its exact report/month path.

        Args:
            stage: Fixed generated folder name, such as sources or reports.
        """
        path = self.storage_directory / stage / self.partition_start.strftime("%Y-%m")
        if path.resolve() != path:
            raise ValueError(
                "Output directory redirect escapes its expected stage/month"
            )
        return path

    @property
    def sources_dir(self) -> Path:
        return self._published_directory("sources")

    @property
    def inputs_dir(self) -> Path:
        return self._published_directory("inputs")

    @property
    def processed_dir(self) -> Path:
        return self._published_directory("processed")

    @property
    def reports_dir(self) -> Path:
        return self._published_directory("reports")

    def source_path(self, name: str) -> Path:
        """Locate a named source snapshot within this report month's source folder.

        Args:
            name: A source identifier from the report configuration.
        """
        path = self.sources_dir / f"{identifier(name)}.xlsx"
        if not path.resolve().is_relative_to(self.sources_dir):
            raise ValueError("Source path escapes report storage")
        return path

    def report_path(self, filename: str) -> Path:
        """Keep rendered output filenames inside the partition's reports directory."""
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.xlsx", filename):
            raise ValueError(
                f"Expected a plain .xlsx output filename, got {filename!r}"
            )
        path = self.reports_dir / filename
        if not path.resolve().is_relative_to(self.reports_dir):
            raise ValueError("Output path escapes the workspace")
        return path

    def create(self) -> None:
        """Create this report partition's working directories."""
        if not self.directory.resolve().is_relative_to(self.root):
            raise ValueError("Report workspace escapes its root")
        self.directory.mkdir(parents=True, exist_ok=True)
        for path in (
            self.sources_dir,
            self.inputs_dir,
            self.processed_dir,
            self.reports_dir,
        ):
            if not path.resolve().is_relative_to(self.storage_directory):
                raise ValueError("Output directory escapes report storage")
            path.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_context(
        cls,
        context: dg.AssetExecutionContext,
        report_name: str,
        storage_path: Path | None = None,
    ) -> "ReportWorkspace":
        """Derive local working paths and the report's published storage folder.

        Args:
            context: Asset execution context containing the selected month.
            report_name: Stable identity shared by the report's assets.
            storage_path: Explicit report folder, or None for the local resources root.
        """
        window = context.partition_time_window
        root = project_path(os.environ.get("REPORT_WORKSPACE_ROOT", "workspaces"))
        if storage_path is None:
            storage_root = project_path(
                os.environ.get("REPORT_STORAGE_ROOT", "resources")
            )
            storage_path = storage_root / report_name
            if storage_path.resolve() != storage_path:
                raise ValueError(
                    "Report storage redirect escapes its expected report folder"
                )
        return cls(root, report_name, window.start, window.end, storage_path)


def component_definitions(
    report_name: str,
    asset_key: dg.AssetKey,
    dependencies: list[dg.AssetKey],
    run: Callable[[ReportWorkspace], dict[str, str | int]],
    *,
    storage_path: Path | None = None,
    validate_paths: Callable[[ReportWorkspace], None] | None = None,
) -> dg.Definitions:
    """Give each component the same partition, workspace, and failure context."""
    identifier(report_name)
    for key in [asset_key, *dependencies]:
        if key.path[0] != report_name:
            raise ValueError("Assets must belong to the containing report")
        for part in key.path:
            identifier(part)

    @dg.asset(
        key=asset_key,
        deps=dependencies,
        partitions_def=REPORT_PARTITIONS,
        group_name=report_name,
    )
    def report_asset(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
        try:
            workspace = ReportWorkspace.from_context(context, report_name, storage_path)
            if validate_paths is not None:
                validate_paths(workspace)
            workspace.create()
            return dg.MaterializeResult(metadata=run(workspace))
        except Exception as error:
            raise dg.Failure(
                description=f"{asset_key.to_user_string()} [{context.partition_key}]: {error}"
            ) from error

    return dg.Definitions(assets=[report_asset], executor=dg.in_process_executor)
