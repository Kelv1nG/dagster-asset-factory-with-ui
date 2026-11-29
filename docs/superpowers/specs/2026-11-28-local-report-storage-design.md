# Local report storage and shared source snapshots

The user approved a report-owned source snapshot and configurable report storage,
then requested a local demo that runs immediately without a network share.

## Approach

Add named report sources and one fetch asset per source. Table steps reference the
source name and read its saved copy. Keep direct source_path ingestion supported.
Use local resources/<report_id> for published files and retain local DuckDB/dbt
workspaces. A configurable storage_path can later point at another report folder.
Fetching separately avoids the current three copies of one source workbook.

## Contract

- ReportComponent accepts optional storage_path (a complete report folder, relative
  to the project root or absolute) and sources: {name: {path: original_workbook}}.
- By default, published artifacts use resources/<report_id>. REPORT_STORAGE_ROOT
  can override the resources root; explicit storage_path takes precedence. Resolve
  this default at execution time, consistent with REPORT_WORKSPACE_ROOT.
- Source paths remain relative to the report configuration folder or absolute.
- Each monthly source asset has key [report_id, sources, source_name]. It copies
  the original .xlsx atomically to sources/<YYYY-MM>/<source_name>.xlsx.
- excel_table accepts exactly one of source or source_path, independently of its
  exactly-one columns/table_name selector. Unknown source references fail at load.
- Referencing a source automatically adds its fetch asset as a dependency. All
  table selections share that snapshot and do not reopen or recopy the original.
- A full materialization refreshes sources first. Materializing only table/report
  assets reuses the existing copy. Demo storage retains the latest source per month;
  it does not introduce run-level archives or a refresh scheduler.
- Keep originals unchanged; reject original==snapshot; failed copies preserve the
  last complete snapshot. Missing snapshots fail clearly before extraction.
- Reject generated workbook paths overlapping any original source or template
  before publishing. Reject default report-folder and stage/month redirects,
  including redirects within the same storage root. Names are unique ignoring case.
- Published files use report-folder/{sources,inputs,processed,reports}/<YYYY-MM>.
  Direct source_path staging also moves to sources, away from extracted inputs.
- data.duckdb and dbt artifacts remain under workspaces/<report_id>/<YYYY-MM>.
  Preserve path confinement, report/month isolation, data inference, and report totals.
- The demo has six assets: one shared source fetch, three inputs, summary, report.
  No new dependencies or sibling library changes. Generated resources are ignored.
- Update docs and demonstrate a real local October materialization with visible
  source snapshot, three inputs, processed export, and final workbook.

## Verification

Test source dependencies, original/snapshot isolation, refresh versus reuse,
relative paths, custom/default local storage, report/month separation, missing
source/snapshot failures, copy failure preservation, selector validation, and full
six-asset materialization. Run all project checks and one read-only code review.
