# UI to FastAPI to Dagster API: first increment

Status: implemented and locally verified on December 1, 2026. See the
[verification record](../plans/2026-12-01-ui-fastapi-dagster-api-progress.md). Branch:
`codex/ui-fastapi-dagster-api-integration`.

## Intent and agreed scope

Analysts continue using our custom UI. FastAPI becomes the adapter to Dagster's
GraphQL API for execution, progress, and cancellation. Dagster's native UI is not
part of the analyst workflow.

The user's immediate priorities are canceling a running report and rerunning one
asset during a trial. Keep the existing Run report action as well. Rerun means a
new materialization of that asset for the selected report month, using existing
upstream data. It does not mean restarting an old Dagster run from a step.

Multi-asset selection, automatic upstream selection, schedules, sensors, queues,
parallel report runs, remote hosting, authentication, and replacing the editor
are outside this increment. They remain possible later. Missing prerequisite
data must produce an actionable error, never an implicit full report run.

## Alternatives and selected direction

1. Add selection to the current fresh worker: smallest change, retains repeated
   startup, and leaves orchestration owned by Workspace.
2. Keep a custom worker alive: may reuse imports, but we own execution lifecycle,
   cancellation, and recovery.
3. Put native Dagster services behind FastAPI: selected by the user for flexibility.
   More local services and packaging work; uses Dagster's run launcher and API.

The first increment remains local and portable on Windows. Keeping one Dagster
deployment per sandbox, using a managed code location, and initially omitting the
daemon are engineering proposals, not additional user requirements.

## Proposed architecture

```mermaid
flowchart TD
    UI[Custom analyst UI] -->|REST| API[FastAPI]
    API --> WS[Workspace: files, revisions, and execution facade]
    WS --> EXEC[ExecutionService: snapshots and launch journal]
    EXEC -->|GraphQL over loopback| DG[Dagster webserver]
    DG --> CODE[Dagster-managed code location]
    CODE --> WORKER[Dagster-launched run worker]
    WORKER --> STEPS[Report assets and dbt subprocess]
```

The app supervisor starts the Dagster webserver once per application session;
Dagster manages its Python code-location process. The supervisor does not start
a custom report worker for each request. Native Dagster may still start a worker
per run. This change promises API integration and lifecycle ownership, not zero
startup cost. Measure service startup, repeat-run submission, and time to first
asset event separately before claiming a performance improvement.

No daemon is necessary for the initial manually submitted runs. Explicitly use
DefaultRunLauncher and the direct/default run coordinator; retain the existing
in-process asset executor so one run does not add one process per asset. Keep one
active execution per sandbox to protect its monthly DuckDB files.

## Runtime and ownership

- Bind FastAPI, GraphQL and code-server TCP listeners to loopback. Browser code
  calls only FastAPI; do not add an arbitrary GraphQL proxy or Dagster UI link.
- Start Dagster via the bundled interpreter/module, never an absolute console
  wrapper. Pin dagster-webserver and dagster-graphql to 1.13.30 alongside the
  existing dagster 1.13.30. No upgrade is part of this increment.
- Keep `DAGSTER_HOME=<sandbox>/state`. Telemetry stays disabled. Service launch
  settings belong under `<sandbox>/execution/`; reports, resources and historical
  records retain their existing locations and identities.
- Acquire sandbox ownership before creating or reconciling any execution state.
  Publish app readiness only after GraphQL and the bootstrap code location respond.
  Backend startup deadline: 75 seconds; total launcher deadline: 90 seconds.
- Use an owned process-tree helper: Windows Job Object with kill-on-close and
  child startup coordinated before it can spawn unowned descendants; POSIX owned
  process group. A parent's crash must not orphan Dagster or dbt processes. Do not
  terminate a PID read from a stale endpoint, or another sandbox's services.
- Normal shutdown stops accepting submissions, requests safe cancellation of its
  active run, waits up to 20 seconds, then cleans up its owned service tree. All
  children must stop before sandbox ownership is released. Preserve existing files.
