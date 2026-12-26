# Selective Asset Execution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal** — Run several chosen assets in one report, then reuse that capability for upstream, downstream and manual failure retries.

**Architecture** — Resolve the selection on the server from the saved report graph. Pass one tuple of asset keys to the existing Dagster GraphQL adapter and journal the effective scope before submission. Keep the primary run and any existing partial-render attempt under one Workbench launch ID.

**Tech stack** — CPython 3.12, uv, unittest, FastAPI, Pydantic, Dagster, DuckDB, Angular 19, Node 20 and jsdom.

**Spec** — [Phase 2.2 decisions and acceptance graph](../../todo/02.2-selective-asset-execution.md). **Ship Tasks 1–5 first** as Run selected. Tasks 6–7 are separate increments before Phase 3.

## Global constraints

- One saved report revision, location, period, concrete variant if applicable, immutable snapshot and workspace slot. Never loop over single-asset launches.
- Keep existing full, single-asset, batch, explicit mail refresh and delivery retry requests working. No new report fields, dependencies or scheduler.
- Keep selection out of saved YAML. Preserve both step IDs and `source:NAME` IDs. Use the existing report key mapping, output ownership and variant partition rules.
- Document proposed behavior as planned until its tests pass. Work in temporary sandboxes. Never use production delivery folders or a live mailbox as test fixtures.

## Review focus

1. A selected ancestor changes while the user omits a transform on the path to another selected node. Require the missing bridge explicitly (Task 1).
2. A previous success exists for a selected producer that now fails. Never read the earlier value, including during partial rendering (Tasks 2–4).
3. An unselected Excel report shares an upstream dependency. It must neither render nor deliver (Task 3).
4. A Ctrl+click fires both pointerdown and click. Toggle once without moving the node or changing editor focus (Task 5).
5. The last displayed status comes from a newer run. Retry the recorded failed run only, with the original scope and a fresh validation of reusable inputs (Task 7).

---

## Task 1 — Resolve exact selections and identify missing intermediates

**Files** — Create `src/report_workbench/dagster_backend/selection.py` and `tests/test_asset_selection.py`. Use `asset_parents` in `src/report_workbench/dagster_backend/history.py`. Update `docs/REPORTS.md` with the proposed contract.

- [x] Build a shared fixture using the spec graph with IDs `source:mail`, `source:attachment`, `raw`, `api`, `summary`, `book`. Add an independent workbook `other` fed by `api`. In `test_exact_selection` assert that reversed clicks on book, summary and raw resolve to raw, summary, book. External direct inputs are attachment and api. Two unrelated roots are valid. Test empty, duplicate, blank, unknown and wrong-case IDs.
- [x] In `test_missing_bridge`, assert raw + book identifies summary. Test a diamond where one path is complete and another has a gap. Run `uv run python -m unittest tests.test_asset_selection -v` and confirm the resolver is missing.
- [x] Implement `resolve_selection(config: dict, asset_ids: tuple[str, ...]) -> ResolvedSelection`. Return immutable ordered `asset_ids` and a mapping `external_parents` from each chosen ID to its unselected direct parents. Use the full parent graph, including implicit workbook sources, mail attachments, email tables and add-ons. Sort topologically with ID tie breaks. Reject cyclic or broken references.
- [x] Find omitted nodes in the intersection of ancestors and descendants of the selected set. Raise `UpstreamRebuildRequired` with those IDs before submission. This avoids consuming old intermediate results after refreshing their inputs. Keep unrelated branches selectable.
- [x] Rerun the focused suite, expect all tests green and commit the resolver, tests and contract together.

## Task 2 — Separate in-run dependencies from external inputs

**Files** — Modify `src/report_workbench/dagster_backend/{freshness,history}.py`, `src/report_workbench/report_workspace.py`, `src/report_workbench/components/{report,excel_report}.py` and `tests/test_report_freshness.py`. Reuse the publication policies in `src/report_workbench/report_publication.py`.

- [ ] Add `test_mixed_input_plan` and `test_selected_producer_is_never_reused`. Seed an old successful summary, then a failed attempt. Selecting summary + book must allow summary to rebuild. Only api may come from history. Test changed SQL, changed source version, edited DuckDB cells, missing receipt, wrong variant, and an empty but valid table.
- [ ] Run `uv run python -m unittest tests.test_report_freshness -v` and observe failure on mixed provenance.
- [x] Add `selection_plans(state: dict, entry: dict, selection: ResolvedSelection) -> dict` in freshness. Refactor the recursive provenance check in `input_plan` for reuse. Check external inputs and their ancestry against the scoped projection, node revisions and saved versions. Exclude selected producers from old failure checks. For unavailable required inputs raise one `UpstreamRebuildRequired` listing the rebuild IDs. Partial Excel nodes may retain unavailable entries with reasons. Keep normal Outlook no-match and attachment fallback rules.
- [x] Separate current producer IDs from reusable records in the worker plan. For selected parents let Dagster dependency success gate execution. Resolve their actual typed artifacts in the worker using the normal full-run path. Construct the complete Excel plan there, merging current tables as `success` with verified external tables as `reused`. Never index a missing plan key or treat an unresolved placeholder as available. Keep fingerprint checks on reused tables and normal file ownership, checksum and pinned mail revision checks at read time. Do not wait for UI polling to establish current success.
- [ ] Rerun the focused suite plus `uv run python -m unittest tests.test_run_projection tests.test_outlook_sources tests.test_addon_execution -v`. Expect green, including unchanged single-node behavior. Commit the mixed-input planning changes.

