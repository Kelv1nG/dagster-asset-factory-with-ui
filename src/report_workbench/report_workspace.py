"""Paths and reporting period boundaries shared by report components."""

import json
import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import dagster as dg

from report_workbench.outlook_mailbox import (
    NO_MATCH_MESSAGE,
    NoMatchingOutlookEmail,
    OutlookSearchError,
)
from report_workbench.output_layout import OutputPolicy, validate_source_filename
from report_workbench.periods import PeriodType, ReportPeriod
from report_workbench.publication import publication_transaction
from report_workbench.variants import validate_variants, variant_segment

if TYPE_CHECKING:
    from report_workbench.components.dbt_table import DbtPreflight

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPORT_PARTITIONS = dg.MonthlyPartitionsDefinition(
    start_date="2026-01-01", end_offset=1
)
PERIOD_PARTITIONS = {
    "monthly": REPORT_PARTITIONS,
    "daily": dg.DailyPartitionsDefinition(start_date="2026-01-01", end_offset=1),
    "quarterly": dg.TimeWindowPartitionsDefinition(
        start="2026-01-01", fmt="%Y-%m-%d", cron_schedule="0 0 1 */3 *", end_offset=1
    ),
    "annual": dg.TimeWindowPartitionsDefinition(
        start="2026-01-01", fmt="%Y-%m-%d", cron_schedule="0 0 1 1 *", end_offset=1
    ),
}


def partitions_for(
    period_type: PeriodType, variants: Sequence[str] = ()
) -> dg.PartitionsDefinition:
    time_partitions = PERIOD_PARTITIONS[period_type]
    if not variants:
        return time_partitions
    return dg.MultiPartitionsDefinition(
        {
            "period": time_partitions,
            "variant": dg.StaticPartitionsDefinition(validate_variants(variants)),
        }
    )


