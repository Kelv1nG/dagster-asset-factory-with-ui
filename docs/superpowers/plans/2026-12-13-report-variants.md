# Report Variants Implementation Plan

The Workbench implementation is in place. Regression coverage includes the
Angular controls, native Dagster launches, isolated workbooks and DuckDB files,
dbt variables, Outlook adapter fixtures, delivery folders, and durable batch
retry and restart behavior. Workplace verification with a live Outlook mailbox
and network share remains a rollout check.

**Goal**

Let one report run for all configured variants in a reporting period or for one selected variant, with independent outputs, outcomes, and retries.

**Architecture**

Give a report an optional list of variant keys. Reports with variants use Dagster's two-dimensional partition over `period` and `variant`. Carry the selected variant through Workbench's existing native launch, storage, and batch services, and expose its value to report configuration as `{{ run.variant }}`. [Dagster partitioning guide](https://dagster.io/docs/guides/build/partitions-and-backfills/partitioning-assets)

**Tech stack**

Python 3.12, Dagster 1.13.30, Pydantic, FastAPI, DuckDB, dbt, Angular, unittest, and the Node test runner.

**Spec**

The [feature contract](#feature-contract) below extends [report configuration](../../REPORTS.md), [Workbench run controls](../../UI.md), and the [batch run plan](2026-12-09-reports-and-batch-runs.md).

## Feature contract

```yaml
period_type: monthly
variants: [A, B, C, D]
```

- Call the selector **Variant**. Its first choice is **All variants**, followed by the keys in their configured order. Select **Reporting period** separately. **Run all 4 variants** queues one job per key for that period. Select B and use **Run variant B** for one job. An individual asset run uses one explicit variant so the operator can see which output is being refreshed.
- Reports without `variants` or with an empty list use the reporting-period selector and one run per period. Mixed report batches expand a variant report into its requested variants and add one entry for each period-only report.
- The configured value is exposed as `{{ run.variant }}` in supported report settings and workbook template context. For example, an Outlook subject can be `Sales close - {{ run.variant }}` and its fallback can be `'\\server\share\{{ run.variant }}\sales.xlsx'`. Use `$variant` as a bound value in Workbench report queries and `var('variant')` in dbt. Existing `reporting_period` dates continue to represent the selected calendar period.
- Every variant has its own DuckDB data, fetched workbooks, Outlook message outcomes and `.msg` archives, published attachments, report files, delivery destination, and run and asset statuses. Display the variant alongside the period in Run History and Batch Runs. Assets shows files for one explicit variant at a time.
- If October B fails, the batch continues with C and D. A batch with failures displays **Completed with failures** and **Retry failed** submits only the failed combinations. If B has an earlier published October workbook, Assets still shows that workbook with its publication time and shows the latest failed run separately. A first failure leaves B with no published workbook.
- Store immutable run identities with history and receipt data. Removing or reordering a variant changes future selection. Its past runs and downloads remain available by run ID.

## Global constraints

- Accept one optional list of stable keys per report. Keys are strings of 1–64 ASCII letters, digits, underscores, or hyphens, starting with a letter or digit. Reuse Windows segment validation and reject case-insensitive duplicates, reserved device names, and non-string values. Keep each authored key's spelling and reject case-only key replacements when saving a revised list.
- Use `variant: str | None` through the API, run journal, and receipts. Treat a missing or null `variant` in older persisted data as a period-only run. Keep period keys such as `2026-10` and expose the variant separately outside Dagster.
- Keep one active execution slot per workspace and reuse the sequential durable batch queue. Keep report revisions pinned when building a batch. Users can fix a report and retry failed entries using its current saved revision and the original period and variant keys.
- Resolve only the documented `run.variant` token in selected runtime fields. Continue using DuckDB parameter binding for Workbench queries. Variant selection comes from the configured list and is validated server-side before launch.

## Review focus

1. A failed B run or canceled submission neither invalidates A's reusable assets nor changes A's file links. Tasks 2 and 4.
2. A period-only report gains variants or later removes B. Old ownership markers, archived Outlook results, and run-scoped download links still resolve to their original location. Tasks 2 and 5.
3. An earlier batch request is repeated after the report's variant list changes, or interrupted work is resumed. Workbench uses the original expanded rows and avoids duplicate submissions. Task 4.
4. Two variants publish the same basename, including under a custom layout with `{stage}` before `{period}` and to the same configured network delivery folder. Workbench resolves separate destinations. Task 2.
5. An Outlook retry with only B selected cannot open an archive or use a confirmed miss from A. Filename and subject resolution receive B and the same selected reporting period. Tasks 2 and 3.

## Task 1 — Define variants and the Dagster partition

**Files**

- Add `src/report_workbench/variants.py` and `tests/test_report_variants.py`.
- Update `src/report_workbench/components/report.py`, `src/report_workbench/report_library.py`, `src/report_workbench/report_workspace.py`, `src/report_workbench/periods.py`, and `src/report_workbench/dagster_backend/{execution,graphql}.py`.

**Interfaces**

- `ReportComponent.variants: list[str] = []` stores ordered keys. Publish `variants` on report catalog entries from `ReportLibrary.list()` so batch review can expand the visible choices. The report draft and copy flow carry the same field.
- `validate_variants(values: list[str]) -> tuple[str, ...]` checks the configuration. `validate_run_variant(variants: Sequence[str], variant: str | None) -> None` requires an exact allowed key when variants exist and permits `None` for period-only runs. `partitions_for(period_type, variants)` returns the existing time definition or `MultiPartitionsDefinition({'period': time_partitions, 'variant': StaticPartitionsDefinition(variants)})`.
- `native_partition_tags(month: str, period_type: PeriodType, variants: Sequence[str], variant: str | None) -> dict[str, str]` uses the existing `ReportPeriod.parse(month).start.isoformat()` for the time dimension. Use the installed Dagster partition API to generate the composite key and its tags from `MultiPartitionKey({'period': start, 'variant': variant})`. Supply the tags through the native GraphQL launch and verify the exact tags in the engine harness.

- [ ] Add `test_variant_config_validates_windows_safe_keys` and `test_native_variant_partition_keeps_period_window`. Check `A` and `a`, path separators, `CON`, and numeric YAML values are rejected where appropriate. Check A and B use the same October bounds and distinct native partition keys. Cover one daily, monthly, quarterly, and annual case, and an older report with no `variants` key.
- [ ] Run `uv run python -m unittest tests.test_report_variants tests.test_report_periods -v` and verify the new tests fail at the missing config or partition behavior.
- [ ] Thread the shared partitions definition into every asset built by `ReportComponent`, including Outlook Mail and Outlook Attachment. Read the concrete key from Dagster's execution context and put the variant on `ReportWorkspace`. Carry it through `ExecutionService.reserve()` and `submit()` and through the launch tags. Store `variant` and the native partition identity in the launch journal before submission so recovery can confirm the same job.
- [ ] Ensure report save, catalog, and duplicate/copy operations preserve `variants`, and that validation gives a useful error before a launch can reserve a workspace slot. Reuse one snapshot per saved revision and output policy across A–D, since the snapshot contains the entire variant definition.
- [ ] Rerun the focused tests plus `tests.test_dagster_snapshots` and `tests.test_dagster_api`.

## Task 2 — Isolate working files, outputs, and history

**Files**

- Update `src/report_workbench/report_workspace.py`, `src/report_workbench/output_{layout,ownership,settings,artifacts}.py`, `src/report_workbench/report_delivery.py`, `src/report_workbench/outlook_publication.py`, `src/report_workbench/dagster_backend/{execution,history}.py`, `src/report_workbench/workspace.py`, and `src/report_workbench/api/{runs,schemas}.py`.
- Extend `tests/test_output_layout.py`, `tests/test_output_artifacts.py`, `tests/test_output_settings.py`, `tests/test_report_delivery.py`, `tests/test_run_projection.py`, and `tests/test_outlook_sources.py`.

**Interfaces**

- Add `variant: str | None` to `ReportWorkspace`. Put variant workspaces under `workspaces/<report>/<period>/variant=<key>/`. Keep the shared scope under `workspaces/shared/`. Callers deriving caches and files from `workspace.directory` inherit the same scope.
- `OutputPolicy.directory(..., *, variant: str | None = None, check_filesystem: bool = True)` inserts `variant=<key>` immediately before the `{stage}` segment in any layout. Example `output/monthly_sales/2026-10/variant=B/reports/`. Inserting before the stage keeps period-only and variant stages disjoint even when `{stage}` comes first. Carry the same logic through `file_path()`, `attachment_file_path()`, and legacy explicit storage paths. Preserve the established folder format for period-only paths.
- Keep four-part `.wb-owner` identities for period-only folders and add the variant to ownership identities for variant folders. Use `variant` in projection paths, asset reuse lookups, receipt selection, fallback and delivery protection, and logs. Record `variant` on both ordinary workbook receipts and Outlook Attachment receipts. Match `(report, location, period, variant, source asset)` when reusing a fetched input or attachment.
- `GET /api/outputs` accepts `variant` for current Asset listings. A `run_id` lookup uses the run's journal identity, including the original variant, so old links still work after configuration or output layout changes. Reject conflicting explicit report, location, period, or variant parameters with a clear error.

- [ ] Add tests that run the same workbook name through October A and October B and verify distinct DuckDB tables, published paths, attachment origins, and download receipts. Run a successful A, then a failing B and prove A remains reusable. Read an old receipt without a variant after enabling variants and after removing a key. Use both default and `{stage}/{report}/{period}` layouts.
- [ ] Add a delivery test that sends both variants to one configured root and asserts they get distinct paths. Run `uv run python -m unittest tests.test_output_layout tests.test_output_artifacts tests.test_output_settings tests.test_report_delivery tests.test_run_projection tests.test_outlook_sources -v` to reveal collisions and unscoped lookups.
- [ ] Implement the working and output paths. Compare configured identities at report save, and probe only the selected run's concrete paths at launch where possible. In receipt recovery, use the journal's pinned variant and policy and keep Outlook attachment publication recovery rules intact. Never fall back from an explicit variant to a period-only file. Surface failed status separately from the latest successfully published file.
- [ ] Add an automatic `variant=<key>` directory to delivery beneath the configured destination after resolving `{period}`. Pin both the resolved destination and its generated directory segments in the receipt. Extend the existing redirect and directory-creation checks to create only Workbench-generated period and variant descendants of the validated configured destination. Preserve delivery retry for older receipts and continue to reject overlap with managed outputs and source originals.
- [ ] Re-run the focused tests and add a native integration check with a variant-specific output layout. Confirm older history files and prior layouts remain browsable by their stored identity.

## Task 3 — Pass the selected value into reports and sources

**Files**

- Update `src/report_workbench/period_headers.py`, `src/report_workbench/report_sources.py`, `src/report_workbench/outlook_publication.py`, `src/report_workbench/components/{excel_table,excel_report,dbt_table}.py`, and `src/report_workbench/sql_queries.py`.
- Update runtime template callers for path preflight, output filename preview, and receipt reconciliation in `components/report.py`, `output_settings.py`, `output_artifacts.py`, and `report_delivery.py`.
- Extend `tests/test_period_headers.py`, `tests/test_report_sources.py`, `tests/test_outlook_sources.py`, `tests/test_excel_report.py`, and `tests/test_dbt_table.py`.

**Interfaces**

- Extend the existing runtime resolution helpers to accept `variant: str | None`. Preserve `{{ run.variant }}` through the Dagster resolution pass and expand it alongside reporting-period expressions at runtime. Supported fields are original and fallback paths, Outlook subjects and attachment filenames, Excel worksheet names, table names and column headers, and report output filenames. Dagster dependencies keep their configured source IDs. Validate final filenames and paths after expansion. A variant token with no selected variant fails with the name of the field.
- Workbook rendering receives `run.variant` when a variant is selected. Protect the `run` context name on variant reports and report any existing conflicting binding during configuration validation. Period-only reports can still use an unrelated authored binding named `run`.
- Add `$variant` to the allowed Workbench `SELECT` binding parameters on variant runs. Add `variant` to dbt CLI variables for both parse and run on variant runs. Keep the dbt parse cache scoped to the full variable set.

- [ ] Add tests for `Close {{ run.variant }} {{ reporting_period.calendar_end:YYYY-MM-DD }}` resolving to `Close B 2026-10-31`, a matching UNC fallback path, and a workbook cell displaying B. Use different test data across A and B to prove `$variant` and `var('variant')` select the corresponding rows. Assert that a missing variant or unsupported `run` expression fails before file publication.
- [ ] Run the focused template, Outlook, SQL binding, and dbt tests. Implement the shared resolution and binding paths, including the saved-filename lookup used during later extraction and receipt recovery. Avoid expanding report settings with arbitrary evaluation or replacing SQL text with variant values.
- [ ] Run the same tests again and add a full path from Outlook Mail to Outlook Attachment to Excel import using two variants in the same reporting period. Confirm Outlook search, filename selection, and fallback history all use the selected variant.

## Task 4 — Expand all variants and retry exact batch rows

**Files**

- Update `src/report_workbench/api/{schemas,runs}.py`, `src/report_workbench/workspace.py`, `src/report_workbench/batch_runs.py`, and `src/report_workbench/dagster_backend/execution.py`.
- Extend `tests/test_batch_runs.py`, `tests/test_execution_api.py`, and `tests/test_dagster_recovery.py`.

**Interfaces**

- `POST /api/runs` accepts one optional `variant` string. Variant reports require a concrete key for this endpoint. Send **All variants** through the existing `POST /api/run-batches` endpoint.
- A batch report entry accepts optional `variants`. Omit the field for all configured keys or for the single period-only entry. Use `["B"]` for a specific variant or `[null]` to retry exactly a period-only run. Reject an explicitly empty list, duplicate keys, unknown keys, and explicit keys on a period-only report. The shared `month` remains the selected reporting-period key.
- Persist the original batch selection with the request ID for idempotent replays, and persist an expanded row `{report_id, location, revision, variant, status, launch_id, error}` for each run. Match row updates on `(report_id, location, variant)` within the batch's period. Previously saved batches with no variant fields load as period-only rows.

- [ ] Add `test_mixed_batch_expands_variants_and_continues_after_failure`, `test_batch_replay_uses_frozen_variant_selection`, and `test_resume_and_retry_preserve_variant_identity`. Build one mixed batch with A, B, C, D and one period-only report, fail B, and verify the remaining runs finish once. Submit a retry containing only `["B"]` at the original period. Test app restart with a B launch journal and a waiting C row, and a request replay after the report's variant list changes.
- [ ] Run `uv run python -m unittest tests.test_batch_runs tests.test_execution_api tests.test_dagster_recovery -v` to confirm current row identity cannot distinguish several runs from one report in a batch.
- [ ] Expand and pin rows during batch creation without probing the mailbox or network source. Pass the key into `ExecutionService.launch()` for each row. Preserve the existing recovery and slot-locking flow. Treat revision changes and removed variant keys as failures on the affected rows with an actionable message. Keep batch journal `COMPLETE` for terminal batches and derive **Completed with failures** from failed child statuses.
- [ ] Run the focused suites again and confirm existing period-only requests and batch journals still load and advance.

## Task 5 — Add Workbench controls, history, and documentation

**Files**

- Update `frontend/src/{app.component.ts,app.component.html}`, `frontend/src/lib/{workbench.js,batch-runs.js,api.js}`, and `frontend/src/components/{reports-view,batch-run-view,assets-view,run-history,run-activity,report-output-settings,node-settings}.component.{ts,html}` where each surface reads or edits the run selection. Add a dedicated Variant settings component only if the existing report settings form cannot host the ordered key list cleanly.
- Extend `frontend/tests/app.test.mjs`. Document the configuration and run behavior in `docs/REPORTS.md`, `docs/UI.md`, `docs/INGESTION.md`, and `docs/DBT.md`.

- [ ] Add tests for editing and reopening a report's variant list, defaulting to **All variants**, selecting just B plus October, and viewing a period-only report. Assert the exact one-run and all-variant payloads, that an unsaved report is saved before an all-variant run, and that a rapid A-to-B selection ignores a late response for A.
- [ ] Add tests for a mixed batch review showing concrete child rows, **Completed with failures** when B fails, and **Retry failed** submitting B without adding A, C, or D. Assert history shows October B, older period-only history opens after enabling variants, and the last published B file remains available alongside the later B error.
- [ ] Run `npm test --prefix frontend` to confirm the new UI checks fail before implementation.
- [ ] Add ordered variant editing in report settings. Keep **All variants** as the default run selection when opening a variant report. With B selected show **Run variant B**. With all selected show **Run all 4 variants**, and display the queued batch in the existing batch view. In Assets and output previews, select a concrete browse variant, initially the first configured key if the run selector is set to All. Clearly label that selection. Keep the run scope and the currently displayed asset variant separate so browsing A cannot change a queued B run.
- [ ] Show the Variant value in child rows and run headers. Use `run_id` for historical results and a concrete variant for current files. Keep flow controls scoped so an individual asset action has an explicit variant. Update batch retry to carry child variant keys and the original period through the review screen.
- [ ] Run `npm test --prefix frontend`, `uv run python -m unittest discover -s tests -v`, and `uv run dg check defs` with `DAGSTER_HOME` set to the repository sandbox. Verify the built UI includes the new controls and run status. For workplace rollout, run a period-only report and an A/B/C/D report for the same period, force B to fail, confirm C and D complete, then retry B. Confirm source paths, Outlook search, workbook contents, and network delivery use the intended variant in that run.
