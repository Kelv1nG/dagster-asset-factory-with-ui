# Svelte migration and dark theme implementation plan

User selected Svelte for readable components and requested completing the
migration with a dark theme. Preserve the prototype's scope and Python launcher.

## Design

Use Svelte + Vite for a client-side application. Python continues to serve the
compiled frontend and existing APIs; analyst machines do not build the UI.
Components own markup and interaction; graph rules and API calls remain small
plain JavaScript modules. Default to a dark palette, offer a light/dark toggle,
and remember the choice in localStorage. CSS uses shared theme variables with
readable rules. Preserve independent sandbox data, editing, dependency validation,
real runs, status, history, downloads, and the existing Windows launcher.

## Tasks

- [x] Create `frontend/` with Svelte/Vite build scripts and lockfile. Build into
      `src/my_project/ui_static/`; include output in the distributed Python app.
- [x] Extract readable components: Sidebar, WorkflowCanvas, NodeSettings,
      AssetsView, RunHistory, RunActivity, NameDialog, and small shared controls.
      `App.svelte` coordinates state, API calls, actions, and polling.
- [x] Preserve pure graph rules in `frontend/src/lib/graph.mjs`; add theme helpers
      and contrast-appropriate dark/light variables. Remove authored legacy UI
      after successful compilation, leaving only generated output in ui_static.
- [x] Serve nested build assets safely and test module loading without sockets.
- [x] Verify build, graph/theme tests, component interactions, real report output,
      full regression suite, formatting, type checks, and definition validation.
- [x] Review and document analyst launch versus developer build instructions.

## Review focus

Save/run locking, report/month selection races, invalid JSON drafts across node
selection, pointer connection and drag cleanup, history/asset month filtering,
theme persistence, and escaped user configuration in component markup.

## Execution evidence

The user installed the frontend dependencies from their host terminal. The
project now uses locked Svelte 5.59.2, Vite 8.4.0, and the Svelte Vite plugin
7.3.2. `npm test --prefix frontend` compiles the production bundle before
running tests, avoiding checks against stale generated output.

Production build and all 12 frontend scenarios pass: compiled component editing,
SQL and JSON, joins/cycle rejection, invalid drafts across node selections,
adding/removing/dragging nodes, save/run/history, actual dark/light CSS colors,
saved appearance, unavailable browser storage, and pure graph rules.

Independent review found a stale-poll race that could hide a newly queued run.
The compiled-bundle test reproduced it (RED); a refresh version guard invalidates
pre-action responses and the same test now passes (GREEN).

Python lint, format, type checks, and definition validation pass. The full Python
regression suite passed all 71 tests in 158.088 seconds, including real report
output and preservation after failed SQL. The execution environment blocks socket
binding, so a live browser preview is unavailable. Windows execution is not
verified here. An optional offline wheel build could not run because hatchling
is absent from the writable uv cache; no installer or wheel is claimed.

There is no usable Git metadata in this workspace. The Python launch command and
Windows batch launcher are preserved; compiled browser files are included.
