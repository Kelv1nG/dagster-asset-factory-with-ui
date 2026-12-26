# UI to FastAPI to Dagster API Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans
> to implement this plan task-by-task in the current chat, with one independent
> review at the end. Implementation is complete; see the verification record.

**Goal:** Let analysts cancel a running report and rerun one asset through our
custom UI, backed by native Dagster services accessed through FastAPI.

**Architecture:** Workspace retains report editing and exposes an execution facade.
An ExecutionService snapshots reports and journals submissions. A narrow GraphQL
adapter submits, observes and cancels native Dagster runs. An application-owned
Dagster webserver manages the local code location; analysts use only our UI.

**Tech Stack:** Python 3.12, FastAPI 0.165.0, Uvicorn 0.54.0, Dagster /
dagster-webserver / dagster-graphql 1.13.30, existing Svelte, dbt and DuckDB.

**Spec:** ../specs/2026-12-01-ui-fastapi-dagster-api-design.md

## Global constraints

- Branch: `codex/ui-fastapi-dagster-api-integration`; preserve all existing edits.
- First increment: full-report run, rerun ONE asset, cancel a live run. No
  multi-selection, automatic upstream runs, scheduling, remote server or native UI.
- Bind services to loopback and use the same bundled Python runtime. No Docker,
  WSL, Windows service installation or new analyst prerequisites.
- One active execution per sandbox; keep Local/Shared and month output isolation.
- Preserve successful existing API fields, JSON errors, report-conflict HTTP 409,
  2,000,000-byte mutation limit, same-origin writes and confined file downloads.
- Existing history and original input files survive. Cancellation does not undo
  outputs. Unknown submission/cancellation outcomes must not be shown as success.
- Native Dagster can still start per-run workers. Measure performance; promise
  no startup reduction without evidence.
- Source integration, local acceptance build and documentation are in scope;
  publication, Git commits and overwriting release archives are not authorized by
  this planning request. Keep the verified baseline separately before coding.

## File structure and interfaces

Create the focused package `src/my_project/dagster_backend/`:

| File | Responsibility |
| --- | --- |
| `models.py` | PreparedReport, NativeRun, EventPage, LogPage and service error types. |
| `owned_process.py` | Owned Windows process tree / POSIX process group lifetime. |
| `runtime.py` | Dagster webserver, generated workspace config, readiness and shutdown. |
| `snapshots.py` | Immutable report snapshots and atomic active descriptor. |
| `definitions.py` | Code-location loader and named `workbench_report` job. |
| `graphql.py` | Explicit GraphQL operations, bounded transport and response decoding. |
| `execution.py` | Launch journal, native run mapping, busy/cancel/recovery policy. |
| `history.py` | Event-to-existing-UI projection, incremental logs and legacy history. |

Keep `workspace.py` as the report service and facade; remove its new-run Popen and
direct Dagster polling once native integration passes. Retain validation mode in
`ui_worker.py`; legacy run mode is not the fallback for a failed backend.

Shared types:

```python
AssetKeyPath = tuple[str, ...]

@dataclass(frozen=True)
class PreparedReport:
    snapshot_id: str
    snapshot_path: Path
    report_id: str
    location: str
    revision: str
    asset_keys: tuple[AssetKeyPath, ...]

# NativeRun includes run_id, status, tags, start/end times and selected asset keys.
# EventPage includes normalized events, an opaque next cursor and has_more.
# LogPage includes stdout, stderr and an opaque next cursor.
```

Required boundaries (type names above live in `models.py`):

```python
DagsterRuntime.start() -> DagsterApi
DagsterRuntime.close() -> None
SnapshotCatalog.prepare(report_id: str, location: str, revision: str) -> PreparedReport
SnapshotCatalog.activate(prepared: PreparedReport) -> None
DagsterApi.reload_location(expected_snapshot_id: str) -> None
DagsterApi.launch(prepared: PreparedReport, launch_id: str, month: str,
                  asset_keys: tuple[AssetKeyPath, ...]) -> str
DagsterApi.find_launch(launch_id: str) -> list[NativeRun]
DagsterApi.get_run(run_id: str) -> NativeRun
DagsterApi.events(run_id: str, cursor: str | None, limit: int = 100) -> EventPage
DagsterApi.logs(log_key: tuple[str, ...], cursor: str | None,
                limit: int = 24000) -> LogPage
DagsterApi.terminate(run_id: str) -> None
ExecutionService.launch(report_id: str, month: str, location: str = "local",
                        revision: str | None = None, *, asset_id: str | None = None) -> dict
ExecutionService.cancel(launch_id: str) -> dict
ExecutionService.runs() -> list[dict]
ExecutionService.busy() -> bool
ExecutionService.close() -> None
```

