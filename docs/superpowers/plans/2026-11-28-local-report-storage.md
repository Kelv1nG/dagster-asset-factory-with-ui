# Local Report Storage Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans inline; the user has
> authorized local implementation of the discussed source/storage design.

**Goal:** Run the demo locally with one shared source snapshot and visible report
storage under resources/monthly_sales.

**Architecture:** Named source models produce fetch assets. The report component
adds source dependencies to table assets and passes a report storage folder to the
shared workspace. Keep the database/dbt runtime separate from published workbooks.

**Tech Stack:** Existing Python 3.12, Dagster/Pydantic, shutil, unittest, DuckDB.

**Spec:** `docs/superpowers/specs/2026-11-28-local-report-storage-design.md`

## Global Constraints

- No new dependencies, sibling edits, network share setup, or source workbook edits.
- Default local resources/<report_id>; local workspaces retain DuckDB/dbt files.
- Preserve report/month isolation, originals, atomic publication, and 1400/200 totals.
- Full runs refresh sources; table-only runs reuse the latest snapshot for the month.

## Review Focus

- Different table assets must read the same captured workbook if the original changes.
- Source copying failures must preserve the prior snapshot and downstream artifacts.
- Explicit output storage must not redirect DuckDB onto that storage path.
- Snapshot/output path checks must reject escapes and avoid overwriting originals.
- Configured source dependencies and storage overrides must survive YAML resolution.

### Task 1: Shared sources, local storage, and runnable demo

**Files:** Create report_sources.py and source/storage integration tests. Modify
report.py, report_workspace.py, excel_table.py, sample YAML, affected tests/docs,
and .gitignore.

**Interfaces:** ReportSource(path: str).fetch(workspace, source_name, base_path)
returns asset metadata. ReportWorkspace adds storage_path, sources_dir, and
source_path(name), with published stage folders separated from its local directory.
ReportComponent accepts sources and optional storage_path. ExcelTableStep accepts
source or source_path. The shared definition helper accepts explicit AssetKeys and
dependencies so both source and table assets use one execution/workspace policy.

- [x] Write failing source/storage tests, including real YAML loading, fetch/reuse,
  missing originals/snapshots, atomic copy failure preservation, and path confinement.
  Extend complete demo/copy-bundle tests for source dependency and new file layout.
- [x] Implement source fetching, stage storage paths, typed configuration/dependencies,
  and migrate the demo to a single named source. Preserve direct ingestion behavior.
- [x] Update public docs and local run instructions; verify focused tests, full suite,
  lint/format, ty, and dg check defs; request independent read-only review.
- [x] Resolve review issues with regressions, run a real local demo, inspect its
  workbooks, and record final checks. Git metadata is unavailable; work in place.

## Progress

- User selected local defaults after discussing named sources and report storage.
  The demo uses latest-per-month snapshots; full runs refresh and table-only runs
  reuse. This avoids an additional refresh/versioning feature for the local demo.
- Existing code and tests inspected. Git metadata is unavailable in this managed
  workspace. Plan/spec recorded before implementation; TDD and inline execution.
- RED: named sources/storage were rejected by the original schema; source fetching
  and stage storage properties were absent. New tests captured these failures.
- GREEN: source fetch/reuse, failed-refresh preservation, missing snapshots/originals,
  separate storage/database paths, and confinement pass. Optional field constraints
  now wrap the non-null type so Dagster can accept explicit null settings.
- Repeated YAML source names are checked in Component.load, where the original
  source coordinates remain available. Direct-stage snapshot/name collisions are
  rejected. Their regression failed before implementation and now passes.
- Public docs and local CLI instructions updated; static checks pass. Full suite
  and independent read-only review are running. Dagster definitions validate.
- Actual local demo command completed successfully in process, materializing all
  six assets and writing the expected resources/monthly_sales stage folders. Logs:
  `/tmp/local-storage-review/demo.log`. No new demo wrapper or dependency was needed.
- Initial full suite: 59 tests pass; all project checks and the local CLI demo pass.
- Independent review identified three Important storage cases: redirects at the
  default report folder, links across months inside storage, and generated outputs
  overlapping originals. It also identified case-sensitive filename collisions;
  regraded as Important because source files could overwrite each other on Windows.
- Review fix pass RED→GREEN: default report folder and stage/month paths retain
  their expected boundaries; report assets preflight all workbook destinations
  against originals/templates; direct ingestion rejects its own preview as origin;
  source/step names and generated snapshot names cannot collide ignoring case.
  The added regressions failed first, then all 27 focused storage/source/container
  tests passed. Static checks pass after the fixes.
- Concurrent refreshes and per-run archives remain outside this local demo's
  documented latest-per-month policy. No requested behavior was left unreviewed.
- Task 1: complete. Final full suite: 64 tests pass in 103.385 seconds. Dagster
  YAML/definition validation, Ruff lint, formatting of all 29 Python files, and ty
  pass. Review findings all have passing regressions; no deferred findings remain.
- The documented local launch command was rerun after the fixes and successfully
  materialized all six assets. Reopened the final report and verified total 1400;
  verified the original workbook is unchanged and the sole saved source snapshot
  is byte-identical. Files are ready under resources/monthly_sales.
- Final evidence: `/tmp/local-storage-review/final-tests.log`,
  `/tmp/local-storage-review/final-definitions.log`,
  `/tmp/local-storage-review/final-demo.log`. Git metadata remains unavailable;
  completed changes and generated demo artifacts remain in the shared workspace.
