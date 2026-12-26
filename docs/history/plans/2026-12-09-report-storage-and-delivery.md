# Report Storage and Excel Delivery Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement the approved plan task by task. Steps use checkboxes for tracking.

**Goal** Give each report control over where the app stores its generated files, and let each Excel Report node copy its finished workbook to a delivery folder.

**Architecture** Resolve a report's storage settings against the app defaults before launch. Pass the effective policy through the existing snapshot, worker, and artifact receipt flow. Attempt Excel delivery after recording the generated workbook, and track the copy's outcome in the originating run.

**Tech stack** Python 3.12, Dagster 1.13.30, FastAPI, Svelte 5, and the existing filesystem and JSON receipt utilities.

**Spec** [Proposed behavior](#proposed-behavior) below.

## Proposed behavior

### Report storage

| Setting | Scope | Behavior |
| --- | --- | --- |
| App **Output folder** and **Folder layout** | Workspace | Defaults for reports that inherit them. |
| Report **Output folder** and **Folder layout** | One report | An optional override for each setting. A report can change its root and inherit the app layout, or vice versa. |
| Excel Report **Delivery folder** | One Excel Report node | An optional local or UNC folder for a copy of that node's finished `.xlsx`. A blank field means no copy. |

The first version gives each report **one root and one layout** for four generated stages: `sources`, `inputs`, `processed`, and `reports`. This matches the existing app settings and keeps all four paths predictable. Four independent stage roots are a separate design decision. If the team needs, for example, source copies on a local disk and processed workbooks on a team share for the same report, settle that before implementing storage.

- Store optional `output_storage.root` and `output_storage.layout` in the report's `defs.yaml`. Inherit an omitted or blank field from the app. Keep `{report}`, `{period}`, and `{stage}` as required layout segments and retain the `shared` prefix for shared reports.
- A saved override in a shared report travels with that definition. Every machine running it needs access to its configured root. The UI identifies whether each effective value came from the app or report and previews the four paths for the selected month before saving.
- Working databases, dbt runtime files, run history, and snapshots remain in the app workspace. Changing a report's storage affects subsequent writes. Existing files stay where they were, downloads still use publication receipts, and extraction-only runs can reuse a fetched workbook from the old root. Clearing an override resumes inheritance.
- Preserve `storage_path` for direct Dagster use. Workbench already rejects a run using that setting on its own. Open report output settings to preview the legacy location and adopt `output_storage` before running or enabling delivery.

### Excel delivery

- Save `delivery_folder` on an `excel_report` step, beside `output_filename`. The file uses that basename. For example, `\\network\shared\Finance\Sales\{period}` delivers `monthly_sales.xlsx` to `\\network\shared\Finance\Sales\2026-12\monthly_sales.xlsx` for a December 2026 run. `{period}` is an optional final folder segment. The base folder must exist and the app may create the period folder. A literal folder without `{period}` receives the workbook directly.
- Start with explicit opt-in at each Excel Report node. An app-wide delivery default would cause additional reports to copy files when enabled, so leave that for a separate decision. Clear delivery settings when a report or Excel Report node is duplicated so a new copy does not send a workbook to the original destination. Report storage overrides may carry over because the layout includes the new report ID.
- Render and register the run's workbook first. Then copy only that complete file. A full run delivers each configured Excel Report node that renders successfully. An Excel Report-only run delivers that node. Source, extraction, and transform-only runs never deliver files.
- Preview the managed file and the delivery file separately. Validate Windows paths, the period token, and the basename without requiring the share to be online to save the report. Check access, redirects, and collisions when copying. Refuse destinations that overlap report definitions, originals, app runtime data, or managed output files. Copy through a temporary file in the destination directory and publish only when the copy is complete.
- Replace the existing delivered workbook only when it was previously delivered by this workspace for the same report, location, node, and period and still matches the recorded file. Leave pre-existing, manually changed, and other periods' files alone. This keeps a December run from replacing a November report that uses the same filename. Use `{period}` for recurring workbooks with fixed names.
- Show delivery status separately from rendering and link it to the run and producing node. If the share is unavailable, a file is locked, or the copy fails, show **Report generated · Delivery failed** and keep the generated workbook downloadable. Capture **Delivered**, **Failed**, or **Interrupted** for configured deliveries. Record the resolved destination at launch so later settings edits cannot redirect an existing run. Treat a delivery in progress during termination as interrupted unless completion was recorded.
- A retry can use the existing workbook if its contents still match the recorded artifact and it has not been superseded by a newer delivery to that destination. Scope it to the saved run and node, use the original delivery path, and serialize the retry with active runs. If the original workbook was replaced, show why the older delivery can no longer be retried. Ship this after automatic delivery works, without making it a dependency of report storage.

### Approaches considered

| Approach | Tradeoff |
| --- | --- |
| Only override the output root per report | Changes where every generated file lands. A team folder for finished workbooks would also receive source copies and previews. |
| Render the finished workbook directly to the team folder | Makes the destination's availability part of report generation. |
| Resolve per-report storage and copy finished workbooks separately | Gives users both controls and keeps network delivery failures distinct from rendering failures. Recommended. |

## Implementation order

### 1. Resolve and pin report storage

**Files** `src/report_workbench/output_layout.py`, `output_settings.py`, `components/report.py`, `report_workspace.py`, `report_library.py`, `workspace.py`, `dagster_backend/execution.py`, `dagster_backend/snapshots.py`, `api/{schemas,workspace}.py`.

- [ ] Add `effective_output_policy(sandbox, app_settings, report_storage) -> OutputPolicy` in `output_layout.py`. Accept optional `root` and `layout` fields and reuse `OutputPolicy` for the four stages, serialization, and Windows validation. Add the optional typed `output_storage` block to `ReportComponent`.
- [ ] Refactor `output_settings.validate_policy` so each catalog report resolves its own effective settings. Use the candidate draft for a report preview or save and the proposed app settings for an app settings change. Check protected paths, existing receipts, and overlapping report destinations. Check target availability for the policies being changed or launched. An unrelated report with an offline override must not prevent running a healthy report. Preserve validation of the app default itself, including an empty catalog.
- [ ] Extend `POST /api/output-preview` to accept the selected report's optional draft override and return effective root, layout, their sources, all four directories, and the generated report path. An omitted draft reads saved settings, an explicit empty draft previews inheritance. Keep the existing app settings preview and its unsaved preferences working.
- [ ] Resolve the policy against the exact configuration and revision loaded for launch. Use the same resolution in `SnapshotCatalog.prepare` when no policy was passed. Keep the existing `output_policy` shape in run journals and descriptors. When the report adopts `output_storage`, clear its legacy path only in the Workbench snapshot so that the worker uses the pinned policy. Preserve the original receipt and source lookup paths.
- [ ] Verify in `tests/test_output_settings.py`, `tests/test_dagster_snapshots.py`, and `tests/test_output_native.py`. Cover two reports with different roots, independent root and layout inheritance, reset to app settings, a preview that writes nothing, an unrelated offline override, shared/local reports with the same ID, legacy `storage_path`, and a selected-asset rerun that reuses the old source after changing roots.

### 2. Expose report storage in the UI

**Files** `frontend/src/App.svelte`, `frontend/src/lib/workbench.svelte.js`, new `frontend/src/components/ReportOutputSettings.svelte`, `frontend/tests/app.test.mjs`, and `docs/UI.md`.

- [ ] Open **Report output settings** from the selected report. Keep edits in the report draft and save through the existing report revision check. Offer **Use app settings** per field, show the effective values and the four paths, and disable editing for read-only shared reports.
- [ ] Verify that settings are saved to the selected report only, reset removes the overrides, preview follows the selected period, and switching reports does not carry over draft values. Run the frontend tests, which rebuild the bundled UI.

### 3. Deliver a completed Excel Report

**Files** new `src/report_workbench/report_delivery.py`, `src/report_workbench/components/{excel_report,report}.py`, `src/report_workbench/report_workspace.py`, `src/report_workbench/dagster_backend/execution.py`, `src/report_workbench/workspace.py`, `frontend/src/{components/NodeSettings.svelte,components/RunActivity.svelte,lib/settings.js,lib/workbench.svelte.js}`, and `docs/{UI,REPORTS}.md`.

- [ ] Add `delivery_folder` to `ExcelReportStep`. Add `resolve_delivery_path(folder, period, filename) -> Path` with lexical validation and run-period expansion. Resolve configured destinations in the launch journal by Excel node and selected month. Preview from the same resolver and clear the field in the report and node duplicate flows. A run with no delivery settings has no delivery records or filesystem work for delivery.
- [ ] Add the delivery hook after `ReportWorkspace.record_publications` in `component_definitions`, enabled only for an Excel Report step. Have registration return the report artifact receipt so delivery can bind to its ID. Store delivery outcome and source fingerprint in sandbox state keyed by launch ID and node. Surface the outcome in individual run details without changing the Dagster render status or registering the delivered copy as a managed download.
- [ ] Publish a complete copy without overwriting a file that appeared in the meantime. For replacement, move the old workbook to a temporary recovery path and check the actual file before installing the completed copy. Restore it on failure, or keep it at the recovery path if another user has already written to the destination. Validate against managed stage directories, protected paths, and originals. Reconcile an incomplete receipt as interrupted and do not auto-retry after restart.
- [ ] Add `tests/test_report_delivery.py` and extend `tests/test_output_native.py` and `frontend/tests/app.test.mjs`. Verify byte-for-byte copies, separate destinations for two nodes, delivery-only copies of final workbooks, source-only runs, disabled delivery, unavailable share, locked destination, unrelated existing workbook, unsafe overlap, same-period replacement, cross-period collision, duplicate config, and delivery failure while the normal download still works. Verify actual UNC access on a writable test share if one is available.

### 4. Retry a failed delivery without rendering again

**Files** `src/report_workbench/report_delivery.py`, `src/report_workbench/api/runs.py`, `src/report_workbench/workspace.py`, `frontend/src/components/RunActivity.svelte`, and delivery tests.

- [ ] Add a run-scoped retry action, `POST /api/runs/{launch_id}/deliveries/{asset_id}/retry`. Resolve the destination and source receipt from saved run data. Accept failed or interrupted deliveries if their source fingerprint still matches, reject superseded attempts, and serialize the copy with launches and other retries. The UI offers **Retry delivery** beside the failed copy status and reports errors from the action.
- [ ] Verify that an available destination can be retried after restoration without a Dagster run, and that retry refuses changed output bytes, an active run, a newer delivery, or arbitrary client paths.

## Verification before release

- [ ] Run focused Python suites with `uv run python -m unittest tests.test_output_settings tests.test_dagster_snapshots tests.test_output_native tests.test_report_delivery -v`, then run the existing artifact, download, recovery, cancellation, and batch regression suites.
- [ ] Run `npm test --prefix frontend`. Check the packaged UI uses the rebuilt assets.
- [ ] Walk through an inherited report, an overridden report, and a successful copy on a writable network share. Repeat with the delivery destination unavailable. The first run should produce both workbooks and the second should still offer the generated workbook with a visible delivery failure.

## Implementation notes

- Storage and delivery use the existing single active run slot. Retry uses the same slot and the original run's destination.
- Managed artifact receipts include the workbook hash for configured deliveries. If a run stops after the workbook is registered, the app can show the interrupted copy and verify the workbook before retrying.
- Review added tests for a future month's managed folder, a disappearing source workbook, an unchanged offline override, malformed UNC paths, and an edit arriving while a delivered workbook is being replaced.
- UNC path handling is covered on Windows. A smoke test on the team's writable network share remains a deployment check.