Constructors receive explicit sandbox paths, owned runtime/API dependencies and
ReportLibrary. All synchronous boundaries stay in FastAPI sync endpoints. No
module-level singleton, cwd change or execution-specific environment mutation in
the FastAPI process. The code-location entry owns its process environment.

## Review focus

1. Windows cancellation during a real dbt process must stop descendants and allow
   another DuckDB run; Task 1 feasibility and Task 5 cancellation tests own this.
2. A lost launch response can hide a successful native run: no automatic mutation
   retry or second launch; Tasks 4 and 6 exercise unknown/reconciled outcomes.
3. Managed code reload must use the new saved snapshot, while an active run keeps
   its old revision; Tasks 1 and 3 cover fresh reconstruction and reload races.
4. Local and Shared reports with identical asset keys must not share displayed
   status or output paths; Tasks 3 and 4 test ownership-tag-filtered projections.
5. A crash/update/duplicate launch must not orphan service processes or rewrite
   live history; Tasks 2 and 7 cover owned-tree cleanup and launcher identity.

## Task 0: Preserve the existing baseline

**Files:** git-ignored `.cache/ui-fastapi-dagster-api-baseline/` only.

- [x] Record branch, HEAD, status, current test receipts and hashes of changed files.
  Save `git diff --binary HEAD --output=<baseline>/tracked.patch` plus copies of
  nonignored untracked files and their manifest. Do not use PowerShell text
  redirection for a binary Git patch. Do not stage or reset anything.
- [x] Read back the manifest and verify every saved hash. Expected: all current
  tracked edits and new source/docs/assets are recoverable independently of later
  integration edits. Preserve this baseline for review; branch creation alone did
  not commit the current FastAPI work.

## Task 1: Prove native Windows execution before integration

**Files:** create `tests/test_dagster_feasibility.py` and
`tests/fixtures/dagster_api_report.py`; modify `pyproject.toml` and `uv.lock`.

**Interfaces:** consumes the installed report component and native GraphQL schema;
produces a passing platform feasibility gate and a small timing receipt in `.cache/`.

- [x] Write a real-service test fixture with named upstream/downstream assets, a
  slow cancellable step, and a snapshot loader. Launch from a path containing
  spaces and non-ASCII text with temporary DAGSTER_HOME and free TCP ports.
  Assertions: GraphQL responds; selection runs only the requested asset; the
  month tag is preserved; repeat runs retain webserver/code-location PIDs when
  the revision is unchanged; an edited snapshot is loaded after managed reload.
- [x] Run `uv run --locked python -m unittest tests.test_dagster_feasibility -v`.
  Expected RED: the production launch/reload boundary has not been introduced.
- [x] Promote `dagster-webserver==1.13.30` and explicitly pin
  `dagster-graphql==1.13.30` in production requirements, keeping dagster 1.13.30.
  Use a minimal real GraphQL harness rather than a new custom report executor.
- [x] Extend the feasibility test to cancel the real report's dbt subprocess and
  immediately rerun against the same database. Assert the canceled worker/dbt
  child have exited and another sandbox remains running. Always clean owned
  children in a finally block; tests may not kill unrelated Python processes.
- [x] Rerun the command. Expected GREEN on native Windows. Capture cold service
  readiness, repeat submission and first-step times separately. If execution,
  managed reload or Windows termination is unsupported, stop integration and
  report that precise blocker rather than substituting another architecture.

## Task 2: Own the service lifecycle and readiness

**Files:** create `dagster_backend/{__init__,models,owned_process,runtime}.py`,
`tests/test_dagster_runtime.py`; modify `ui.py`, `app_runtime.py` and
`packaging/launcher/Workbench.psm1`.

**Interfaces:** produces DagsterRuntime.start()/close(), an owned-process helper,
and an initially empty `workbench` code location for the GraphQL adapter.

- [x] Write failing tests for loopback-only runtime config, independent sandboxes,
  startup failure cleanup, a root process crash, duplicate app startup and normal
  shutdown. Assert app readiness is not published before its backend responds.
- [x] Run `uv run --locked python -m unittest tests.test_dagster_runtime -v`.
  Expected RED for the absent runtime/lifetime helper.
- [x] Implement the owned process tree before spawning service descendants. Windows
  must use a Job Object with kill-on-close; do not rely only on a parent PID after
  the parent has crashed. On POSIX use an owned process group. Isolate native OS
  handling in owned_process.py and prove ownership with actual subprocess tests.