def native_partition_tags(month: str, variant: str | None = None) -> dict[str, str]:
    period = ReportPeriod.parse(month)
    start = period.start.isoformat()
    if variant is None:
        return {"dagster/partition": start}
    definition = partitions_for(period.period_type, (variant,))
    return dict(
        definition.get_tags_for_partition_key(
            dg.MultiPartitionKey({"period": start, "variant": variant})
        )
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
class Artifact:
    """A published upstream artifact, scoped to the current period and variant."""

    type: str
    path: Path
    table: str | None = None
    expected_output: Literal["table", "single_row"] = "table"


def validate_single_row(table: str, count: int) -> None:
    if count != 1:
        raise ValueError(
            f"Table {table!r} must return exactly one row, received {count}"
        )


@dataclass(frozen=True)
class ValidatedPaths:
    mail_inputs: set[Path]
    reserved: frozenset[str]


@dataclass(frozen=True)
class ReportWorkspace:
    root: Path
    report_name: str
    partition_start: datetime
    partition_end: datetime
    storage_path: Path | None = None
    output_policy: OutputPolicy | None = None
    sandbox_path: Path | None = None
    report_location: str = "local"
    dbt_preflight: "DbtPreflight | None" = field(
        default=None, repr=False, compare=False
    )
    period_type: PeriodType = "monthly"
    run_id: str | None = None
    launch_id: str | None = None
    inputs: dict[str, Artifact] = field(default_factory=dict, compare=False)
    input_plan: dict | None = None
    api_authenticator_digest: str | None = None
    staging_path: Path | None = None
    variant: str | None = None
    reserved_source_paths: frozenset[str] = frozenset()

    def __post_init__(self):
        identifier(self.report_name)
        object.__setattr__(self, "root", Path(self.root).resolve())
        if self.storage_path is not None:
            object.__setattr__(self, "storage_path", Path(self.storage_path).resolve())
        if self.partition_end <= self.partition_start:
            raise ValueError("Partition end must follow its start")
        if self.partition_start.date() != self.period.start:
            raise ValueError(
                "Partition must begin on the first day of the report period"
            )
        if not self.directory.resolve().is_relative_to(self.root):
            raise ValueError("Report workspace escapes its root")

    @property
    def period(self) -> ReportPeriod:
        return ReportPeriod.containing(self.partition_start.date(), self.period_type)

    @property
    def directory(self) -> Path:
        base = self.root / self.report_name / self.period.key
        return base if self.variant is None else base / variant_segment(self.variant)

    @property
    def database_path(self) -> Path:
        return self.directory / "data.duckdb"

    @property
    def storage_directory(self) -> Path:
        """Report folder containing published sources and workbook outputs."""
        if self.output_policy is not None:
            return self.output_policy.root / (
                "shared" if self.report_location == "shared" else ""
            )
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
        if self.output_policy is not None:
            return self.output_policy.directory(
                self.report_name,
                self.period.key,
                stage,
                self.report_location,
                variant=self.variant,
            )
        base = (
            self.storage_directory
            if self.variant is None
            else self.storage_directory / variant_segment(self.variant)
        )
        path = base / stage / self.period.key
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

    def source_path(self, name: str, filename: str | None = None) -> Path:
        """Locate a named source snapshot within the report period's source folder.

        Args:
            name: A source identifier from the report configuration.
            filename: Chosen published basename, or the legacy asset-based name.
        """
        identifier(name)
        selected_filename = validate_source_filename(
            filename if filename is not None else f"{name}.xlsx"
        )
        if self.output_policy is not None:
            return self.output_policy.file_path(
                self.report_name,
                self.period.key,
                "sources",
                selected_filename,
                self.report_location,
                variant=self.variant,
            )
        path = self.sources_dir / selected_filename
        if not path.resolve().is_relative_to(self.sources_dir):
            raise ValueError("Source path escapes report storage")
        return path

    def email_archive_directory(self, source_name: str) -> Path:
        from report_workbench.output_layout import exact_path

        return exact_path(self.directory / "email" / identifier(source_name))

    def fetched_attachment_path(
        self, source_name: str, filename: str | None = None
    ) -> Path:
        from report_workbench.outlook_publication import fetched_attachment

        return fetched_attachment(self, source_name, filename)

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

    def fetched_source_path(self, name: str, filename: str | None = None) -> Path:
        """Read the latest fetched copy even if output preferences changed."""
        identifier(name)
        if self.sandbox_path is not None:
            from report_workbench.output_artifacts import ArtifactStore

            path = ArtifactStore(self.sandbox_path).source(
                self.report_name,
                self.period.key,
                self.report_location,
                name,
                filename,
                variant=self.variant,
            )
            if path is not None:
                return path
            raise FileNotFoundError(
                f"Fetch source {name!r} first; no fetched copy is registered for this period"
            )
        return self.source_path(name, filename)

    def record_publications(
        self, metadata: dict, asset_key: dg.AssetKey, launch_id: str
    ) -> list[dict]:
        if self.output_policy is None or self.sandbox_path is None:
            return []
        from report_workbench.output_artifacts import ArtifactStore

        asset_id = (
            "source:" + asset_key.path[-1]
            if len(asset_key.path) == 3
            else asset_key.path[-1]
        )
        files = []
        source_key = (
            "source_path" if len(asset_key.path) == 3 else "published_source_path"
        )
        for key in (source_key, "preview_path", "report_path", "artifact_path"):
            if not metadata.get(key):
                continue
            path = Path(metadata[key])
            for stage, directory in (
                ("sources", self.sources_dir),
                ("inputs", self.inputs_dir),
                ("processed", self.processed_dir),
                ("reports", self.reports_dir),
            ):
                if path.parent == directory:
                    files.append((stage, path))
        if not files:
            return []
        return ArtifactStore(self.sandbox_path).publish(
            self.output_policy,
            self.report_name,
            self.period.key,
            self.report_location,
            asset_id,
            launch_id,
            files,
            variant=self.variant,
            partial=bool(metadata.get("partial")),
            report_fingerprint=str(metadata["report_fingerprint"])
            if metadata.get("report_fingerprint")
            else None,
        )

    def create(self, mail_inputs: set[Path] | None = None) -> None:
        """Create this report partition's working directories."""
        if not self.directory.resolve().is_relative_to(self.root):
            raise ValueError("Report workspace escapes its root")
        self.directory.mkdir(parents=True, exist_ok=True)
        if self.output_policy is not None and self.sandbox_path is not None:
            from report_workbench.output_artifacts import ArtifactStore
            from report_workbench.output_ownership import (
                MARKER,
                claim_directory,
                existing_outputs,
                output_identity,
            )

            period = self.period.key
            directories = [
                (
                    stage,
                    self.output_policy.directory(
                        self.report_name,
                        period,
                        stage,
                        self.report_location,
                        variant=self.variant,
                    ),
                )
                for stage in ("sources", "inputs", "processed", "reports")
            ]
            adopt = any(
                not (directory / MARKER).exists()
                and any(existing_outputs(directory, stage))
                for stage, directory in directories
            )
            known = (
                {
                    Path(entry["path"])
                    for entry in ArtifactStore(self.sandbox_path).entries()
                }
                if adopt
                else set()
            )
            for stage, directory in directories:
                claim_directory(
                    self.sandbox_path,
                    directory,
                    output_identity(
                        self.report_name,
                        self.report_location,
                        period,
                        stage,
                        self.variant,
                    ),
                    known | (mail_inputs or set()),
                )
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
        *,
        dbt_preflight: "DbtPreflight | None" = None,
        period_type: PeriodType = "monthly",
    ) -> "ReportWorkspace":
        """Derive local working paths and the report's published storage folder.

        Args:
            context: Asset execution context containing the selected period.
            report_name: Stable identity shared by the report's assets.
            storage_path: Explicit report folder, or None for the local resources root.
            dbt_preflight: Manifest cache owned by the current Dagster run.
            period_type: Calendar period shared by the report's steps.
        """
        window = context.partition_time_window
        key = context.partition_key
        variant = (
            key.keys_by_dimension["variant"]
            if isinstance(key, dg.MultiPartitionKey)
            else None
        )
        root = project_path(os.environ.get("REPORT_WORKSPACE_ROOT", "workspaces"))
        if storage_path is None and os.environ.get("REPORT_OUTPUT_POLICY"):
            return cls(
                root,
                report_name,
                window.start,
                window.end,
                output_policy=OutputPolicy.from_dict(
                    json.loads(os.environ["REPORT_OUTPUT_POLICY"])
                ),
                sandbox_path=Path(os.environ["REPORT_SANDBOX_ROOT"]),
                report_location=os.environ["REPORT_LOCATION"],
                dbt_preflight=dbt_preflight,
                period_type=period_type,
                variant=variant,
            )
        if storage_path is None:
            storage_root = project_path(
                os.environ.get("REPORT_STORAGE_ROOT", "resources")
            )
            storage_path = storage_root / report_name
            if storage_path.resolve() != storage_path:
                raise ValueError(
                    "Report storage redirect escapes its expected report folder"
                )
        return cls(
            root,
            report_name,
            window.start,
            window.end,
            storage_path,
            dbt_preflight=dbt_preflight,
            period_type=period_type,
            variant=variant,
        )


