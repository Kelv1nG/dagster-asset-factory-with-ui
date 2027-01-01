# Python refactoring plan

**Next up is R5.** R4 separated source acquisition and file publication.
R5 follows execution through submission and recovery.
Aim for one independently verifiable pull request per milestone. Keep each
extraction in a focused commit so reviewers can follow the moves.

| Milestone | Question a developer should be able to answer | Suggested branch |
| --- | --- | --- |
| [R2 — Report management](#r2--report-management) | What changes on disk when I save or copy a report? | `refactor/report-management` |
| [R3 — Domain graph and asset factories](#r3--domain-graph-and-asset-factories) | Why does an asset depend on this input, and how does it become a Dagster asset? | `refactor/asset-factory` |
| [R4 — Data ingestion and publication](#r4--data-ingestion-and-publication) | Which file can I reuse or download after a failed refresh? | `refactor/data-lifecycle` |
| [R5 — Execution orchestration](#r5--execution-orchestration) | What happens if Dagster accepts a run but Workbench loses the reply? | `refactor/execution-lifecycle` |

## Baseline and scope

- [x] [R1 — Structural foundations](https://github.com/Kelv1nG/dagster-asset-factory-with-ui/pull/19) grouped Python modules and tests by responsibility, extracted shared rules and retained older imports.
- [x] [Startup follow-up](https://github.com/Kelv1nG/dagster-asset-factory-with-ui/pull/20) separated CLI parsing, application startup, sandbox initialization, report loading and legacy execution. See [application startup](../ARCHITECTURE.MD#application-startup) for the current flow.

R2–R5 cover Python internals only. Keep the public API, report YAML, add-on
interfaces, CLI commands and existing sandbox data compatible. Keep Angular
and new features in separate work. [Run selected](../REPORTS.md#run-selected)
already works. Run from node, Run up to node and Retry failed remain on the
[Phase 2.2 feature track](02.2-selective-asset-execution.md). Revisit
[Phase 3 report cycles](03-report-cycles.md) after R5.

## R2 — Report management

Follow [Workspace.save() and Workspace.duplicate()](../../src/report_workbench/workspace.py)
into [ReportLibrary](../../src/report_workbench/reports/library.py). The
[save and copy flow](../ARCHITECTURE.MD#when-you-save) describes what changes
on disk and which inputs stay live in run snapshots.

- [x] Run the focused tests before extraction. Cover an external edit during validation, rollback after a failed definition replacement and copying an unsaved draft.
- [x] Keep catalog, create, read, save and duplicate in `ReportLibrary`. Check compatibility and validate drafts in [configuration.py](../../src/report_workbench/reports/configuration.py). Parse and serialize definitions in [yaml.py](../../src/report_workbench/reports/yaml.py).
- [x] Plan model, scaffold and destination changes in [dbt.py](../../src/report_workbench/reports/dbt.py). Preserve author-managed models, properties and macros.
- [x] Group revisions, locks and reversible writes in [transactions.py](../../src/report_workbench/reports/transactions.py). Check the revision twice under the report lock. Share [bundle copying](../../src/report_workbench/reports/bundles.py) between duplication and [snapshot preparation](../../src/report_workbench/dagster_backend/snapshots.py).

**Done when** a reader can trace a save through one coordinator. A stale shared
save changes nothing, a failed write restores the prior bundle, and copying a
draft leaves the original intact. Reopening a renamed SQL step finds the right model.

```powershell
uv run python -m unittest -v tests.reports.test_report_library tests.reports.test_report_bundle tests.reports.test_configuration_versioning tests.reports.test_sql_transform_defaults tests.api.test_create_report tests.dagster_backend.test_dagster_snapshots
```

## R3 — Domain graph and asset factories

**Implemented in [PR #44](https://github.com/Kelv1nG/dagster-asset-factory-with-ui/pull/44).**
[ReportComponent](../../src/report_workbench/components/report.py),
[history](../../src/report_workbench/dagster_backend/history.py) and
[selection](../../src/report_workbench/dagster_backend/selection.py) now use
the same dependency rules.

- [x] Build a deterministic [ReportGraph](../../src/report_workbench/domain/report_graph.py) from explicit dependencies, named Excel sources and attachment-to-mail edges.
- [x] Centralize unknown-node, cycle and exact-selection checks. Return selected IDs and external parents. Leave freshness decisions to the execution layer.
- [x] Extract [partitions](../../src/report_workbench/execution/partitions.py) and [asset construction](../../src/report_workbench/execution/asset_factory.py) from [ReportWorkspace](../../src/report_workbench/execution/context.py). Preserve compatibility imports.

**Done when** the graph can be tested without Dagster or disk access, and
selection, history and asset construction agree on dependencies. In a chain
of import, transform and render, selecting import and render while omitting
transform must identify the missing transform. Never silently expand the run.

```powershell
uv run python -m unittest -v tests.domain.test_package_structure tests.domain.test_report_graph tests.components.test_report_component tests.execution.test_asset_selection tests.execution.test_report_workspace tests.reports.test_report_variants tests.dagster_backend.test_dagster_execution
```

## R4 — Data ingestion and publication

**Implemented.** Follow the [publication flow](../ARCHITECTURE.MD#publication-and-recovery)
from a named source to its registered files. The scope includes API snapshots,
shared preparation and Outlook operation limits introduced after the original plan.

- [x] Keep declarations and filename rules in [sources.py](../../src/report_workbench/ingestion/sources.py). Move acquisition to [acquisition.py](../../src/report_workbench/ingestion/acquisition.py). Preserve provider contracts, launch authentication, JSON table fan-out, Excel coordinates and DuckDB types.
- [x] Split Outlook [capture](../../src/report_workbench/ingestion/outlook/capture.py), [revision selection](../../src/report_workbench/ingestion/outlook/revisions.py) and [attachments](../../src/report_workbench/ingestion/outlook/attachments.py). Verify shared attachments against their parent message. Keep cache hits and extraction outside live Outlook slots.
- [x] Separate [registration](../../src/report_workbench/outputs/registration.py), [verification](../../src/report_workbench/outputs/verification.py) and [reconciliation](../../src/report_workbench/outputs/reconciliation.py) behind `ArtifactStore`. Roll back local attachment receipts with their files and check journal fingerprints before recovering named sources.
- [x] Separate [path validation](../../src/report_workbench/outputs/policy_paths.py) and [directory collisions](../../src/report_workbench/outputs/collisions.py). Preserve ownership across shared and per-variant folders and independent delivery retries.

**Done when** a failed refresh or receipt write preserves the prior files and
receipts together. A modified or redirected file cannot be downloaded or reused.
A delivery retry copies the verified workbook without running the report again.

```powershell
uv run python -m unittest -v tests.ingestion.test_report_sources tests.ingestion.test_outlook_sources tests.integration.test_api_table_execution tests.components.test_excel_table tests.addons.test_source_addons tests.components.test_typed_nodes
uv run python -m unittest -v tests.ingestion.test_outlook_slots tests.reports.test_shared_assets tests.integration.test_variant_monitoring
uv run python -m unittest -v tests.outputs.test_output_artifacts tests.outputs.test_output_settings tests.outputs.test_output_downloads tests.outputs.test_report_delivery tests.outputs.test_partial_publication
```

## R5 — Execution orchestration

**Start here.** Follow `launch()`, `reserve()`, `submit()` and `_refresh()` in
[ExecutionService](../../src/report_workbench/dagster_backend/execution.py).
Use R3's graph to identify required inputs and R4's receipts to verify them.

Preserve the [batch history contract](../ARCHITECTURE.MD#execution-and-recovery)
when splitting the service. A batch owns its saved limits and a launch keeps
its slot through Outlook waits, cancellation, unknown submissions and final
events. Derive `run_slots` and `wait_reason` at the HTTP boundary. Reconcile
from launch journals after restart, including the single-slot fallback for
older rows. A wait indicator alone cannot establish ownership.

- [ ] Introduce typed internal plans and submission results alongside [existing Dagster models](../../src/report_workbench/dagster_backend/models.py). Preserve the serialized run journals and HTTP response shapes.
- [ ] Separate planning, snapshot activation, GraphQL submission and journal updates. Keep each reservation and the write before submission visible in the coordinator. Preserve the active workspace policy as [concurrent variants](02.3-variant-concurrency.md) roll out.
- [ ] Isolate event polling, cancellation and restart recovery. Distinguish rejection from an unknown submission result. Reconcile by launch identity before releasing the run slot.
- [ ] Give [freshness](../../src/report_workbench/dagster_backend/freshness.py) and [materialization history](../../src/report_workbench/dagster_backend/history.py) one shared basis for reuse decisions. Keep [batch coordination](../../src/report_workbench/execution/batches.py) on the same submission path as manual runs.

**Done when** a lost launch reply reconciles to the existing run without a
second submission. Restarting preserves selection and cancellation state.
Rebuilding a projection yields the same reuse decisions for each report,
location, period and variant. A failed batch item cannot strand the queue.

```powershell
uv run python -m unittest -v tests.execution.test_execution_service tests.execution.test_asset_selection tests.execution.test_report_freshness tests.execution.test_run_projection tests.execution.test_batch_runs
uv run python -m unittest -v tests.dagster_backend.test_dagster_recovery tests.dagster_backend.test_dagster_cancellation tests.integration.test_native_asset_control tests.execution.test_execution_facade
```

## Closing each milestone

1. Run the focused tests above before and after the extraction. Add a regression test for any uncovered behavior. Record any test removal and its reason in the PR.
2. Run the full [development checks](../DEVELOPMENT.md#checks), including test discovery, Dagster definitions, Ruff and ty. Report failures and environment skips separately.
3. Update the [repository map](../ARCHITECTURE.MD#repository-map) with the new owners. Link the merged PR here and advance the next milestone in the [roadmap](README.md#python-refactoring).

The startup baseline was 570 discovered test methods, 561 passed and nine
skipped because Windows blocked directory links. One method had four subtests,
so `unittest` reported 12 skips. Run the redirect cases on a link-capable
host when changing file handling. Compare the discovered tests by name as
coverage grows.