- After initial startup, a service failure leaves the UI available for editing:
  `/api/health` retains the existing app identity and adds `engine.status`.
  Launch/cancel fail with a useful JSON 503; history may show cached records with
  an explicit unavailable warning. Do not invent terminal run states or silently
  switch back to the old worker backend. Recovery begins with closing/reopening
  the app; automatic restart is deferred.

## Edited reports, snapshots, and code loading

Continue optimistic revisions and report-bundle snapshotting, including external
templates and dbt projects. Source workbooks remain references to live input files.

Cache immutable snapshots at `execution/snapshots/<compact-key>/report/`.
The directory key is the first 24 digest characters to keep Windows paths short;
verify the complete SHA-256 snapshot identity in its descriptor before reuse.
Snapshot identity combines report ID, Local/Shared location, resolved source path,
and the existing report-library revision (which includes external templates and
dbt projects). Verify revision while copying; publish a new snapshot atomically.
Persist the normalized configuration and source revision with the descriptor.

A stable generated Python entry file reads `execution/active.json` in its own
code-location process. It sets that process's output roots for Local/Shared scope,
loads the immutable report snapshot, and exposes a named job `workbench_report`.
Initially it exposes empty Definitions so the app can start before a report runs.

Use a Dagster-managed Python-file location named `workbench`, with the bundled
executable explicitly selected. When snapshot identity changes, update the active
descriptor atomically and reload the managed location through GraphQL; await its
loaded revision before submitting. Repeating the same asset without a report edit
reuses that loaded location. Never reload/change the active descriptor while a run
is submitting, running, canceling, or of uncertain status. Saves cannot mutate a
snapshot already used by a run. User-level report edits keep existing locking rules.

Do not assume reload of a separately managed external gRPC server reloads Python
definitions: official client documentation distinguishes that case. The Windows
feasibility task must prove managed-location reload and snapshot isolation.

## API contract

Keep current successful routes and JSON fields. All validation and conflict errors
retain `{error: ...}`, with report conflicts remaining HTTP 409. Existing same-origin
write restrictions, the 2,000,000-byte limit, and download confinement remain.

Extend `POST /api/runs` with optional `asset_id: str | None = None`:

```json
{"report_id":"monthly_sales","month":"2026-10","location":"local","revision":"...","asset_id":"summary"}
```

Omitted/null means the entire report. A step name maps to `[report_id, step]`;
`source:sales_pack` maps to `[report_id, "sources", "sales_pack"]`. Reject unknown
or empty IDs before submission. Derive keys on the server; accept no arbitrary
job/location or GraphQL selector from the browser. Set the monthly partition tag
and report/launch/sandbox ownership tags on the native run.

Add `POST /api/runs/{launch_id}/cancel`, no request body. The application launch
ID stays distinct from the native Dagster run ID. Resolve through its own journal
and validate sandbox ownership before calling GraphQL termination. Repeated cancel
requests and cancel-after-completion are idempotent. A historical legacy run has
no active service worker to cancel; return its actual terminal state.

Dagster is authoritative for new run states/events. Project them into the existing
run response and add `asset_id`, `selection` and `submission_state`. UI states:
QUEUED, RUNNING, CANCELING, CANCELED, SUCCESS, FAILURE; retain INTERRUPTED for older
worker history and proven orphaned legacy runs. An unselected asset is not marked
skipped/failed because it did not participate. Keep run-scoped statuses separate
from the latest known per-asset materialization for that report/location/month.

## Reliable submission and progress

Write a launch journal before the network call. Add a unique `analyst_launch` tag
and stable sandbox/report ownership tags. Serialize submissions with a short
workspace lock, but do not hold that lock across long network waits: health,
polling and cancellation must remain usable. Reconcile unknown submissions via
GraphQL tag queries. Never automatically retry a timed-out launch mutation: it may
have succeeded. Keep the journal and snapshot pinned, expose
`submission_state="unknown"`, and block another launch until it is resolved.
No matching run in one poll is not proof that the submission failed.

Read new-run status, step events, materializations and stdout/stderr through the
GraphQL adapter. Use bounded event/log pages and cursors. Keep current UI polling;
WebSockets are unnecessary here. Do not return backend log-download URLs to the
browser: retrieve bounded captured logs in FastAPI. Existing file downloads remain
FastAPI routes. Legacy records/logs and Dagster storage may be read locally only
for the read-only history compatibility path, never to launch new runs.

