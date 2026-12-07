# Rename Assets Implementation Plan

> **For agentic workers:** Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let analysts rename every workflow asset after creation without breaking its connections or editor state.

**Architecture:** A pure graph helper rekeys `sources` or `steps` and rewrites references. The workbench moves selection, layout, SQL, and invalid editor drafts to the new ID. The existing name dialog and save endpoint handle input and persistence.

**Tech Stack:** Svelte 5, JavaScript, Node test runner, existing Python backend.

**Spec:** `docs/superpowers/specs/2026-12-04-rename-assets-design.md`

## Global Constraints

- Apply the existing identifier pattern `[A-Za-z_][A-Za-z0-9_]*` and case-insensitive uniqueness across visible nodes.
- Preserve non-identity settings and historical run records.
- Keep prior network-source filename changes in the working tree.

## Review Focus

- Workbook references and legacy saved filenames survive a rename.
- Step dependencies and SQL drafts follow a renamed SQL model asset.
- Duplicate or invalid names leave the whole graph unchanged.
- Selected node, layout, and invalid editor drafts remain attached after rename.
- Save and reload preserve the renamed graph; older run receipts retain old asset IDs.

---

### Task 1: Rename graph identities

**Files:** `frontend/src/lib/graph.mjs`, `frontend/tests/graph.test.mjs`.

**Interface:** `renameNode(config, oldId, newName) -> newId` validates and mutates the draft graph atomically, updating source or dependency references.

- [x] Add failing graph tests for source, processing-step, legacy filename, and collision behavior.
- [x] Implement the smallest graph rename helper and run its tests green.

### Task 2: Rename action and editor state

**Files:** `frontend/src/lib/workbench.svelte.js`, `frontend/src/components/NodeSettings.svelte`, `frontend/src/components/NameDialog.svelte`, `frontend/src/App.svelte`, `frontend/tests/app.test.mjs`.

**Interface:** The inspector opens `NameDialog` with action `rename`; submit moves editor state to the returned ID and marks the report draft dirty.

- [x] Add failing compiled UI tests for rename, cancel, duplicate, save, SQL and layout preservation.
- [x] Implement the rename control, dialog behavior, and workbench state migration; run the tests green.

### Task 3: Document and verify

**Files:** `docs/UI.md`, generated `src/report_workbench/ui_static/` bundle.

- [x] Explain renaming and its effect on historical runs and filenames.
- [x] Run frontend tests, backend tests that validate saved reports, and diff checks.
