# Configurable Output Layout Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Publish report workbooks under configurable folders, defaulting to `output/{report}/{period}/{stage}`, while preserving existing outputs and selected-asset reruns.

**Architecture:** A shared output policy resolves and validates paths. Native workers persist publication receipts in the sandbox, which provide artifact downloads and source reuse across layout changes. The existing settings dialog exposes optional customization and a backend-validated preview.

**Tech Stack:** Python 3.12, pathlib, atomic JSON receipts, FastAPI, Dagster 1.13.30, Svelte 5; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-01-configurable-output-layout-design.md`

## Global Constraints

- Default root `<sandbox>/output`; default template `{report}/{period}/{stage}`.
- Templates contain each of `{report}`, `{period}`, `{stage}` once, in separate segments; fixed stages are sources, inputs, processed, reports.
- Monthly and quarterly labels are `YYYY-MM`; `2026-12` quarterly coverage is `[2026-10-01, 2027-01-01)`, authored in SQL. Existing monthly variables/partition keys stay compatible.
- Workspace-wide root/layout settings; shared reports use a `shared` prefix. No per-report output preferences or report-definition machine paths.
- Keep originals, definitions, databases, and execution state protected. Preserve old resources paths/downloads without moving files.
- Preserve single-active-run, cancellation, source-snapshot reuse, and recovery behavior. Pin output settings per run/snapshot.
- Continue inline in the current feature checkout. Preserve all prior changes; no commits, publication, release replacement, or restart of the user's running app.

## Review Focus

- A custom output root beside original workbooks must never overwrite another report's source/template.
- A layout change followed by source extraction alone must read the fetched copy, even if the live workbook changed.
- Delayed reconciliation of an older run must not replace a newer asset's download entry.
- Missing files or junction redirects under previously configured roots must not expose another workbook.
- Canceled runs and restarts must retain files already published by successful assets.

## File structure and interfaces

- Create `src/my_project/output_layout.py`: `OutputPolicy(root: Path, template: str)`, `from_settings(sandbox: Path, settings: dict)`, `directory(report: str, period: str, stage: str, location: str = 'local') -> Path`, serialization and template/Windows/confinement checks. This module does not import report library/workspace.
- Create `src/my_project/output_artifacts.py`: `ArtifactStore(sandbox: Path)` persists atomic per-publication receipts, validates registered paths, lists latest/run-filtered artifacts, reads prior source publications, and adapts legacy resources. `publish(policy: OutputPolicy, report: str, period: str, location: str, asset_id: str, launch_id: str, files: list[tuple[str, Path]])` records completed files only.
- Create `src/my_project/output_settings.py`: report-library-aware checks of proposed policies, protected paths, cross-report collisions, and preview paths. Keep file resolution independent from Dagster.
- Final-review additions: `src/my_project/output_ownership.py` reserves stage folders exclusively for a sandbox; `src/my_project/output_downloads.py` verifies and streams the same opened workbook handle. Regression coverage lives in `tests/test_output_review.py` and `tests/test_output_downloads.py`.
- Modify `report_library.py`, `api/schemas.py`, `api/workspace.py`: persist/merge `output_root` and `output_template`, expose defaults, and preview proposed settings without mutation.
- Modify `report_workspace.py`, `components/excel_table.py`, `dagster_backend/{models,snapshots,definitions,execution}.py`: pin policy, resolve worker paths, persist successful publications, and reuse indexed named sources. Explicit legacy `storage_path` remains supported for non-Workbench component callers; Workbench uses its workspace preferences.
- Modify `workspace.py`, `api/runs.py`: list indexed/legacy artifacts, optional `run_id`, and `/api/output-files/{artifact_id}` downloads that accept registered identifiers only.
- Modify `frontend/src/{App.svelte,components/ReportFolders.svelte,components/AssetsView.svelte,components/RunActivity.svelte,lib/api.js,lib/workbench.svelte.js}`: period label, editable settings, debounced preview, run-specific history, full paths and missing-file states.
- Update focused Python/frontend tests, docs, and `packaging_smoke.py`/packaging checks for the new default paths. Rebuild bundled UI.

### Task 1: Resolve paths and save settings

**Consumes:** existing sandbox/settings/report library. **Produces:** `OutputPolicy`, validated output settings and preview, preserving unrelated preferences.

- [x] Add failing `tests/test_output_layout.py` cases asserting literal default `output/monthly_sales/2026-12/reports`, reordered `2026-12/monthly_sales/inputs`, shared scope, invalid/missing/repeated tokens, invalid Windows names, redirects, absolute/traversal templates, and protected/colliding paths. Add settings persistence/preview tests to `tests/test_output_settings.py`.
- [x] Run `.venv/Scripts/python.exe -m unittest tests.test_output_layout tests.test_output_settings -v`; confirm missing feature failures.
- [x] Implement the three policy/settings modules/interfaces above (artifact store belongs to Task 2), merge preferences in `ReportLibrary.configure`, extend typed settings, and add `POST /api/output-preview` with settings/report/month/location/filename context. Preview returns root, template, stage directories, and final path; invalid proposals change nothing.
- [x] Run the new tests plus existing `tests.test_report_library` and API settings tests. Expected: all pass.

### Task 2: Register and serve published artifacts

**Consumes:** `OutputPolicy`. **Produces:** durable `ArtifactStore.publish`, `outputs(..., run_id=None)`, `download(artifact_id)`, `source(report,period,location,name)`; legacy adapter preserves old URLs.

- [x] Add failing `tests/test_output_artifacts.py` cases for external-root downloads, stable stage metadata under reordered templates, latest publication per asset/output, run filtering, missing/redirected files, legacy discovery, restart, and failed publication preserving the previous receipt.
- [x] Run `.venv/Scripts/python.exe -m unittest tests.test_output_artifacts -v`; confirm feature failures.
- [x] Implement immutable atomic receipt JSONs under sandbox `state/output-artifacts`, with random identifiers, output policy, identities, timestamp, and expected file paths. Validate on both registration/download. Latest view deduplicates by stage+asset+filename; legacy files fill gaps, never override known publications. Missing newest files remain unavailable rather than reverting silently to older content.
- [x] Connect `Workspace.outputs` and routes, including optional run filter; keep `/files/{path}` confined to legacy resources. Run store/listing/API download tests. Expected: all pass.

### Task 3: Pin native policy and preserve reruns

**Consumes:** policy/settings/store from Tasks 1–2. **Produces:** native execution writing selected layout, recorded publications, source reuse across settings changes.

- [x] Add failing snapshot tests showing unchanged revision plus changed output preferences yields a different snapshot and descriptor. Add workspace tests asserting independent database/export paths and source lookup across roots. Add a real native integration test: full run, change root/template, modify live workbook, extraction-only rerun uses old fetched copy, report-only rerun writes new path, source-only refresh uses new root; verify run-filtered files and restart.
- [x] Run focused unit tests and the native test to observe the missing behavior.
- [x] Extend `PreparedReport` with optional serialized output policy; preserve existing positional callers. Include policy in snapshot digest/descriptor and run journal. Definitions install explicit policy/sandbox/location environment values; old descriptors remain readable. Resolve policy into `ReportWorkspace` without changing its working DB paths or explicit-storage callers.
- [x] Register successful component publications from returned metadata and `context.run.tags['analyst_launch']`; source extraction uses the latest valid indexed fetched copy, with legacy fallback. Worker receipts survive app crashes independently of browser polling. Reconcile absent receipts from successful native nodes/journal plus pinned policy without overriding publication ordering.
- [x] Serialize settings changes against launch reservation with existing execution locks. Validate launch output paths against all available reports' originals/protected directories and registered identities. Update expected new default paths in affected tests; retain explicit legacy compatibility tests.
- [x] Run `.venv/Scripts/python.exe -m unittest tests.test_output_native tests.test_dagster_snapshots tests.test_report_workspace tests.test_output_artifacts tests.test_output_settings -v`; expected all pass, including exact selected-node assertions.

### Task 4: Expose customization in the UI

**Consumes:** settings/preview/output API. **Produces:** optional root/layout fields, accurate preview, period wording, artifact paths and filtered history.

- [x] Add failing frontend behavior tests: default fields require no setup; edits preview `2026-12/monthly_sales/reports/monthly_sales.xlsx`; shared prefix shown; save payload includes both fields; invalid preview disables save; run history sends run filter. Assertions use rendered UI/API requests rather than source strings.
- [x] Build existing UI and run the new tests to confirm missing behavior.
- [x] Implement fields/reset/preview in the existing folder dialog, preserving shared-report settings. Pass report/month/location/filename context. Debounce and ignore stale preview responses. Change month label to Report period; display full output paths and unavailable-file state; use run filter for history while main period view stays unfiltered. Save settings then refresh current report where possible, without falsely claiming all outputs stay local.
- [x] Run `npm test` in frontend (builds UI then tests), expected all pass.

### Task 5: Verify delivery and document usage

**Consumes:** completed Tasks 1–4. **Produces:** current bundled UI, docs, verification evidence, one final review.

- [x] Update packaging smoke/output expectations and concise UI/quickstart/architecture docs, including no-setup default, customization, old-file compatibility, historical overwrite behavior, and explicit monthly/quarterly DuckDB/dbt SQL examples.
- [x] Run full `.venv/Scripts/python.exe -m unittest discover -s tests -v`, Ruff check/format, `ty check src tests`, frontend test/build, and existing PowerShell launcher checks. Inspect every failure and fix actual regressions.
- [x] Run local portable build/smoke using a fresh unique build ID, preserving all existing releases. UNC acceptance remains pending because the user has no share. Validate custom-root behavior in the native integration test; do not modify the user's sandbox/app.
- [x] Request one fresh whole-change review against the saved before-change files, spec, plan, and ledger. Fix substantive findings with reproducing tests and rerun affected/full checks as warranted.
- [x] Mark plan progress and report outcome, tests, any actual limitation, and how to use the feature. Do not stage/commit/publish or remove evidence when no commits exist.


Completed 2026-12-02. Evidence and review decisions: [implementation record](2026-12-01-configurable-output-layout-progress.md). New local portable build: `0.1.0-20261202.1`. All local checks passed; real-share/manual rollout checks remain separate. Changes remain uncommitted and unpublished.
