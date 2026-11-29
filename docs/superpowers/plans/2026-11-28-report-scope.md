# Report-scoped Configuration Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan
> in the current session. The user has authorized the edits.

**Goal:** Declare report identity once and use named steps with `depends_on`.

**Architecture:** A `ReportComponent` validates and builds one report graph from
typed step models. It supplies the report ID, step name, and configuration folder;
steps retain their processing settings and execution behavior.

**Tech Stack:** Python 3.12, existing Dagster/Pydantic, unittest, Ruff, ty.

**Spec:** `docs/superpowers/specs/2026-11-28-report-scope-design.md`

## Global Constraints

- No new dependencies, UI, scheduler, or dbt functionality.
- Preserve current monthly_sales asset keys, workspace paths, and workbook output.
- Preserve configuration-relative and absolute paths.
- The report ID is stable and declared once; dependencies use local step names.
- Preserve annotations and processing/failure behavior.

## Review Focus

- Unknown dependencies must fail at load time rather than create external assets.
- Self-dependencies and cycles must fail before any processing begins.
- Forward references and multiple dependencies must resolve independently of order.
- Folder moves must not change report identity; different IDs must isolate assets.
- Bound runners must retain their own step name and configuration folder.

### Task 1: Build and migrate report-scoped configuration

**Files:**
- Create: `src/my_project/components/report.py`, `src/my_project/report_yaml.py`,
  `tests/test_report_component.py`.
- Modify: all three existing step modules, `src/my_project/report_workspace.py`,
  `src/my_project/defs/monthly_sales/defs.yaml`, `tests/report_helpers.py`, existing
  step tests, `tests/test_report_bundle.py`, README and current contract documents.

**Interfaces:**
- `ReportComponent(report_id: str, steps: dict[str, ReportStep])` exposes
  `build_defs(context: dg.ComponentLoadContext) -> dg.Definitions`.
- `ReportStep` is a discriminated union of `ExcelTableStep`, `DbtTableStep`, and
  `ExcelReportStep`, each with `type`, `depends_on`, and existing processing fields.
- Each step exposes `run(workspace: ReportWorkspace, asset_name: str,
  base_path: Path = PROJECT_ROOT) -> dict[str, str | int]`.
- `component_definitions` consumes local `depends_on` names and prefixes the report
  ID when building dependency asset keys.

- [x] Write real YAML-loading tests asserting stable asset keys/groups, empty
  default dependencies, forward references, and multiple dependencies. Add invalid
  identifier, empty-step, unknown/self/cyclic dependency, unknown-type, stale-field,
  and malformed-step cases. Extend the copied-bundle integration test to exercise
  an additional report ID and verify its independent output path and template ID.
- [x] Run focused tests and observe failures because the report component is absent.
- [x] Move existing processing to nested typed step models; pass execution context
  explicitly and obtain template report_name from the workspace. Implement report
  graph validation and definition assembly with bound runners.
- [x] Migrate the example, direct-call tests/helpers, and all current user-facing
  configuration examples. Historical plans remain historical.
- [x] Run focused tests, then the complete unittest suite, Ruff lint/format, ty,
  and `dg check defs`. Inspect failures and resolve within the authorized scope.
- [x] Review the complete change, update this checklist and the execution ledger,
  and report verification and any remaining limitations. Git metadata is unavailable
  in this managed workspace, so do not create a worktree or commit.

Review fixes: preserve scalar/collection Dagster templating using derived per-step
input schemas and an explicit resolver; reject repeated YAML step keys using the
original file's syntax tree and the resolver's source path. Each has a failing
regression test followed by a passing focused run.
