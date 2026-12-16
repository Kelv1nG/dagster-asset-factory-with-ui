# Report configuration contract

Each report folder contains one `defs.yaml` using `ReportComponent`. The report
owns its stable identity; its steps contain processing settings and local
dependencies. The same shape lets a future UI supply report identity once.
The `my_project` type path is kept for compatibility with existing report files
and older releases. New application code imports `report_workbench`.

```yaml
type: my_project.components.report.ReportComponent
attributes:
  report_id: monthly_sales
  period_type: monthly
  storage_path: null
  sources:
    sales_pack:
      path: source.xlsx
  steps:
    raw:
      type: excel_table
      source: sales_pack
      sheet: Sales
      columns: [transaction_id, transaction_date, region, product, quantity, unit_price, status]
      target_table: inputs.sales
      column_types:
        unit_price: DECIMAL(18,2)

    summary:
      type: dbt_table
      depends_on: [raw]
      dbt_model: summary

    report:
      type: excel_report
      depends_on: [summary, products, targets]
      template_path: template.xlsx
      output_filename: monthly_sales.xlsx
      table_bindings:
        regional_sales: SELECT region, sales_amount FROM processed.regional_sales ORDER BY region
        product_catalog: SELECT sku, product_name, list_price FROM inputs.products ORDER BY product_name
        regional_targets: |
          SELECT targets.sales_region AS region, targets.owner,
                 targets.monthly_target AS target_amount,
                 COALESCE(sales.sales_amount, 0) AS actual_sales,
                 COALESCE(sales.sales_amount, 0) - targets.monthly_target AS variance
          FROM inputs.targets AS targets
          LEFT JOIN processed.regional_sales AS sales ON sales.region = targets.sales_region
          ORDER BY targets.sales_region
      scalar_bindings:
        total_sales: SELECT COALESCE(SUM(sales_amount), 0) FROM processed.regional_sales
    products:
      type: excel_table
      source: sales_pack
      sheet: Sales
      columns: [sku, product_name, list_price]
      target_table: inputs.products
      column_types:
        list_price: DECIMAL(18,2)
    targets:
      type: excel_table
      source: sales_pack
      sheet: Sales
      columns: [sales_region, monthly_target, owner]
      target_table: inputs.targets
      column_types:
        monthly_target: DECIMAL(18,2)
```

## Reporting periods

Set `period_type` on the report. Every step in the report uses the same calendar
period. Choose a period when launching a run.

| `period_type` | Period key | Example window |
| --- | --- | --- |
| `daily` | `2027-01-02` | Jan 2 through the start of Jan 3 |
| `monthly` | `2027-01` | Jan 1 through the start of Feb 1 |
| `quarterly` | `2027-Q1` | Jan 1 through the start of Apr 1 |
| `annual` | `2027` | Jan 1 through the start of the following year |

SQL receives an inclusive `partition_start` and an exclusive `partition_end`.
`calendar_end` uses the last day of the selected period. `business_end` uses the
last business day on or before that date. Nonzero month offsets are relative
to the period's closing month.
Each period gets a separate DuckDB database and output folder. Reruns within
the same period can use the tables already materialized for that period.

## Variants

Give a report an optional, ordered list of variant keys.

```yaml
period_type: monthly
variants: [A, B, C, D]
```

Choose **All variants** to queue one run per key for the selected period,
or choose one key to run that combination. A report with an empty or omitted
list runs once per period. If one variant fails, the batch continues with the
remaining variants. **Retry failed** queues only the failed combinations
using the latest saved report.

Every report, period, and variant combination has its own DuckDB file at
`workspaces/<report_id>/<period>/variant=<key>/data.duckdb`. The combination's
steps and reruns share that database. Generated files include a
`variant=<key>` directory immediately before the stage folder, and Excel
delivery puts it under the configured destination after resolving `{period}`.
Run history retains the original key and file paths when the list changes.

Use `{{ run.variant }}` in workbook source paths, Excel sheet or table
selectors and headers, Outlook subjects and attachment filenames or fallback
paths, generated report filenames, and workbook template cells. Report-node
SQL bindings use `$variant`, and dbt models use `var('variant')`. The variant
value is available when the report runs with a configured key. Keys can use
up to 64 ASCII letters, digits, hyphens, and underscores. Start each key with
a letter or digit, avoid Windows device names, and use each key only once
regardless of case.

## Identity and execution context

