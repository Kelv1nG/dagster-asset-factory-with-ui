# Minimal report bundle design

Revised 2026-11-27 to follow the user's clarified scope. This supersedes the earlier
shared-project / multi-model design in this conversation.

## Approved authoring contract

Keep one self-contained report folder at `src/my_project/defs/monthly_sales/`:
`defs.yaml`, `source.xlsx`, `template.xlsx`, a template builder and short README,
and `dbt/` containing only project/profile configuration and `models/summary.sql`.
There is no schema.yml, dbt source declaration, extra staging/totals model, or dbt
data-test directory. The Python integration tests remain developer checks.

Keep three assets: raw → summary → report. Ingestion retains Polars inference and
its optional price override. The transformation YAML names the dbt model instead
of containing business SQL. Rendering retains the existing small SELECT bindings.
Resolve source/template/dbt paths relative to the folder containing defs.yaml;
absolute external source paths remain supported. Runtime files stay in the existing
per-report/month workspace, outside the reusable definition folder.

## Implementation

Replace SqlTableComponent with DbtTableComponent. It invokes the real dbt CLI via
Dagster's DbtCliResource and supplies the absolute DuckDB file path plus half-open
partition date boundaries through --vars. The local profile targets the processed
schema; project config maps summary to regional_sales. The single SELECT reads
inputs.sales directly, filters the selected month/completed status, and aggregates
by region. dbt handles the table materialization.

After dbt exits successfully, resolve the selected model's schema/alias from its
manifest and export the result as processed/summary.xlsx. Scope manifests/logs to a
unique invocation directory within the partition workspace. On failed dbt execution,
do not publish an inspection export or run the renderer. Model replacement is dbt's
transaction boundary; final workbook publication remains atomic.

## Approaches

Chosen: a minimal dbt project inside each report bundle. A shared top-level project
scatters report definition files and conflicts with the user's request. Generating
a project/UI is deferred; the example keeps its small required scaffolding visible.

## Verification

Use the installed pinned dbt packages. Verify real monthly dbt runs (October 1400,
November 200), reruns, SQL failure preserving the previous result/export, complete
three-asset execution, and copying the report folder to another location while
using that copy's source, SQL, and template. Reopen final workbooks. Run definition
validation, the full project suite, Ruff, and ty. Review the final change independently.

No source/template bytes change when moving the authored workbooks. Sibling libraries
remain unchanged. Git metadata is unavailable, so preserve work and the ledger in place.
