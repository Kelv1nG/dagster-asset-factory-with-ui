# Workflow Node Labels Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show clearer node type names and Processing categories without changing custom asset names or report configuration.

**Architecture:** Centralize type labels/categories in `TYPES`. Derive a Network tag from clearly UNC workbook source paths for canvas display. Update the hard-coded legend and starter copy to match.

**Tech Stack:** Svelte 5, JavaScript, Node test runner, Vite.

**Spec:** [Workflow Node Labels](../specs/2026-12-05-node-labels-design.md)

## Global Constraints

- Preserve user-entered node names, IDs, saved configuration, and output folder names.
- Both `excel_table` and `dbt_table` have the Processing canvas category.
- Network tags apply only to source nodes with UNC paths; no Local tag for other paths.
- Rebuild checked-in `ui_static` through `npm test --prefix frontend`.

## Review Focus

1. Creating a node still uses the entered name and existing type key.
2. Import and SQL nodes both show Processing while retaining distinct type labels.
3. A UNC source shows Network; a plain or drive-letter path does not claim Local.
4. Editing a source path updates the tag without renaming the node.
5. Add menu, name dialog, inspector, Assets view, legend, and starter copy use consistent wording.

---

### Task 1: Labels and category tags

**Files:**
- Modify: `frontend/src/lib/graph.mjs`
- Modify: `frontend/src/components/WorkflowCanvas.svelte`
- Modify: `frontend/src/components/NameDialog.svelte`
- Modify: `docs/UI.md`
- Test: `frontend/tests/graph.test.mjs`
- Test: `frontend/tests/app.test.mjs`
- Rebuild: `src/report_workbench/ui_static/`

**Interfaces:**
- Export `isNetworkSource(node)` from `graph.mjs` for UNC detection.
- Use the chosen `TYPES` labels/categories from the spec; keep `node.name` unchanged.

- [x] **Step 1: Add tests** for type/category labels, UNC detection, add-menu wording, canvas tags, and unchanged custom names.
- [x] **Step 2: Run** `npm test --prefix frontend` and verify the new tests fail for the missing labels/tags.
- [x] **Step 3: Update** `TYPES`, add `isNetworkSource`, render the Network tag and matching legend, and update the name dialog and starter docs.
- [x] **Step 4: Run** `npm test --prefix frontend` and `git diff --check`; inspect the rebuilt bundle.
