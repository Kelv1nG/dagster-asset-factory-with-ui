# Windows Packaging Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship a Windows application that analysts open through one shortcut,
with bundled dependencies, local execution, and updates on reopening.

**Architecture:** A stable bootstrap reads one network release manifest and caches
an immutable portable-Python release locally. Application processes stay on their
selected release; sandboxes and shared report configurations live outside it.

**Tech Stack:** CPython 3.12, Windows x64, Windows PowerShell 5.1 bootstrap, Python
standard-library release tooling, existing uv lock and Svelte/Vite build.

**Spec:** [Windows packaging design](../specs/2026-11-29-windows-packaging-design.md).
Status: implementation in progress. See [execution ledger](2026-11-29-windows-packaging-progress.md).
The native Windows runtime gate and local bootstrap/update delivery checks have
passed on the user's Windows x64 PC. UNC/SMB, desktop/browser, and a target analyst
environment without development tools or internet remain required before rollout.

## Global Constraints

- First target: Windows x64, standard user account, local default browser.
- CPython 3.12; pin the exact runtime archive and SHA-256 during Task 1.
- No analyst installation of Python, uv, Node.js, npm, or source repositories.
- No analyst package-manager or internet access; network share uses Windows identity.
- Bootstrap honors organizational script policy; it does not change execution policy.
- Build IDs are unique and never reused; `current.json` alone selects the release.
- Sandboxes stay outside the release cache; existing report settings win over defaults.
- No background updates, schedules, approval portal, or sandbox migration in this cut.
- Preserve current development launch commands. No publication during implementation.
- Windows relocation and UNC acceptance are release gates, not simulated Linux claims.

## Review Focus

- Paths containing spaces, UNC paths, and relocated console entry points: Task 1.
- Missing package data or unbuilt sibling libraries: Task 1.
- Duplicate launches modifying active run records or using a stale endpoint: Task 2.
- Interrupted downloads, corrupt manifests, archive escapes, and offline starts: Task 3.
- Publication while an old build runs, rollback, and persistent settings: Tasks 4–5.

## Task 1: Prove a relocatable runtime with a real report

**Files:** create `tools/build_windows.ps1`, `tools/build_release.py`,
`packaging/runtime.json`, `src/my_project/dbt_cli.py`,
`tests/test_dbt_cli.py`, `tests/test_release_build.py`; modify
`src/my_project/components/dbt_table.py`, `pyproject.toml` packaging rules if
needed, `docs/DBT.md`.

**Interfaces:** `run_model(project: Path, artifacts: Path, model: str,
variables: dict) -> tuple[dict, dict]` returns manifest and run results after a
successful real dbt CLI subprocess. `build_release(build_id: str, output: Path)
-> Path` emits a validated archive and its release metadata; it never publishes.

- [x] Write failing tests: packaged dbt uses `sys.executable -m my_project.dbt_cli`;
      failure preserves existing exports; app wheel contains compiled assets,
      example YAML/SQL/XLSX, and standalone runtime imports both sibling wheels.
- [x] Observe focused failures with `uv run python -m unittest
      tests.test_dbt_cli tests.test_release_build -v`.
- [x] Implement the small dbt subprocess helper, preserving selection, variables,
      separate target/log directories, streamed worker output, and existing
      manifest/run-results checks. Update the dbt contract for the invocation.
- [x] Build Svelte, app and sibling wheels; export production pins from `uv.lock`
      without source-directory install references; install them into a fresh
      pinned Windows runtime using wheels. Record hashes and source identities.
      Exclude development dependencies; include required third-party notices.
- [x] Move the runtime to another directory containing spaces. With user Python
      paths removed and a clean PATH, run validation and October monthly_sales;
      reopen Excel output and assert total 1400 and expected source/table exports.
      Verify no runtime package writes or sibling repository access.
- [x] Release gate: verify this passes on Windows x64. Keep the normal
      development report tests passing; capture runtime pin and relocation evidence.

## Task 2: Make packaged launches identify and protect their sandbox

**Files:** create `src/my_project/app_runtime.py`, `tests/test_app_runtime.py`;
modify `ui.py`, `ui_worker.py`, `frontend/src/App.svelte`, relevant frontend tests.

**Interfaces:** `sandbox_session(root: Path)` holds an OS process lock and owns
an atomic endpoint record for its lifetime. `GET /api/health` returns
`{status, build_id, sandbox, pid, instance_id}`. Packaged startup accepts an
explicit sandbox and `--port 0`; build identity comes from release metadata.

- [x] Write failing process tests: a second launch cannot initialize an occupied
      sandbox or mark its run interrupted; stale records permit recovery; two
      independent sandboxes run on distinct ports; endpoint identity is verified.
- [x] Implement the guard in application startup **before** `Workspace(...)`,
      holding it until server shutdown. Existing direct Workspace helpers remain
      usable by tests. Write/remove the endpoint record only while holding its lock.
- [x] Expose readiness, packaged build ID in the UI and run records, and isolated
      packaged subprocess environment. Keep console shutdown behavior.
