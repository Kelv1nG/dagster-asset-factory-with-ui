# Workbench architecture

Report Workbench is a local application for building and running recurring Excel reports. An analyst edits a report in Angular and chooses a reporting period. FastAPI saves the report and submits runs to a private Dagster service. Dagster runs the report's assets in dependency order, using DuckDB for working tables and Excel files for inputs and published outputs.

```mermaid
flowchart TD
    UI[Angular editor] <-->|REST| API[FastAPI]
    API --> WS[Workspace]
    WS <-->|Read and save| REPORTS[Local or shared definitions]
    WS --> EXEC[Execution service]
    EXEC <-->|GraphQL| DAG[Private Dagster service]
    DAG --> CODE[Report snapshot]
    CODE --> RUN[Run worker]
    RUN --> DATA[(DuckDB for the period and variant)]
    RUN --> FILES[Published workbooks]
```

## Repository map

| Area | Responsibility |
| --- | --- |
| [`frontend/src/`](../frontend/src/) | Angular views, workflow canvas, and settings panels. `lib/` holds editor state, graph rules, API calls, and polling. |
| [`src/report_workbench/api/`](../src/report_workbench/api/) | FastAPI routes and request models for report editing, launches, history, and workbook access. |
| [`ui.py`](../src/report_workbench/ui.py) and [`app_runtime.py`](../src/report_workbench/app_runtime.py) | Local app startup, sandbox ownership, discovery of an existing session, and shutdown. |
| [`workspace.py`](../src/report_workbench/workspace.py) and [`report_library.py`](../src/report_workbench/report_library.py) | Connect the API to report files, validation, settings, output access, and execution. |
| [`src/report_workbench/dagster_backend/`](../src/report_workbench/dagster_backend/) | Manages Dagster's local services, report snapshots, run submission, status, and cancellation. [`batch_runs.py`](../src/report_workbench/batch_runs.py) coordinates multiple report runs. |
| [`src/report_workbench/components/`](../src/report_workbench/components/) | Turns report definitions into Dagster assets and implements the built-in Excel and dbt steps. [`addons.py`](../src/report_workbench/addons.py) registers optional workplace step types. |
| [`ui_static/`](../src/report_workbench/ui_static/), [`tools/`](../tools/), and [`packaging/`](../packaging/) | Built browser assets, release tooling, and the Windows launcher. Browser source lives under `frontend/`. |
| [`examples/`](../src/report_workbench/examples/), [`tests/`](../tests/), and [`frontend/tests/`](../frontend/tests/) | Runnable report bundles and backend and frontend tests. |

The Python implementation lives under `src/report_workbench/`. The Excel reader and template writer are separate Python libraries used by the Workbench steps. [Development guide](DEVELOPMENT.md)

## Report model and data flow

A report folder contains `defs.yaml`, with a stable `report_id`, named sources, and steps. Step names become Dagster asset names. The `depends_on` lists define execution order, and a named workbook source can feed several extraction steps. The folder can also hold a dbt project, SQL models, and Excel templates. Relative file references resolve from the report folder. [Report configuration](REPORTS.md)

1. Source assets fetch files or capture Outlook messages. A single message
   can supply several attachments and HTML tables.
