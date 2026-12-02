# How the UI, FastAPI and Dagster work together

**Analysts use our UI. FastAPI handles its requests. Dagster's API manages report
execution, progress and cancellation behind the scenes.** Everything runs locally.

```mermaid
flowchart TD
    UI[Analyst UI] <-->|REST and JSON| API[FastAPI]
    API --> WS[Workspace service]
    WS --> EXEC[Execution service]
    EXEC <-->|Private GraphQL API| DAG[Dagster webserver]
    DAG --> CODE[Managed report code location]
    CODE --> WORKER[Dagster run worker]
    WORKER --> STEPS[Excel, DuckDB and dbt steps]
```

## What stays running

The launcher starts FastAPI and a private Dagster service. Dagster keeps the report
code location available. Those services stay up while the app's console is open.
Dagster can start a separate worker for each report or asset run; that worker exits
when the run ends. Keeping the services available does not remove all per-run
startup costs. Node.js is needed for development builds, not by packaged users.

The browser calls only FastAPI. The internal Dagster address is managed by the app;
analysts do not need Dagster's native UI or GraphQL syntax.

## When you save

The browser sends the edited configuration, SQL and layout to `PUT /api/report`.
A short-lived validation process checks that the report definitions can load.
If valid, the files are saved. Saving does not run report assets.

Shared report revisions protect against overwriting another analyst's changes.
A conflict preserves your browser draft so you can reload or save a local copy.

## When you run a report or one asset

1. **The UI saves a changed draft**, then calls `POST /api/runs` with the report,
   month, location and revision. Run this asset also supplies its `asset_id`.
2. **Workspace delegates to the execution service.** It checks the request and
   prepares an immutable snapshot of configuration, SQL and templates. Unchanged
   report revisions reuse a cached snapshot. Source workbook references are read
   when their asset runs.
3. **The execution service prepares Dagster.** A changed snapshot is loaded into
   the managed code location. The snapshot is pinned until the execution ends.
4. **FastAPI's backend submits through GraphQL.** Dagster receives the named job,
   month and selected asset keys, then launches its run worker. Run report selects
   the full graph; Run this asset selects just that node.
5. **The worker executes the asset functions.** Our code reads Excel, operates on
   DuckDB, invokes dbt and renders workbooks. Dagster controls dependency order and
   records events and materializations.
6. **The UI polls FastAPI.** The backend retrieves status, events and captured logs
   from Dagster's API and translates them into the existing activity display.
   Generated Excel files are downloaded through FastAPI.

Rerunning an asset creates a new materialization for the selected month. Its
upstream assets do not run automatically: their saved data must be available.
For example, rerunning `summary` reuses that month's extracted tables. Rerunning
`report` renders Excel from existing transformed tables.

If an input asset started and then failed or was canceled, run it successfully
again before running dependent assets. The app remembers this across restarts.
A full report run can rebuild the prerequisites as well. Only one execution is
allowed per sandbox, protecting its working database.

The canvas shows the latest known activity of each asset for the selected month;
running one asset does not erase the other nodes' history. Run activity describes
the selected individual run.

## Cancellation and reopening

Cancel run sends a cancellation request through FastAPI to Dagster. The UI shows
Canceling until Dagster confirms the run ended. Our dbt wrapper handles interruption
and waits for its child to stop, allowing the database to be used by a later run.
Cancellation preserves files already written; it is not rollback.
If cancellation cannot be confirmed, its warning stays visible and **Retry cancel**
lets you request it again. The app keeps checking status and blocks another run
until the active execution has ended. Final events are reconciled before dependent
asset reuse, and captured logs continue loading through their final diagnostic.

Closing the console stops the app's owned service tree, including its workers.
Closing only the browser leaves the app running. On Windows, process ownership
also stops descendants if the app crashes. Reopening reconciles an interrupted
native run only after verifying its previous service owner and process tree have
stopped. A lost submission response is checked against Dagster rather than blindly
submitted again.

## Where files live

