# Packaging execution ledger

Plan: `docs/superpowers/plans/2026-11-29-windows-packaging.md`.
Spec: `docs/superpowers/specs/2026-11-29-windows-packaging-design.md`.
Goal: implement the full Windows packaging, launch, update, and publication flow.

## Current status

All planned source components are implemented. The runtime builder, app process
ownership, bootstrap/cache, publication/rollback, and native acceptance scripts
are available. Native Windows and UNC acceptance are still pending; no Windows
release archive, share deployment, or Git commit is claimed. The chronological
entries below include earlier checkpoints superseded by continued implementation.

## Starting state

- Existing application: 90 Python tests, frontend, lint/type, and definition checks
  passed before packaging. Existing staged reporting baseline and untracked UI
  files are preserved; Git metadata is read-only and has no commits.
- Worktree fallback: an unborn repository and read-only Git metadata prevent a
  separate worktree. Continue in the current authorized workspace without changing
  the index. Keep this durable ledger instead of Git-dependent skill scripts.
- Execution: inline implementation. Independent review is required before handoff.

## Shared interfaces and gates

- Task 1 → Task 3: archive root is `python/python.exe` plus `release.json`, which
  identifies the build/platform. The bootstrap verifies the archive before launch.
- Task 2 → Task 3: startup owns a sandbox process lock and publishes a verified
  local readiness endpoint. The bootstrap must reuse an active owner.
- Task 1/4 → Task 3: schema-1 manifest names an immutable archive and its size/hash.
- Task 4 → Task 5: maintainer publication and rollback remain separate explicit
  actions, with actual SMB acceptance required before rollout.
- Windows native relocation is the first release gate. Linux tests establish only
  their tested behavior; they do not close this gate. An actual Windows machine or
  runner is needed for native acceptance. Source implementation proceeds while
  acceptance remains the gate for completion and rollout.

## Task 1: in progress

Implement the interpreter-based dbt CLI boundary, wheel/package verification,
portable runtime build recipe, and relocated real-report smoke command. Record
exact runtime pin and all observed verification results here.

- Implemented `dbt_cli.run_model`: real `sys.executable -m dbt.cli.main`, streaming
  logs and isolated artifacts; preserves DagsterDbtCliRuntimeError on failure.
- Real dbt with an empty executable PATH and the existing rerun, skipped-model,
  and invalid-SQL preservation tests passed (4 tests, 30.217 seconds).
- Built actual app and sibling wheels offline using cached Hatchling modules;
  package data includes YAML, Excel, SQL, compiled assets, and the smoke entry.
- Added pinned CPython 3.12.16 / standalone build 20261124. Archive SHA-256
  `96694b50dcfde13d56e40346ddaa552a9cd650290e9b933cecf83c1d82226960`
  verified against the official release asset list linked in runtime.json.
- Added Windows build wrapper, builder, archive checks, and installed smoke entry.
  Actual native build remains gated: Linux host, no PowerShell; shell DNS cannot
  download artifacts. Asked asynchronously where Windows acceptance can run.
- Archive test found tar members with pre-1980 timestamps; ZIP creation now
  clamps timestamps using the standard-library option instead of changing input
  data. Focused regression is being rerun. Optional Git provenance also handles
  a builder without Git installed.

- User confirmed a Windows PC is available for native acceptance.
- Full suite after initial runtime changes: 99 tests passed in 110.923 seconds.
  The strengthened wheel test also passed isolated app/library imports from
  relocated extracted wheels. Ruff/type and Dagster definition checks passed.
- Independent review found one P1: a source-only locked dbt parser cannot satisfy
  a binary-only install. Corrected by separating source-only requirements,
  checking their source hashes, building wheels on the builder, and recording both
  source/wheel hashes. A real local PEP 517 fixture and bad-hash test pass, alongside
  a requirement-splitting regression. No additional concrete review findings.
- A follow-up source inspection found the parser's native executable is installed
  in Scripts alongside generated wrappers. Cleanup now removes only entry points
  declared in distribution metadata, preserving the native tool. Regression passed.