## Task 3 — Submit and recover one scoped launch

**Files** — Modify `src/report_workbench/api/{schemas,runs}.py`, `src/report_workbench/workspace.py`, `src/report_workbench/dagster_backend/execution.py`, `src/report_workbench/report_delivery.py` and `tests/{test_execution_api,test_execution_service,test_report_delivery,test_dagster_recovery}.py`.

- [ ] Add `test_selected_request` and `test_one_native_selection`. Assert a single call to `DagsterApi.launch` with the three resolved keys, one journal and the saved revision. Reject zero IDs, ambiguous request forms, stale revision, all variants on a variant report, unavailable required add-ons and a busy slot. Check unselected delivery folders are ignored and an ambiguous submission is reconciled by ID without relaunching.
- [ ] Run `uv run python -m unittest tests.test_execution_api tests.test_execution_service tests.test_report_delivery tests.test_dagster_recovery -v`. Confirm the new route is absent.
- [x] Add a strict `SelectionRequest` and `POST /api/runs/selection`. Use a dedicated route so an older server cannot ignore an unfamiliar field and accidentally run the full report. Forbid extra fields including `asset_id` and `refresh_mail`. Require revision and a nonempty list of strict string IDs. Reuse period, location and variant validation. Example body

```json
{"report_id":"close","location":"local","month":"2026-10","revision":"<saved revision>","mode":"selected","asset_ids":["book","summary","raw"]}
```

- [x] Pass the validated request as an optional keyword through `Workspace.launch` and `ExecutionService.launch/reserve/submit`. Resolve under the existing mutation and execution guards, confirm previous events are complete, call `assert_available` for the selected roots and their dependencies, and build Task 2 plans after snapshot preparation. Preserve slot release on every exception. Return the existing 409 `upstream_rebuild_required` body with `asset_ids` for gaps and blocked inputs.
- [x] Persist `selection_mode`, `requested_asset_ids`, `resolved_asset_ids` and existing native `selection` keys before submission. Keep the singular `asset_id` for legacy single runs. Distinguish a multi-selection from a full run explicitly anywhere that tests a null singular ID. Scope `delivery_destinations` to selected reports before resolving folders. Expose the resolved IDs and input status summaries through `public`, keeping private plans and fingerprints internal.
- [ ] Repeat the four suites and expect green. Commit the route and execution changes together.

## Task 4 — Verify real Dagster execution and partial recovery

**Files** — Modify `src/report_workbench/dagster_backend/{execution,freshness}.py` and `tests/{test_partial_publication,test_dagster_execution,test_dagster_cancellation}.py`. Use `tests/report_helpers.py` for isolated workspaces.

- [ ] Add `test_selected_failure_preserves_independent_data`. Seed valid raw and API-equivalent tables from local fixtures, produce a complete workbook, then fail the selected transform. Expect only the chosen partial workbook, the independently verified value, a missing transform diagnostic, no old transform value and an unchanged complete workbook. Check strict mode, a failed render, cancellation and an unselected sibling workbook.
- [ ] Run `uv run python -m unittest tests.test_partial_publication tests.test_dagster_execution tests.test_dagster_cancellation -v`. Confirm the mixed partial case fails before changing recovery.
- [x] In failure collection and `_finish_failed_graph`, restrict the single render-only attempt to selected, skipped, partial Excel nodes after primary events settle. Require the current launch ID for selected producers and revalidate pinned external versions independently. Never retry a failed renderer or start work after cancellation or interruption. Preserve original failure, selection and delivery scope during recovery.
- [ ] In `test_native_multi_selection`, run through Workbench with actual Dagster GraphQL. Assert materialization events contain exactly the selected keys, each once, with producer before consumer. Repeat after changing the selected input. Reopen Excel to check updated values. Verify disconnected branches, partial recovery and history after restart.
- [ ] Rerun the three suites, expect green and commit the regression coverage and recovery changes.

## Task 5 — Deliver Run selected on the canvas