```text
reports/                         Local definitions and templates
execution/snapshots/<key>/report/ Cached immutable report revisions
execution/sessions/              Service ownership and recovery records
execution/projections/           Rebuildable per-month asset status
runs/<id>.json                   Launch journal and native run identity
state/                           Dagster runs, events and captured logs
state/output-artifacts/          Durable workbook publication receipts
workspaces/                      Working DuckDB databases and dbt artifacts
output/<report>/<period>/<stage>/ Source snapshots, table previews and final Excel
resources/                       Older generated files, preserved for compatibility
```

Shared definitions can live in a team folder. Working databases and history stay
in the sandbox. Folder settings can change the output root and template; shared
reports receive a `shared` prefix. The resolved output policy is saved with each
run and included in its Dagster snapshot identity, so later preference edits do
not redirect that run's paths. Older worker-based history and `.log` files remain
readable.

After publishing a complete workbook, the native worker saves a receipt in the
sandbox. FastAPI lists these receipts and serves their registered file identifiers,
including files outside the sandbox. Receipts survive restarts and successful
assets before a later cancellation; native journals can rebuild missing receipts.
Generated stage folders contain a small `.wb-owner` marker, claimed exclusively
for one sandbox before writing. Another sandbox cannot adopt those folders or
overwrite unregistered existing workbooks. Downloads verify the opened file's
final path and stream that same handle, so a folder redirect cannot switch the
file between checking and opening it.
An extraction rerun looks up the last fetched source copy for that report's period,
even when a folder change left it under an older root. Existing `resources` files
have a compatibility adapter; nothing is moved automatically.

## Where to look in code

| File | Responsibility |
| --- | --- |
| [workbench.svelte.js](../frontend/src/lib/workbench.svelte.js) | Browser draft, run/rerun/cancel actions and polling. |
| [api/runs.py](../src/report_workbench/api/runs.py) | Typed REST routes for runs and cancellation. |
| [workspace.py](../src/report_workbench/workspace.py) | Report editing, file access and the execution facade. |
| [dagster_backend/execution.py](../src/report_workbench/dagster_backend/execution.py) | Submission journal, cancellation and reconciliation. |
| [dagster_backend/graphql.py](../src/report_workbench/dagster_backend/graphql.py) | Native GraphQL operations and response decoding. |
| [dagster_backend/runtime.py](../src/report_workbench/dagster_backend/runtime.py) | Private services, readiness, ownership and shutdown. |
| [dagster_backend/snapshots.py](../src/report_workbench/dagster_backend/snapshots.py) | Cached immutable report revisions. |
| [dagster_backend/definitions.py](../src/report_workbench/dagster_backend/definitions.py) | Loads a snapshot as the native `workbench_report` job. |
| [dagster_backend/history.py](../src/report_workbench/dagster_backend/history.py) | Monthly status and invalid-input projection. |
| [output_layout.py](../src/report_workbench/output_layout.py) | Shared output-template and Windows path validation. |
| [output_settings.py](../src/report_workbench/output_settings.py) | Preview, report-original protection and output collision checks. |
| [output_artifacts.py](../src/report_workbench/output_artifacts.py) | Publication receipts, legacy files, downloads and source reuse. |
| [output_ownership.py](../src/report_workbench/output_ownership.py) | Exclusive sandbox ownership of generated directories. |
| [output_downloads.py](../src/report_workbench/output_downloads.py) | Opened-handle verification and workbook streaming. |
| [components/report.py](../src/report_workbench/components/report.py) | Builds connected Dagster assets from configuration. |
| [ui_worker.py](../src/report_workbench/ui_worker.py) | Short-lived validation; legacy run entry point for compatibility. |

Start normally and add `/docs` to the app's address to explore our FastAPI routes.
See the [Windows quick start](WINDOWS_QUICKSTART.md) for operating instructions.

This version supports manual full-report and single-asset runs. Scheduling, queues,
remote execution and selecting several assets together remain outside this version.
