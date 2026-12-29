# Report Run Summaries Implementation Plan

**Status** — JSON export implemented. The HTML view remains deferred.

**Goal** — Give analysts an offline record of what ran, what was published
and which SQL checks need attention, including when execution failed.

**Architecture** — Derive a small versioned summary from a finalized Workbench
launch and its committed publication receipts. Write `latest_asset_checks.json`
and per-launch JSON history. A future dashboard can reuse the builder directly.

**Tech stack** — CPython 3.12, standard library, existing Dagster backend,
uv and unittest. No new service, database or frontend dependency.

**Spec** — [Report run summaries and v1 example](../specs/2026-12-30-report-run-summaries-design.md)
· [Checklist and acceptance checks](../../todo/report-monitoring.md)

## Global constraints

- The private launch journal and publication receipts remain authoritative.
  No new Dagster asset, dependency, check query, status override or delivery.
- Follow [SQL checks](../../REPORTS.md#sql-asset-checks) and
  [execution and recovery](../../ARCHITECTURE.MD#execution-and-recovery).
  Do not read the current draft, canvas state, live DuckDB or newest 30 runs
  to explain a historical execution.
- Keep samples off in v1. Use temporary sandbox fixtures and synthetic data.
  Keep existing reports, output layouts and API requests working.
- Ship Tasks 1–3 together as the JSON export. Task 4 is optional and deferred.

## Review focus

| Failure mode | Required outcome | Task |
| --- | --- | --- |
| A successful run contains a warning and a skipped comparison | Both are visible with the correct counts and missing inputs | 1 |
| An earlier workbook still exists after a failed rerun | No false publication or link to the old workbook | 1 |
| A delayed export finishes after a newer full run | Only the older history file changes | 2 |
| The final check event or partial render arrives after the primary run ends | One summary under the parent launch ID after reconciliation | 3 |
| Paths or labels contain HTML, or the journal contains private data | Literal text only, no scripts, SQL, logs or samples | 1, 4 |

## Task 1 — Build a summary for one launch

**Create** `src/report_workbench/execution/run_summary.py` and
`tests/execution/test_run_summary.py`. Use the data shapes in
`dagster_backend/checks.py`, `dagster_backend/execution.py` and
`outputs/artifacts.py` under `src/report_workbench/`.

- [x] Build a fixture from the spec's JSON example using journal field names.
  In `test_warning_and_skipped`, add a skipped rule missing `tab1`. Assert
  execution SUCCESS, quality WARNING, one warning, one skipped, counts 3 and
  null, and the exact missing input. Assert no fields leak from injected
  configuration, log, sample and credential values.
- [x] Add table-driven tests for the spec's quality precedence, no checks,
  query errors, all passed, canceled or interrupted runs, missing times,
  quarterly periods and check-only, selected and single-asset scopes.
  Preserve all planned checks. Treat any unevaluated rule left queued or
  running on a confirmed rejected launch as skipped in the export only.
- [x] In `test_publication_scope`, pass receipts from a previous launch,
  another variant and an inspection file alongside a matching partial
  workbook. Assert only the matching publication appears. Test two workbook
  branches with just one blocked, a missing receipt for a successful step,
  and a failed full rerun with an earlier file still on disk.
- [x] Run `uv run python -m unittest tests.execution.test_run_summary -v`.
  Confirm the new builder is missing.
- [x] Implement `build_run_summary(entry: dict, receipts: list[dict], *, blocked: set[str]) -> dict`.
  Use explicit fields from the spec and UTC timestamps. Sort checks by status
  (ERROR, FAILED, SKIPPED, PASSED), then by asset and check name.
  Derive in-scope Excel assets from the recorded selection and step types.
  Filter committed report receipts by launch, report, location, period,
  variant and asset. Reject paths outside the captured root. Keep the
  function free of filesystem access and Dagster imports.
- [x] Rerun the focused command. Confirm exact output, deterministic ordering
  and unchanged inputs.

## Task 2 — Write JSON safely under the configured output layout

**Create** `src/report_workbench/outputs/monitoring.py` and
`tests/outputs/test_monitoring.py`. **Modify** `src/report_workbench/outputs/layout.py`
and `src/report_workbench/outputs/ownership.py`.

- [x] In `test_summary_location`, use default and reordered layouts, local
  and shared reports with the same name, two variants and no variant.
  Verify exact destinations. Reject redirected directories, unowned
  JSON/HTML, another sandbox's marker and overlong Windows paths. Verify
  normal workbook stages and file listing remain unchanged.
- [x] In `test_latest_full_attempt`, write successful full A, failed full B,
  check-only C, asset D and selection E. Replay A last. Assert five history
  files and B in `latest_asset_checks.json`. A scope with only C has no
  `latest_asset_checks.json`. Verify the exact filenames and JSON indentation.
  Inject an interrupted replacement and retry. Verify the prior JSON is
  readable throughout and a repeated identical write is a no-op.
- [x] Run `uv run python -m unittest tests.outputs.test_monitoring -v` and
  confirm the writer is missing.
- [x] Add `OutputPolicy.monitoring_directory(report: str, period: str, location: str, *, variant: str | None = None) -> Path`.
  Share the existing validated directory resolution. Keep `STAGES` unchanged.
  Validate the launch ID and every destination including history. Use
  `claim_directory` for the monitoring scope and protect unowned history
  contents. Reuse existing sandbox ownership and Windows path checks.
- [x] Implement `write_summary(sandbox: Path, policy: OutputPolicy, summary: dict, *, latest: bool) -> None`.
  Write UTF-8 JSON with two-space indentation using `write_runtime_state`,
  history first. Update `latest_asset_checks.json` only for a full run
  eligible under Task 3. When all checks are removed, a full run clears
  only an owned latest file matching its history. Compare submission
  time and launch ID with the existing latest file as a second guard.
  Never replace a newer attempt. Allow repair for the same ID.
- [x] Run `uv run python -m unittest tests.outputs.test_monitoring tests.outputs.test_output_layout tests.outputs.test_output_listing -v`.
  Confirm the storage checks pass.

## Task 3 — Export on backend reconciliation and recover failed writes

**Create** `src/report_workbench/dagster_backend/monitoring.py` and
`tests/dagster_backend/test_monitoring.py`. **Modify**
`src/report_workbench/dagster_backend/execution.py` and `docs/REPORTS.md`.

- [x] Exercise a primary failure with paged events followed by a successful
  partial render. Assert no early export and one parent summary showing
  FAILURE and PARTIAL. Cover terminal success, confirmed rejection before
  native submission, interruption, cancellation and unresolved submission.
- [x] Test both `run(id)` and `runs()`, including a batch child, a completed
  launch outside the recent 30, an old journal without export intent and
  restart with pending work. Simulate denied access, then restore it.
  Confirm a visible export warning, unchanged run and delivery status,
  successful repair and no new evaluation, launch or delivery.
- [x] Run `uv run python -m unittest tests.dagster_backend.test_monitoring -v`
  and confirm the missing exports fail the tests.
- [x] Mark new journals with an export version and pending state on first
  persistence. Implement `summary_ready(entry: dict) -> bool` for terminal
  launches with complete events and no unresolved submission, failure
  collection or pending render. Permit confirmed terminal rejection without
  a native run. Skip old journals by default.
- [x] Implement `reconcile_summaries(root, entries, save, *, only=None)`
  recording per-launch export outcomes through the journal writer. Under the existing refresh lock,
  reconcile missing receipts after event collection, group committed
  `ArtifactStore.entries()` by launch once, derive blocked Excel assets
  with `blocked_by_checks` and call Tasks 1–2. Pick the newest eligible
  full launch per output policy, location, report, period and variant by
  `(created_at, id)` across all journals, including completed exports.
  A confirmed gate must be supported by a failed or unavailable blocking
  check on the affected branch. Do not call a canceled branch blocked
  solely because its checks never started.
- [x] Invoke the same reconciliation after list and single-run refresh,
  before truncating recent history. Use the application's launch ID for
  recovery. Record success only after all required writes. Persist a safe
  warning on failure and expose it through the existing run warning channel
  without hiding engine warnings. Retry pending exports on later
  reconciliation with a delay after I/O failure. Skip completed work on
  normal polls. Never perform export I/O in the generic journal writer.
- [x] Document the JSON location, status semantics, retry behavior and limits.
  Run `uv run python -m unittest tests.dagster_backend.test_monitoring tests.dagster_backend.test_sql_checks tests.outputs.test_partial_publication tests.execution.test_batch_runs tests.api.test_execution_api -v`.
  Confirm the JSON milestone passes the focused tests.

## Deferred Task 4 — Optional HTML view

**Create** `src/report_workbench/outputs/summary_html.py` and
`tests/outputs/test_summary_html.py`. **Modify** the Task 2 writer and tests,
Task 3 reconciliation tests, `docs/UI.md`, `docs/REPORTS.md` and `CHANGELOG.md`.

- [ ] Use the same summary fixture as Task 1. Assert time with zone, scope,
  launch ID, report identity, workbook path and partial status. Check that
  failed checks, errors and skipped rules appear before passed checks.
  Distinguish missing inputs from a generic skip. Cover no checks, no
  workbook, null counts, literal markup and non-ASCII labels.
- [ ] Test failure between JSON and HTML writes. A retry repairs both files
  for the same launch. An older retry cannot advance either latest file.
  Verify check-only history leaves both full-run files unchanged.
- [ ] Run `uv run python -m unittest tests.outputs.test_summary_html tests.outputs.test_monitoring -v`
  and confirm the HTML tests fail.
- [ ] Implement `render_summary_html(summary: dict) -> str` using escaped
  text, embedded CSS, headings, tables and native details elements. Include
  text labels for all statuses, the next actions from the spec and a note
  that Preview uses current data. No scripts, live links or remote assets.
- [ ] Render from the exact JSON payload. Atomically replace each history
  file and each eligible latest file individually. Include the launch ID in
  both formats so a reader can detect a mismatch during replacement.
  Mark the export complete only after both formats succeed.
- [ ] Rerun the focused tests and Task 3 integration tests. Open the HTML
  offline with Workbench closed. Check narrow windows, long paths, warning
  and blocking examples and print preview. Update analyst instructions
  and the changelog. Commit the analyst view and verification results.

## Release verification

Use a disposable sandbox. Run the [development checks](../../DEVELOPMENT.md)
in PowerShell from the repository root.

```powershell
uv run python -m unittest discover -s tests -t . -v
$env:DAGSTER_HOME = "$PWD/sandbox"
uv run dg check defs
uv run ruff check src tests
uv run ruff format --check src tests
uv run ty check src tests
```

- [ ] Verify a full run, failed warning, skipped comparison, blocking
  failure, partial publication and passing check-only rerun against the
  corresponding Run Activity entries and committed receipts.
- [ ] Verify a temporary unavailable output folder leaves execution intact
  and recovers after access returns. Record Windows network-share testing
  separately from local simulations.
- [ ] Keep [later decisions](../specs/2026-12-30-report-run-summaries-design.md#later-decisions)
  on the roadmap. No historical samples, dashboard, alerts or retention
  changes are required to release the summaries.