**Files** — Modify `frontend/src/lib/workbench.js`, `frontend/src/app.component.{ts,html}`, `frontend/src/components/workflow-canvas.component.{ts,html,css}`, `frontend/src/components/run-{activity,history}.component.html`, `frontend/tests/app.test.mjs`, `docs/UI.md` and `docs/ARCHITECTURE.MD`.

- [ ] Add a jsdom test dispatching both pointerdown and click with Ctrl held. Assert one toggle, no drag, unchanged settings focus, keyboard operation, visible count, clear, and no request when empty. Verify one POST for three marked nodes, a failed save causing zero launches, 409 preserving selections, and no variant batch fallback. Run `npm --prefix frontend test` and confirm the control is missing.
- [x] Store `selectedAssetIds` independently of `model.selected`. Show the Ctrl+click shortcut in the toolbar. Support Space on a focused node and a modifier-click handler that skips `startDrag` and toggles only on click. Keep normal configure, dragging, scrolling and port connections intact. Clear on report, period, variant or graph identity changes and after accepted submission. Keep selections across polling and validation errors.
- [x] Add **Run selected (N)** and **Clear**. Use the existing save-before-run flow, recheck IDs after saving, require a concrete variant where applicable and disable duplicate submission while busy. For blocked inputs offer **Add missing nodes** with the returned IDs. Require a second explicit run action. On uncertain submission refresh history without resending.
- [x] Show scope, selected results and reused or unavailable inputs in activity and history. Read per-launch `nodes` separately from latest `asset_nodes`. Retain legacy labels. Update operator docs and explain the new execution scope and dependency checks.
- [ ] Rerun the frontend suite and the release checks below. Manually run the five spec examples, including Ctrl+click and keyboard selection. Commit the UI, tests, docs and normal generated bundle. **This is the first usable release.**

## Task 6 — Add Run from node and Run up to node

**Files** — Extend Task 1 resolver, Task 3 routes and schemas, Task 5 workbench and canvas, `tests/test_asset_selection.py`, `tests/test_execution_api.py`, `frontend/tests/app.test.mjs` and both user guides.

- [ ] Add failing closure and preview tests. From raw expect raw, summary, book with api reused. Up to summary expect mail, attachment, raw, api, summary. Verify a shared ancestor occurs once. Run `uv run python -m unittest tests.test_asset_selection tests.test_execution_api -v` and `npm --prefix frontend test`.
- [ ] Extend `resolve_selection` with keyword `mode: str = "selected"`. Require one anchor for `from` or `up_to`. Walk reverse or forward parent links, respectively, including the anchor. Use the same exact-set validation and submission code.
- [ ] Add `POST /api/runs/selection/preview` returning `resolved_asset_ids` and `external_parents` without taking a run slot, launching, or reading external providers. Show the expanded set before confirmation. Re-resolve at launch with the same revision and recheck eligibility. Reject stale previews.
- [ ] Repeat both commands, expect green and commit both actions and updated guides.

## Task 7 — Add manual Retry failed within the prior scope

**Files** — Extend Task 6 files, `src/report_workbench/dagster_backend/execution.py`, `frontend/src/components/run-history.component.{ts,html}`, `tests/test_execution_service.py` and `tests/test_partial_publication.py`.

- [ ] Add a test where summary fails, book produces a partial revision and other succeeds. Retry must include summary and book only. Assert newer projected statuses cannot replace historical failure evidence. Reject canceled, incomplete, mismatched, changed-revision and failure-without-node records. Run `uv run python -m unittest tests.test_execution_service tests.test_partial_publication -v` and confirm retry mode is absent.
- [ ] Accept `mode: "retry_failed"` with `retry_of` instead of client-supplied asset IDs. Read the original completed failed journal by validated launch ID. Verify scope and revision and use its native selection and per-launch failures. Compute the union of failed roots and descendants intersected with that selection. Reject an empty result. Never infer missing scope from the current graph or rerun unrelated successes.
- [ ] Reuse preview and normal launch validation. If a required input outside scope is stale, explain how to start a new selection. Store `retry_of` on the new run and link it in history. Keep batch and delivery retry buttons unchanged.
- [ ] Repeat the focused suites and release checks. Commit the manual action, history, tests and guides. Leave retry timers, policy, deadlines and revision retention to Phase 3.

## Release checks for each usable increment

Use the project development environment. Run the full checks in PowerShell and record the actual results and any unavailable native checks.

```powershell
uv run python -m unittest discover -s tests -v
uv run ruff check src tests
uv run ruff format --check src tests
uv run ty check src tests
$env:DAGSTER_HOME = (Resolve-Path ./sandbox).Path
uv run dg check defs
npm --prefix frontend test
git diff --check
```

Confirm legacy full and single-node runs, Outlook refresh, variant batches, cancellation, artifact downloads and delivery retry remain usable. Mark only verified items in the Phase 2.2 checklist.
