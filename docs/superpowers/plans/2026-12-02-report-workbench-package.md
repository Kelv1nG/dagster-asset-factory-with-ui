# Report Workbench Package Rename Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the placeholder Python identity with Report Workbench while keeping existing saved reports usable.

**Architecture:** Move the application to `src/report_workbench` and update active imports, commands, build paths, and package metadata. Keep small `src/my_project` aliases for persisted Dagster component YAML and old launcher entry points. Current report saves retain the persisted component path so older archives remain usable for rollback.

**Tech Stack:** Python 3.12, uv, Hatchling, Dagster, FastAPI, Svelte, Windows PowerShell.

**Spec:** `docs/superpowers/specs/2026-12-02-report-workbench-package-design.md`

## Global Constraints

- Python import module: `report_workbench`; distribution: `report-workbench`.
- Preserve old `my_project.components.report.ReportComponent` YAML loading and writing for rollback.
- Preserve old `my_project.ui` and `my_project.packaging_smoke` launcher entry points.
- Keep visible app name and existing sandbox, cache, feed, and archive layout.
- Do not change existing release archives or publish a release.

## Review Focus

- Shared reports and old snapshots with the legacy component type load after update.
- New saves retain the legacy component type without changing report attributes.
- The wheel contains both the application and compatibility module.
- The Windows bootstrap imports the renamed application from the installed runtime.
- `uv --locked` works with the renamed distribution in `uv.lock`.

---

### Task 1: Rename source package and preserve old reports

**Files:** `src/report_workbench/**`, `src/my_project/components/report.py`, `src/my_project/ui.py`, `src/my_project/packaging_smoke.py`, `pyproject.toml`, `tests/test_report_component.py`, `tests/test_report_library.py`.

- [x] Add a test that loads the old component path through Dagster and checks identity with the new class.
- [x] Add a test that a newly saved report retains the legacy component path for rollback.
- [x] Run the new import test and observe the missing `report_workbench` package before implementation.
- [x] Move the package, update imports, add the compatibility aliases, and update Hatch and Dagster package configuration.
- [x] Run the focused tests and confirm they pass.

### Task 2: Rename build and launcher references

**Files:** `tools/**`, `packaging/**`, `frontend/vite.config.js`, `tests/test_release_build.py`, `src/report_workbench/release_artifacts.py`, `uv.lock`.

- [x] Update wheel and launcher tests to require the new package plus compatibility path.
- [x] Attempt the pre-change wheel check; uv's sandbox cache restriction stopped that run before its assertions.
- [x] Update active build, source launch, smoke, wheel validation, frontend output, and lockfile references; keep the deployed bootstrap stable.
- [x] Run focused checks and confirm they pass.

### Task 3: Update documentation and verify delivery

**Files:** `README.md`, `docs/*.md`, `src/report_workbench/defs/monthly_sales/README.md`.

- [x] Update current commands and links; preserve historical design records.
- [x] Run static checks, Python tests, and frontend tests/build.
- [x] Build a fresh portable Windows archive and run native and local delivery acceptance.
- [x] Review the final diff and prepare the change as one focused rename commit.

## Verification

- `uv lock --check`, Ruff check/format, and ty passed.
- 221 Python tests and 33 frontend tests passed.
- Windows x64 archive `0.1.0-20261202.2` passed native report, selected asset, cancellation, and rerun acceptance.
- Windows PowerShell 5.1 launcher checks: 11 passed.
- Local delivery from `0.1.0-20261202.1` to `0.1.0-20261202.2` and back: 12 checks passed, including saving with the renamed app and running the report after rollback.
- UNC/SMB and manual desktop/browser rollout checks remain pending because no test share was available.
