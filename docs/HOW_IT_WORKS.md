# How the UI API and Dagster work together

**The UI describes what you want. The Python backend handles your request. A
worker runs the report, with Dagster controlling the order of its steps and
recording what happened.** These parts run on your computer.

## The parts and their jobs

| Part | What it does |
| --- | --- |
| **UI** | The Svelte app in your browser. Shows the canvas, edits settings, sends requests, and displays progress. |
| **Backend and API** | A FastAPI application served by Uvicorn. Its routes receive the UI's requests, check their data, and call the Workspace service to manage reports and workers. |
| **Worker** | A separate Python process started for a report run. This lets the backend keep answering requests while the report executes. |
| **Dagster** | The execution engine used inside the report worker. Runs the asset steps in dependency order and records successes, failures, and logs. |

The backend serves both the compiled UI files and the API from the same local
address. Node.js builds the UI beforehand; it does not run the packaged backend.

```mermaid
flowchart TD
    UI["Browser UI"] <-->|"HTTP requests and JSON responses"| API["FastAPI routes"]
    API -->|"Python method call"| SERVICE["Workspace service"]
    SERVICE -->|"Starts a separate process"| DAGSTER
    subgraph WORKER["Report worker"]
        DAGSTER["Dagster coordinates execution"] --> STEPS["Python report steps"]
    end
    STEPS --> FILES["Working database and Excel files"]
    DAGSTER --> STATE["Local run and event storage"]
    SERVICE -->|"Reads progress"| STATE
    API -->|"Serves downloads"| FILES
```

## Explore the API

Start the app normally and add `/docs` to its local address, for example
`http://127.0.0.1:8765/docs`. The page groups endpoints into **Workspace**,
**Reports**, and **Runs**. Expand an endpoint to see its fields and response codes.
**Try it out** sends a real request to your running app; saving and running there
affect the same sandbox as the UI. The documentation works without internet access.
The machine-readable API description is at `/openapi.json`.

For a run, the exact call chain is:

```text
Browser: POST /api/runs with {report_id, month, location, revision}
  -> FastAPI: api/runs.py checks the RunRequest model
  -> Workspace.launch(): validates, snapshots, records QUEUED, starts a process
  -> python -m my_project.ui_worker run <sandbox> <run record>
  -> ui_worker.py: loads the assets and calls dagster.materialize(...)
```

The route calls Workspace directly as a Python method. The worker is a separate
process. No HTTP call to a Dagster server is involved. FastAPI runs the blocking
service calls in its thread pool, so health checks remain responsive during them.

## When you edit and save

Editing a field, moving a node, or changing a connection first changes a draft in
the browser. Saving sends that draft to the backend with `PUT /api/report`.

The backend starts a short-lived validation worker. It uses Dagster to check that
the report definitions can load, including their dependency graph. If valid, the
backend saves the YAML configuration, SQL files, and canvas layout. Saving does
not execute the report or produce its output workbooks.

A connection sets execution order. For example, connecting `raw` to `summary`
makes `summary` wait for `raw`; the SQL still specifies which database table to read.
Dragging boxes changes their saved positions, not their execution order.

## When you click Run report

1. **The UI saves a changed draft**, then sends the report ID, month, location,
   and revision to `POST /api/runs`.
2. **The backend checks the request** and validates the report. It copies the
   report bundle into a run-specific snapshot and records a `QUEUED` launch.
3. **The backend starts the report worker** and returns the launch ID to the UI.
   The full report continues in that separate process.
4. **The worker loads the snapshot into Dagster assets.** An asset is an executable
   step representing a source or processing result. The worker calls Dagster's
   `materialize()` for the selected month.
5. **Dagster executes the steps.** In the sales example, Python code fetches the
   workbook, extracts tables into DuckDB, runs the dbt transformation, and renders
   the final Excel report. A dbt step starts an additional Python subprocess.
6. **The UI asks for updates about every two seconds.** `GET /api/runs` returns
   progress assembled from launch records, Dagster events, and the worker's console
   log. `GET /api/outputs` lists generated workbooks for download.

The UI never calls Dagster directly. The backend reads Dagster's stored records
and translates them into node statuses such as `RUNNING`, `SUCCESS`, and `FAILURE`.
One report can run at a time in each sandbox. Separate sandboxes can run independently.

## Dagster dbt and DuckDB have different jobs

- **Dagster** decides when a step may run and records its execution.
- **dbt** manages the SQL model transformation.
- **DuckDB** stores the working tables and executes the SQL.
- **The Excel libraries** read source workbooks and write the final workbook.

Your canvas is the custom UI for these operations. The normal application does
not require a separate Dagster webserver or daemon.

## Where things are kept

Inside your sandbox:

```text
reports/                    Saved local report definitions and templates
runs/<id>/report/           A report snapshot for that run
runs/<id>.json and .log     Launch status and worker console output
state/                      Dagster run and event storage
workspaces/                 Working DuckDB databases and dbt artifacts
resources/                  Source snapshots, inspection exports, final reports
```

Shared definitions may live in a team folder, but execution data stays in your
local sandbox. The report snapshot protects a run from later definition edits;
external input files still need to be accessible when the run reads them.

Closing the browser leaves the Python application running. Closing its console
stops the application and any active report worker.

## Where to look in the code

| File | Responsibility |
| --- | --- |
| [workbench.svelte.js](../frontend/src/lib/workbench.svelte.js) | Browser draft, Save and Run actions, progress polling. |
| [ui.py](../src/my_project/ui.py) | Launcher, sandbox ownership, Uvicorn startup and shutdown. |
| [api/app.py](../src/my_project/api/app.py) | FastAPI app, error handling, local docs, and UI files. |
| [api/schemas.py](../src/my_project/api/schemas.py) | Typed request fields and validation rules. |
| [api/workspace.py](../src/my_project/api/workspace.py), [api/reports.py](../src/my_project/api/reports.py), [api/runs.py](../src/my_project/api/runs.py) | Routes grouped by their purpose. |
| [workspace.py](../src/my_project/workspace.py) | Report operations, worker launches, and status responses. |
| [report_library.py](../src/my_project/report_library.py) | Reading, saving, copying, and snapshotting report bundles. |
| [ui_worker.py](../src/my_project/ui_worker.py) | Validation and report-worker entry points; calls Dagster. |
| [components/report.py](../src/my_project/components/report.py) | Turns the report configuration into connected Dagster assets. |

For operating the app, see the [Windows quick start](WINDOWS_QUICKSTART.md).