- [x] Start `sys.executable` with the existing packaged isolation flags and
  `-m dagster_webserver -h 127.0.0.1 -p <free-port> -w <runtime-workspace.yaml>`.
  Set DAGSTER_HOME to sandbox/state and choose the bootstrap code file's bundled
  executable explicitly. Use managed Python-file location `workbench`, not an
  external static gRPC endpoint. Disable telemetry and use direct/default run
  coordination, DefaultRunLauncher and in-process asset execution. No daemon.
- [x] Integrate ownership in ui.py before session.publish. Use a 75-second backend
  startup deadline and 90-second launcher startup deadline. Extend health with
  `engine: {status: "ready" | "unavailable"}` while preserving app identity and
  duplicate-launch checks. A later service failure disables launches with JSON
  503 and keeps the editor accessible; reopening the app recovers the service.
- [x] Rerun runtime and `tests.test_app_runtime`. Expected GREEN, with no orphan
  descendants and no native service requirement for ordinary in-process API tests.

## Task 3: Load immutable report snapshots into a managed code location

**Files:** create `dagster_backend/{snapshots,definitions}.py`,
`tests/test_dagster_snapshots.py`; modify snapshot-oriented existing tests only
where the new documented cache path changes their expectation.

**Interfaces:** produces PreparedReport, SnapshotCatalog.prepare()/activate(),
and `load_definitions(descriptor_path: Path) -> dg.Definitions`.

- [x] Write failing tests asserting the same revision/location/source path reuses
  a cached snapshot, changed SQL/external template/dbt project produces a new
  identity, copy-time conflicts preserve the active descriptor, and Local/Shared
  reports with the same ID keep distinct paths. Empty bootstrap Definitions load.
- [x] Run `uv run --locked python -m unittest tests.test_dagster_snapshots -v`.
  Expected RED for the absent snapshot catalog.
- [x] Implement content-addressed snapshots under execution/snapshots, using the
  existing revision() and copy_bundle() locking/confinement. Publish complete
  descriptors atomically. Keep source workbooks as references; never silently
  freeze them as cached report outputs. Snapshot collection/deletion is deferred.
- [x] Generate the stable Python-file entry reading execution/active.json. In
  that process set Local/Shared workspace/resource roots, load report Definitions,
  and expose `workbench_report` with monthly partitions, in-process executor and
  `workbench/snapshot_id` job tag. No active descriptor means empty Definitions.
- [x] Add real managed-location tests: reload exposes the expected snapshot tag;
  a run worker reconstructs from that immutable snapshot; a later source edit
  cannot change it; an unchanged rerun does not reload the location. Active or
  unresolved runs prohibit activation of another descriptor.
- [x] Rerun snapshot tests and the Task 1 managed-reload test. Expected GREEN.

## Task 4: Submit and observe native runs through GraphQL

**Files:** create `dagster_backend/{graphql,execution,history}.py`,
`tests/test_dagster_api.py`, `tests/test_dagster_execution.py`; modify `workspace.py`,
`api/{schemas,runs,app}.py`, `tests/test_api.py` and `tests/test_ui.py`.

**Interfaces:** produces DagsterApi and ExecutionService methods listed above;
Workspace.launch gains keyword-only `asset_id: str | None = None` and delegates.

- [x] Write transport/contract tests with explicit GraphQL response fixtures from
  installed 1.13.30: launchRun success, HTTP-200 error unions, validation failures,
  service outage, missing run, reload mismatch, and paginated events/captured logs.
  Use bounded urllib HTTP with ProxyHandler({}); no private client `_execute` API.
  Timeouts: reads/cancel 10 seconds, launch/reload 30 seconds. Never automatically
  retry a launch mutation. Limit event pages to 100 and returned console to 24000
  characters. Keep GraphQL documents and error decoding inside graphql.py.
- [x] Write execution regressions: missing asset_id retains full-report execution;
  `summary` selects `[report_id, "summary"]` only; `source:sales_pack` selects the
  source key; empty/unknown IDs submit nothing; a report revision conflict stays
  409; summary-only without input tables fails with the current actionable input
  error rather than running upstream automatically.
- [x] Run `uv run --locked python -m unittest tests.test_dagster_api tests.test_dagster_execution -v`.
  Expected RED for missing adapter/service behavior.
- [x] Implement a launch journal before POSTing GraphQL. Discover/validate the
  repository and named job in the loaded location; submit assetSelection plus
  `dagster/partition`, `analyst_launch`, report, location and stable workspace-ID
  tags. Persist a stable random workspace ID under execution/ while owning the
  sandbox; app session instance IDs remain ephemeral. Native run ID and app
  launch ID are separate. Journal entries include `backend="dagster-api"`.
