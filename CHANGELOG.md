# Report Workbench changelog

Selected changes merged into `main`. Dates are merge or commit dates.
See the [upgrade guide](docs/WORKBENCH-MIGRATION.md) before opening older
reports and the [roadmap](docs/todo/README.md) for planned work.

## Unreleased

- [Report batches](docs/UI.md#execution-settings) can run variants of one
  report and period together after preparing shared assets once. The default
  limits are three runs and one live Outlook operation per workspace.
  Run history shows occupied slots, shared reuse or failure, and why each
  variant is waiting. Cancel a single variant, resume a paused batch with
  its original limits, or review failed and blocked variants for retry.
  Set **Maximum concurrent runs** to 1 for sequential execution.

- The Windows source launcher and Angular dev server support
  [local add-ons](docs/REPORTS.md#local-add-ons) through a Git-ignored
  `addons.local.json`. The launcher loads editable Python projects on each run.

- Workbench exports [asset check summaries](docs/REPORTS.md#offline-check-summary)
  to `monitoring/latest_asset_checks.json` for full report runs and keeps
  separate per-run history. A full run after removing all checks clears
  the generated latest file and preserves previous summaries.

- **Breaking change** - [SQL asset checks](docs/REPORTS.md#sql-asset-checks)
  derive comparison inputs from qualified table names in the query.
  [Remove `compare_with` from existing checks](docs/WORKBENCH-MIGRATION.md#sql-asset-checks).
  Preview and Run check verify these inputs without changing the transform's dependencies.
  A missing or stale comparison table outside an asset run's selection skips
  the affected warning check and lets the selected assets run.

- Excel cells and runtime settings share [report dates, calendar quarters
  and variants](docs/DATES.md). Copy expressions in Excel Report settings,
  keep native dates for formulas or format dates as text.

- **Breaking change** — Replace combined `api_table` imports with an API Source
  and independent JSON Tables. [Update existing reports](docs/WORKBENCH-MIGRATION.md#combined-api-imports)
  before opening them. Sources now stores the complete JSON response.

- The [workflow canvas](docs/UI.md#workflow-canvas), Add node menu and output
  preview now distinguish Sources, Extraction, Processing and Reports. Saved
  reports and output paths need no changes.

- Excel templates can reference connected assets as `data.<asset_name>`.
  Copy expressions from **Available tables**. The rename dialog lists
  affected reports. Legacy destinations still work unless a physical
  `data` table uses a different name from its asset. See the
  [migration steps](docs/WORKBENCH-MIGRATION.md#workbook-asset-names).

- [Individual values](docs/INGESTION.md#fetching-individual-values) imports
  combine worksheet lookups into one row. Each column uses the anchor
  text or an optional alias. Set offsets, range, occurrence and type per value.
- [Repeated Excel tables](docs/INGESTION.md#choosing-between-repeated-tables)
  can be selected by worksheet range or matching occurrence. Existing
  imports still require a unique match by default.
- [SQL asset checks](docs/REPORTS.md#sql-asset-checks) support scalar and
  table comparisons, check-only runs, discrepancy previews and optional
  blocking of downstream steps and partial workbook publication.

## 2026-12-24

- **Provider filenames (PR #16).** Source providers can return the final
  filename. Workbench checks ownership, type and contents before replacing
  a file. Refresh [older local source records](docs/WORKBENCH-MIGRATION.md#provider-filenames)
  once before rerunning consumers.
- **API imports (PRs #14–15).** Import selected JSON records into DuckDB
  with an Excel preview. Nested values remain JSON. Public APIs work without
  credentials. The optional [private authenticator](docs/PACKAGING.md#api-imports)
  now lives at the checkout root or beside the cached launcher.

## 2026-12-23

- **Email tables (PR #13).** Preview stored HTML and import tables with
  multi-row headers from captured Outlook messages or manual MSG files.

## 2026-12-22

### Phase 2.1 — Configuration versioning

**Breaking change (PR #12).** Reports require a quoted
`attributes.schema_version: "0.1"`. The library checks local and shared
definitions independently before editing, copying or execution. Incompatible
reports remain inspectable with prior runs and outputs available. Opening
the library leaves definitions unchanged. See the [five compatibility states](docs/UI.md#configuration-compatibility-demo)
and [manual updates](docs/REPORTS.md#configuration-versions).

### Phase 2 — Partial publication and freshness

**PR #11.** Workbench tracks attempts separately from validated results and
checks input versions, configuration, location, period and variant before
reuse. Empty successful tables remain eligible. A failed producer cannot
silently supply its previous table. Eligible branches can still render
a separate `.partial.xlsx` workbook. The previous complete workbook stays
intact. Delivery defaults to complete workbooks only. See
[publication and freshness](docs/REPORTS.md#publication-and-freshness).

### Phase 1 — Connected tables

**Breaking change (PR #10).** Excel templates read directly connected
tables. Move legacy SQL bindings into transforms. Single-row outputs
must contain exactly one row. Follow the [binding migration](docs/WORKBENCH-MIGRATION.md#excel-bindings)
and run the complete report to establish fresh input versions.

Other changes included optional consecutive Excel headers, clearer header
diagnostics and dynamic Outlook attachment filenames.

## Earlier changes

- **Outlook and historical runs (PRs #7–9).** Workbench tracks file
  ownership and checksums, distinguishes a failed refresh from an earlier
  publication, captures mail metadata and HTML, and supports manual MSG
  overrides. Attachment fallback requires a completed search with no match.
- **Typed nodes.** Workbench validates the types consumed and produced
  by connected steps. [Migrate older add-on registrations](docs/REPORTS.md#migrate-saved-reports)
  before rebuilding their outputs.
- **Report authoring.** Added the Angular workbench, shared definitions,
  variants, batch runs, named sources, date-aware workbook paths and headers,
  configurable Excel extraction, SQL destinations and workbook delivery.
- **dbt performance.** Eligible steps share a preflight manifest within
  a run. See the [Windows benchmark](docs/DBT.md#preflight-reuse-and-benchmark).
- **Windows packaging.** The Python package changed from `my_project` to
  `report_workbench`. Upgrade the [component and launcher](docs/WORKBENCH-MIGRATION.md#package-name)
  together.