## Task 2: in progress (independent preparation while native acceptance is pending)

- Implemented sandbox OS ownership before Workspace initialization, atomic endpoint
  records, identity-checked /api/health discovery, stale-endpoint crash recovery,
  packaged isolated workers, default local sandbox/ephemeral port, and initial
  deployment settings that preserve existing preferences.
- Eight focused tests passed, including separate processes contending for a
  sandbox, an abrupt process exit, prevention of live-run interruption by a second
  UI launch, identity mismatch rejection, and unavailable/malformed defaults.
- Added build identity to overview, run records, console, and the Svelte header.
  Frontend rebuild and the full Python suite are running after these changes.
- Task ordering: prepare the independent sandbox/readiness and maintainer release
  tools while the user runs the Task 1 Windows check. The bootstrap/update gate
  remains open until native relocation evidence is available.

- Full Python suite after sandbox startup changes: 110 tests passed in 111.161
  seconds. Frontend production rebuild and all four test files passed (21 scenarios).
  A test fixture initially shadowed its build-ID option with request options;
  corrected the fixture, then verified the actual compiled build label.

## Task 4: source implemented; final regression/review in progress

- Added explicit `python -m my_project.releases publish` / `rollback` commands.
  Native acceptance metadata is required; no actual share has been published.
- Eight focused publication tests passed: immutable archives while an old file
  is held open, duplicate build rejection, interrupted/corrupt transfer safety,
  retained-release verification on rollback, publication lock contention,
  acceptance gating, and archive traversal rejection.
- Added a PowerShell entry for independently repeating native package acceptance
  with a fresh temporary sandbox and receipt. The bootstrap and full Windows/SMB
  delivery smoke remain pending the Task 1 native gate.

## Review fixes and remaining gate

- Runtime/publication review found two P2 issues. Reproduced and fixed both:
  corrupted ZIP payload entries must fail CRC/decompression checks even if their
  release.json is readable; loopback readiness must bypass HTTP proxies. The
  corrupted-member and real-opener/proxy-transport regressions failed before the
  fixes and passed afterward. All 18 focused runtime/publication tests pass.
- No other review findings were reported. Ruff lint/format and ty pass. The
  full suite is being repeated after these final fixes.
- Task 3 remains intentionally unimplemented pending actual native relocation
  evidence. The user confirmed a Windows PC; supplied
  `tools/build_windows.ps1 -BuildId "0.1.0-20261129.1"`. Need its acceptance.json
  (or build failure output) to close the gate and continue the bootstrap.
- Goal remains **implement the full packaging**. This checkpoint is not completion:
  bootstrap/local cache/offline shortcut, native duplicate-launch/port checks,
  update/rollback acceptance with running apps, and real SMB checks remain open.
- Invocation adjustment: the pinned dbt package imports dbt.cli.main from its
  package initializer, so `python -m dbt.cli.main` emits a runpy double-import
  warning. Use the bundled `python -m my_project.dbt_cli` wrapper to call its
  exported CLI once instead. A real CLI-version regression failed before the
  entry point existed; report execution tests and the full suite are repeated
  after the change. The relocation contract and dbt error type are preserved.

## Verified checkpoint

- Final full Python suite: **121 tests passed in 93.088 seconds**, after all review
  fixes and the dbt entry adjustment. Offline wheel checks used the cached
  Hatchling/Pluggy/trove-classifiers modules and UV_NO_BUILD_ISOLATION=1; no package
  downloads or source edits outside this workspace were needed.
- Frontend rebuild and all four files passed (21 scenarios), including dynamic
  served build identity. Ruff lint/format, ty, and `dg check defs` passed.
- CLI help for builder, app, and publish/rollback commands verified. Documentation
  links/code fences checked. Existing Git index remains unchanged (60 staged files).
- Native Windows gate remains open. No Windows binary package or bootstrap is
  claimed verified; no network deployment or Git commit was performed. Continue
  from the user's Windows acceptance output, then implement Task 3 and perform
  complete Windows/SMB launch/update/rollback acceptance before completing the goal.

## Continued implementation