- [x] Serialize one submission without holding Workspace's lock during network
  waits. Use explicit pending/accepted/unknown/rejected submission states. A
  timeout reconciles by launch/workspace tags and never blindly resubmits; one
  zero-result poll cannot clear the unknown state. Block another execution and
  descriptor change until resolution. An endpoint retried for an unresolved
  launch must not create a duplicate native run. Surface its launch ID in errors.
- [x] Map native statuses/events into existing run JSON and persist incremental
  cursors. Derive latest asset state by report/location/month and ownership tags,
  never by global AssetKey alone (Local/Shared can have identical keys). Persist
  a rebuildable monthly projection so untouched asset state survives partial
  runs and the 30-row visible history limit. Keep run-scoped nodes separate.
- [x] Extend the projection with invalid-input markers for assets that actually
  started and later failed/canceled/interrupted. Add tests that a downstream-only
  launch is rejected with HTTP 409 and code `upstream_rebuild_required` until a
  successful rebuild of that prerequisite, including after reopening the app.
  Include `asset_ids` in that error so the UI can name what needs rerunning.
  Running the marked asset itself or a whole report remains allowed. Never taint
  an asset solely because it was not selected or has no recorded history.
- [x] Preserve legacy JSON/log history via a read-only compatibility path. On
  startup reconcile native entries through GraphQL before marking any run
  interrupted; the old process-handle busy() test no longer determines new runs.
  Poll native stdout/stderr through capturedLogs; never expose its raw backend
  download URLs to browser code. Keep FastAPI's existing workbook routes.
- [x] Add real-service integration assertions: full report succeeds with final
  Excel total 1400; summary-only rerun leaves upstream materialization counts
  unchanged; a saved SQL edit affects that rerun; two months and Local/Shared
  scopes remain isolated. Health responds while launch/read operations block.
- [x] Rerun the command plus `tests.test_api tests.test_ui`. Expected GREEN.

## Task 5: Safe cancellation and immediate asset rerun

**Files:** extend `dagster_backend/{graphql,execution}.py`, `workspace.py`,
`api/runs.py`; modify `dbt_cli.py` if native cancellation does not clean its child;
create `tests/test_dagster_cancellation.py` and API cancellation regressions.

**Interfaces:** Workspace.cancel(launch_id: str) -> dict; REST endpoint
`POST /api/runs/{launch_id}/cancel`; DagsterApi.terminate uses SAFE_TERMINATE.

- [x] Write failing tests: cancel is accepted for an owned running launch;
  wrong-sandbox/unknown launch is rejected; duplicate cancellation and
  cancel-after-success are harmless; a timeout leaves the outcome unconfirmed;
  cancel requested during submission is retained until run ID reconciliation.
- [x] Run `uv run --locked python -m unittest tests.test_dagster_cancellation -v`.
  Expected RED before cancellation is wired into the service.
- [x] Implement cancellation without the launch network lock. Record intent
  atomically, resolve the native ID, send SAFE_TERMINATE and expose CANCELING
  until the terminal status is confirmed. Completion winning the race stays
  SUCCESS. A launch of another asset is rejected while prior termination is
  unconfirmed. Do not use MARK_AS_CANCELED_IMMEDIATELY.
- [x] If necessary replace dbt_cli.run_model's subprocess.run with an owned Popen
  try/finally that forwards Dagster interruption and waits for its own child.
  Cancellation still travels through Dagster; this is cleanup inside an asset,
  not a second FastAPI process-kill API. Preserve dbt diagnostics and exit errors.
- [x] Add a real Windows test canceling during dbt, verify no child continues
  writing, then rerun that asset using the same monthly database successfully.
  Also exercise cancel during extraction/render, service shutdown and cancel
  against an unrelated sandbox. Validate safe termination before unblocking a
  rerun; uncertain state must remain visibly uncertain, not a fabricated cancel.
- [x] Rerun cancellation, execution and runtime tests. Expected GREEN.

## Task 6: Add simple analyst controls

**Files:** modify `frontend/src/lib/workbench.svelte.js`, `frontend/src/App.svelte`,
`frontend/src/components/{NodeSettings,RunActivity,RunHistory,WorkflowCanvas,StatusBadge}.svelte`,
`frontend/src/app.css` only as needed; extend `frontend/tests/app.test.mjs`.

**Interfaces:** `workbench.runAsset(assetId: string)` sends optional asset_id through
the same saved-draft flow as run(); `workbench.cancelRun(launchId: string)` operates
while report editing/running controls are busy. Retain selected-node inspection.

