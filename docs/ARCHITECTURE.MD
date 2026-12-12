# Workbench architecture

Report Workbench is a local application for building and running recurring Excel reports. An analyst edits a report in Angular and chooses a reporting period. FastAPI saves the report and submits runs to a private Dagster service. Dagster runs the report's assets in dependency order, using DuckDB for working tables and Excel files for inputs and published outputs.

```mermaid
flowchart LR
    UI[Angular UI] <-->|REST and JSON| API[FastAPI]
    API --> WS[Workspace service]
    WS <-->|Read and save| REPORTS[Local or shared report folders]
    WS <--> EXEC[Execution service]
    EXEC <-->|Private GraphQL| DAG[Dagster service]
    DAG --> RUN[One worker per run]
    RUN --> DATA[(DuckDB database for the report period)]
    RUN --> FILES[Published Excel workbooks]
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

The Python implementation lives under `src/report_workbench/`. The `src/my_project/` package provides compatibility imports for older report definitions. The Excel reader and template writer are separate Python libraries used by the Workbench steps. [Development guide](DEVELOPMENT.md)

## Report model and data flow

A report folder contains `defs.yaml`, with a stable `report_id`, named sources, and steps. Step names become Dagster asset names. The `depends_on` lists define execution order, and a named workbook source can feed several extraction steps. The folder can also hold a dbt project, SQL models, and Excel templates. Relative file references resolve from the report folder. [Report configuration](REPORTS.md)

1. A source asset copies an Excel workbook into the selected period's published source folder.
2. An Excel ingestion step reads a table or worksheet range, writes a DuckDB table, and exports an inspection workbook.
3. A dbt step selects a model from the configured dbt project and runs its SQL against the period's DuckDB database. A workplace step can also process data at this stage.
4. A render step evaluates table and scalar bindings against DuckDB and fills an Excel template. Workbench publishes the resulting workbook and can deliver it to a configured folder.

DuckDB carries data between steps. The inspection workbooks show intermediate results in Assets. [Excel ingestion](INGESTION.md) · [dbt integration](DBT.md)

## Saving and running reports

- **Save.** Angular submits the draft configuration, SQL, and layout to FastAPI. A short-lived Python process validates the definitions before the report is written. Revision checks detect edits to a shared report made since the analyst opened it.
- **Run.** Workbench prepares or reuses an immutable snapshot of the report revision, including its SQL and templates. The snapshot identity includes the resolved output policy and any configured add-on manifest. Source workbooks are read when their fetch or direct-ingestion assets execute.
- **Execute.** FastAPI submits the job to Dagster. The `in_process_executor` runs the selected assets inside one Dagster worker process per run. dbt uses child processes for its CLI operations and can reuse eligible preflight manifests within that run.
- **Track.** Angular polls FastAPI for status and logs. Dagster records execution events, and Workbench keeps a launch journal and publication records so history and file access survive a restart.

FastAPI and Dagster stay up for the workspace session. The worker exits when its run ends. A sandbox allows one active run at a time, so a batch submits its reports in sequence. Separate sandboxes can run independently. A single-asset rerun uses existing upstream results from the selected period and requires those results to be usable. [Execution and recovery](HOW_IT_WORKS.md)

## Sandbox, shared folders, and outputs

| Location | What it holds |
| --- | --- |
| `reports/` or a configured shared report folder | Editable report definitions, SQL, and templates. |
| `settings.json` | The analyst's report-folder and output preferences. |
| `workspaces/` | Working DuckDB databases and dbt artifacts, organized by report and period. |
| `execution/`, `runs/`, and `state/` | Cached report snapshots, launch journals, Dagster history, batch state, and published-file records. |
| `output/<report>/<period>/<stage>/` by default | Fetched sources, input and processing previews, and final reports. The output root and layout can be configured separately from the report folder. |

Analysts can share report definitions while keeping their working databases and execution history local. Workbench records the destination of each published workbook. The Assets view uses those records for downloads and asks the local Windows app to open a published or delivered workbook directly. [Workspace and Assets guide](UI.md)

## Workplace add-ons

The workplace checkout owns its `addons.json`, Python package, and optional Angular panel. `WORKBENCH_ADDONS_CONFIG` selects the manifest in development. Workbench validates it and uses the same manifest identity for report validation, snapshots, and workers. The UI receives public step labels and settings from `/api/workspace`.

Angular renders a standard form from the declared fields or compiles a custom panel that updates alongside the dev app. A workplace release bundles the configured panels and installs the private wheels into its Python runtime. The core build runs without workplace add-ons. If an add-on is missing, Workbench keeps its saved settings and blocks runs that require it. [Workplace handoff](workplace-component-template/HANDOFF.md)

## Development and Windows delivery

During frontend development, the Angular development server proxies requests to local FastAPI. For the packaged app, the release builder stages the compiled Angular and Swagger assets alongside Python and the application dependencies. The Windows launcher verifies and caches a release locally before it starts. Launching a different cached build continues to use the analyst's separate sandbox. [Frontend development](UI.md#frontend-development) · [Windows packaging](PACKAGING.md)
