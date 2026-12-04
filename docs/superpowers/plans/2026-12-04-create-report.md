# Create Report Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement the approved design in this session. Track steps below.

**Goal:** Let analysts create an independent report with a configurable starter workflow.

**Architecture:** A separate `POST /api/reports/create` route calls `Workspace.create` and `ReportLibrary.create`. The sidebar and name dialog create the report, then load it through the existing editor.

**Tech Stack:** Python, FastAPI, Dagster, Svelte, unittest, Node test runner.

**Spec:** `docs/superpowers/specs/2026-12-04-create-report-design.md`

## Global Constraints

Use the approved three-node starter and Local/Shared destinations. Preserve the existing copy API and persisted component type. New reports contain configuration only; analysts supply their own workbooks and bindings.

## Review Focus

- Existing destination folders must survive failed creation.
- A failed write must leave no incomplete report in the catalog.
- Missing or unavailable shared folders must not be created implicitly.
- Canceling the unsaved-edits prompt must preserve the current draft and create nothing.
- A new report must never inherit the current report's unsaved settings or SQL.

### Task 1: Backend creation

**Files:** `api/schemas.py`, `api/reports.py`, `workspace.py`, `report_library.py`, `tests/test_create_report.py` under the existing source/test roots.

**Interfaces:** `CreateReportRequest(report_id, location='local')`; `Workspace.create(report_id: str, location: str = 'local') -> dict`; `ReportLibrary.create(report_id: str, location: str, validate: Callable[[dict], None]) -> dict`. Return `{id, location}`.

- [x] Write API/service tests for the starter, catalog, independent saves, shared location, invalid names, existing folders, active runs, validation failure and write failure cleanup.
- [x] Run `.venv\Scripts\python.exe -m unittest tests.test_create_report -v`; observed absent-route failures (405) and missing `Workspace.create`.
- [x] Implement identifier/root checks, starter validation, exclusive mkdir and cleanup; write configuration last.
- [x] Rerun the tests; all 7 passed, including the review regression below.

### Task 2: UI creation and guide

**Files:** `frontend/src/components/Sidebar.svelte`, `NameDialog.svelte`, `frontend/src/App.svelte`, `frontend/src/lib/workbench.svelte.js`, `frontend/tests/app.test.mjs`, `docs/UI.md`.

**Interfaces:** `workbench.createReport()` opens `action: 'create'`; `submitName` sends only `{report_id, location}` to Task 1's endpoint. Existing copy/add actions keep their contracts.

- [x] Add UI tests for create request, starter selection, destination, unique name check and unsaved-edit cancellation. Keep copy regression coverage.
- [x] Build and run targeted tests; observed missing Create report control failures.
- [x] Implement explicit create/copy/add dialog text, sidebar action, default destination, unsaved-edit guard, load and setup message. Explain the starter in the UI guide.
- [x] Run `npm test --prefix frontend`; all 38 UI/graph tests passed, including the review regressions below.

### Task 3: Verification and review

- [x] Run Python discovery, frontend tests, Ruff and diff checks. Review the change against the spec and review focus, using one fresh reviewer.
- [x] Record evidence and resolve material findings; deliver the changed files in the current branch.

## Execution notes

The user approved implementation in the current chat. Reuse the current feature checkout and installed environment. No additional plan approval is needed. Keep the edits available for review; release packaging is a separate operation.

Pre-flight: Task 2 consumes Task 1's `/api/reports/create` request and `{id, location}` response; the interfaces match. Existing add/copy actions keep their payloads.

Execution: reuse the current feature checkout and keep changes available for review. The user's explicit implementation approval covers execution here.

Verification environment: sandboxed API tests hung in Windows asyncio's local socketpair creation; a traceback isolated that environment restriction. The same tests ran normally outside the sandbox. Existing Starlette/httpx deprecation warning remains unrelated to this feature.

Fresh review: found and reproduced two material issues. The initial report load could disable independent creation; retaining the workspace overview and gating Create independently fixes it (failed initial load and empty catalog tests RED → GREEN). Configuration writes could recreate a share removed during creation; requiring an existing parent and tolerating vanished cleanup fixes it (shared-root rename test RED → GREEN). Removed a misleading optional SQL instruction from the guide. No deferred findings.

Review boundaries: placeholder workflows require analyst-supplied files, as approved. Live SMB and portable release acceptance remain outside this UI change; no test share is available and no release publication was requested. Built frontend assets are included. The full Python suite was restarted after the fixes so it loads the final code.

Final verification: `python -m unittest discover -s tests -v` passed all 228 tests in 556.517 seconds on the final code. `npm.cmd test --prefix frontend` built the production frontend and passed all 38 tests. `ruff check src tests`, `ruff format --check src tests` (102 files), and `git diff --check` passed. Full Python output: `build/verification/create-report-python-final.log` (ignored local artifact).
