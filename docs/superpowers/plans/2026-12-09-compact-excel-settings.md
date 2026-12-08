# Compact Excel Table Settings Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Excel table settings compact and readable while Configuration and the header editor grow with the canvas.
**Architecture:** Keep the existing settings schema and Svelte components. Scope compact layout to Excel table nodes, resize the existing header textarea, and remove the Configuration height cap.
**Tech Stack:** Svelte 5, CSS, Node tests, Vite.
**Spec:** `docs/superpowers/specs/2026-12-09-compact-excel-settings-design.md`

## Global Constraints
- Preserve workbook extraction settings, validation, YAML, and existing node types.
- Keep How to extract manually collapsible.
- Keep narrow layouts usable without side-by-side controls that become unreadable.

## Review Focus
- Named source and worksheet share a row at normal width; a direct path stays full width.
- Configured header lists fit without an inner textarea scrollbar in ordinary cases, including after edits and pane resizing.
- Invalid column drafts survive mode and node changes.
- A tall canvas lets Configuration grow beyond the prior 650 px cap.
- Narrow stacked layout keeps Configuration reachable through page scrolling.

---

### Task 1: Compact Excel table inspector
**Files:** `frontend/src/components/NodeSettings.svelte`, `frontend/src/components/SettingField.svelte`, `frontend/tests/app.test.mjs`
- [x] Add UI tests for paired controls, a compact extraction summary, and an auto-growing header editor; observe them fail.
- [x] Implement the scoped layout, Advanced settings group, and textarea sizing.
- [x] Run frontend tests and confirm the new and existing behavior.

### Task 2: Configuration height
**Files:** `frontend/src/components/WorkspacePanels.svelte`, `frontend/tests/app.test.mjs`
- [x] Replace the bounded-height expectation with a test for Configuration following a tall canvas; observe it fail.
- [x] Remove the height cap while retaining scrolling when the canvas is short; keep narrow layout reachable.
- [x] Run frontend tests and confirm the panel behavior.

### Task 3: Guidance and verification
**Files:** `docs/UI.md`, `src/report_workbench/ui_static/`
- [x] Update UI guidance for compact table settings and Configuration sizing.
- [x] Run the full frontend test and build command, inspect the diff, and run `git diff --check`.
