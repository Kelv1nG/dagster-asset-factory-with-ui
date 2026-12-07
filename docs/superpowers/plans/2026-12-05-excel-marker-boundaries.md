# Excel Marker Boundaries Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let an `excel_table` step stop an inferred worksheet body when a chosen output column contains an authored text marker, from YAML and the report editor, without silently ignoring the boundary.

**Architecture:** Keep `ExcelTableStep` as the single configuration and validation boundary. For marker-enabled header selection, construct `BodyPolicy.stop_at/stop_before(..., header=selected_header)` and pass it as `TableQuery(..., body=policy)`; keep the existing convenience query for steps without a marker and the existing native `table_name` path. Store three flat optional settings in report YAML and the UI: `stop_at`, `stop_before`, and `marker_header`. The API and Dagster snapshot paths already carry the complete configuration mapping.

**Tech Stack:** Python 3.12, Dagster/Pydantic, sibling `excel-data-reader`, DuckDB, Svelte, Node test runner.

**Spec:** [Project ingestion contract](../../INGESTION.md) (update in Task 1); [reader extraction contract](../../../../excel-data-reader/SPEC.md), especially lines 72–118.

## Design Choices

The flat optional fields fit the report's existing YAML and editor settings. A nested `body` object would mirror the library more closely but add a second configuration layer and more UI serialization. **User-confirmed decisions:** marker search follows one selected output header, such as `@column1` among `columns: [column1, column2]`, down the worksheet with no separate row-range setting; the app requires `marker_header` and does not expose physical Excel-letter or all-column search. A marker on a native Excel Table raises an error instead of being silently ignored. Explicit `table_name` plus a marker fails configuration validation; a native Table found through `columns` fails during extraction, when the workbook match is known.

## Global Constraints

- `stop_at` and `stop_before` are optional literal marker strings and mutually exclusive. Exactly one `marker_header` is required with either mode; it identifies a required header in the step's selected output `columns`. The app does not expose the reader's physical-letter `columns=` scope or its unscoped search.
- Marker settings require header selection (`columns`). Explicit `table_name` and a native Excel Table returned by header discovery must reject a marker setting with a clear error, because the reader preserves native authored bounds.
- The reader resolves `marker_header` to the selected physical column for each header projection, so the workbook's column letters may change. It searches that column below the header through the worksheet's apparent bottom. `stop_before` excludes the marker row and trims blank selected-column rows immediately before it. `stop_at` includes the marker row and every intervening row. Marker text in another column cannot set this boundary. Missing or duplicate markers reject that header projection, including a duplicate farther down the sheet; a different matching header block may still be chosen if it has one valid marker.
- Because `marker_header` is an output column, `stop_at` includes its marker text in the imported row. Existing strict numeric/date type overrides may reject that row; do not strip or coerce it implicitly.
- Existing steps without marker settings retain their two-blank-row behavior, column order, typing, and saved configuration. Marker matching and selected-header projection belong to `excel-data-reader` rather than duplicate application logic.
- A `marker_header` may name a configured reporting-period header expression; map it to the same resolved selected header for the run. Keep `stop_at`/`stop_before` marker text literal and leave `column_types` behavior unchanged.
- Preserve the current unrelated worktree changes, including edits in the same Python/frontend files and already modified generated UI assets. Update `docs/INGESTION.md` before changing the public ingestion contract; edit frontend source, then rebuild `ui_static` through the normal build.

### Dirty checkout procedure

Before implementation, record `git status --short`, save a binary diff of the currently modified paths, and copy the complete `src/report_workbench/ui_static` directory to a temporary backup outside the repository; the existing untracked hashed bundle is not included in `git diff`. After each task, inspect `git diff` and `git diff --cached`. Stage text at hunk level with `git add -p` when a file already had unrelated edits. A generated bundle cannot be split by hunk: stage it only after checking that the rebuilt output represents the intended combined frontend source. If a focused commit cannot separate existing work, keep the implementation uncommitted and preserve a reviewable diff instead of committing someone else's changes.

## Dependency Preflight

The app resolves `excel-data-reader` from `../excel-data-reader` (`pyproject.toml:46`, `uv.lock:670`). The user reinstalled it, and the current virtual environment exposes `header=` on both marker methods. Before Task 1, verify the installed capability with the project interpreter:

