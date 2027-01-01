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

For a first read, open [application.py](../src/report_workbench/application.py)
and follow `run()` and `serve_workspace()`. Then open
[Workspace](../src/report_workbench/workspace.py) to see how one sandbox
connects the API to its report library, execution service and batch queue.

| To change… | Start here |
| --- | --- |
| The HTTP API used by the editor | [api/](../src/report_workbench/api/) for FastAPI routes, request models and app setup |
| Report periods, variants, names or artifact values | [domain/](../src/report_workbench/domain/) for rules independent of Dagster, storage and HTTP |
| Catalog, creation, opening, saving or duplicating reports | [reports/library.py](../src/report_workbench/reports/library.py) coordinates the [save and copy flow](#when-you-save) |
| Report schema, draft validation or YAML format | [reports/configuration.py](../src/report_workbench/reports/configuration.py) checks compatibility and settings. [reports/yaml.py](../src/report_workbench/reports/yaml.py) parses and serializes definitions. |
| SQL model files, default dbt projects or generated table destinations | [reports/dbt.py](../src/report_workbench/reports/dbt.py) plans the changes and checks for author-managed files |
| Report locks, revision conflicts or rollback | [reports/transactions.py](../src/report_workbench/reports/transactions.py) |
| Which files and references a duplicate or run snapshot inherits | [reports/bundles.py](../src/report_workbench/reports/bundles.py) |
| Built-in steps and their dependencies | [components/report.py](../src/report_workbench/components/report.py) and its sibling step modules |
| Workplace step and source registration | [addons.py](../src/report_workbench/addons.py) |
| Named sources and saved filenames | [ingestion/sources.py](../src/report_workbench/ingestion/sources.py) declares the inputs. [acquisition.py](../src/report_workbench/ingestion/acquisition.py) stages workbooks, provider files and [HTTP](../src/report_workbench/ingestion/http/client.py) snapshots. |
| Outlook messages, HTML bodies and attachments | [outlook/publication.py](../src/report_workbench/ingestion/outlook/publication.py) coordinates [capture](../src/report_workbench/ingestion/outlook/capture.py), [revision selection](../src/report_workbench/ingestion/outlook/revisions.py) and [attachment extraction](../src/report_workbench/ingestion/outlook/attachments.py). |
| Incoming tables | [Excel selection](../src/report_workbench/ingestion/excel/selection.py), [JSON records](../src/report_workbench/ingestion/json_records.py) and [table publication](../src/report_workbench/ingestion/tables.py) |
| Dependencies and sharing rules | [domain/report_graph.py](../src/report_workbench/domain/report_graph.py) and [domain/sharing.py](../src/report_workbench/domain/sharing.py) |
| Partition keys, workspace paths and Dagster assets | [execution/partitions.py](../src/report_workbench/execution/partitions.py), [execution/context.py](../src/report_workbench/execution/context.py) and [execution/asset_factory.py](../src/report_workbench/execution/asset_factory.py) |
| Batch scheduling and shared versions | [execution/batches.py](../src/report_workbench/execution/batches.py) and [dagster_backend/freshness.py](../src/report_workbench/dagster_backend/freshness.py) |
| Launching and tracking a Dagster run | [dagster_backend/execution.py](../src/report_workbench/dagster_backend/execution.py), [selection.py](../src/report_workbench/dagster_backend/selection.py) and [freshness.py](../src/report_workbench/dagster_backend/freshness.py) |
| Output paths and collisions | [outputs/settings.py](../src/report_workbench/outputs/settings.py) coordinates [path checks](../src/report_workbench/outputs/policy_paths.py) and [directory reservations](../src/report_workbench/outputs/collisions.py). |
| File publication, downloads and recovery | [ArtifactStore](../src/report_workbench/outputs/artifacts.py) and the [publication flow](#publication-and-recovery) |
| Session ownership, shared filesystem operations or Windows paths | [runtime/](../src/report_workbench/runtime/) |
| Release builds, wheel checks and the launcher | [tools/](../tools/), [distribution/](../src/report_workbench/distribution/) and [packaging/](../packaging/) |
| Examples and backend tests | [examples/](../src/report_workbench/examples/) and [tests/](../tests/), grouped by responsibility |
| Editor and browser tests | [frontend/src/](../frontend/src/) and [frontend/tests/](../frontend/tests/). Built assets live in [ui_static/](../src/report_workbench/ui_static/). |

## Application startup

Run `uv run python -m report_workbench` from the checkout. The default source
sandbox is `./analyst-sandbox` and the default port is 8765. Packaged Windows
launches use a per-user sandbox and ask Windows for a free port.

1. [__main__.py](../src/report_workbench/__main__.py) calls
   [cli.main()](../src/report_workbench/cli.py) to parse options. Existing
   launchers using `python -m report_workbench.ui` call the same function.
2. [application.run()](../src/report_workbench/application.py) acquires the
   [sandbox lock](../src/report_workbench/runtime/session.py) before constructing
   a workspace. A duplicate launch checks the existing server's identity and
   reopens it if ready. It leaves the owner's run history alone.
3. [Workspace](../src/report_workbench/workspace.py) calls
   [initialize_sandbox()](../src/report_workbench/runtime/sandbox.py) to prepare
   storage. Its `_build_services()` connects the library, execution service and
   batch queue. Legacy recovery marks abandoned older runs as interrupted.
4. `serve_workspace()` applies folder settings, then calls `Workspace.start_engine()`.
   [DagsterRuntime.start()](../src/report_workbench/dagster_backend/runtime.py)
   starts an empty code location so even a broken report can be opened for editing.
   The batch watcher starts once Dagster is ready.
5. `_serve_http()` passes the workspace to [create_app()](../src/report_workbench/api/app.py).
   Uvicorn publishes the endpoint once it accepts connections. On exit,
   `Workspace.close()` stops the batch watcher and execution service before the
   session removes the endpoint and releases the lock.

### Following a request

- **Save a report** — `api/reports.py` calls `Workspace.save()`. The library checks
  the revision and writes the bundle. The validation callback invokes `ui_worker.py`
  in a separate process.
- **Run selected assets** — `POST /api/runs/selection` in [api/runs.py](../src/report_workbench/api/runs.py)
  calls `Workspace.launch()`. In [ExecutionService](../src/report_workbench/dagster_backend/execution.py),
  `reserve()` validates the request and reserves its partition. Follow `submit()` into
  [snapshot loading](#how-dagster-loads-a-report) and the GraphQL launch.
- **Find a published workbook** — start with `ArtifactStore` in `outputs/artifacts.py`.
  `outputs/delivery.py` tracks copies to other folders separately.

The Excel reader and template writer are separate Python libraries.
See the [development guide](DEVELOPMENT.md) for import conventions and checks.

## Report model and data flow

A report folder contains `defs.yaml`, with a stable `report_id`, named sources, and steps. Step names become Dagster asset names. The `depends_on` lists define execution order, and a named workbook source can feed several extraction steps. The folder can also hold a dbt project, SQL models, and Excel templates. Relative file references resolve from the report folder. [Report configuration](REPORTS.md)

1. Source assets fetch files, save API responses or capture Outlook messages. A single message
   can supply several attachments and HTML tables.
2. Workbook, email and JSON extractions write DuckDB tables and publish
   inspection workbooks. See [ingestion](INGESTION.md) and
   [JSON tables](REPORTS.md#api-source-and-json-table).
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

`POST /api/run-batches` queues reports and variants for one period.
`BatchRuns` polls each occupied slot by launch ID and admits waiting variants
in request order. Only distinct variants of the same report, location,
snapshot and period can overlap. `ExecutionService.reserve()` enforces the
limit while serializing submissions. The UI
uses the private service's direct launcher. Changing `sandbox/dagster.yaml`
for development does not change that limit. Closing the browser leaves the
service and its batch running.

The [execution settings](UI.md#execution-settings) API exposes both limits
in `GET /api/workspace` under `execution_settings`. `PUT /api/settings/execution`
requires both integer fields (`max_concurrent_runs` and `max_concurrent_outlook`).
`BatchRuns.create()` freezes the pair with the request. Each variant row
records the effective `run_limit`. Older rows without that field use one slot.
An unreadable settings file triggers a workspace warning and conservative
limits of 1 until the user saves again.

Each launch journal records the Outlook limit. Shared preparation and
individual variants compete for the same numbered file locks under
`state/outlook-slots`. The process performing a live search or capture
owns the lock. Closing the handle or exiting releases it, even across a
Workbench restart. Waiting workers check their launch for cancellation and
keep their run slots. Local MSG parsing, cache reads and publication run
outside the lock. The Classic Outlook helper's 120-second timeout includes
the wait for a slot. Search and capture each have their own timeout.

Batch history counts starting and running launches, including shared
preparation. Live Outlook waits are observed by launch ID and included only
in API responses. They never change the batch journal or grant capacity.
The batch endpoints return `run_slots` with `occupied` and `limit`. Rows
in `items` and `preparations` include a nullable `wait_reason` with values
`outlook`, `capacity`, `preparation`, `earlier_report` or `paused`.
An Outlook waiter holds a separate lock on `waiting-<launch_id>.lock` only
while queued. A leftover file from an exited worker has no active lock.
If the wait cannot be observed, the row keeps its ordinary run status.

Queued and running batches reserve the workspace between launches, blocking
manual runs, report edits and output folder changes. Preparation reserves a
location, report, period and variant under the execution lock. The launch
journal retains ownership through uncertain submissions and cancellation.
The scheduler waits for final events and any render-only follow-up before
releasing a slot. An independent failure frees that slot for the next variant.
The next report waits until all active work for the current report finishes.
Restart pauses new admissions while the service reconciles all outstanding
launches. **Resume batch** continues waiting work with the original limits.

### How a launch survives a lost reply

Manual runs, shared preparation and batch variants all enter through
`ExecutionService.launch()`. The coordinator reserves the partition under
the workspace lock. Planning resolves the immutable snapshot, input versions,
asset keys, checks and output paths. A fully reusable shared preparation
returns its pins directly to the batch.

1. Write the launch journal as `preparing` before loading the snapshot. A
   failed activation can safely release its reservation because no launch
   request has been sent.
2. Write `pending` before calling Dagster. An explicit rejection ends the
   attempt. An ambiguous reply leaves it `unknown` and keeps its slot.
3. Look up the launch tag after a lost reply. Save the unique native ID
   before polling status, then honor any outstanding cancellation request.
   Multiple matches require investigation. An empty result only establishes
   rejection once the owning service generation has stopped.
4. Drain final events before allowing another run to take the slot. A partial
   render uses a separate attempt ID under the original launch and follows
   the same submission rules. A successful render preserves the original
   upstream failure.

Projection replay uses the saved materialization versions, including the
versions of direct inputs at the time of success. A failed, canceled,
interrupted, running or skipped attempt blocks reuse of that asset until it
succeeds again. A completed empty Outlook search remains a valid input for
attachment fallbacks.

### Shared assets in a batch

`BatchRuns` stores one entry in `preparations` for each report with shared
assets. It records the report location, revision, refresh choice, snapshot,
status, launch ID and shared versions. Reports without shared assets go
straight to their variants. Older batches retain their first-variant pins.

`shared_selection()` verifies existing outputs. If all are reusable, the
batch records their versions without launching a Dagster run. Otherwise one
`_shared` run builds missing or stale producers and affected shared descendants.
An explicit refresh rebuilds the entire shared selection once, including
shared Outlook captures. The batch waits for final events, checks blocking
results and verifies the outputs before saving the complete version map.

Each variant must match the saved snapshot and versions at launch. Workers
recheck the versions before using inputs, open the shared database
[read-only](../src/report_workbench/execution/shared_tables.py) and write to
their own databases. If preparation fails, the batch records the error once,
marks waiting variants of that report `blocked_by_shared` and can continue
with other reports. **Retry failed** includes blocked variants.

See the [concurrency design](superpowers/specs/2026-12-31-variant-concurrency-design.md)
and [Phase 2.3 checklist](todo/02.3-variant-concurrency.md) for Outlook and monitoring work.

### When you save

The browser sends the revision, configuration, SQL and layout to
`PUT /api/report`. `Workspace.save()` rejects edits during a run and passes
the draft to `ReportLibrary.save()`.

1. Take the report lock and compare the browser revision with the files on disk,
   including referenced external templates and dbt projects.
2. Validate the draft against the saved definition and output policy. A worker
   checks that Dagster can load the definition without running report assets.
3. Plan dbt changes, then serialize the layout and definition. A renamed SQL
   step can keep its model because the project and model name identify the file.
4. Check the revision again under the same lock. A conflict leaves the draft
   available for a local copy. Otherwise write new project files, generated
   properties and macros, SQL, `.ui-layout.json` and finally `defs.yaml`.
   If a write fails, remove new files and restore earlier files in reverse order.

`ReportLibrary.duplicate()` makes an independent draft with a new ID and
removes delivery folders. It shares `copy_bundle()` with `SnapshotCatalog.prepare()`.
Both copy external templates and dbt projects into the destination and publish
`defs.yaml` last. Duplicates use their own bundled workbooks. Snapshots keep
references to the original input workbooks so a rerun can read fresh data.

### How Dagster loads a report

The project-level [definitions.py](../src/report_workbench/definitions.py) serves
Dagster project discovery, including `dg check defs`. To debug a Workbench run,
start in [dagster_backend/definitions.py](../src/report_workbench/dagster_backend/definitions.py).

```mermaid
flowchart TD
    Submit["ExecutionService.submit()"] --> Changed{"New snapshot for this service?"}
    Changed -->|Yes| Activate["SnapshotCatalog.activate()"]
    Activate --> Reload["Reload code location"]
    Reload --> Load["load_definitions()"]
    Load --> Build["load_report() builds report assets"]
    Build --> Job["Register workbench_report"]
    Job --> Launch["Launch through GraphQL"]
    Changed -->|No| Launch
```

[SnapshotCatalog.activate()](../src/report_workbench/dagster_backend/snapshots.py)
writes `execution/active.json` and `execution/code_location.py` in the sandbox.
The generated module calls `load_definitions()` with that descriptor.
[load_report()](../src/report_workbench/dagster_backend/loader.py) loads the
snapshot's `defs.yaml`. [ReportComponent.build_defs()](../src/report_workbench/components/report.py)
binds steps to the [asset factory](../src/report_workbench/execution/asset_factory.py).
Save-time validation uses the same loader in a separate process.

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
   all ordinary nodes and any shared nodes requiring work.
   **Run this asset** selects just that node.
5. **The worker executes the asset functions.** Our code reads Excel, operates on
   DuckDB, invokes dbt and renders workbooks. Dagster controls dependency order and
   records events and materializations.
6. **The UI polls FastAPI.** The backend retrieves status, events and captured logs
   from Dagster's API and translates them into the existing activity display.
   Generated Excel files are downloaded through FastAPI.

### Error reporting

Request failures and run records share an `issues` array. The
[issue contract](../src/report_workbench/domain/issues.py) carries a stable
code, severity, title, explanation and suggested action. Optional fields
identify the asset, setting, diagnostic reference and safe context. Field
paths are relative to the request or asset and use zero-based list indices.
Only include configured labels, coordinates and other safe facts. Keep raw
exceptions and cell contents out of issue descriptions.

The [API handlers](../src/report_workbench/api/errors.py) retain the existing
HTTP statuses, `error`, conflict codes and upstream `asset_ids`. Validation
returns one issue per invalid field. Unexpected request failures have a
reference ID that also appears in the server log.

After launch, the asset wrapper attaches the translated issue to Dagster
failure metadata. The GraphQL adapter validates the payload. The execution
service records one issue per failed asset in the launch journal, independent
of the rolling event log and any follow-up partial render. Both run endpoints
return the issues for that launch. Older journals can have an empty issue
list even when a step failed. Use the run and node statuses to determine
outcomes.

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
| `state/execution-settings.json` | Local run and Outlook limits for new batches |
| `state/outlook-slots/*.lock` | Stable files for live Outlook operations. Only an open operating system lock occupies a slot. |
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

### Publication and recovery

1. A named source uses the graph ID `source:<name>`. The worker resolves
   filenames for the report, location and period. Shared producers use the
   `_shared` directory and have no account value. Several JSON tables can
   read one authenticated API snapshot.
2. The [asset factory](../src/report_workbench/execution/asset_factory.py)
   opens a [publication transaction](../src/report_workbench/outputs/transactions.py).
   Staged replacements, type records and [registration](../src/report_workbench/outputs/registration.py)
   participate in that transaction. A failed write restores the previous files
   and receipts. Readers wait for a commit marker before accepting grouped files.
3. [Verification](../src/report_workbench/outputs/verification.py) checks which
   receipt still owns the destination, reconstructs its recorded path and checks
   its content. Replacing a file retires its old download even if the bytes
   match. [Reconciliation](../src/report_workbench/outputs/reconciliation.py)
   considers successful journal results only. It checks recorded source
   fingerprints when available and leaves a newer owner's files alone.
4. [Delivery](../src/report_workbench/outputs/delivery.py) runs after publication.
   Retry reads the registered workbook again and checks the fingerprint before
   copying it to the saved destination. It does not launch another report.

Outlook keeps the private capture separate from the public JSON and HTML.
A run pins one mail outcome per source. Body and attachment readers verify that
archive even when a later refresh changes the public files. A failed refresh
leaves the prior downloads intact and records a failed attempt so a new consumer
cannot silently use the earlier message. Shared preparation checks the mail
receipts and matches each shared attachment to the selected revision. Only live
search and capture take an Outlook slot.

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
| [dagster_backend/execution.py](../src/report_workbench/dagster_backend/execution.py) | Manual and batch reservations, submission ordering and run responses. |
| [dagster_backend/planning.py](../src/report_workbench/dagster_backend/planning.py) and [models.py](../src/report_workbench/dagster_backend/models.py) | Resolve requests, snapshots, selection and verified inputs into typed launch plans. |
| [dagster_backend/journal.py](../src/report_workbench/dagster_backend/journal.py) | Serialize launch plans and persist run updates. |
| [dagster_backend/submission.py](../src/report_workbench/dagster_backend/submission.py) | Activate snapshots and classify native launch replies. |
| [dagster_backend/recovery.py](../src/report_workbench/dagster_backend/recovery.py) | Reconcile primary and render attempts, service generations and cancellations. |
| [dagster_backend/events.py](../src/report_workbench/dagster_backend/events.py) and [render.py](../src/report_workbench/dagster_backend/render.py) | Collect events, reconcile receipts, drain logs and launch eligible partial renders. |
| [dagster_backend/provenance.py](../src/report_workbench/dagster_backend/provenance.py) | Materialization versions and reuse rules for history and freshness. |
| [dagster_backend/graphql.py](../src/report_workbench/dagster_backend/graphql.py) | Native GraphQL operations and response decoding. |
| [dagster_backend/runtime.py](../src/report_workbench/dagster_backend/runtime.py) | Private services, readiness, ownership and shutdown. |
| [dagster_backend/snapshots.py](../src/report_workbench/dagster_backend/snapshots.py) | Cached immutable report revisions. |
| [dagster_backend/definitions.py](../src/report_workbench/dagster_backend/definitions.py) | Loads a snapshot as the native `workbench_report` job. |
| [dagster_backend/history.py](../src/report_workbench/dagster_backend/history.py) | Per-period status and invalid-input projection. |
| [outputs/layout.py](../src/report_workbench/outputs/layout.py) | Shared output-template and Windows path validation. |
| [outputs/settings.py](../src/report_workbench/outputs/settings.py) | Preview and preflight across reports, periods and variants. |
| [outputs/artifacts.py](../src/report_workbench/outputs/artifacts.py) | Public interface for registration, verified downloads, source reuse and recovery. |
| [outputs/ownership.py](../src/report_workbench/outputs/ownership.py) | Exclusive sandbox ownership of generated directories. |
| [outputs/downloads.py](../src/report_workbench/outputs/downloads.py) | Opened-handle verification and workbook streaming. |
| [components/report.py](../src/report_workbench/components/report.py) | Builds connected Dagster assets from configuration. |
| [dagster_backend/loader.py](../src/report_workbench/dagster_backend/loader.py) | Loads report bundles for validation and execution. |
| [ui_worker.py](../src/report_workbench/ui_worker.py) | Validates YAML in a subprocess and forwards older run commands. |
| [dagster_backend/legacy.py](../src/report_workbench/dagster_backend/legacy.py) | Reads and recovers older run records and handles the original materialization command. |

Start normally and add `/docs` to the app's address to explore our FastAPI routes.
See the [Windows quick start](WINDOWS_QUICKSTART.md) for operating instructions.

## Workplace add-ons

The workplace checkout owns its `addons.json`, Python package, and optional Angular panel. `WORKBENCH_ADDONS_CONFIG` selects the manifest in development. Workbench validates it and uses the same manifest identity for report validation, snapshots, and workers. The UI receives public step labels and settings from `/api/workspace`.

Angular renders a standard form from the declared fields or compiles a custom panel that updates alongside the dev app. A workplace release bundles the configured panels and installs the private wheels into its Python runtime. The core build runs without workplace add-ons. If an add-on is missing, Workbench keeps its saved settings and blocks runs that require it. [Workplace handoff](workplace-component-template/HANDOFF.md)

## Development and Windows delivery

During frontend development, the Angular development server proxies requests to local FastAPI. For the packaged app, the release builder stages the compiled Angular and Swagger assets alongside Python and the application dependencies. The Windows launcher verifies and caches a release locally before it starts. Launching a different cached build continues to use the analyst's separate sandbox. [Frontend development](UI.md#frontend-development) · [Windows packaging](PACKAGING.md)