## Cancellation and asset reruns

Use `terminateRun` with `SAFE_TERMINATE`. Acknowledgement means a cancellation
request was accepted; show Canceling until Dagster confirms a terminal state.
Never use mark-canceled-only behavior to claim work stopped. Before allowing a
rerun, prove the old worker and its dbt child stopped and the DuckDB file can be
used again. Preserve whatever completed steps wrote; cancellation is not rollback.
If safe termination cannot be confirmed, keep launches blocked and show the error.

Recovery exception: after reopening, verify the previous app process identity and
that its named Windows Job Object no longer contains processes. A native run tagged
with that stopped service generation may then be reconciled through Dagster's
mark-canceled API policy. This records already-proven termination; it must never
be used as the mechanism for stopping a live run. Persist session ownership and
native generation tags, and reject recovery when ownership cannot be proved.

The feasibility gate must exercise native Windows cancellation, including a real
dbt subprocess. Where necessary, make `dbt_cli.run_model` forward interruption and
close/wait for its own child. No table-wide transactions or output rollback are
introduced. An unconfirmed/aborted upstream write is not certified as reusable;
the UI should advise rerunning the affected asset before using its results.

First-version policy: block a downstream-only run if a declared upstream
asset started and then failed, was canceled, or was interrupted after its last
successful materialization for this report/location/month. Persist this invalid
input marker across app restarts. Rerunning the affected asset itself is allowed;
its next successful materialization clears its marker. A whole-report run may
also rebuild prerequisites. An upstream asset with no recorded failed/canceled
attempt is not blocked merely because this application has no history for it;
the runner still checks actual input availability. This is application policy;
native Dagster does not enforce this extra reuse guard.

## Analyst UI

- Keep Run report for the full graph.
- The selected node's settings gain Run this asset, with the existing month picker.
  Save a dirty draft before either run, preserving conflict handling. Label the
  result with the selected asset so success does not imply the full report ran.
- Run activity gains Cancel run for a live native run; show Canceling and disable
  duplicate clicks until reconciled. Cancellation must remain accessible while
  report controls are busy. Do not require a new confirmation dialog.
- A partial run must not erase previously known statuses for untouched nodes.
  Derive their latest monthly materialization state from persisted events. Clearly
  indicate when the displayed status belongs to the selected run versus history.
- Keep technical service names, ports and GraphQL details out of analyst controls.

## Acceptance and exploration boundary

First prove on Windows: startup on free TCP ports, repeated selected runs through
GraphQL, code reload after an edit, safe cancellation during dbt, and complete
owned-tree shutdown. Stop and report a concrete platform blocker if this fails;
do not replace the architecture with a custom persistent worker without agreement.

Then verify full-run parity, a successful summary-only rerun using prior inputs,
missing-input failure, rerun after SQL changes, month/location isolation,
cancellation races, ambiguous submissions, service loss, historical runs, packaged
runtime relocation, and duplicate-launch identity. Record cold/repeated timings
without a fabricated performance threshold. Build a new local acceptance ZIP only
after source integration passes; never overwrite or publish an existing release.

Existing checkout changes remain intact and uncommitted during planning. The
initial code baseline must be preserved separately before implementation; do not
mix a baseline checkpoint with the integration changes or rewrite main.

## Planning review

A read-only independent builder check found one material question: whether a
downstream-only run may use results left by an aborted upstream write. The proposed
policy above blocks that reuse until a successful rebuild. Other architectural
details were sufficiently specified to plan. No implementation has begun; the
user should review this policy with the plan.

## References checked

- [OSS architecture](https://dagster.io/docs/deployment/oss/oss-deployment-architecture)
- [GraphQL API](https://dagster.io/docs/api/graphql)
- [Python client and reload caveat](https://dagster.io/docs/api/graphql/graphql-client)
- [Managed code locations](https://dagster.io/docs/guides/build/projects/workspaces/workspace-yaml)
- Installed 1.13.30 client, schema, managed-location reload and run-launcher source.
  Public web docs currently describe 1.13.31; implementation tests target 1.13.30.
