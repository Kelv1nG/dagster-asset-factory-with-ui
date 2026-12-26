# Reports Page and Batch Runs Implementation Plan

> **For agentic workers:** Use the executing-plans or subagent-driven-development skill when implementation is requested. Complete and verify each task independently.

**Goal:** Find and select reports in one place, then start and track multiple reports for a single period with one action.

**Architecture:** Use the existing workspace Reports navigation for a catalog. Keep the individual report editor and use the existing Dagster launch path for every report in a batch. Add a small server-side queue to run them one at a time.

**Tech stack:** Svelte 5, FastAPI, the existing Dagster execution service, and sandbox JSON storage.

## First release

1. Click **Reports** in the sidebar. Search by report name or ID, filter by **Local** or **Shared**, and tick the five reports you need. Opening a report name takes you to its existing Workflow, Assets, and Runs views. Keep the current sidebar shortcuts during this first pass so analysts can try both ways of navigating.
2. Show **5 selected**, including any selections hidden by the current filter. **Select visible** applies only to the filtered results. Pick one **Report period** and review the names and locations in the selection before submitting **Run 5 reports**.
3. After submission, show each report as **Waiting**, **Starting**, **Running**, **Succeeded**, **Failed**, or **Canceled**. Continue after an individual failure when the runner is available. **Retry failed** previews only the failed reports and creates a new batch for the same period. The original results remain in history.

A batch runs complete saved reports. Use `(location, report_id)` as the identity because a Local report and a Shared report can have the same name. Capture each saved revision when the batch is submitted. If a report changes or disappears while waiting, mark that row failed with a specific message and leave other reports eligible to run. If the currently open report has unsaved changes and is selected, have the analyst save it or remove it from the selection before starting. Never save an unrelated draft as a side effect of a batch.

## Approaches considered

| Approach | Tradeoff |
| --- | --- |
| Full Reports page | Recommended. Gives search, selection, and progress room to grow and keeps the workflow editor focused on one report. |
| Checkboxes and search in the sidebar | A fast first step, but selected reports, configuration matches, and batch status would compete for space. |
| Launch all reports concurrently | Could shorten a batch, but the runner currently reserves one workspace execution at a time and switches active Dagster snapshots. Parallel execution needs its own design. |

## Task 1: Build the searchable Reports page

**Files:** `frontend/src/App.svelte`, `frontend/src/components/Sidebar.svelte`, new `frontend/src/components/ReportsView.svelte`, `frontend/src/lib/workbench.svelte.js`, and `frontend/tests/app.test.mjs`.

- [x] Add UI tests for opening the catalog from the sidebar, finding a report by ID or display name, distinguishing equal Local and Shared names, and opening the correct report editor. Add a case where a user filters a selected report out of view and the selected count stays accurate.
- [x] Add a workspace catalog view separate from the current report's Workflow, Assets, and Runs tabs. Render the existing `/api/workspace` catalog entries. Keep **Create report** available from the catalog. Use checkboxes for selection and preserve the existing unsaved draft handling when opening a different report.
- [x] Verify the desktop and narrow layouts. Check heading, keyboard focus, filter, and empty search results. Run `npm test --prefix frontend`.

## Task 2: Add durable batch execution

**Files:** new `src/report_workbench/batch_runs.py`, `src/report_workbench/workspace.py`, `src/report_workbench/api/runs.py`, `src/report_workbench/api/schemas.py`, and `src/report_workbench/dagster_backend/execution.py`. Add `tests/test_batch_runs.py` and extend `tests/test_execution_api.py`.

- [x] Test a batch of five reports with one failure and one existing active run. Assert the batch waits for the existing run, starts at most one report at a time, and reaches the remaining reports after the failure. Add tests for duplicate submissions, stale revisions, and restart during a launch.
- [x] Add `POST /api/run-batches` with `{request_id, month, reports: [{report_id, location}]}`. Validate the period with the existing execution rules and verify every report identity before accepting the batch. Reject duplicates within a batch and use the request ID to make submission retries return the same batch. Reject a second unfinished batch in the first release. Add `GET /api/run-batches` for recent summaries and `GET /api/run-batches/{batch_id}` for full item status, errors, and launch IDs.
- [x] Store each batch atomically under sandbox state and let one workspace-owned worker advance it independently of browser polling. Resolve and store report revisions when accepting a batch. Reuse the execution service's existing workspace guard, revision check, and normal launch record. If the slot is occupied, wait instead of marking the report failed.
- [x] Persist each item's launch ID before submission and pass it internally to the execution service. A launch writes its receipt before contacting Dagster, so recovery can distinguish a launch that never reached submission from one Dagster may have accepted. Reconcile an unresolved receipt through the existing execution service before attempting another launch. Add `GET /api/runs/{launch_id}` so a batch can link to a child run even after it falls outside the 30-run history list. On app restart, reconcile the in-flight item, pause waiting items, and require an explicit **Resume batch** via `POST /api/run-batches/{batch_id}/resume` before starting another job.
- [x] Verify request validation, state recovery, and the unchanged single report and single asset launch paths with `uv run python -m unittest tests.test_batch_runs tests.test_execution_api tests.test_execution_service -v`.

## Task 3: Connect selection, progress, and retry

**Files:** `frontend/src/components/ReportsView.svelte`, new `frontend/src/components/BatchRunView.svelte`, `frontend/src/lib/api.js`, `frontend/src/lib/workbench.svelte.js`, `frontend/tests/app.test.mjs`, and `docs/UI.md`.

- [x] Add UI tests that select five reports across filters, verify the period and exact Local/Shared selection in one submission, drive a mixed result through polling, and retry only the failed items from a new review. Test the handling of a selected report with unsaved changes and a paused batch restored after reopening.
- [x] Add a selection review and a batch details view with status and count by report. Reuse the request ID if a submission response is lost. Refresh batch status through the existing polling loop and surface recent batches through Run History. Link completed rows to their existing run details and artifacts by launch ID.
- [x] Add the user guide and rebuild the packaged UI. Run the frontend suite, Python suite, and checks in `docs/DEVELOPMENT.md`. In a local browser, start a batch, navigate away, return to Run History, and confirm that the batch progressed without the Reports page open.

Verification: 94 frontend tests and 322 Python tests passed. Dagster definition
validation, Ruff, and type checking the changed Python files passed. The full
type check reported five diagnostics in unchanged output and Excel code. A test
batch of two sample reports finished with the browser tab closed, and Run History
linked to the published workbooks when reopened.

## Follow-ups to iterate on

- **Saved groups.** Add **Save selection as group** when analysts want to reuse the same report sets. Store named groups in the personal workspace as explicit lists of report identities. Groups can overlap. Opening a group fills the selection and leaves the period editable. Show missing members for review and preserve the remaining selections.
- **Configuration search.** Start with one field people actually search for. Workbook filename or source name, worksheet, and destination table are candidates. Add explicit field filters and show the matched setting on the result. Read saved configuration summaries on the server and return only the searchable metadata. Add broader fields after observing real searches.
- **Sidebar.** Once analysts are using the catalog, decide whether sidebar shortcuts should show pinned reports, recent reports, or both.

## Review focus

- Select five and filter three out of view. The review and the submitted batch still contain five.
- Queue a Local and a Shared report with the same ID. Each launches with its own revision, location, and output links.
- Edit a waiting report and fail another during execution. Each problem is visible on its own row and the remaining reports run.
- Close or refresh the browser mid-batch. Progress continues while the workspace app is running. Restart the app during submission and confirm the same attempt is reconciled before a resume can start another report.
- Repeat submit after a lost response. The same request ID returns the existing batch and launches no duplicates.
