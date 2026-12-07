# SQL Transform Destination Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let analysts set the actual SQL transform output as an explicit `schema.table` name.

**Architecture:** `DbtTableStep.target_table` is optional for compatibility. Report validation checks names and collisions; report-local dbt project configuration materializes explicit destinations; runtime verifies the manifest relation. The editor displays and validates the value.

**Tech Stack:** Python, Dagster, dbt-duckdb, Svelte, Node tests, unittest.

**Spec:** `docs/superpowers/specs/2026-12-07-sql-transform-destination-design.md`

## Global Constraints

- Existing SQL steps without `target_table` keep their dbt-defined relation.
- New SQL steps default to `processed.<asset_name>`.
- Destinations use exactly two simple identifiers; compare collisions case-insensitively.
- Custom dbt projects and existing schema macros must not be silently overwritten.

## Review Focus

- Two models can both use `same` in different schemas and `ref()` resolves each stable destination.
- A model with an existing dbt alias keeps that alias when its step has no target.
- Saving or copying a new SQL step builds a runnable local dbt project.
- A failed save restores prior authored dbt files.
- A custom project that produces another relation reports the actual and requested names.

---

### Task 1: Backend contract

**Files:** `src/report_workbench/components/dbt_table.py`, `src/report_workbench/components/report.py`, `tests/test_sql_destination_validation.py`

**Interfaces:** Optional `DbtTableStep.target_table: str | None`; report validation and runtime manifest check consume it.

- [x] Add tests for valid names, invalid names, collisions, legacy steps, and manifest mismatch; run them to see the expected failures.
- [x] Implement validation and runtime comparison; run the focused tests to green.

### Task 2: dbt project output

**Files:** `src/report_workbench/report_library.py`, `tests/test_sql_transform_defaults.py`

**Interfaces:** Save and copy use explicit `target_table` to configure each managed dbt model's schema and alias.

- [x] Add real dbt tests for an exact nondefault destination, same table name in different schemas, `ref()` stability, legacy behavior, and save rollback; run them red.
- [x] Configure managed models and a selective schema macro, preserving custom project files; run the focused tests green.

### Task 3: Editor and docs

**Files:** `frontend/src/lib/settings.js`, `frontend/src/lib/workbench.svelte.js`, `frontend/src/components/NodeSettings.svelte`, `frontend/tests/app.test.mjs`, `docs/DBT.md`, `docs/REPORTS.md`

**Interfaces:** The editor reads and writes `target_table`, with a `processed.<asset_name>` default for new nodes.

- [x] Add UI tests for visible destination, custom value, invalid name, collisions, stable rename, and legacy blank; run them red.
- [x] Implement the editor and update documentation; run the UI tests green.

### Task 4: Integration verification

**Files:** No production file unless a failing test identifies a gap.

- [x] Run targeted Python suites, `npm test --prefix frontend`, Ruff, source type checking, and Dagster definition validation. The full Python suite was attempted but stalled in an unrelated Dagster API run test.
- [x] Review the diff and commit the verified change.
