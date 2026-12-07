# Network Source Filenames Implementation Plan

> **For agentic workers:** Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let workbook source assets retain the source filename or publish under a chosen `.xlsx` name, with clear fetch progress.

**Architecture:** `ReportSource` resolves a filename from configuration. The report graph passes that name to fetching, extraction, path checks, and output receipt recovery. The Svelte source inspector edits the mode and custom name; asset output lookup uses the recorded asset identity.

**Tech Stack:** Python, Dagster, Pydantic, Svelte 5, Node test runner, unittest.

**Spec:** `docs/superpowers/specs/2026-12-04-network-source-filenames-design.md`

## Global Constraints

- Only `.xlsx` source workbooks are supported.
- New source nodes default to original filename; omitted mode keeps legacy asset-derived filename.
- Validate Windows-safe basenames and case-insensitive filename collisions before copying.
- Preserve atomic replacement and existing fetched copies when a copy fails.

## Review Focus

- A source basename containing spaces or case differences remains intact in original mode.
- A custom name containing a path or invalid Windows characters fails validation.
- Two named sources selecting the same destination fail before either source copies.
- Extraction after changing the configured name cannot silently reuse a stale receipt.
- Existing reports with no new fields keep their former output filenames.

---

### Task 1: Backend filename resolution and reuse

**Files:** `src/report_workbench/report_sources.py`, `src/report_workbench/report_workspace.py`, `src/report_workbench/components/report.py`, `src/report_workbench/components/excel_table.py`, `src/report_workbench/output_artifacts.py`, `src/report_workbench/output_settings.py`, `tests/test_report_sources.py`, `tests/test_output_artifacts.py`, `tests/test_output_settings.py`, `tests/test_output_native.py`.

**Interface:** `ReportSource` accepts `filename_mode: "original" | "custom" | None` and `output_filename: str | None`; its effective filename depends on the asset name and report folder. Extraction and receipt lookup consume that effective name.

- [x] Write tests for original, custom, and legacy names, collisions, invalid names, extraction reuse, and receipt changes.
- [x] Run focused tests and verify each new case fails for the missing behavior.
- [x] Implement filename resolution and thread it through fetch, extraction, collision checks, policy validation, and receipt recovery.
- [x] Run focused tests again and verify they pass.

### Task 2: Source editor and progress

**Files:** `frontend/src/components/NodeSettings.svelte`, `frontend/src/components/WorkflowCanvas.svelte`, `frontend/src/components/AssetsView.svelte`, `frontend/src/lib/workbench.svelte.js`, `frontend/tests/app.test.mjs`.

**Interface:** New source configuration uses `filename_mode: "original"`. Existing sources with no mode display the custom choice with `<asset name>.xlsx`. The published file is matched by `asset_id` where available.

- [x] Write UI tests for selecting each filename mode, saving a custom filename, displaying the source fetch status, and associating a published custom file with its asset.
- [x] Run those tests and verify expected failures.
- [x] Add source filename controls and fetching label; resolve asset files by `asset_id` with a legacy fallback.
- [x] Run the UI tests and verify they pass.

### Task 3: Documentation and full verification

**Files:** `docs/UI.md`, `docs/INGESTION.md`, generated `src/report_workbench/ui_static/` files.

- [x] Explain both source filename options and the legacy default in the user documentation.
- [x] Run the full frontend and Python test suites, then inspect the diff and built assets.