def component_definitions(
    report_name: str,
    asset_key: dg.AssetKey,
    dependencies: list[dg.AssetKey],
    run: Callable[[ReportWorkspace], dict[str, str | int]],
    *,
    storage_path: Path | None = None,
    validate_paths: Callable[[ReportWorkspace], ValidatedPaths] | None = None,
    deliver: bool = False,
    use_dbt_preflight: bool = False,
    period_type: PeriodType = "monthly",
    variants: Sequence[str] = (),
) -> dg.Definitions:
    """Give each component the same partition, workspace, and failure context."""
    identifier(report_name)
    for key in [asset_key, *dependencies]:
        if key.path[0] != report_name:
            raise ValueError("Assets must belong to the containing report")
        for part in key.path:
            identifier(part)

    resources = {}
    if use_dbt_preflight:
        from report_workbench.components.dbt_table import dbt_preflight_resource

        resources["dbt_preflight"] = dbt_preflight_resource

    @dg.asset(
        key=asset_key,
        resource_defs=resources or None,
        required_resource_keys=set(resources),
        deps=dependencies,
        partitions_def=partitions_for(period_type, variants),
        group_name=report_name,
    )
    def report_asset(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
        try:
            workspace = ReportWorkspace.from_context(
                context,
                report_name,
                storage_path,
                dbt_preflight=context.resources.dbt_preflight
                if use_dbt_preflight
                else None,
                period_type=period_type,
            )
            workspace = replace(
                workspace,
                run_id=context.run.run_id,
                launch_id=context.run.tags.get("workbench/parent_launch")
                or context.run.tags.get("analyst_launch"),
            )
            journal_data = {}
            if (
                workspace.sandbox_path
                and workspace.launch_id
                and len(asset_key.path) == 2
            ):
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", workspace.launch_id):
                    raise ValueError("Invalid launch ID")
                journal = (
                    workspace.sandbox_path / "runs" / (workspace.launch_id + ".json")
                )
                if journal.exists():
                    journal_data = json.loads(journal.read_text(encoding="utf-8"))
                    plan = journal_data.get("input_plans", {}).get(asset_key.path[-1])
                    workspace = replace(
                        workspace,
                        input_plan=plan,
                        api_authenticator_digest=journal_data.get(
                            "api_authenticator_digest"
                        ),
                    )
                if (
                    context.run.tags.get("workbench/parent_launch")
                    and workspace.input_plan is None
                ):
                    raise ValueError("Missing input selection for partial render")
            paths = validate_paths(workspace) if validate_paths else None
            if paths:
                workspace = replace(workspace, reserved_source_paths=paths.reserved)
            workspace.create(paths.mail_inputs if paths else None)
            with publication_transaction():
                metadata = run(workspace)
                receipts = []
                if workspace.output_policy is not None:
                    launch_id = workspace.launch_id
                    assert launch_id
                    receipts = workspace.record_publications(
                        metadata, asset_key, launch_id
                    )
            if receipts and len(asset_key.path) == 3:
                metadata["output_version"] = receipts[0]["sha256"]
            if oversized := metadata.get("oversized_json_cells"):
                context.log.warning(
                    f"{asset_key.path[-1]}: {oversized} JSON cells exceed Excel's text limit. "
                    "The full values are available in DuckDB."
                )
            if metadata.get("mail_outcome") == "matched":
                origin = (
                    "manual MSG"
                    if metadata["source_origin"] == "manual_msg"
                    else "Outlook email"
                )
                reuse = "Reused cached" if metadata["cached"] else "Captured"
                context.log.info(
                    f"{reuse} {origin}. Metadata saved to {metadata['metadata_path']}"
                )
                if metadata.get("body_path"):
                    context.log.info(f"HTML body saved to {metadata['body_path']}")
                else:
                    context.log.warning(
                        "No HTML body was available. Metadata and attachments are still usable."
                    )
            elif metadata.get("mail_outcome") == "no_match":
                context.log.info(f"{asset_key.path[-1]}: {NO_MATCH_MESSAGE}")
            elif metadata.get("attachment_path"):
                label = {
                    "network_fallback": "Sources fallback"
                    if metadata.get("fallback_location") == "sources"
                    else "network fallback",
                    "manual_msg": "manual MSG",
                    "outlook": "Outlook email",
                }[str(metadata["source_origin"])]
                if metadata.get("cached"):
                    label += " (cached)"
                if metadata["source_origin"] == "network_fallback":
                    label += " after a completed search with no matches"
                context.log.info(
                    f"Retrieved from {label}. Saved to {metadata['attachment_path']}"
                )
            if deliver and receipts and workspace.sandbox_path is not None:
                from report_workbench.report_delivery import DeliveryStore

                try:
                    plan = journal_data.get("delivery_plans", {}).get(
                        asset_key.path[-1]
                    )
                    if plan and (
                        not metadata.get("partial") or plan.get("partial_path")
                    ):
                        result = DeliveryStore(workspace.sandbox_path).deliver(
                            receipts[0],
                            Path(plan["path"]),
                            create_period=plan["create_period"],
                            partial_path=plan.get("partial_path"),
                        )
                        if result["status"] == "failed":
                            context.log.warning(f"Delivery failed: {result['error']}")
                except (OSError, ValueError) as error:
                    context.log.warning(f"Delivery failed: {error}")
            return dg.MaterializeResult(metadata=metadata)
        except Exception as error:
            if isinstance(error, (OutlookSearchError, NoMatchingOutlookEmail)):
                context.log.error(f"{asset_key.path[-1]}: {error}")
            raise dg.Failure(
                description=f"{asset_key.to_user_string()} [{context.partition_key}]: {error}"
            ) from error

    return dg.Definitions(assets=[report_asset], executor=dg.in_process_executor)