`report_id` is an identifier for asset keys, asset grouping, and workspace paths.
Step keys (`raw`, `summary`, and `report` here) provide the asset names. The
resulting asset keys remain `monthly_sales/raw`, `monthly_sales/summary`, and
`monthly_sales/report`. All steps use the report's partition definition and
the same DuckDB database for the chosen period and variant. A period-only
report uses `workspaces/<report_id>/<period>/data.duckdb`. Named sources add fetch
assets such as `monthly_sales/sources/sales_pack` in the same group and partitions.

Report and step identifiers must match `[A-Za-z_][A-Za-z0-9_]*`. A report can
omit processing steps when it has a source add-on or an Outlook source.
Repeated step or source names in `defs.yaml` fail with the duplicate name
and source location rather than silently overwriting a step. Moving or renaming
the report folder leaves its identity
unchanged. To register a copied report alongside the original, change its
`report_id`; its local dependency references can remain unchanged. Registering
two reports with the same ID and overlapping step names creates duplicate assets.

Original source, template, and dbt project paths resolve relative to the folder
containing `defs.yaml`; absolute paths also work. `REPORT_WORKSPACE_ROOT` controls
the local working database and dbt files independently of published report storage.

## Sources and published storage

For Python utilities that derive a source's business date from a report date,
see [Report dates and business days](DATES.md). The calendar defaults to weekdays
and accepts supplied holidays. Original workbook paths may use the same restricted
reporting-period date expressions as Excel column headers. For example,
`\\server\share\{{ reporting_period.calendar_end:MMDD }}\sales.xlsx` selects a
month-specific folder, and `sales_{{ reporting_period.business_end:MMDDYYYY }}.xlsx`
selects a month-specific filename. Both named `sources.<name>.path` and direct
`source_path` resolve using the selected reporting period. The grammar is documented in
[Excel ingestion](INGESTION.md); bare `{{ reporting_period:MMDD }}` is invalid.

For a workbook on disk, `sources` maps a source name to its original workbook `path`. An `excel_table` step
uses `source: <name>` to read its fetched copy; its source asset dependency is added
automatically. The original is copied atomically before extraction, and the three
demo tables share one `sales_pack.xlsx` snapshot. Unknown source references and
invalid identifiers fail at load time.

