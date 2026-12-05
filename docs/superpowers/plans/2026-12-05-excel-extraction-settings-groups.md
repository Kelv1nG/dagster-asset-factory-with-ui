# Excel Extraction Settings Groups Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Organize Excel table extraction controls into collapsible groups and let a new report's native-table starter switch to column-header selection in the editor.

**Architecture:** Keep the existing flat report configuration. Derive the active selection mode from `table_name` versus `columns`; treat the mode control as editor-only. Render the selector and body controls in native `<details>` groups inside the Excel node inspector. Preserve inactive mode values only in an in-memory draft cache while editing, and remove inactive keys from saved configuration.

**Tech Stack:** Svelte 5, JavaScript, Node test runner, Vite.

**Spec:** [Excel extraction settings groups design](../specs/2026-12-05-excel-extraction-settings-groups-design.md)

## Global Constraints

- New reports keep `table_name: Table1` as their backend starter; no API, YAML schema, or reader changes.
- Body rules appear only for `columns` selection. Switching to a native Table deletes `columns`, `stop_at`, `stop_before`, and `marker_header` from the active draft.
- Keep workbook source/path, worksheet, destination, type overrides, and other node types in their present order and behavior.
- Group disclosure state is local to the selected node; an active marker opens Body rules initially.
- Preserve in-progress mode values during same-draft toggling without serializing inactive keys.

## Review Focus

1. A fresh new report's native starter shows How to extract and an obvious way to reach Column headers, but no marker fields until switched.
2. Switching from headers with a marker to native selection leaves a valid native configuration and no stale marker keys.
3. Switching back during the same draft restores authored selector and marker values without putting both selectors in the saved mapping.
4. An invalid JSON draft for `columns` must not block saving after switching to native mode.
5. Selecting another node or report must not inherit a previously opened or closed disclosure state.

---

### Task 1: Editor selection mode

**Files:**
- Modify: `frontend/src/lib/settings.js`
- Modify: `frontend/src/lib/workbench.svelte.js`
- Test: `frontend/tests/app.test.mjs`

**Interfaces:**
- Produce `excelSelectionMode(settings)` returning `'table_name'` or `'columns'` in `settings.js`.
- Consume synthetic `extraction_mode` in `updateField(node, key, text)`; update only the active selector in `node.settings`. Use a `WeakMap` keyed by the settings object for inactive draft values.

- [x] **Step 1: Add failing app tests** for switching the new report starter to Column headers, editing `columns` and a marker, saving only those keys, toggling back to Excel Table with the previous name restored, and clearing an invalid inactive JSON draft.
- [x] **Step 2: Run** `npm test --prefix frontend`; expect the new tests to fail.
- [x] **Step 3: Implement** `excelSelectionMode` and the `extraction_mode` branch in `updateField`, including cleanup of inactive keys and invalid drafts.
- [x] **Step 4: Rerun** `npm test --prefix frontend`; expect pass.

### Task 2: Collapsible inspector groups

**Files:**
- Modify: `frontend/src/components/NodeSettings.svelte`
- Modify: `docs/UI.md`
- Test: `frontend/tests/app.test.mjs`
- Rebuild: `src/report_workbench/ui_static/` through `npm test --prefix frontend`

**Interfaces:**
- Consume `excelSelectionMode(settings)` and existing `stopBodyMode(settings)`.
- Render `data-group="extraction"` and, only for header selection, `data-group="body"` as native `<details>` elements.

- [x] **Step 1: Add failing app tests** for group labels, field placement, initial open states, active marker summary, and disclosure reset when another node is selected.
- [x] **Step 2: Run** `npm test --prefix frontend`; expect failure.
- [x] **Step 3: Render** How to extract with the synthetic mode select and active selector field. Render Body rules with the existing marker controls only in header mode. Keep other fields in place, and key disclosure instances to the selected settings object.
- [x] **Step 4: Add concise local styles and update `docs/UI.md`** to explain the mode switch and grouped controls.
- [x] **Step 5: Run** `npm test --prefix frontend` and `git diff --check`; expect pass, and inspect generated asset changes.

## Handoff

Execute the two tasks inline in this session, as requested. Verify frontend tests and the clean generated UI bundle before reporting completion. The user can iterate on the grouping later.
