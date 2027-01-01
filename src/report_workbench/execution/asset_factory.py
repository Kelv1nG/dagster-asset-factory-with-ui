"""Build report-scoped Dagster assets and run their publication lifecycle."""

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING

import dagster as dg

from report_workbench.domain.identifiers import identifier
from report_workbench.domain.periods import PeriodType
from report_workbench.domain.report_graph import source_asset_id
from report_workbench.execution.issues import describe_failure
from report_workbench.execution.partitions import partitions_for
from report_workbench.ingestion.outlook.mailbox import (
    NO_MATCH_MESSAGE,
    NoMatchingOutlookEmail,
    OutlookSearchError,
)
from report_workbench.outputs.transactions import publication_transaction

if TYPE_CHECKING:
    from report_workbench.execution.context import ReportWorkspace, ValidatedPaths


def _verify_consumer(root: Path, entry: dict) -> None:
    """Check the pinned generation again in the worker, before reading inputs."""
    from report_workbench.dagster_backend.freshness import (
        invalid_reason,
        require_shared_versions,
    )
    from report_workbench.dagster_backend.history import RunProjection
    from report_workbench.domain.sharing import SHARED

    state = RunProjection(root).read({**entry, "variant": SHARED})
    invalid = invalid_reason(state, entry, False)
    shared = set(entry["shared_assets"])
    versions = {
        name: state["validated"][name]["version"]
        for name in shared
        if not invalid(name)
    }
    require_shared_versions(shared, versions, entry["shared_versions"])


def asset_key(report: str, asset_id: str) -> dg.AssetKey:
    """Translate a report-local graph ID to the existing Dagster namespace."""
    if asset_id.startswith("source:"):
        return dg.AssetKey([report, "sources", asset_id.removeprefix("source:")])
    return dg.AssetKey([report, asset_id])


def component_definitions(
    report_name: str,
    asset_key: dg.AssetKey,
    dependencies: list[dg.AssetKey],
    run: Callable[["ReportWorkspace"], dict[str, str | int]],
    *,
    storage_path: Path | None = None,
    validate_paths: Callable[["ReportWorkspace"], "ValidatedPaths"] | None = None,
    deliver: bool = False,
    use_dbt_preflight: bool = False,
    period_type: PeriodType = "monthly",
    variants: Sequence[str] = (),
    shared_assets: frozenset[str] = frozenset(),
) -> dg.Definitions:
    """Give each component the same partition, workspace, and failure context."""
    from report_workbench.execution.context import ReportWorkspace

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
            if workspace.sandbox_path and workspace.launch_id:
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", workspace.launch_id):
                    raise ValueError("Invalid launch ID")
                journal = (
                    workspace.sandbox_path / "runs" / (workspace.launch_id + ".json")
                )
                if journal.exists():
                    journal_data = json.loads(journal.read_text(encoding="utf-8"))
                    if journal_data.get("shared_consumer"):
                        _verify_consumer(workspace.sandbox_path, journal_data)
                    # Sources need the launch fingerprint, but only steps have input plans.
                    plan = (
                        journal_data.get("input_plans", {}).get(asset_key.path[-1])
                        if len(asset_key.path) == 2
                        else None
                    )
                    workspace = replace(
                        workspace,
                        input_plan=plan,
                        api_authenticator_digest=journal_data.get(
                            "api_authenticator_digest"
                        ),
                    )
                if (
                    len(asset_key.path) == 2
                    and context.run.tags.get("workbench/parent_launch")
                    and workspace.input_plan is None
                ):
                    raise ValueError("Missing input selection for partial render")
            node_id = (
                source_asset_id(asset_key.path[-1])
                if len(asset_key.path) == 3
                else asset_key.path[-1]
            )
            workspace = replace(workspace, shared_assets=shared_assets).for_asset(
                node_id
            )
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
                from report_workbench.outputs.delivery import DeliveryStore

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
                            message = result.get("issue", {}).get(
                                "message", "Check the delivery destination."
                            )
                            context.log.warning(f"Delivery failed: {message}")
                except (OSError, ValueError):
                    context.log.warning(
                        "Delivery could not finish. Check the destination and retry delivery."
                    )
            return dg.MaterializeResult(metadata=metadata)
        except Exception as error:
            if isinstance(error, (OutlookSearchError, NoMatchingOutlookEmail)):
                context.log.error(f"{asset_key.path[-1]}: {error}")
            raise dg.Failure(
                description=f"{asset_key.to_user_string()} [{context.partition_key}]: {error}",
                metadata={
                    "workbench_issue": json.dumps(asdict(describe_failure(error)))
                },
            ) from error

    return dg.Definitions(assets=[report_asset], executor=dg.in_process_executor)