In **Import workbook data**, use **Column headers** for named columns that can
move independently, **Exact column layout** for consecutive columns with named
headers or blank header cells, or **Excel Table** for a table named in the workbook.
See [Excel ingestion](INGESTION.md#exact-column-layout) for the layout rules.

`storage_path` is an optional complete report folder. Relative values resolve from
the project root; absolute paths also work. Null/omitted uses local
`resources/<report_id>`, or `<REPORT_STORAGE_ROOT>/<report_id>` if that environment
variable is set. An explicit storage_path takes precedence. Default environment
paths are resolved at execution time. Copying a report with storage_path null only
requires changing its report_id to select a separate destination automatically.
When copying a report with an explicit storage_path, choose a distinct destination
for the copy as well.

The report storage folder contains `sources/<YYYY-MM>`, `inputs/<YYYY-MM>`,
`processed/<YYYY-MM>`, and `reports/<YYYY-MM>`. The source folder holds unchanged
workbook copies; inputs holds extracted inspection workbooks; processed holds dbt
inspection exports; reports holds finished workbooks. Database/dbt runtime files
remain in the local workspace. Path validation keeps published files inside the
configured report folder.
Generated stage and period directories cannot be redirected through symbolic links.
Before publishing, each report asset checks that generated workbook destinations
are distinct and do not overlap original sources or authored templates. Source
and step names must also be unique ignoring case so configurations remain safe to
copy between Linux and Windows.

A full materialization includes source fetch assets and refreshes their snapshots.
Selecting only table/report assets reuses the saved source, even if the original
is unavailable. A missing snapshot fails with a request to fetch the source first.
The demo retains the latest complete source per month, with no per-run archive.
Failed copying preserves the last complete snapshot. Source and destination must
be different paths, and the original workbook is never changed by fetching.

Existing direct `source_path` ingestion remains available, with a per-step source
copy stored separately from extracted inputs. Exactly one of source/source_path
must be configured; its generated snapshot name must not collide with a named source.

The template's built-in `report_name` receives the report ID, preserving the
existing template API. The built-in `partition` and SQL `$partition_start` /
`$partition_end` parameters retain their existing meanings.

### Source add-ons

Set `WORKBENCH_ADDONS_CONFIG` to the absolute path of a trusted version 1
[manifest](../examples/source_addons/addons.json). Each source declares
`kind: "source"`, a unique `id`, its Add node `label`, a `module:function` backend,
and an `output_format` such as `json` or `xlsx` (lowercase letters and digits,
without a dot). The optional `settings` list uses the existing text, checkbox
and select fields. Entries without `kind` remain processing add-ons.

The [example report](../examples/source_addons/source_demo/defs.yaml) saves
each provider ID, format and settings under `sources.<name>.addon`. Workbench
checks the saved format against the manifest. Keep secrets outside the report.
Reports retain their settings when a provider is missing. A run that needs
that provider identifies it by ID.

Keep the provider and its dependencies in a separate Python package available
to Workbench and its workers. The synchronous function receives four keyword
arguments and writes one completed file to `staging_path` (a `pathlib.Path`).
`settings` contains validated values and defaults. `period` supplies the key,
period type, start date, exclusive end date and last day. `variant` is the
selected key or `None`. Close the file before returning and raise an exception
on failure. Workbench checks for a nonempty regular file, then atomically
publishes it under the report's source output policy as `<name>.<format>`.
The provider is responsible for the file contents.

From the repository root with the project environment set up, use PowerShell
to try both packages in a separate workspace. The copy runs only on first use.

```powershell
$examples = (Resolve-Path .\examples\source_addons).Path
$env:WORKBENCH_ADDONS_CONFIG = "$examples\addons.json"
$reports = ".\.cache\source-demo\reports"
New-Item -ItemType Directory -Force -Path $reports | Out-Null
if (!(Test-Path "$reports\source_demo")) {
    Copy-Item "$examples\source_demo" $reports -Recurse
}
uv run --no-sync --with "$examples\json_source" --with "$examples\workbook_source" python -m report_workbench.ui --workspace .\.cache\source-demo
```

Open **source_demo** and select **feed** → **Run this asset** to download
`feed.json` from **Assets**. Run the report to publish `metrics.xlsx` and
import the **Sales** sheet into `inputs.sales`. **Import workbook data** accepts
`xlsx` sources. The JSON file needs no consumer. Both providers are available
under **Add node** as **Period JSON** and **Period workbook**.

### Outlook Mail and Outlook Attachment sources

Use one `outlook` source to select and save a message. Create one `attachment`
source per file, each referencing that mail source. Each Outlook Attachment can have its
own UNC fallback for a completed mailbox search with no matches. `on_multiple`
defaults to `error`. Set it to `most_recent` to select the unique latest received message.

```yaml
sources:
  close_mail:
    outlook:
      mailbox: reports@example.com
      folder: Inbox
      subject: 'Sales close {{ reporting_period.calendar_end:YYYY-MM-DD }}'
      on_multiple: most_recent
  sales:
    attachment:
      mail: close_mail
      filename: sales.xlsx
      output_filename: sales.xlsx
      fallback_path: '\\server\share\sales.xlsx'
  briefing:
    attachment:
      mail: close_mail
      filename: briefing.pdf
      output_filename: briefing.pdf
steps:
  raw_sales:
    type: excel_table
    source: sales
    sheet: Sales
    columns: [region, sales]
    target_table: inputs.sales
```

The default Windows adapter uses the signed-in Classic Outlook profile. A workplace
can set `WORKBENCH_OUTLOOK_ADAPTER=module:factory` for a different Outlook adapter
that implements search, native `.msg` export, and extraction from that archive. Provide the
adapter in the Workbench runtime. The mailbox and folder must be readable by that
profile, and the Workbench process must have access to the configured UNC paths.
[Outlook saved message API](https://learn.microsoft.com/en-us/office/vba/api/outlook.namespace.openshareditem)

Outlook Attachment outputs support `.xlsx`, `.pdf`, `.ppt`, and `.pptx`. A compatible
add-on declares `depends_on: ["source:briefing"]` and reads its input through
`workspace.fetched_attachment_path("briefing")`. Use `steps: {}` to save and run
just the mail and attachment nodes.

## Workbench storage and delivery

Set `attributes.output_storage.root` to override the app output folder, or
`attributes.output_storage.layout` to override the folder layout. Each omitted
field inherits its app setting. The layout still includes `{report}`,
`{period}`, and `{stage}`. The effective storage policy is pinned when a run
starts.

Excel Report filenames can use the same reporting period expressions as
workbook paths. For example:

```yaml
output_filename: 'Sales_{{ reporting_period.business_end:YYYY-MM-DD }}.xlsx'
```

This produces `Sales_2026-10-30.xlsx` for the October 2026 run. Use
`calendar_end` for the last calendar day, or
`{{ (reporting_period - 1M).business_end:YYYY-MM-DD }}` for the previous
month. Use filename-safe separators such as hyphens and underscores.

Set `delivery_folder` on an `excel_report` step to copy its completed workbook
using the step's `output_filename`. For example:

```yaml
delivery_folder: '\\server\Finance\Sales\{period}'
```

The final `{period}` folder is optional and resolves to the selected reporting
month, including on backfills. The processor needs write access to the parent
folder. The generated workbook and delivery outcome appear separately in the
run. A rerun can replace its own previously delivered workbook for the same
period when the destination file still matches the previous copy.

## Step types and dependencies

- `excel_table` selects a table by its `columns` headers or native `table_name`,
  applies optional column type overrides, and publishes an inspection export.
  Header-discovered blocks end after two blank rows across the selected columns
  by default; set `blank_rows` to a positive integer to change the count. Set
  `stop_before` to exclude a marker row or `stop_at` to include
  it. Either option requires `marker_header` to name one of the selected columns.
  Native Excel Tables keep their authored bounds. See [ingestion](INGESTION.md).
- `dbt_table`: one selected dbt model and its inspection export. Set
  `target_table: schema.table` to choose its output relation. New editor nodes
  start with `processed.<asset_name>`; existing steps without the setting keep
  their dbt-defined relation. `project_dir` defaults to `dbt`. See
  [dbt integration](DBT.md).
- `excel_report` binds read-only SELECT queries to an authored workbook.

This header selection ends before the row containing `END` in the `transaction_id`
column. The reader searches that column below the header to the worksheet's apparent
bottom using normalized whole-cell text matching. A repeated marker rejects that
header projection, and another projection with exactly one marker can still match.

```yaml
      columns: [transaction_id, region]
      stop_before: END
      marker_header: transaction_id
```

`depends_on` is a list of local step names and defaults to `[]`. Multiple
dependencies support branches and joins, for example `depends_on: [raw, rates]`.
Step declaration order does not control execution; forward references work.
Dependencies may refer only to steps in the containing report. Unknown names,
report-prefixed names, self-dependencies, and cycles fail while loading definitions,
before workbooks are read or dbt runs. Unknown step types, missing required
processing settings, and extra configuration fields also fail validation.

Step settings retain Dagster's template resolution, including `env()` values and
expressions returning complete lists or dictionaries. The step `type` is a required
literal tag; choose one of the three supported types when authoring the YAML.

Dependencies control execution order. SQL and query bindings still explicitly
name the database tables they read; dependencies do not infer those table names.

## Excel report bindings

An `excel_report` step maps binding names to read-only SELECT queries. Supply
`table_bindings` and `scalar_bindings` as empty maps when unused.
`row_bindings` is optional.

| Binding | YAML field | Query result in the template |
| --- | --- | --- |
| Table | `table_bindings` | A list of rows for iteration. |
| Row | `row_bindings` | Exactly one row with one or more uniquely named columns. Use `{{ name.column }}` to render a field. |
| Scalar | `scalar_bindings` | Exactly one row and one column. Use `{{ name }}` to render the value. |

Binding names must match `[A-Za-z_][A-Za-z0-9_]*` and be unique across all three
maps. The built-in names `report_name` and `partition` are reserved. Variant
reports also reserve `run` for `{{ run.variant }}`. Use SQL
aliases to give Row columns simple identifiers for dot access, or use key access
such as `{{ name["Sales Target"] }}`. Template expressions forbid column names
that start with an underscore in both dot and bracket access. Alias those
columns in SQL to names such as `sales_target`. A Row query that returns zero
or multiple rows fails with an error naming the binding. A query or template
failure leaves the previous published workbook intact.

Set `depends_on` to include the SQL transform that produces the relation used
by the query. The bundled [single-row report example](../src/report_workbench/examples/single_row_report/README.md)
declares `depends_on: [selected_region]` and uses this binding to render fields
such as `{{ selected_region.actual_sales }}`.

```yaml
row_bindings:
  selected_region: SELECT * FROM processed.selected_region
```

## Migrating standalone component configuration

Replace the old multi-document YAML with one report component. Move the shared
`report_name` value to `attributes.report_id`, use each former `asset_name` as a
key under `attributes.steps`, and replace the fully qualified component type with
the short step `type`. Change `upstream_asset_keys: [monthly_sales/raw]` to
`depends_on: [raw]`, then remove all per-step identity fields. Keep processing
settings such as workbook paths, queries, table names, and dbt model names.

Standalone `ExcelTableComponent`, `DbtTableComponent`, and `ExcelReportComponent`
YAML declarations are replaced by this format. Python processing models are now
`ExcelTableStep`, `DbtTableStep`, and `ExcelReportStep`; direct calls use
`step.run(workspace, asset_name, base_path=report_folder)`. Normal Dagster execution
receives this context from `ReportComponent` automatically.
