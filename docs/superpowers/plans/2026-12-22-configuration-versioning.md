# Configuration versioning implementation plan

**Goal** Detect incompatible Workbench report definitions before changes or execution and isolate diagnostics per report.

**Architecture** A Python version and structure check reads the YAML envelope and returns a catalog status. The report library enforces the same check for all writes and runs. Angular renders server decisions and enables read-only inspection of blocked files.

**Stack** Python, PyYAML, FastAPI, Dagster, Angular, unittest and Node tests.

**Spec** [Phase 2.1](../../todo/02.1-configuration-versioning.md)

## Constraints

Use `attributes.schema_version: "0.1"` for built-in reports. Keep the snapshot schema independent. Do not migrate files, transform bindings or change existing report behavior. Use inline execution with test-first checks.

## Review focus

- Numeric or ambiguous YAML versions must never be coerced to the supported string.
- A hand-crafted draft must not bypass the on-disk check.
- An unreadable report must not hide later local or shared entries.
- Output collision protection must survive incompatible neighbors.
- An all-incompatible workspace must remain navigable, including prior runs.

## 1. Configuration boundary

- [x] In `tests/test_configuration_versioning.py` cover the five states, strict parsing, mixed folders, API save and copy bypass, run rejection and inspection. Run `uv run --locked python -m unittest tests.test_configuration_versioning` and verify failures.
- [x] Introduce `src/report_workbench/configuration.py` with a version constant, structured diagnostics and guarded YAML loading. Update `report_library.py`, `components/report.py`, bundled definitions, `workspace.py` and `api/reports.py`. Return compatibility metadata from the catalog and expose a bounded read-only definition view. Gate the source and draft independently.
- [x] Verify the tests and exercise the existing report, source and snapshot suites.

## 2. Safe execution and examples

- [x] Test that valid reports in a mixed workspace run, collision checks apply and invalid requests create no runs. Exercise the existing batch preflight and selected asset paths.
- [x] Adapt `output_settings.py` and `report_delivery.py` to read usable path information separately from execution authorization. Add a disposable mixed workspace demo under `tools/`. Run a native demo acceptance test verifying October 2026 monthly sales of 1,400.
- [x] Run the output and batch suites and check report examples.

## 3. Library and documentation

- [x] In `frontend/tests/app.test.mjs` test mixed and blocked-only startup, inspection, report selection, run history and select visible. Verify failure using `npm.cmd test` in `frontend`.
- [x] Update `frontend/src/lib/workbench.js`, `app.component` and `reports-view.component` for compatibility states, guidance, read-only inspection and batch exclusion. Rebuild the checked-in UI and rerun the frontend tests.
- [x] Update `docs/REPORTS.md`, `docs/UI.md`, migration notes and roadmap. Verify examples, tests, Ruff, ty, Dagster definitions and the branch diff before handoff.

## Verification record

- Workbench checks the saved definition and the submitted draft independently. A batch containing a blocked report fails before any run is created. The raw definition preview is read-only and capped at 256,000 bytes.
- Regression tests reproduced invalid periods, malformed path expressions, explicit YAML tag errors and conflicting merged versions. The corrected loader isolates those reports. Tests also cover a renamed folder, a protected source under a malformed folder name, and an unrenderable output path in an incompatible neighbor.
- A failed batch retry now opens the first blocked definition for inspection. The UI regression test failed before the change and passed after it.
- The demo produced the expected October 2026 total of 1,400. Run history and the workbook remained available after the definition became invalid.
- All 483 discovered Python tests passed across grouped runs and native Windows reruns. All 139 frontend tests passed. Ruff, ty, Dagster definitions, the wheel check and a local startup probe passed.