```powershell
.\.venv\Scripts\python.exe -c "from excel_data_reader import BodyPolicy, TableQuery; assert BodyPolicy.stop_at('END', header='column1').marker_header == 'column1'; assert BodyPolicy.stop_before('END', header='column1').marker_header == 'column1'"
```

Expected: exit code 0. If the capability check fails, refresh the sibling installation with `uv sync --locked --reinstall-package excel-data-reader` and rerun it; a matching `0.6.0` version alone does not prove the `header=` feature is present. The installed API and a temporary workbook probe passed this check during planning.

## Review Focus

1. Missing marker for the only matching header projection: fail extraction and retain the prior DuckDB table and inspection workbook (Task 2).
2. Duplicate marker cells in the only matching header projection's chosen column: report ambiguity and retain prior outputs; matching text in another column must not count (Task 2).
3. Header discovery resolving to a native Excel Table: fail clearly instead of ignoring the boundary (Task 2).
4. Marker in the chosen selected column: `stop_at` includes that row and value, while `stop_before` excludes it; decoys in other columns do not change either result (Task 2).
5. Blank or conflicting markers, orphaned or unknown `marker_header`, and marker settings with explicit `table_name`: reject configuration before a run (Task 1).

---

### Task 1: Define and validate the report settings

**Files:**
- Modify: `docs/INGESTION.md` (configuration and boundary behavior)
- Modify: `docs/REPORTS.md` (step field summary and YAML example)
- Modify: `src/report_workbench/components/excel_table.py:28-77`
- Modify: `src/report_workbench/period_headers.py:23-43` (preserve runtime placeholders in a single header reference)
- Test: `tests/test_header_selection.py`

**Interfaces:**
- Produces: `ExcelTableStep.stop_at: str | None = None`, `stop_before: str | None = None`, and `marker_header: str | None = None`.
- Produces: `resolve_header_reference_template(context: dg.ResolutionContext, value: str | None) -> str | None` in `period_headers.py`, used as the Dagster resolver for `marker_header` so its reporting-period placeholder remains literal until execution.
- Contract example:

  ```yaml
  columns: [column1, column2]
  stop_at: value1
  marker_header: column1
  ```

- Omitted marker settings retain the current default. Exactly one stop mode may be populated; `marker_header` is required with it and must identify one of the configured `columns`. Marker settings are invalid with `table_name`. The `@column1` UI notation means “the selected header named column1”; the saved value is `column1` without `@`.

- [ ] **Step 1: Document the YAML contract** in `docs/INGESTION.md` and `docs/REPORTS.md`, including the inclusive/exclusive distinction, marker search only in a chosen selected header, literal full-cell matching, native-table limitation, and existing default. Explain that, without an explicit row-range feature, the reader scans that column from the header to the worksheet's apparent bottom. A duplicate marker rejects that header projection; another uniquely valid header block can still be selected.
- [ ] **Step 2: Add `test_marker_settings_validate_before_ingestion`** in `tests/test_header_selection.py`: assert both modes with `marker_header` matching a configured column validate through `model_validate` and `resolve_from_yaml`; assert both markers together, blank-normalized marker, missing/orphaned/unknown header, marker plus `table_name`, and the obsolete `marker_columns` key raise `ValueError`/Pydantic validation errors. Include a reporting-period placeholder copied verbatim from a selected header and verify it survives Dagster resolution; Task 2 verifies its month-specific value.
- [ ] **Step 3: Run** `uv run --no-sync python -m unittest tests.test_header_selection.HeaderSelectionTest.test_marker_settings_validate_before_ingestion -v`; expect failure because the fields are not implemented.
- [ ] **Step 4: Add the fields and a model validator** in `excel_table.py`. Delegate marker text validation to `BodyPolicy.stop_at(..., header=marker_header)` or `.stop_before(...)`; enforce application-specific mode exclusivity, required selected-header reference, and native-selector incompatibility. Match the reference to exactly one authored `columns` entry using the reader's `normalize_header`. Add a single-header Dagster resolver in `period_headers.py` that protects reporting-period placeholders the same way `columns` already does. Keep marker text literal and `column_types` behavior unchanged.
- [ ] **Step 5: Rerun** the targeted test; expect pass. Run `uv run --no-sync python -m unittest tests.test_header_selection -v`; expect pass.
- [ ] **Step 6: Review and stage only Task 1 hunks** using the dirty checkout procedure; commit `feat: validate Excel marker boundaries` only if the staged diff contains no pre-existing edits.