- [x] Write failing UI tests selecting summary and clicking Run this asset:
  request month/location/revision/asset_id are correct; dirty SQL saves first;
  a conflict prevents execution; invalid JSON prevents save/run. Existing Run
  report sends no asset_id. Cover source-node execution without multi-selection.
- [x] Write tests for Cancel run during an active run, Canceling label, repeated
  click prevention, cancellation error, cancel after completion, stale polling
  response and service unavailable. The busy flag must not disable Cancel run.
  Unknown submission shows a status-reconciliation message, not a second Run.
  For `upstream_rebuild_required`, name the prerequisite and explain how to rerun
  it; do not present the error as an optimistic-edit conflict or automatically run
  extra assets. Adjust the existing `error.status === 409` shortcut accordingly.
- [x] Run `npm test --prefix frontend`. Expected RED for absent controls/actions.
- [x] Add Run this asset to node settings and Cancel run to active run activity.
  Label partial history with the asset and month, distinguish run status from
  previous materialization status, and preserve untouched nodes after partial
  runs. No native Dagster UI, GraphQL port or service-management control appears
  in analyst flows. Use the existing error/toast styles and accessible buttons.
- [x] Rerun npm tests. Expected GREEN with rebuilt compiled UI assets. In a real
  browser: run the example, edit summary SQL, rerun summary only, cancel a slow
  run, rerun, and inspect updated output through the custom UI and FastAPI docs.

## Task 7: Package, recover, and verify the whole path

**Files:** modify `packaging_smoke.py`, `release_artifacts.py`, `tools/build_release.py`
only if needed, `packaging/launcher/Workbench.psm1`, `packaging/tests/launcher.tests.ps1`,
`tests/test_api_runtime.py`, `tests/test_release_build.py`, and
`docs/ARCHITECTURE.MD` and `docs/{UI,PACKAGING,WINDOWS_QUICKSTART}.md`.

**Interfaces:** existing launcher entry points, bundled imports and app identity
remain; source and packaged launches default to native Dagster after these gates.

- [x] Add failing package tests that require webserver/GraphQL and all backend
  modules in the portable runtime. Exercise a relocated wheel/runtime without
  source checkout, Node, global Python or console-script paths. Native runtime
  smoke uses GraphQL, not the old ui_worker run mode.
- [x] Test duplicate launch, closing during submission/cancellation, reopening
  after a crash, service loss, unknown submission recovery and legacy history.
  Verify Windows process-tree ownership and both 90-second launcher diagnostics
  and cleanup. Do not reset native active entries solely because the UI restarted.
- [x] Update the import-only quick check without starting services on every
  launcher cache verification. Full acceptance starts native services and checks
  full report, selected rerun, cancellation and another rerun. No network share
  is required for local acceptance; keep real SMB/UNC acceptance explicitly pending.
- [x] Run:
  `uv run --locked python -m unittest discover -s tests -v`;
  `npm test --prefix frontend`;
  `uv run --locked ruff check src tests`;
  `uv run --locked ruff format --check src tests`;
  `uv run --locked ty check src tests`;
  `uv run --locked dg check defs` with an isolated DAGSTER_HOME;
  native PowerShell launcher/delivery tests; `git diff --check`.
  Expected: all pass, no orphan processes, no changes to original source workbooks.
- [x] Build a NEW local acceptance release using existing build tooling, with a
  unique build ID. Verify startup, partial rerun and cancellation in that runtime.
  Do not publish, overwrite an archive, or update a shared feed. Record size and
  cold/repeated timings beside the baseline; do not claim zero per-run startup.
- [x] Update the architecture guide and short operating instructions: run report,
  run one asset, cancel, preserve prior files, and reopen after an engine failure.
  List scheduling/queues and multi-selection as deferred scope.
- [x] Obtain one read-only independent review of the complete integration. Fix
  important findings with failing-then-passing regressions and rerun the affected
  full suites. Leave the current branch and unrelated checkout changes intact.

## Planning self-review

The plan covers the selected architecture and the user's narrowed scope. Existing
API behavior, snapshots, mutable code-location reload, native process lifecycle,
Windows cancellation, unknown network outcomes, legacy history and packaging each
have an owning task and observable acceptance criteria. Task dependencies are
sequential: feasibility -> lifecycle -> snapshots -> native execution -> cancellation
-> analyst controls -> portable acceptance. Planning made no product changes. Implementation is now complete; see
[the verification record](2026-12-01-ui-fastapi-dagster-api-progress.md).
