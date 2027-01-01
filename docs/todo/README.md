# Reporting roadmap

**[Phase 2.2 - Selective asset execution](02.2-selective-asset-execution.md) is in progress.**
[Run selected](../REPORTS.md#run-selected) runs several selected nodes together.
The remaining [implementation plan](../superpowers/plans/2026-12-26-selective-asset-execution.md)
covers Run from node, Run up to node and manual Retry failed.

**[Phase 2.3 — Concurrent variants](02.3-variant-concurrency.md) is in progress.**
Workspace limits, [shared preparation](../superpowers/specs/2026-12-31-variant-concurrency-design.md),
concurrent scheduling, recovery, Outlook limits and batch monitoring are
in place. [Deployment VM measurements](02.3-variant-concurrency.md#measuring-the-deployment-vm)
remain before tuning the defaults.

See the [changelog](../../CHANGELOG.md) for completed milestones and
[upgrade guide](../WORKBENCH-MIGRATION.md) for changes to saved reports.

## Python refactoring

The [Python refactoring plan](python-refactoring.md) tracks internal work
separately. R1 through [R3](python-refactoring.md#r3--domain-graph-and-asset-factories)
are complete. [R4 — Data ingestion and publication](python-refactoring.md#r4--data-ingestion-and-publication)
is next on that track.

## Execution milestones

1. [Phase 2.2 — Selective asset execution](02.2-selective-asset-execution.md)
2. [Phase 2.3 — Concurrent variants](02.3-variant-concurrency.md)
3. [Phase 3 — Report cycles, retries and revisions](03-report-cycles.md)
4. [Phase 4 — Scheduling and unattended execution](04-scheduling.md)
5. [Stable configuration baseline](stable-configuration-baseline.md) after Phase 4

Manual and scheduled runs should share the same execution rules. Reports
supply defaults, nodes can override applicable settings and schedules supply
the time window. Show effective values beside inherited settings.

## Report monitoring

- [x] [Export report runs and asset checks to JSON](report-monitoring.md).
  Analysts can review execution, SQL checks and published workbook paths
  in `latest_asset_checks.json`. The dashboard is deferred.

## Decisions for report cycles

- [ ] Decide which inputs each workbook requires. Partial mode currently treats
  every direct input as optional. Two workbooks may depend on the same producer
  with different requirements.
- [ ] Decide whether a deadline can waive a required input. Record any waiver
  on the publication. Define what happens to a running attempt at cutoff.
- [ ] Set retention rules for revisions, execution snapshots and cached releases.
  Protect active work, downloadable revisions and rollback targets.

## Deferred work

These items have no assigned phase. Check them when planning the relevant feature.

| Area | Next decision or test |
| --- | --- |
| Excel templates | [Workbook references](../REPORTS.md#excel-report-inputs) follow asset names. Consider moving destination overrides into Advanced and defining how omitted model and table settings interact with external dbt projects. |
| Workflow canvas | [UX3 and UX4](workflow-canvas.md) cover dependency highlighting, adding connected nodes, fit to view, search and collapsible stages. |
| JSON tables | [Benchmark expansion costs](api-table-unnesting.md) before raising row or size limits. |
| Report catalog | [Save reusable groups, search configuration fields and evaluate pinned or recent shortcuts](../history/plans/2026-12-09-reports-and-batch-runs.md#follow-ups-to-iterate-on). |
| Step definitions | [Review the built-in step catalog](../history/plans/2026-12-12-workbench-structure.md) and unify lookup, settings and output classification where they still diverge. |
| Validation | [SQL asset checks](../REPORTS.md#sql-asset-checks) support warning and blocking rules. Consider key and tolerance controls for the [comparison examples](sql-asset-checks.md). |
| Diagnostics | Identify errors that still need consistent messages across the worker, API and editor. |
| Delivery | Decide whether to offer application-wide delivery defaults. Keep delivery opt-in per workbook meanwhile. |
| Shared reports | Evaluate approval and publication of shared definitions separately from workbook delivery. Revisit cross-machine coordination and failover if needed. |
| Performance | Measure large inspection exports before changing the Excel export path. |

## Deployment checks

- [ ] Verify [workplace package approval and Excel opening](../history/plans/2026-12-12-angular-migration.md) on the deployment share.
- [ ] Complete [Windows rollout checks](../PACKAGING.md) on a clean standard-user
  machine. Test UNC/SMB permissions, locking, offline reopening, updates and
  rollback. Record evidence separately from local test results.

## Configuration support

During 0.x, document breaking changes and update examples and compatibility
tests. Manual updates may be required. Report schema versions advance
independently of Workbench releases and roadmap phases.

After Phase 4, review the full format before publishing schema v1.0 as the
first supported baseline. Every incompatible change after v1.0 needs a tested,
documented migration path for earlier stable reports. Experimental 0.x and
unversioned reports are outside that commitment. Revisit
[migration design options](../superpowers/specs/2026-12-22-configuration-migrations-design.md)
for upgrade previews, backups, rollback and bulk migration tools.
