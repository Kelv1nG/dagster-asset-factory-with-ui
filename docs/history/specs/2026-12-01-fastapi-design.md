# FastAPI backend migration

## Purpose

Replace the custom HTTP handler with FastAPI so the API is easy to browse in code
and through interactive documentation. Preserve the current report workflow.

## Approaches

1. Keep everything in ui.py and replace only its HTTP handler. Smallest diff, but
   routing, report operations, and server startup remain in one large file.
2. Separate FastAPI routes from report operations. Recommended for the user's
   stated goal of understanding and navigating the backend.

## Proposed structure

```text
src/my_project/
  ui.py                 CLI, sandbox ownership, Uvicorn startup and shutdown
  workspace.py          Existing Workspace operations and worker management
  api/
    app.py              FastAPI factory, error handling, UI/docs file serving
    schemas.py          Named request models shown in API documentation
    dependencies.py     Access to the active Workspace from route functions
    workspace.py        Health, report catalog, and folder settings routes
    reports.py          Read, save, and copy report routes
    runs.py             Start runs, read progress, list/download outputs
  ui_worker.py          Existing validation and Dagster execution processes
```

Routes call Workspace methods. Workspace starts a worker with subprocess.Popen.
The worker continues to call Dagster's materialize function directly.

## Behavior

- Keep current successful API URLs and JSON shapes so the Svelte UI keeps working.
- Keep useful JSON error messages and report-conflict responses.
- Use typed request models and grouped routes in /openapi.json and /docs.
- Bundle documentation assets locally so /docs works without internet.
- Continue serving the compiled UI and output workbooks from the same local app.
- Keep loopback binding, same-origin mutations, the 2 MB mutation-body limit,
  sandbox ownership, ephemeral packaged ports, and duplicate-launch behavior.
- Keep report execution in its existing separate Python worker, one run per sandbox.
- Keep launcher commands and runtime health identity compatible.
- Add FastAPI/Uvicorn to locked production dependencies and verify package assets.

## Verification

Test routes through FastAPI TestClient, including existing editing/report cases,
request validation, conflicts, origin/body limits, safe static/download paths,
local documentation assets, and OpenAPI route coverage. Test real startup on an
ephemeral port, duplicate launches, shutdown, and a real report. Run the full
Python/frontend checks and update the explanation and file map in the docs.

No publication or release ZIP rebuild is part of this migration unless requested.