- [x] Test readiness/startup failure and existing subprocess/report regressions.
      Rebuild/test the actual frontend bundle after the build-label change.

## Task 3: Implement the stable bootstrap and local cache

**Files:** create `packaging/launcher/Open Workbench.cmd`,
`packaging/launcher/launcher.ps1`, `packaging/launcher/Workbench.psm1`, `packaging/deployment.example.json`,
`packaging/tests/launcher.tests.ps1`. Bootstrap tests use PowerShell/.NET with
no extra analyst dependencies. Retain `launch-ui.bat` for source development.

**Interfaces:** `launcher.ps1 -FeedRoot <path> [-Workspace <path>]` reads schema-1
`current.json`; caches under `%LOCALAPPDATA%\ReportWorkbench`; defaults workspace
to its `Sandbox` child. Local cached bootstrap remembers the feed and last
successfully started build in `bootstrap.json`.

- [x] Complete native fixture coverage and run it: one manifest chooses the build regardless of
      version ordering; duplicate launches reuse a healthy matching endpoint;
      no cached build is replaced; corrupt/missing archives and malformed manifests
      preserve the last good cache; extraction rejects path traversal.
- [x] Implement serialized manifest lookup (10-second deadline), transfer progress,
      checksum/size verification, staged extraction/import verification, and final
      cache promotion. Do not execute incomplete or unverified staging directories.
- [x] Start only the selected interpreter; verify app readiness/identity before
      remembering success, using a 30-second startup deadline. On startup failure,
      stop only this launch's new process tree. Release the bootstrap lock after coordination.
      A second click reopens the running sandbox even if current.json has advanced.
- [x] Cache the bootstrap and provide a local shortcut for offline reopening.
      If feed/update retrieval fails, offer the last successfully started cache;
      first launch without a usable release shows a clear error.
- [x] Apply optional shared-folder deployment defaults once to a fresh sandbox;
      preserve existing local/shared preferences and explicit workspace arguments.
      An inaccessible default share warns and leaves the local example usable.
- [ ] Pass fixture tests and a real Windows first-launch/offline launch with
      neither Python nor uv on the analyst PATH and internet access disabled.

## Task 4: Build and publish releases without replacing running files

**Files:** create `src/my_project/releases.py`, `tests/test_releases.py`;
extend `tools/build_release.py` and `tools/build_windows.ps1`.

**Interfaces:** `publish_release(archive: Path, feed: Path) -> dict` validates
archive metadata, uploads under its unique build ID, verifies the uploaded hash,
then atomically replaces schema-1 `current.json` under a publication lock.
`select_release(build_id: str, feed: Path) -> dict` verifies an existing release
and republishes its pointer for rollback. Neither function changes bootstrap files.

- [x] Write failing tests: duplicate IDs rejected; interrupted upload leaves the
      old pointer; bad hash never becomes current; concurrent publishers serialize;
      rollback selects an existing verified release without changing its contents.
- [x] Implement explicit maintainer commands; generate archive size/hash and
      metadata from actual artifacts. Keep publication separate from build output.
- [x] Test publishing B while A runs, then reopening into B, then selecting A for
      the next start. Existing sandbox settings and generated files survive all steps.
- [ ] Repeat atomic-pointer/publication tests against the intended SMB share.

## Task 5: Verify and document analyst delivery

**Files:** create `tools/smoke_windows.ps1`, `docs/PACKAGING.md`; update README and
UI guide to distinguish packaged analyst launch from source development.

- [x] Run frontend tests, the full Python suite, Ruff lint/format, ty, and
      definition checks. Obtain an independent review of the implementation.
- [ ] On a standard Windows x64 account: launch via UNC, use the local shortcut
      offline, test interrupted transfer/retry, duplicate clicks, two sandboxes,
      real report outputs, updates during an active run, and rollback after closing.
- [ ] Verify bundled interpreter/native imports and worker execution with no
      installed development tools, no checkout access, and no internet access.
- [ ] Record Windows/PowerShell versions, script-policy compatibility, runtime pin,
      build ID, share behavior, and output assertions. Leave unverified gates open.
- [x] Document maintainer build/publish/rollback commands and analyst shortcuts,
      sandbox locations, update behavior, cached fallback, and support build ID.

## Completion and handoff

Deliverables: one repeatable Windows build command, an immutable release archive,
stable bootstrap, explicit publication/rollback commands, and acceptance evidence.
The relocated real-report runtime, native cache installation/reuse, and local
update/offline/rollback checks have passed. The unchecked analyst-environment,
UNC/SMB, and manual desktop/browser checks remain open. Deployment to the user's actual share is a separate
requested action with a concrete built artifact and verification results.

Planning validation: inspected the current launcher, workspace initialization,
worker subprocesses, dbt entry point, wheel configuration, and sibling dependency
metadata. A fresh independent builder check found no important unanswered design
questions. No runtime/build verification is claimed by this documentation task.
