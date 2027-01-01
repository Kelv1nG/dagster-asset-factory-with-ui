"""Resolve a saved report, output policy and verified inputs without launching work."""

from dataclasses import replace

from report_workbench.dagster_backend.checks import (
    check_inputs,
    plan_checks,
)
from report_workbench.dagster_backend.freshness import (
    SharedInputsChanged,
    input_plan,
    node_revisions,
    require_shared_versions,
    selection_plans,
    shared_selection,
)
from report_workbench.dagster_backend.history import RunProjection
from report_workbench.dagster_backend.models import (
    AssetKeyPath,
    LaunchPlan,
    LaunchRequest,
    PreparedReport,
    ReservedRun,
    RunPartition,
    SharedCacheHit,
    UpstreamRebuildRequired,
)
from report_workbench.dagster_backend.selection import (
    ResolvedSelection,
    resolve_selection,
)
from report_workbench.dagster_backend.snapshots import SnapshotCatalog
from report_workbench.domain.periods import PeriodType, ReportPeriod
from report_workbench.domain.sharing import SHARED, shared_ids, validate_sharing
from report_workbench.domain.variants import validate_run_variant
from report_workbench.execution.partitions import PERIOD_PARTITIONS
from report_workbench.ingestion.http.authentication import authenticator_digest
from report_workbench.outputs.settings import validate_policy
from report_workbench.reports.library import ReportConflict, ReportLibrary
from report_workbench.reports.publication import blocked_inputs, publication_settings


def validate_run_period(key: str, period_type: PeriodType) -> None:
    period = ReportPeriod.parse(key)
    if period.period_type != period_type or not PERIOD_PARTITIONS[
        period_type
    ].has_partition_key(period.start.isoformat()):
        raise ValueError(f"Choose an available {period_type} report period")


def resolve_request(
    library: ReportLibrary,
    request: LaunchRequest,
    revision: str | None,
    outlook_limit: int,
) -> ReservedRun:
    partition = request.partition
    report_id, location, month, variant = (
        partition.report_id,
        partition.location,
        partition.month,
        partition.variant,
    )
    asset_id, asset_ids = request.asset_id, request.asset_ids
    batch_id, refresh_mail = request.batch_id, request.refresh_mail
    report = library.read(report_id, location)
    if revision is not None and report["revision"] != revision:
        raise ReportConflict(
            "The report changed before the run started. Reload and try again."
        )
    config = report["configuration"]
    validate_run_period(month, config.get("period_type", "monthly"))
    validate_sharing(config, report.get("sql"))
    requested = set(asset_ids or ([asset_id] if asset_id else ()))
    if batch_id and variant == SHARED:
        if requested or not shared_ids(config):
            raise ValueError("Shared preparation requires a report with shared assets")
    elif requested and requested <= shared_ids(config):
        variant = SHARED
    else:
        validate_run_variant(config.get("variants", []), variant)
    if config.get("storage_path") is not None and config.get("output_storage") is None:
        raise ValueError(
            "Use Report settings to replace the legacy storage_path before running in Workbench"
        )
    available: dict[str, AssetKeyPath] = {
        name: (report_id, name) for name in config["steps"]
    }
    available.update(
        {
            "source:" + name: (report_id, "sources", name)
            for name in config.get("sources", {})
        }
    )
    if asset_id is not None and asset_id not in available:
        raise ValueError("Choose an existing asset to run")
    library.addons.assert_current()
    if refresh_mail and (
        not asset_id
        or not asset_id.startswith("source:")
        or not config.get("sources", {}).get(asset_id[7:], {}).get("outlook")
    ):
        raise ValueError("Select one Outlook Mail node to refresh")
    selection = None
    if asset_ids is not None:
        if asset_id is not None or refresh_mail:
            raise ValueError(
                "Asset selection cannot include a separate single-asset action"
            )
        selection = resolve_selection(config, asset_ids)
        library.addons.assert_available(config, selection.asset_ids)
    else:
        library.addons.assert_available(config, asset_id)
    partition = RunPartition(location, report_id, month, variant)

    return ReservedRun(
        replace(request, partition=partition),
        report,
        available,
        selection,
        outlook_limit,
    )