2. Workbook, email table and API imports write DuckDB tables and publish
   inspection workbooks. See [ingestion](INGESTION.md) and
   [API imports](REPORTS.md#import-api-table).
3. Each SQL step runs one [dbt model](DBT.md) against the period database.
   Compatible steps can reuse a preflight manifest within one run.
4. An Excel report renders its directly connected tables. Workbench records
   the publication and can deliver the workbook to a configured folder.

## Execution and recovery

The launcher keeps FastAPI and a private Dagster service running for the
workspace session. The browser talks only to FastAPI. Dagster loads the
report into a managed code location and starts a worker for each attempt.
The worker uses `in_process_executor` for its assets. dbt invokes child
processes. The worker exits when the attempt ends.

Each sandbox runs one job at a time to protect its local DuckDB files.
`POST /api/run-batches` queues reports and variants in sequence. Independent
sandboxes can run separately. Closing a browser tab leaves the service and
its batch running.

### When you save

The browser sends the edited configuration, SQL and layout to `PUT /api/report`.
A short-lived validation process checks that the report definitions can load.
If valid, the files are saved. Saving does not run report assets.

Shared report revisions protect against overwriting another analyst's changes.
A conflict preserves your browser draft so you can reload or save a local copy.

### When you run a report or one asset

1. **The UI saves a changed draft**, then calls `POST /api/runs` with the report,
   period, location, revision and applicable variant. **Run this asset** also
   supplies its `asset_id`.
2. **Workspace delegates to the execution service.** It checks the request and
   prepares an immutable snapshot of configuration, SQL and templates. Unchanged
   report revisions reuse a cached snapshot when output policy and add-on
   identity also match. Workers read source workbooks when their assets run.
3. **The execution service prepares Dagster.** A changed snapshot is loaded into
   the managed code location. The snapshot is pinned until the execution ends.
4. **FastAPI's backend submits through GraphQL.** Dagster receives the named job,
   period and selected asset keys, then launches its run worker. **Run report** selects
   the full graph. **Run this asset** selects just that node.
5. **The worker executes the asset functions.** Our code reads Excel, operates on
   DuckDB, invokes dbt and renders workbooks. Dagster controls dependency order and
   records events and materializations.
6. **The UI polls FastAPI.** The backend retrieves status, events and captured logs
   from Dagster's API and translates them into the existing activity display.
   Generated Excel files are downloaded through FastAPI.

### Reuse and partial publication

A single-asset run leaves upstream nodes untouched. Workbench checks saved
versions for this report, location, period and variant. Rebuild missing or
invalid prerequisites before running a dependent transform. A strict workbook
requires every direct table. A partial workbook can show eligible tables
and flag missing data. See [publication and freshness](REPORTS.md#publication-and-freshness).

**Run selected** uses a separate [selection request](REPORTS.md#run-selected).
Workbench resolves the saved dependency graph and rejects omitted steps between
chosen nodes. It journals requested IDs, resolved IDs and native asset keys
before one primary Dagster submission. A selected dependency must succeed in
that run. External inputs use the scoped history and are checked again when
read. The run has one cancellation action and follows the workspace run limit.

If a failure skips a partial workbook during a full or selected run, Workbench
can submit one render-only attempt after collecting the primary results.
For a selection, only chosen workbooks are eligible for recovery and delivery.
The launch retains the original failure. The canvas shows the latest status
of each node for the selected scope. Run activity shows one launch.

### Cancellation and reopening

Cancel run sends a cancellation request through FastAPI to Dagster. The UI shows
Canceling until Dagster confirms the run ended. Our dbt wrapper handles interruption
and waits for its child to stop, allowing the database to be used by a later run.
Cancellation leaves already published files in place.
If cancellation cannot be confirmed, its warning stays visible and **Retry cancel**
lets you request it again. The app keeps checking status and blocks another run
until the active execution has ended. Final events are reconciled before dependent
asset reuse, and captured logs continue loading through their final diagnostic.

Closing the console stops the app's owned service tree, including its workers.
Closing only the browser leaves the app running. On Windows, process ownership
also stops descendants if the app crashes. Reopening reconciles an interrupted
native run only after verifying its previous service owner and process tree have
stopped. After a lost submission response, Workbench checks Dagster for the
original launch to avoid duplicate work.

## Sandbox, shared folders, and outputs

| Location | Contents |
| --- | --- |
| `reports/` or a configured shared folder | Editable report definitions, SQL and templates |
| `settings.json` | Report folders and output preferences |
| `execution/snapshots/<key>/report/` | Immutable configuration, SQL and templates |
| `execution/sessions/` and `execution/projections/` | Service ownership, recovery and per-period asset status |
| `runs/<id>.json` | Launch journal and native run identity |
| `state/` and `state/output-artifacts/` | Dagster history, batch state, logs and publication receipts |
| `workspaces/` | Local DuckDB databases and dbt artifacts per report, period and variant |
| `output/<report>/<period>/<stage>/` | Default location for sources, previews and reports |
| `resources/` | Older generated files, kept for compatibility |

Shared definitions can live in a team folder. Working databases and history stay
in the sandbox. Folder settings can change the output root and template. Shared
reports receive a `shared` prefix. The resolved output policy is saved with each
run and included in its Dagster snapshot identity, so later preference edits do
not redirect that run's paths. Older worker-based history and `.log` files remain
readable.

After publishing a workbook, the native worker saves a receipt in the
sandbox. FastAPI lists these receipts and serves their registered file identifiers,
including files outside the sandbox. Receipts survive restarts and cancellation
of later steps. Native journals can rebuild missing receipts.
Generated stage folders contain a small `.wb-owner` marker, claimed exclusively
for one sandbox before writing. Another sandbox cannot adopt those folders or
overwrite unregistered existing workbooks. Downloads verify the opened file's
final path and stream that same handle, so a folder redirect cannot switch the
file between checking and opening it.
An extraction rerun looks up the last fetched source copy for that report's period,
even when a folder change left it under an older root. Existing `resources` files
remain accessible through a compatibility adapter.

The [Assets view](UI.md) uses publication receipts for downloads. On Windows,
analysts can also open a published or delivered workbook directly.

## Execution code

| File | Responsibility |
| --- | --- |
| [workbench.js](../frontend/src/lib/workbench.js) | Browser draft, run/rerun/cancel actions and polling. |
| [api/runs.py](../src/report_workbench/api/runs.py) | Typed REST routes for runs and cancellation. |
| [workspace.py](../src/report_workbench/workspace.py) | Report editing, file access and the execution facade. |
| [dagster_backend/execution.py](../src/report_workbench/dagster_backend/execution.py) | Submission journal, cancellation and reconciliation. |
| [dagster_backend/graphql.py](../src/report_workbench/dagster_backend/graphql.py) | Native GraphQL operations and response decoding. |
| [dagster_backend/runtime.py](../src/report_workbench/dagster_backend/runtime.py) | Private services, readiness, ownership and shutdown. |
| [dagster_backend/snapshots.py](../src/report_workbench/dagster_backend/snapshots.py) | Cached immutable report revisions. |
| [dagster_backend/definitions.py](../src/report_workbench/dagster_backend/definitions.py) | Loads a snapshot as the native `workbench_report` job. |
| [dagster_backend/history.py](../src/report_workbench/dagster_backend/history.py) | Per-period status and invalid-input projection. |
| [output_layout.py](../src/report_workbench/output_layout.py) | Shared output-template and Windows path validation. |
| [output_settings.py](../src/report_workbench/output_settings.py) | Preview, report-original protection and output collision checks. |
| [output_artifacts.py](../src/report_workbench/output_artifacts.py) | Publication receipts, legacy files, downloads and source reuse. |
| [output_ownership.py](../src/report_workbench/output_ownership.py) | Exclusive sandbox ownership of generated directories. |
| [output_downloads.py](../src/report_workbench/output_downloads.py) | Opened-handle verification and workbook streaming. |
| [components/report.py](../src/report_workbench/components/report.py) | Builds connected Dagster assets from configuration. |
| [ui_worker.py](../src/report_workbench/ui_worker.py) | Short-lived validation and the legacy run entry point. |

Start normally and add `/docs` to the app's address to explore our FastAPI routes.
See the [Windows quick start](WINDOWS_QUICKSTART.md) for operating instructions.

## Workplace add-ons

The workplace checkout owns its `addons.json`, Python package, and optional Angular panel. `WORKBENCH_ADDONS_CONFIG` selects the manifest in development. Workbench validates it and uses the same manifest identity for report validation, snapshots, and workers. The UI receives public step labels and settings from `/api/workspace`.

Angular renders a standard form from the declared fields or compiles a custom panel that updates alongside the dev app. A workplace release bundles the configured panels and installs the private wheels into its Python runtime. The core build runs without workplace add-ons. If an add-on is missing, Workbench keeps its saved settings and blocks runs that require it. [Workplace handoff](workplace-component-template/HANDOFF.md)

## Development and Windows delivery

During frontend development, the Angular development server proxies requests to local FastAPI. For the packaged app, the release builder stages the compiled Angular and Swagger assets alongside Python and the application dependencies. The Windows launcher verifies and caches a release locally before it starts. Launching a different cached build continues to use the analyst's separate sandbox. [Frontend development](UI.md#frontend-development) · [Windows packaging](PACKAGING.md)