### Task 2: Apply marker policies during extraction

**Files:**
- Modify: `src/report_workbench/components/excel_table.py:117-152`
- Test: `tests/test_header_selection.py`
- Test: `tests/test_excel_table.py`

**Interfaces:**
- Consumes: Task 1 settings and `BodyPolicy.stop_at/stop_before(marker, header=resolved_marker_header)`.
- Produces: marker-enabled discovery through `TableQuery(required_headers=tuple(resolved_columns), sheet=self.sheet, body=policy)`, `reader.query_tables(query).require_one()`, and `MatchSource.HEADER` enforcement. Resolve `marker_header` through the same authored-column index as `columns` before constructing the policy. Do not also pass `sheet=` to `query_tables`/`find_tables` with a `TableQuery`.

- [ ] **Step 1: Add marker workbook tests** in `tests/test_header_selection.py`. Use selected headers `Data!B2=column1`, `D2=column2`; data on rows 3 and 5; blank rows 4 and 6; marker `END` in `B7` under `column1`; and post-marker data on row 8. Put decoy `END` cells in `F7` and `D8`. Assert `marker_header: column1` with `stop_before: END` yields rows 3–5 including the internal blank, while `stop_at` yields rows 3–7 including blank row 6 and `END` in column1. Assert DuckDB records and metadata `row_count`, output column order, and unchanged no-marker behavior. Extend the existing reporting-period header test with a marker under the selected dynamic header and assert the correct column is searched for each month.
- [ ] **Step 2: Add failure and scoping tests**: remove `B7` while leaving the decoys and assert a missing marker; add a second `END` in `B10` and assert ambiguity, even after blank rows. Both failures retain the prior DuckDB table and inspection export. A header query resolving to a native Excel Table raises an explicit boundary-not-applied error before replacement; `stop_at` text in a selected numeric column follows existing strict conversion and also preserves prior outputs. Check that failure context still names workbook, sheet, and selected headers.
- [ ] **Step 3: Run** `uv run --no-sync python -m unittest tests.test_header_selection tests.test_excel_table -v`; expect the new marker tests to fail and existing tests to pass.
- [ ] **Step 4: Wire the policy** in `ExcelTableStep.run`. Resolve period-templated `columns`, map the authored `marker_header` to that same resolved column by index, and build a structured query only for marker-enabled selection. Require exactly one match, reject `match.source is MatchSource.NATIVE_TABLE`, then keep the existing logical-column rename, extraction, DataFrame validation, transaction, and export path.
- [ ] **Step 5: Rerun** `uv run --no-sync python -m unittest tests.test_header_selection tests.test_excel_table -v`; expect pass, including preservation assertions.
- [ ] **Step 6: Review and stage only Task 2 hunks** using the dirty checkout procedure; commit `feat: apply Excel stop markers during ingestion` only if the staged diff contains no pre-existing edits.

### Task 3: Expose boundaries in the report editor

**Files:**
- Modify: `frontend/src/lib/settings.js:1-52`
- Modify: `frontend/src/lib/workbench.svelte.js:141-159`
- Modify: `frontend/src/components/NodeSettings.svelte:24-59`
- Modify: `frontend/src/components/SettingField.svelte:10-39` (marker help text)
- Modify: `docs/UI.md` (extraction node instructions)
- Test: `frontend/tests/app.test.mjs`
- Rebuild: `src/report_workbench/ui_static/` through `npm run build --prefix frontend`

**Interfaces:**
- Consumes/produces: the three Task 1 configuration keys, serialized unchanged in the report draft.
- Show a **Stop body** select for header-selected `excel_table` nodes: default two blank rows, stop before marker, stop at marker. A selected mode shows a marker text field and a required **Search in selected column** dropdown populated from that node's `columns` array. Display entries as `@column1` for clarity but serialize `marker_header: column1`. Hide the controls for explicit `table_name` nodes.