def prepare_snapshot(
    library: ReportLibrary, catalog: SnapshotCatalog, run: ReservedRun
) -> PreparedReport:
    part = run.request.partition
    report_id, location, month, variant = (
        part.report_id,
        part.location,
        part.month,
        part.variant,
    )
    report = run.report
    config = report["configuration"]
    pinned_snapshot = run.request.pinned_snapshot
    policy = validate_policy(
        library,
        library.settings,
        (month,),
        focus=(report_id, location),
        draft=config,
        variant=None if variant == SHARED else variant,
    )
    prepared = catalog.prepare(
        report_id, location, report["revision"], output_policy=policy
    )
    if pinned_snapshot is not None and pinned_snapshot != prepared.snapshot_id:
        raise SharedInputsChanged(
            "The prepared report snapshot changed. Review and retry the affected variants together."
        )

    return prepared


def _inputs(
    state: dict,
    context: dict,
    selection: ResolvedSelection | None,
    asset_id: str | None,
    shared: set[str],
    only: tuple[str, str] | None,
) -> dict:
    config = context["configuration"]
    selected = config["steps"].get(asset_id, {})
    plans = {}
    if selection is not None:
        plans = selection_plans(state, context, selection)
    elif not only and asset_id and (shared or selected.get("type") == "json_table"):
        plans = selection_plans(
            state,
            context,
            resolve_selection(config, (asset_id,)),
        )
    elif not only and asset_id and selected.get("depends_on"):
        plan = input_plan(
            state,
            context,
            asset_id,
            current_run=False,
        )
        if selected["type"] == "excel_report":
            missing = blocked_inputs(publication_settings(config, asset_id).mode, plan)
            if missing:
                raise UpstreamRebuildRequired(missing)
        plans[asset_id] = plan

    return plans


def plan_launch(
    library: ReportLibrary,
    projection: RunProjection,
    run: ReservedRun,
    prepared: PreparedReport,
    deliveries: dict,
) -> LaunchPlan | SharedCacheHit:
    request = run.request
    part = request.partition
    preparing_shared = request.preparing_shared
    asset_id, check_name = request.asset_id, request.check_name
    pinned_shared, refresh_shared = request.pinned_shared, request.refresh_shared
    report, selection, available = run.report, run.selection, run.available
    config = report["configuration"]
    keys: tuple[AssetKeyPath, ...]
    only = None
    if check_name is not None:
        if not asset_id or check_name not in config.get("checks", {}).get(asset_id, {}):
            raise ValueError("Choose an existing check on the selected asset")
        only = (asset_id, check_name)
        keys = ()
    elif selection is not None:
        keys = tuple(available[name] for name in selection.asset_ids)
    elif asset_id is not None:
        keys = (available[asset_id],)
    else:
        keys = prepared.asset_keys
    auth_digest = (
        authenticator_digest()
        if any(s.get("api") for s in config.get("sources", {}).values())
        else None
    )
    revisions = node_revisions(
        report,
        prepared.addons_digest,
        prepared.snapshot_path,
        api_authenticator_digest=auth_digest,
    )
    scope = part.scope(config)
    context = {
        "configuration": config,
        "node_revisions": revisions,
        "output_policy": prepared.output_policy,
    }
    shared = shared_ids(config)

    state = projection.read(scope)
    full = selection is None and asset_id is None
    versions = {}
    if shared and full:
        selection, versions = shared_selection(
            projection.root,
            scope,
            state,
            context,
            refresh=refresh_shared,
            prepare_only=preparing_shared,
        )
        if pinned_shared is not None:
            require_shared_versions(shared, versions, pinned_shared)
        if preparing_shared and not selection.asset_ids:
            # The batch record itself is the receipt for a cache hit.
            require_shared_versions(shared, versions)
            return SharedCacheHit(prepared.snapshot_id, versions)
        keys = tuple(available[name] for name in selection.asset_ids)
    plans = _inputs(state, context, selection, asset_id, shared, only)
    checks, inputs = {}, {}
    if config.get("checks"):
        chosen = {("source:" if len(key) == 3 else "") + key[-1] for key in keys}
        checks = plan_checks(config, chosen, only)
        if checks:
            inputs = check_inputs(state, context, chosen, checks)
    addon_workbooks = [
        name
        for name, step in config["steps"].items()
        if (addon := library.addons.get(step["type"]))
        and addon.descriptor.output == "processed_workbook"
    ]

    return LaunchPlan(
        reserved=run,
        prepared=prepared,
        keys=keys,
        selection=selection,
        revisions=revisions,
        auth_digest=auth_digest,
        input_plans=plans,
        shared=shared,
        versions=versions,
        checks=checks,
        check_inputs=inputs,
        deliveries=deliveries,
        addon_workbooks=addon_workbooks,
    )