- Previous goal turn classified as progress: runtime build, process ownership,
  publication/rollback, and 121 passing Python checks changed authoritative state.
- Revalidated: Linux host, no PowerShell/.NET runner, no dist/acceptance receipt.
- Sequencing correction: treating native acceptance as a stop on all source
  implementation left authorized work unfinished. Continue the bootstrap/cache
  source and author its Windows tests now. Native acceptance remains required
  before completion or rollout. If the runtime proof fails, adapt the runtime
  boundary; the manifest/cache protocol remains independently implementable.
- PowerShell tests will be written before their implementation, but their native
  execution is unverified until run on Windows. Do not count them as passing
  from source inspection. Portable protocol checks remain executable here.

## Bootstrap source and delivery checks implemented

- Added the stable CMD/PowerShell entry points and module. It verifies manifest,
  size, SHA-256, safe extraction, imported packages, and app readiness before
  remembering a healthy release. It serializes launches, reuses occupied
  sandboxes, copies immutable releases, creates a local shortcut, and supports
  explicit or prompted offline fallback. No execution-policy override is used.
- Added maintainer `init` to install matching bootstrap/default files without
  replacing differing existing files. App wheels include the bootstrap so a
  bundled runtime can initialize a feed without source access.
- Added startup traceback logging outside releases; a reproduced startup failure
  verifies the log and sandbox-lock release. Init conflict/idempotence cases also
  failed before implementation and passed afterward.
- Authored Windows helper and delivery tests, including real report output,
  duplicate launches, two sandboxes, update while running, saved preferences,
  offline cached entry point, and rollback. Optional UNC test roots use unique
  test folders. These tests have NOT been executed on this Linux host.
- Independent bootstrap review found two issues: stock PowerShell 5.1 path depth
  and trailing workspace separators. Short temporary build/staging paths and
  checksum-key cache names replace deeply nested build IDs; directory comparison
  preserves roots and normalizes trailing separators. Native regressions cover
  deep dependency extraction and a workspace argument with a trailing separator.
- The longest observed locked Windows dependency path is 159 characters.
  Projected default staging/final paths for the example user are now 226/228
  characters rather than 262. Path-budget errors give a shorter-cache remedy;
  `-StagingRoot` provides the builder equivalent. This measurement is not a
  native extraction result.

## Latest observed verification and handoff

- Full Python suite: **124 tests passed in 92.476 seconds**, including real
  app/library wheel builds and relocated imports. Frontend production build and
  all four test files passed (21 scenarios). Dagster definitions loaded.
- Ruff lint/format and ty passed after the final source changes. Documentation
  now distinguishes packaged analyst launch from source development.
- Linux has no Windows PowerShell/.NET runner. A Windows PC is available to the
  user, but no native build output or receipt has been received. Next external
  action: run `tools/build_windows.ps1` on that PC, then the authored launcher
  and delivery tests with the produced archives. A second build and writable
  UNC test share are needed for update/rollback/SMB evidence. Desktop shortcut
  and default browser still require a manual check.
- Preserve the existing 60-file Git index. No publication or commit was attempted.

## Final source-coverage audit

- Previous goal turn was progress: completed launcher source, corrected Windows
  path handling, observed the full portable verification run, and updated handoff
  documentation. Revalidated native constraints: no PowerShell/.NET executable,
  no release archive under dist, and no connected Windows execution tool.
- Added the plan's missing deployment-default example and verified that its JSON
  exactly matches `initialize_feed` output for the example shared path.
- Completed authored fixture cases for unsafe ZIP paths, reserved/trailing Windows
  names, case-insensitive collisions and links. Added missing-archive/malformed-feed
  cases that preserve last-good state/cache, explicit offline selection afterward,
  and rejection of mismatching cache metadata. These are authored PowerShell
  cases, not observed native passes. No production source changed in this audit.
- All remaining unchecked plan items require the actual Windows runtime, native
  launcher execution, standard-user/manual checks, or a writable UNC test share.
  Continue from native build/test output; do not substitute Linux tests for it or
  add unrelated source changes to defer the external gate.
