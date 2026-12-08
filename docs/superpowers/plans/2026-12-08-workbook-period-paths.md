# Workbook Period Paths Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Resolve reporting-period expressions in original workbook paths for the selected run month.

**Architecture:** A shared date resolver handles text in headers and paths. Dagster load-time field resolvers preserve runtime placeholders. Source fetch and direct Excel import resolve paths at execution; filename and collision checks use that same selected period. UI help and documentation expose the existing grammar.

**Tech Stack:** Python 3.12, Dagster, Pydantic, Svelte, unittest, Vite.

**Spec:** `docs/superpowers/specs/2026-12-08-workbook-period-paths-design.md`

## Global Constraints

- Keep explicit `.calendar_end` and `.business_end` rules; bare `reporting_period` remains invalid.
- Keep literal paths, Dagster scoped templates, historical runs, default/custom source filenames, and prior source-copy safety.
- Preserve date placeholders in copied reports and run snapshots until the selected month is known.

## Review Focus

- A date token in a filename with `filename_mode: original` gives the same published name to fetch and downstream import.
- A resolved original cannot collide with any generated workbook path.
- Output-folder preview checks originals and output names for its selected period.
- Reconciliation of a completed run finds a date-named source copy.
- A malformed or missing path never replaces the last good source copy.

---

### Task 1: Shared period path resolution

**Files:** `src/report_workbench/period_headers.py`, `tests/test_period_headers.py`, `tests/test_report_component.py`.

- [x] Add failing tests for path text formatting/errors and preserving path placeholders through report loading, alongside scoped templates.
- [x] Run the focused tests and confirm the new cases fail for missing path support.
- [x] Expose a path-specific wrapper over the existing date grammar and a load-time path resolver. Apply it to both source path fields.
- [x] Rerun focused tests.

### Task 2: Period-aware fetch, import, and safety

**Files:** `src/report_workbench/report_sources.py`, `src/report_workbench/components/excel_table.py`, `src/report_workbench/components/report.py`, `tests/test_report_sources.py`, `tests/test_excel_table.py`.

- [x] Add failing October/November, shifted-month, dynamic-filename, and collision tests.
- [x] Run focused tests and confirm failure from unresolved paths or fixed filenames.
- [x] Resolve original paths and original-mode filenames against `workspace.partition_start.date()` in fetch/import and path validation.
- [x] Rerun focused tests.

### Task 3: Other path consumers and guidance

**Files:** `src/report_workbench/output_settings.py`, `src/report_workbench/output_artifacts.py`, `frontend/src/components/SettingField.svelte`, `docs/INGESTION.md`, `docs/UI.md`, relevant tests, packaged UI assets.

- [x] Add failing tests for output policy checks, artifact reconciliation, and UI path guidance.
- [x] Run focused tests and confirm failure.
- [x] Use the selected period at each remaining filename/path consumer, document the syntax, and rebuild the UI.
- [x] Run Python and frontend suites, check the diff, and review for unintended changes.
