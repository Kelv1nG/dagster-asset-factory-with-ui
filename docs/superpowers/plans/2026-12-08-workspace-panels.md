# Workspace Panels Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Separate run logs from diagnostics and let analysts extend the canvas beyond the viewport while resizing the lower panel independently.

**Architecture:** `RunActivity.svelte` owns the two tab views and shared run controls. `WorkspacePanels.svelte` uses content height with independent canvas and activity tracks, so extending the canvas pushes the lower panel down the page. The canvas scrolls internally only when set shorter than its graph; Configuration remains bounded and scrollable. Node dragging tracks both page and canvas scrolling.

**Tech Stack:** Svelte 5, CSS grid, jsdom Node tests, Vite.

**Spec:** `docs/superpowers/specs/2026-12-08-workspace-panels-design.md`

## Global Constraints

- Preserve the existing selected run, Cancel run action, Show/Hide behavior, published files, and saved `settingsWidth`/`activityHeight` preference keys; add `canvasHeight` with a 520 px default.
- Canvas drawing and SVG edge bounds continue to follow node positions independently of pane height.
- Desktop and narrow stacked layouts keep canvas and Configuration content reachable by scrolling.

## Review Focus

- Raw process output appears in Diagnostics without duplicating it beneath structured Run Activity logs.
- A run with no logs, no console, or no selected run has a useful empty state in each tab.
- Increasing the canvas height pushes the lower panel down and permits page scrolling beyond one viewport.
- Resizing the lower panel does not change canvas height; old browser preferences retain a usable default canvas height.
- Configuration remains scrollable when the canvas and lower panel are resized.
- Node dragging stays aligned if the internal canvas scrolls mid-drag.

---

### Task 1: Bottom tabs

**Files:** `frontend/src/components/RunActivity.svelte`, `frontend/tests/app.test.mjs`.

- [x] Add failing UI tests for tab semantics and keyboard navigation, diagnostics visibility, empty states, selected run persistence, and shared cancellation control.
- [x] Run `npm test --prefix frontend` and confirm the new cases fail for missing tabs.
- [x] Implement Run Activity and Diagnostics tabs with separate scrollable content. Preserve the existing collapse control and log auto-follow.
- [x] Rerun frontend tests and confirm the new and existing cases pass.

### Task 2: Independent resize and page scrolling

**Files:** `frontend/src/components/WorkspacePanels.svelte`, `frontend/src/components/ResizeHandle.svelte`, `frontend/src/lib/panels.js`, `frontend/src/components/WorkflowCanvas.svelte`, `frontend/src/components/NodeSettings.svelte`, `frontend/tests/app.test.mjs`, `frontend/tests/panels.test.mjs`.

- [x] Add failing tests for independent canvas and activity sizes, canvas growth past the viewport, a flowing page layout, narrow stacking, old preferences, and keyboard resizing without a canvas maximum.
- [x] Run `npm test --prefix frontend` and confirm those cases fail for the current fixed height split.
- [x] Persist `canvasHeight`, make the workspace grid follow its content, and put separate resize handles below the canvas and Run Activity.
- [x] Keep Configuration scrolling inside its sized pane and retain page and internal canvas scroll compensation during node drags. Rerun frontend tests.

### Task 3: Guide and verification

**Files:** `docs/UI.md`, generated `src/report_workbench/ui_static/`.

- [x] Document the two lower tabs, independent height controls, page scrolling, and Configuration scrolling.
- [x] Build and run all frontend tests with `npm test --prefix frontend`; inspect generated assets and run `git diff --check`.
- [x] Review narrow/desktop layout and tab behavior against the spec, including keyboard use and retained run data.