- [ ] **Step 1: Add a Svelte app test** using the existing `columns: ['region', 'sales']` fixture: select `stop_before`, type `END`, choose `@region`, save, reload, switch to `stop_at`, save, then select the default. Assert each PUT body has exactly the active marker key plus `marker_header: 'region'`, and default removes all three keys. The dropdown uses the authored header text, not an Excel letter.
- [ ] **Step 2: Add an input test** that removes the chosen header from `columns`, then verifies the header selection is cleared and Save is blocked until another selected header is chosen. Assert an active stop mode with blank marker text also blocks Save with a field-specific message. Switching back to the default stop mode removes the marker and header settings. Keep existing invalid JSON drafts for `columns` visible through these transitions.
- [ ] **Step 3: Run** `npm test --prefix frontend`; expect the new tests to fail. This command rebuilds checked-in `ui_static`, so preserve pre-existing worktree changes there.
- [ ] **Step 4: Implement the controls**. Add labels for `stop_at`, `stop_before`, and `marker_header`; derive dropdown options from the current selected `columns`. In `updateField`, handle mode switching by migrating marker text and keeping the chosen header, deleting the inactive marker key, and deleting all three keys on default. If editing `columns` removes an exact UI-chosen header, clear `marker_header`; block draft Save while an active stop mode lacks a nonblank header or marker text, with a field-specific message. Preserve externally authored non-exact header references as a visible current option and let backend normalization/validation decide whether they are valid; do not duplicate the reader's normalization in JavaScript. Add short help text explaining `@header` references the selected output column and that `stop_at` imports the marker row.
- [ ] **Step 5: Update `docs/UI.md` and rerun** `npm test --prefix frontend`; expect pass. The test script rebuilds `ui_static`; inspect those generated asset changes before staging.
- [ ] **Step 6: Review Task 3 text hunks and rebuilt assets** against the saved baseline; stage the generated bundle only when it reflects the intended combined source. Commit `feat: edit Excel stop boundaries in UI` only if the staged diff contains no pre-existing edits.

### Task 4: Prove persistence and release capability

**Files:**
- Modify: `src/report_workbench/packaging_smoke.py:22-47`
- Modify: `docs/PACKAGING.md` (reader capability requirement)
- Test: `tests/test_report_library.py`
- Test: `tests/test_dagster_snapshots.py`
- Test: `tests/test_release_build.py`

**Interfaces:**
- Consumes: Task 1 keys, existing full-mapping save/snapshot flow, and the reader's public `BodyPolicy` methods.
- Produces: a release smoke failure if a bundled reader has the old same-version API.

- [ ] **Step 1: Add a report-library round-trip test** that adds `stop_before: END` and `marker_header: transaction_id` to the demo's existing `raw` step with `Workspace.save`, reloads with `Workspace.report`, duplicates with `Workspace.duplicate`, and asserts those values survive unchanged.
- [ ] **Step 2: Add a Dagster snapshot test** that changes only a marker setting, observes a new snapshot identity, asserts the generated `defs.yaml` contains the setting, and calls `load_definitions`/`dg.Definitions.validate_loadable` on that snapshot.
- [ ] **Step 3: Extend the relocated-wheel probe** in `tests/test_release_build.py` to call both built `excel_data_reader.BodyPolicy` constructors with `header='column1'` and assert `marker_header == 'column1'`; run `uv run --no-sync python -m unittest tests.test_release_build -v` and expect the new assertion to pass with the selected sibling checkout.
- [ ] **Step 4: Make `check_imports` in `packaging_smoke.py` reject a bundled reader without the `header=` capability on both methods**, then document the same-version dependency trap and the preflight check in `docs/PACKAGING.md`.
- [ ] **Step 5: Run** `uv run --no-sync python -m unittest tests.test_report_library tests.test_dagster_snapshots tests.test_release_build -v`; expect pass. Then run `uv run --no-sync python -m unittest discover -s tests -v`, `npm test --prefix frontend`, `uv run --no-sync dg check defs` with `DAGSTER_HOME` set to the project sandbox, `uv run --no-sync ruff check src tests`, `uv run --no-sync ruff format --check src tests`, and `uv run --no-sync ty check src tests`; expect pass before release work.
- [ ] **Step 6: Review and stage only Task 4 hunks** using the dirty checkout procedure; commit `test: guard packaged Excel marker API` only if the staged diff contains no pre-existing edits.

## Handoff

The existing checkout has unrelated modified files, including frontend source and generated assets. Review the diff before each targeted commit, and retain those edits. Once the tasks pass, inspect the combined diff and run the repository's normal branch review before integration. A future version bump or commit pin in `excel-data-reader` would make dependency identity clearer, but the API capability check is required for this current same-version sibling checkout.
