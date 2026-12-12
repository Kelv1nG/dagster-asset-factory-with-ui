# Workbench Structure and Workplace Add-ons Plan

> Architecture companion to the [Angular migration plan](2026-12-12-angular-migration.md).
> Use it during the migration to guide backend boundaries and Angular integration.

## Goal

Make it clear where to change report editing, execution, and output behavior as
Workbench moves to Angular. Give a workplace component one supported
registration path through an external config. Use the existing Svelte app and
its tests as the feature-parity baseline. Build new UI and add-on features in
Angular.

## Current structure

Workbench already has useful seams. FastAPI serves the browser, Dagster owns
execution, and workbook publication uses durable receipts. A new workflow
step currently touches several places because step types are declared separately
in the report model, node menu, editor defaults, and Assets view. Table
destinations and output recovery also have type-specific branches.

| Area | What it should own | Start from |
| --- | --- | --- |
| UI and API | Display and edit reports, submit actions, and show status | `frontend/src/`, `api/`, `workspace.py` |
| Report authoring | Saved settings, revisions, copying, and dependency validation | `report_library.py`, `report_yaml.py`, `components/report.py` |
| Execution | Snapshot selection, Dagster asset execution, cancellation, and batch recovery | `dagster_backend/`, `batch_runs.py` |
| Outputs | DuckDB working paths, output collision checks, publication, delivery, and file access | `report_workspace.py`, `output_*.py`, `report_delivery.py` |
| Add-ons | Explicit registration and public settings descriptors | A focused registry inside `report_workbench` and a workplace-owned `addons.json` |
| Release | Launchers, packaged assets, dependency pins, and offline validation | `app_runtime.py`, `tools/build_release.py`, `packaging/` |

Keep the existing module paths unless an actual extraction makes an interface
easier to test or removes duplicated behavior. Retain `Workspace` as the
application facade and keep the private Dagster API behind it.

```mermaid
flowchart TD
    UI[Workbench UI] --> API[FastAPI and Workspace]
    API --> AUTHOR[Report authoring]
    API --> RUN[Dagster execution]
    API --> OUTPUT[Output access]
    MANIFEST[External add-ons config] --> REG[Step registry]
    REG --> AUTHOR
    REG --> RUN
    REG --> API
    RUN --> OUTPUT
```

## Contracts to keep stable

- Reports retain their saved step IDs, settings, dependencies, and file format.
  The REST endpoints retain their existing behavior. New step metadata can be
  added to the workspace response.
- Core owns orchestration, working directories, destination checks, and output
  publication. An add-on owns its settings model and library call. It receives
  the current report workspace and period through the same execution path as
  a built-in step.
- The workplace repo owns the private Python package, external manifest, and
  optional custom panel. Use `WORKBENCH_ADDONS_CONFIG` for the manifest path.
  Report definitions reference step IDs. Only the explicit installation config
  selects executable packages.
- The app, save-validator subprocess, and Dagster worker use the same pinned
  registry for a session. Include the enabled add-on identity and version in
  snapshot validation so a cached run cannot silently switch implementations.
- Custom Angular panels are compiled in the workplace release. Ordinary
  settings can use a form built from public field descriptions. Verify the
  linked panel development workflow during Angular add-on integration.

## Delivery sequence

### 1. Describe the built-in step types in one place

- [ ] Establish the baseline with `npm test --prefix frontend` and the
  existing Python report-component, API, and execution tests.
- [ ] Extract the built-in step catalog from `components/report.py` into a
  focused module. Give each type a stable ID, settings model, and explicit
  execution and output capabilities. Keep source fetches on their existing
  path. Keep dbt-specific coordination with the dbt implementation.
- [ ] Use the catalog for step lookup and schema resolution. Route default
  descriptors and output classification through the same contract where the
  existing defaults and order can be preserved. Check that the original fixture
  reports save and run with the same graph and output records.

### 2. Prove an external add-on with a stand-in

- [ ] Use the [external manifest contract](2026-12-12-workbench-addons.md)
  and register one fake Processing step from a separate fixture package.
  Test duplicate IDs, invalid imports, and a backend type that disagrees
  with its configured ID.
- [ ] Test the same registry through the actual normal entry points. Save a
  report, validate it in the child process, snapshot it, run it with FastAPI
  and Dagster, and run the add-on asset by itself. Verify its upstream inputs
  and the selected month.
- [ ] Verify an add-on can declare a destination without bypassing the
  built-in table collision checks. Check output receipts and recovery for
  a published preview. A failing add-on preserves earlier published files.
- [ ] Start core with the add-on omitted. Verify ordinary reports still run.
  Verify a saved report with an unavailable step retains its settings and
  explains the missing component before attempting work that depends on it.

### 3. Connect Angular through a small workspace API contract

- [ ] Expose safe step descriptors through the existing workspace API. The
  Add menu uses enabled types. The editor can render standard fields, and
  Assets can consume declared output information.
- [ ] Cover saved setting round-trips, invalid settings, missing add-ons,
  and the existing reports-first asset order. Keep node presentation,
  API requests, and pure graph rules independently testable.
- [ ] Evaluate a custom panel in the approved Angular toolchain. Build
  workplace UI artifacts outside the core checkout and verify a plain core
  build still launches and runs reports on Windows.

## Frontend sequencing

Use the [Angular migration plan](2026-12-12-angular-migration.md) as the delivery
sequence. Establish parity with the Svelte app, introduce the registry and test
it with a fake backend add-on, then connect Angular to the same registry. Use
the Angular release checks for the workplace custom-panel build.

The [existing workplace scaffold](../../workplace-component-template/HANDOFF.md)
remains a starting point for the Python adapter and its settings. Its Svelte
example documents the prior approach.
