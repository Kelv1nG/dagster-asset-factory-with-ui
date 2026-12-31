# Report configuration contract

Each report folder contains one `defs.yaml` using `ReportComponent`. The report
owns its stable identity; its steps contain processing settings and local
dependencies. The same shape lets a future UI supply report identity once.
Use the Workbench component path below for new and existing reports.
See the [upgrade guide](WORKBENCH-MIGRATION.md) for older definitions.

```yaml
# One report identity, named steps, and one DuckDB database per month.
type: report_workbench.components.report.ReportComponent
attributes:
  schema_version: "0.1"
  report_id: monthly_sales
  period_type: monthly
  # Local default: resources/<report_id>. Set a complete report folder to override.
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
      # Optional overrides: Polars infers every other column across the complete table.
      # Omit column_types entirely to infer all columns, including unit_price.
      column_types:
        unit_price: DECIMAL(18,2)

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

    summary:
      type: dbt_table
      depends_on: [raw]
      dbt_model: summary
      target_table: processed.regional_sales

    product_catalog:
      type: dbt_table
      depends_on: [products]
      dbt_model: product_catalog
      target_table: processed.product_catalog

    regional_targets:
      type: dbt_table
      depends_on: [targets, summary]
      dbt_model: regional_targets
      target_table: processed.regional_targets

    totals:
      type: dbt_table
      depends_on: [summary]
      dbt_model: totals
      target_table: processed.totals
      expected_output: single_row

    report:
      type: excel_report
      depends_on: [summary, product_catalog, regional_targets, totals]
      template_path: template.xlsx
      output_filename: monthly_sales.xlsx
```

## Configuration versions

Workbench supports the experimental report schema **0.1**. The quoted string
`attributes.schema_version` covers the entire report, including built-in nodes.
A YAML number such as `0.1` loses version information. For example, `"0.10"` is
newer than `"0.1"`. Workbench compares the two components numerically.
The application build and the Dagster snapshot format are versioned separately.

Workbench checks each local or shared report independently. **Ready** means
its version and basic settings passed the compatibility check. Execution still
requires a valid graph, installed dependencies and accessible inputs. A blocked
definition cannot be saved, copied through the editor, run or included in a new
batch. Partial publication only applies after a compatible report starts.
Viewing a report leaves the definition unchanged.

### Updating a report manually

1. Back up the entire report folder and any external SQL or templates.
   Coordinate changes with other users of a shared folder. For a newer schema,
   use a Workbench release that supports it. Never lower the version to bypass
   the check.
2. For older or unversioned reports, compare the file with the current example
   above. Check the [component path](WORKBENCH-MIGRATION.md#package-name) and
   [replace legacy SQL binding maps](WORKBENCH-MIGRATION.md#excel-bindings), including
   empty maps. Review template expressions and publication settings.
3. Once the report conforms, set `schema_version: "0.1"` under `attributes`.
   Save the YAML externally and choose **Reports → Refresh reports**. Run a
   known period in an isolated workspace and check the resulting workbook
   before using it with live delivery settings.

Breaking changes during development may require further manual edits.
[Schema v1.0](todo/stable-configuration-baseline.md) is planned after Phase 4.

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
list runs once per period. With the default [execution settings](UI.md#execution-settings),
the first three eligible variants start in order. As each finishes, the next
waiting variant can start. If one fails, the remaining variants continue.
**Retry failed** opens a review of failed and blocked combinations using
the latest saved report. After a restart, **Resume batch** continues the
original batch and leaves completed variants untouched.

Every report, period, and variant combination has its own DuckDB file at
`workspaces/<report_id>/<period>/<key>/data.duckdb`. The combination's
steps and reruns share that database. Generated files include a
`<key>` directory immediately before the stage folder, and Excel
delivery puts it under the configured destination after resolving `{period}`.
Run history retains the original key and file paths when the list changes.

Use `{{ run.variant }}` in workbook source paths, Excel sheet or table
selectors and headers, Outlook subjects and attachment filenames or fallback
paths, generated report filenames, and workbook template cells. In dbt models,
use `var('variant')`. The variant value is available when the report runs with a configured key. Keys can use
up to 64 ASCII letters, digits, hyphens, and underscores. Start each key with
a letter or digit, avoid Windows device names, and use each key only once
regardless of case.

### Share work across variants

When a report has at least two variants, select a source or transformation
and check **Share across variants**. Confirm the upstream changes shown in
the editor. Clearing sharing on an input also requires confirmation before
the editor clears it on dependent shared steps. The **Shared** badge stays
visible when you switch accounts. Final Excel reports always run per variant.

```yaml
variants: [A, B]
sources:
  sales_pack:
    scope: shared
    path: sales.xlsx
steps:
  sales:
    scope: shared
    type: excel_table
    source: sales_pack
    sheet: Sales
    columns: [account, amount]
    target_table: inputs.sales
  filtered:
    type: dbt_table
    depends_on: [sales]
    dbt_model: filtered
    target_table: processed.filtered
```

The filtered model can query `inputs.sales` by its usual name. Workbench
attaches the period's `_shared/data.duckdb` read-only during consumption.
Shared sources and transforms receive no account value. Use
`var('variant')` only in per-account models. A shared check can compare
shared tables. Put checks that need account data on a per-account table.

**Run report** reuses verified shared outputs and rebuilds missing, failed
or stale producers. Check **Refresh shared assets** to reread external data
even if settings have not changed. Remote corrections cannot be detected
from a local snapshot alone. The Reports batch review offers this choice
for each eligible report and a toggle for all of them.

Before any account starts, the batch verifies shared assets for the report
and period. It skips the shared run if everything is reusable. Otherwise it
prepares the affected assets once. Every account uses the same verified
versions. If preparation fails or the versions change, review the shared
error in batch history, correct the cause and use **Retry failed** to
review the affected accounts together.

**Run this asset** and **Run selected** execute exactly the chosen nodes.
Shared-only selections need no account. To evaluate a rule against existing
data, use [Run check](#sql-asset-checks). To look for newer mail without
rebuilding every shared input, use [Refresh from Outlook](UI.md#run-and-refresh).

**Folder change.** Workbench uses bare account keys and the reserved
`_shared` directory. Existing `variant=A` files are left in place.
Run the report to populate the new paths and update external links manually.
If a definition fails validation, open **Inspect** in Reports for the
setting to correct, then refresh Reports. No migration runs automatically.

## Identity and execution context

`report_id` is an identifier for asset keys, asset grouping, and workspace paths.
Step keys provide asset names. For example, `raw` becomes `monthly_sales/raw`
and `summary` becomes `monthly_sales/summary`. Steps use the report's partition
definition. Within a period, shared tables live in `_shared/data.duckdb` and
per-variant tables live in `<key>/data.duckdb`. A period-only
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
move independently. Select **Require consecutive columns** to prevent gaps while
allowing the headers to change order. Use **Exact column layout** for a fixed
sequence including any blank headers, or **Excel Table** for a named workbook table.
Use [Individual values](INGESTION.md#fetching-individual-values) to read
one or more cells relative to text labels on a sheet into a single row.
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
existing template API. The built-in `partition` holds the selected period key.
SQL models can use `var('partition_start')` and `var('partition_end')`.

### API Source and JSON Table

An API source makes one complete HTTPS GET request per execution. It validates
the response before replacing the JSON snapshot for that report, period and
variant. Each JSON Table reads one saved source, including a compatible
JSON source add-on, and publishes its own DuckDB table and inspection workbook.

Use [run expressions](DATES.md) in API Source parameter values. For example,
`{"account":"{{ run.variant }}","endDate":"{{ run.period.calendar_end }}"}`
sends the selected variant and `2026-09-30` for a `2026-Q3` report.
The source resolves these values once when fetching the snapshot.

```yaml
sources:
  feed:
    api:
      url: https://sales.example.com/v1/orders
      params:
        from: "{{ reporting_period.calendar_start:YYYY-MM-DD }}"
steps:
  orders:
    type: json_table
    depends_on: ["source:feed"]
    target_table: inputs.orders
    records_path: data.orders
  order_lines:
    type: json_table
    depends_on: ["source:feed"]
    target_table: inputs.order_lines
    records_path: data.orders
    expand: [lines]
    keep_empty: true
    row_limit: 100000
    fields:
      id: VARCHAR
      customer_name: {path: [customer, name]}
      sku: {path: [lines, sku], type: VARCHAR}
      units: {path: [lines, quantity], type: INTEGER}
```

Run both tables with the source to make one request. Run a table alone to
reuse a verified snapshot. Changing a table's columns leaves its siblings
alone. After a request change or a failed refresh, run the source successfully
before reusing it. A failed request preserves the previous file.

The entire response is saved as `<source name>.json` in Sources. Review access
and retention for that folder even when extracting just one column.
Put non-secret string values in `params`. Period and variant expressions are supported.
Never put credentials in URLs or settings. See [private setup](PACKAGING.md#api-imports).
Without a local `api_authenticator.py`, the node makes an anonymous request.
When present, the file supplies authentication for every configured HTTPS
URL. An invalid authenticator stops the import. Review URLs in shared
reports before running them. Redirects are disabled.

A root array of objects or one list at `data`, `items`, `value`, `results` or
`data.items` works automatically. Set `records_path` to dot-separated keys
for other wrappers or multiple lists, or `$` for a single root object.
By default, objects and arrays inside rows remain JSON, one cell per value in Excel.
Missing or null values become NULL. Automatic columns follow first appearance.
Use ordered `fields` to select columns with [explicit types](INGESTION.md)
or JSON. An output name maps to a type for a same-named field or a list
of exact keys under `path` with an optional `type`. Paths start at the selected
record and preserve keys containing literal dots. Nested paths flatten objects
without adding rows. Missing leaves become NULL. Empty results require fields.
A same-named field absent from every nonempty record fails.

Set `expand` to one array path and specify fields to keep. Paths starting with
that prefix read from each element. Use the array path itself for scalar
elements. All other selected fields repeat for each child. Order and duplicates
are preserved. Empty, null and missing arrays keep one row with null child
fields unless `keep_empty: false`. Use separate tables for independent arrays.
Expansion allows at most 100,000 rows and 32 MiB of repeated parent values,
estimated from compact UTF-8 JSON. Lower the row ceiling with `row_limit`.
Preview and execution apply the same limits.

When JSON exceeds Excel's 32,767-character limit,
the inspection workbook shows a marker and Run Activity lists the number
of affected cells per import. DuckDB keeps the full JSON. Workbench rejects
oversized plain text or characters that Excel cannot store before replacing
the table. Select fewer fields to exclude unneeded text.

Use single-page APIs only. Workbench rejects common continuation markers,
but cannot recognize every paging scheme. The decoded response limit is
10 MiB, with 5 seconds to connect and 30 seconds of read inactivity.
Imports allow up to one million data cells within worksheet dimensions.
Failed requests and invalid records leave existing inputs intact.
See the [upgrade guide](WORKBENCH-MIGRATION.md#combined-api-imports) for older reports.

### Typed sources and processing nodes

Workbench exposes the registry in `GET /api/workspace` under `node_types`.
The picker, canvas and backend allow an edge when at least one upstream
`output_types` value occurs in the downstream `input_types`. Every connected
input must also pass that check with its **actual** type before the step runs.

| Built-in node | Accepts | Produces |
| --- | --- | --- |
| Workbook source | No input | `xls` or `xlsx`, determined by the file extension |
| Outlook Mail | No input | `mail` |
| Outlook Attachment | `mail` | The configured attachment extension |
| Import workbook data | `xls`, `xlsx` | `duckdb` |
| API Source | No input | `json` |
| JSON Table | `json` source | `duckdb` |
| Transform with SQL | `duckdb` | `duckdb` |
| Build Excel report | `duckdb` | `xlsx` |

Import and SQL steps write to the partition database. Their downloadable
inspection workbooks are previews. Choose headers or an exact column layout
for legacy BIFF workbooks. Native Excel Table names require `xlsx`.

Use [local add-ons](#local-add-ons) or set `WORKBENCH_ADDONS_CONFIG` to the
absolute path of a trusted version 1 [manifest](../examples/source_addons/addons.json).
Use unique lowercase type names containing letters and digits, without dots.
Empty or omitted lists mean
no inputs or outputs. A file source requires at least one output and accepts
no inputs. A processor can be a sink. `mail` is reserved for Outlook. A processor
that writes to the partition database declares `["duckdb"]` as its sole output.

```json
{
  "version": 1,
  "addons": [
    {
      "id": "fetch_book", "kind": "source", "label": "Fetch workbook",
      "backend": "company.books:fetch", "input_types": [], "output_types": ["xls", "xlsx"],
      "settings": [{"key": "key", "kind": "text", "label": "Object key", "required": true}]
    },
    {
      "id": "normalize", "kind": "processing", "label": "Normalize workbook",
      "backend": "company.books:Normalize", "input_types": ["xls", "xlsx"], "output_types": ["xlsx"]
    }
  ]
}
```

Configure the file to fetch once. For example, a report using the source
above can supply this key in `defs.yaml`.

```yaml
sources:
  book:
    addon:
      id: fetch_book
      settings:
        key: "incoming/some_file12345_{{ reporting_period.calendar_end:YYYYMMDD }}.xlsx"
```

Workbench resolves reporting-period expressions and `{{ run.variant }}` in
source settings and defaults for each run. The saved template stays intact.
For October 2026, the provider receives `incoming/some_file12345_20261031.xlsx`.
Write the file to the supplied extensionless `staging_path`, close it and
return its basename using `source_file_result`.

```python
from pathlib import PurePosixPath
from report_workbench.addons import source_file_result

def fetch(*, settings, period, variant, staging_path):
    key = settings["key"]
    client.download(key, staging_path)
    return source_file_result(PurePosixPath(key).name)
```

`settings` contains validated values and defaults. `period` supplies the key,
period type, start date, exclusive end date and last day. `variant` is the
selected key or `None`. Workbench publishes `some_file12345_20261031.xlsx`
in Sources. Downstream steps still reference `source:book`.

If the name becomes known during retrieval, pass that basename to the helper.
Providers may also return a dictionary such as
`{"artifact_type": "xls", "filename": "some_file.xls"}`. Reporting-period
expressions in a returned filename resolve before validation. For generated
content without an original name, returning `"json"` or
`{"artifact_type": "json"}` publishes `book.json`.

Workbench rejects null or empty names, paths, unsafe basenames, undeclared
types, mismatched extensions, empty files and unreadable XLS/XLSX workbooks.
It checks the resolved destination before atomic publication. A refresh can
replace the asset's own verified file. A conflict with another asset or an
unowned file fails the refresh and preserves the previous download.
A step run on its own uses the verified publication for that asset, report
location, period and variant.

Processors implement `AddOnStep.run`. The keys of `workspace.inputs` match
`depends_on`. Each artifact has a `type` and a published `path`. File producers
write to `workspace.staging_path` and return `artifact_type` in their metadata.

```python
from typing import Literal
from report_workbench.addons import AddOnStep

class Normalize(AddOnStep):
    type: Literal["normalize"] = "normalize"

    def run(self, workspace, asset_name, base_path):
        book = workspace.inputs[self.depends_on[0]]
        convert_to_xlsx(book.path, book.type, workspace.staging_path)
        return {"artifact_type": "xlsx"}
```

Implement `convert_to_xlsx` in the workplace package. DuckDB processors use
`workspace.database_path` and return `{"artifact_type": "duckdb"}`. A sink
can return `{}`. Keep credentials outside the report and install the provider
and its dependencies in Workbench and its workers.

### Migrate saved reports

1. Stop Workbench and back up each affected report folder. In `addons.json`,
   replace the per-format registrations with one ID and its `output_types`.
   Update the provider return value and declare each processor's types.
2. In each `defs.yaml`, remove `attributes.sources.<name>.addon.output_format`.
   Set `addon.id` to the shared registration and retain each source's name and
   settings. Two source nodes can still fetch different keys with the same ID.
   Keep capability lists in the manifest.
3. Connect sources as `source:<name>` in `depends_on` and processors by step
   name. Excel import accepts exactly one workbook. Keep `source: metrics` for a
   named source, or replace it with `depends_on: [clean]` for a processor output.
   Remove ordering dependencies that do not carry a compatible artifact.
4. Restart Workbench with the updated manifest. Open the report, verify the
   connections and run the entire report once to publish fresh artifacts.

For the sample manifest above, the relevant part of `attributes` becomes

```yaml
sources:
  metrics:
    addon:
      id: fetch_book
      settings: {key: sales.xls}
steps:
  clean:
    type: normalize
    depends_on: ["source:metrics"]
  raw:
    type: excel_table
    depends_on: [clean]
    sheet: Sales
    columns: [region, period]
    target_table: inputs.sales
```

### Local add-ons

For a source checkout with a trusted sibling plugin, copy the
[example](../addons.local.json.example) once from the Workbench root.

```powershell
Copy-Item addons.local.json.example addons.local.json
```

Edit `addons.local.json` to match your directories. Git ignores this file,
so ordinary pulls leave your paths in place. Both relative and absolute paths
work. Relative paths start at the Workbench checkout root.

```json
{
  "manifest": "../some-plugin/addons.json",
  "packages": ["../some-plugin"]
}
```

Keep registrations in one existing `addons.json`. List each editable Python
project directory containing a `pyproject.toml` in `packages`. Use `[]` if
all providers are already available. Only point to trusted code. The launcher
checks the paths and runs `uv run` with `--with-editable` for each project.
This keeps private dependencies out of the core project files. The first run
or a dependency change may require access to your Python package index.

Run `.\launch-ui.bat` as usual, optionally passing a sandbox path. For other
Workbench options or platforms, use the same launcher from the repository root.

```powershell
uv run --no-project --python 3.12 python tools/launch_ui.py --workspace ./analyst-sandbox --no-browser
```

Restart Workbench after Python edits. For a custom Angular panel, also run
`npm run dev --prefix frontend` and open the dev server. It reads the same
manifest. Restart both processes after manifest changes. The bundled UI uses
standard settings for panels absent from its build.

An explicit `WORKBENCH_ADDONS_CONFIG` overrides the entire local setup,
including the package list. Clear it in PowerShell with
`Remove-Item Env:WORKBENCH_ADDONS_CONFIG` to resume using the file. With
neither setting, Workbench starts without private add-ons. A broken local
configuration raises a startup error. Direct `python -m report_workbench`
calls, frontend builds and packaged releases ignore the local file.

### Try the bundled source examples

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
uv run --no-sync --with "$examples\json_source" --with "$examples\workbook_source" python -m report_workbench --workspace .\.cache\source-demo
```

Open **source_demo** and select **feed** → **Run this asset** to download
`feed.json` from **Assets**. Run the report to publish `metrics.xlsx` and
import the **Sales** sheet into `inputs.sales`. **Import workbook data** accepts
`xls` and `xlsx`. Change the Period workbook object key to `sales.xls` and rerun
to publish `metrics.xls` with equivalent rows. The JSON file needs no consumer. Both providers are available
under **Add node** as **Period JSON** and **Period workbook**.

### Outlook Mail and Outlook Attachment sources

An Outlook Mail source produces one logical `mail` output. Its physical
files are subject-named JSON and, when present, HTML. For example, a subject
of *RE: Sales close* produces `RE - Sales close.json` and
`RE - Sales close.html` under `sources`. Windows filename rules apply.
If a filename is already in use, both files receive the same numeric suffix.
The JSON contains only the following email data.

```json
{
  "subject": "RE: Sales close",
  "sender": {"name": "Finance", "email": "finance@example.com"},
  "sent_at": "2026-08-03T09:00:00+08:00",
  "to": [{"name": "Reports", "email": "reports@example.com"}],
  "attachments": ["sales.xlsx", "briefing.pdf"]
}
```

The filename list includes attachments that were not requested. A missing
sent date is `null`. Outlook IDs, cache checksums and run details stay out
of the public metadata. The HTML preserves tables for future processing.
Both files are downloads. The app does not render untrusted email HTML.

For July in the example below, place `July close.msg` in the July Sources
folder. On a variant report, add `variant: North` alongside the period and
filename to select only that variant. Remove the entry to return to the
automatic search. The two attachment nodes keep their existing connections.

```yaml
sources:
  close_mail:
    outlook:
      folder: Inbox
      manual_overrides:
        - period: '2026-07'
          filename: 'July close.msg'
      subject:
        - 'Sales close {{ reporting_period.calendar_end:YYYY-MM-DD }}'
        - 'Sales revised {{ reporting_period.calendar_end:YYYY-MM-DD }}'
      exact_match: true
      require_match: false
      date_from: '{{ (reporting_period + 1M).calendar_start:YYYY-MM-DD }}'
      date_to: '{{ (reporting_period + 1M).calendar_end:YYYY-MM-DD }}'
  sales:
    attachment:
      mail: close_mail
      filename: sales.xlsx
      output_filename: 'Sales_{{ reporting_period.calendar_end:YYYY-MM-DD }}.xlsx'
      fallback_path: '\\server\share\sales.xlsx'
  briefing:
    attachment:
      mail: close_mail
      filename: briefing.pdf
steps:
  raw_sales:
    type: excel_table
    source: sales
    sheet: Sales
    columns: [region, sales]
    target_table: inputs.sales
```

An attachment's optional `output_filename` defaults to the resolved `filename`
when blank or omitted. Both accept `{{ run.variant }}` and reporting-period
expressions. The resolved names must be plain filenames with the same extension.

The Windows adapter uses `email-handler` with the default Classic Outlook account.
Older reports can still supply a single subject. Legacy `mailbox` and `on_multiple`
settings are ignored and removed on the next editor save. Check the folder in
the default account before rerunning a report that previously used another account.

Both received date limits are optional. Each must resolve to a local date in
`YYYY-MM-DD` format. Quote literal dates in YAML. The range includes both full days.
The example searches the month after the report. The [workbook date rules](INGESTION.md)
also apply to each subject. An optional `sender` filters by SMTP address.

Workbench selects the newest match across all subjects and rejects ties.
The Windows adapter reopens the selected item with `GetItemFromID` and reads
the metadata, HTML and requested attachments from that item. Attachment export
uses `Attachment.SaveAsFile`. Manual MSG reading uses `extract-msg` without COM.

A workplace adapter configured through `WORKBENCH_OUTLOOK_ADAPTER=module:factory`
must implement `find_messages` and `capture_message(message, directory, requested)`.
Workbench reserves a separate [Outlook slot](UI.md#execution-settings) for
each call. Keep mailbox access inside those methods and finish it before
returning. The adapter factory and local processing run outside the slot.
The search receives `folder`, `subjects`, `exact_match`, `date_from`,
`date_to` and `sender`. Capture receives the selected `MailboxMessage`,
a new private directory and requested filenames. Follow the capture contract
in the sibling `email-handler` README. Older adapters that export a native
MSG must implement this new method. Existing MSG registrations still work.

#### Cache and refresh

Workbench stores a private revision per acquisition, scoped to report,
location, period, variant and Mail node. Metadata, available HTML and requested
attachments share that revision. Checksums detect damaged files. A run pins
one revision per Mail source, including when attachment branches run separately.
Unrequested attachments stay out of the cache. A missing, ambiguous or
unreadable attachment fails its own node.

A saved manual override takes precedence. Its file must remain readable so
Workbench can check its identity. A changed MSG, search configuration or list
of requested filenames triggers a new acquisition. A valid match never expires
because of age. A search miss is retried on the next Mail run. A failed refresh
keeps earlier downloads and blocks new attachment runs until Mail succeeds.

Use **Refresh from Outlook** or **Reread MSG** to force a new acquisition.
The API equivalent is a one-time `POST /api/runs` for the selected source.

```json
{"report_id":"sales","month":"2026-07","asset_id":"source:close_mail","refresh_mail":true}
```

The default **Continue with attachment fallbacks** sets `outlook.require_match: false`.
An automatic search with zero matches produces **No match** in Workbench. Dagster records
the Mail step as successful so each attachment can try its own `fallback_path`.
Use a plain filename in the selected Sources folder or a full UNC file path.
An attachment without a usable fallback fails independently.

Choose **Fail the mail node** (`outlook.require_match: true`) to fail Mail on
a miss and skip downstream attachments. This also prevents an attachment-only run from using a miss
recorded before the requirement was enabled. A verified cached match or a
valid manual override still satisfies the requirement. A missing attachment
in a matched email, an invalid manual MSG and an Outlook error never enable
fallback.

For a subfolder such as **ORT** under **Inbox**, enter `Inbox\ORT` in the Folder
field or use `folder: 'Inbox\ORT'` in YAML. Classic Outlook searches only the
selected folder. Exact subjects are case-sensitive by default. Set `exact_match: false`
for case-insensitive substring matching. Outlook narrows by date and exact
subjects before reading results. A date range helps limit partial searches.

The run log distinguishes a completed search with no matching email from a
search that could not finish. If Outlook denies access, open the same folder in
Classic Outlook with the account running Workbench and check read permissions.
Only a completed search with no matches can trigger the network fallback.

Outlook Attachment outputs support `.xls`, `.xlsx`, `.pdf`, `.ppt`, and `.pptx`. A compatible
processor declares the extension in `input_types`. Set `depends_on: ["source:briefing"]`
and read `workspace.inputs["source:briefing"].path`. Use `steps: {}` to save and run
just the mail and attachment nodes.

## Workbench storage and delivery

Set `attributes.output_storage.root` to override the app output folder, or
`attributes.output_storage.layout` to override the folder layout. Each omitted
field inherits its app setting. The layout still includes `{report}`,
`{period}`, and `{stage}`. The effective storage policy is pinned when a run
starts.

Excel Report filenames accept the same [date, quarter and variant
expressions](DATES.md) as workbook paths. For example:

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
- `excel_report` renders directly connected DuckDB tables into an authored workbook.

This header selection ends before the row containing `END` in the `transaction_id`
column. The reader searches that column below the header to the worksheet's apparent
bottom using normalized whole-cell text matching. A repeated marker rejects that
header projection, and another projection with exactly one marker can still match.

```yaml
      columns: [transaction_id, region]
      stop_before: END
      marker_header: transaction_id
```

`depends_on` lists local step names or `source:<name>` references and defaults to `[]`. Multiple
dependencies support branches and joins, for example `depends_on: [raw, rates]`.
Step declaration order does not control execution; forward references work.
Dependencies must belong to the same report. Unknown names,
report-prefixed names, self-dependencies, and cycles fail while loading definitions,
before workbooks are read or dbt runs. Unknown step types, missing required
processing settings, and extra configuration fields also fail validation.

Step settings retain Dagster's template resolution, including `env()` values and
expressions returning complete lists or dictionaries. The step `type` is a required
literal tag. Use a built-in or registered processor ID.

SQL models name the tables they read. Declare a dependency on each producer to
ensure that it runs first.

## Excel report inputs

Use `data.<asset_name>` in Excel. The name after `data.` matches the asset on
the canvas and the local key in `depends_on`, including case. For example,
the `summary` asset above writes `processed.regional_sales` and appears in
Excel as `data.summary`. SQL continues to use `processed.regional_sales`.

Connect each required producer directly to the report. A connection orders
execution and exposes that asset's available output for the selected period
and variant. Indirect ancestors and unavailable inputs are absent. A stale
table from a previous run cannot supply a missing value in a partial workbook.

| Producer | Template value | Example |
| --- | --- | --- |
| Table import, DuckDB table add-on or SQL with `expected_output: table` (default) | Collection of records | `{% for row in data.summary %}` then `{{ row.region }}` then `{% endfor %}` |
| Excel import with `individual_values` | One record | `{{ data.balance_sheet_summary.net_assets }}` |
| SQL with `expected_output: single_row` | One record | `{{ data.totals.total_sales }}` |

Changing a destination keeps the asset reference stable. Renaming an asset
requires updating its `data` references in the affected XLSX templates.
Workbench updates graph connections and leaves workbook files unchanged.
Legacy `schema.table` paths remain available. In the literal `data` schema,
the table name must match the asset exactly. Assets starting with `_` can
still use accessible legacy paths. See the [upgrade guide](WORKBENCH-MIGRATION.md#workbook-asset-names).

Use SQL nodes for filtering, ordering, joining, renaming columns and aggregation.
A table remains a collection even when it has one record. An empty collection
produces zero iterations. A single-row SQL transform fails if the result has
zero or multiple rows. The report checks this constraint again on a standalone
render. See [dbt integration](DBT.md) for publication behavior.

Use simple identifiers for both parts of each destination. Names beginning with
`_` are private. Avoid schemas named `report_name`, `partition`, `run`, `true`,
`false`, `none`, `null`, `and`, `or` or `not`. Use bracket access such as
`{{ row["Sales amount"] }}` for column names with spaces. Alias private columns
in SQL. The built-in values `report_name`, `partition`, `run.period`,
`run.quarter`, `run.previous_quarter` and, when configured, `run.variant`
are available even without any connected tables. Open **Dates, quarters
and variants** in Excel Report settings to copy [expressions](DATES.md)
such as `{{ run.period.calendar_end | date("MMMM D, YYYY") }}`.

## SQL asset checks

Select a step with a declared DuckDB destination. Expand **SQL asset checks**,
enter a unique check name, pick a SQL starter and choose **Add check**. Edit
the SQL to return only discrepancies. **Zero rows pass. One or more rows
fail.** A bare `SELECT TRUE` or `SELECT count(*)` returns a row and fails.
Use `HAVING count(*) = 0` to flag an empty table.

The dotted card below the asset opens its checks. Use qualified table names
from the same report in your SQL. For example, if `processtab` reads only
`tab2`, reference `inputs.tab1` in its check without connecting `tab1` to
the transform. **Detected dependencies** lists additional inputs as you edit
the SQL. Removing the last reference removes that comparison dependency.
The checked asset always remains the target. Inputs must be current for the
same period and variant. If a table is missing or stale, run its producer
before retrying the check.

The **Compare two values** starter uses counts. Replace either subquery with a single
value query or a constant. For example, the monthly sales demo can check
its total against the sum of individual regions without a join.

```yaml
# Add inside attributes, alongside steps
checks:
  totals:
    total_ties_out:
      on_failure: warn
      sql: |
        WITH amounts AS (
          SELECT (SELECT total_sales FROM processed.totals) AS actual,
                 (SELECT coalesce(sum(sales_amount), 0)
                  FROM processed.regional_sales) AS expected
        )
        SELECT actual, expected, actual - expected AS difference
        FROM amounts
        WHERE actual IS NULL OR expected IS NULL
           OR abs(actual - expected) > 0.01
```

**Compare all rows** checks both directions with `EXCEPT ALL`, keeping
duplicates. Match the column order and types, or write a full outer join
to explain differences by key. **Custom SQL** supports a single DuckDB
SELECT, including CTEs, with optional `$partition_start` and
`$partition_end` date parameters. The end date is exclusive. The query
runs on isolated copies of materialized report tables with external access
disabled and a 30-second query timeout. Use `schema.table` for physical
tables. CTE names can be unqualified. Views, catalog-qualified names,
table functions (including dynamic SQL) and external files are unsupported.
Use a CTE or a separate SQL Transform for intermediate calculations.

An asset rename preserves its table destination. If a destination changes,
update all affected check queries. Workbench rejects the save if any table
reference no longer resolves, naming the affected check and table. For older
definitions, [remove manual comparison inputs](WORKBENCH-MIGRATION.md#sql-asset-checks).

**Preview** reads the saved rule against current verified inputs without
creating a run. It shows up to 20 rows and 32 columns. **Run check** saves
the draft and records a native Dagster evaluation without rebuilding any
assets. Choose a variant for a per-variant target. A shared target can be
checked without choosing an account. Results appear
on the canvas and in Run Activity. A query error is distinct from a
discrepancy. The history stores the count, not a copy of the returned rows.

- **Warn and continue** (default, `warn`) allows a failed evaluation and a
  successful materialization to coexist. If a comparison table outside the
  selection is missing or stale, Workbench marks that warning check **Skipped**.
  The selected assets and other eligible checks still run. Run the missing
  table and then **Run check** to evaluate the skipped rule.
- **Block downstream** (`block`) prevents affected consumers from running
  when the check fails. Partial recovery cannot publish or deliver a blocked
  workbook. The last good workbook remains available.

Running the report or a selected target includes its checks. A downstream-only
run re-evaluates applicable blocking checks even when a checked ancestor is
reused. Blocking checks, **Preview** and **Run check** require current inputs.
A check has no output port.
Use `POST /api/runs` with `asset_id` and `check_name` for a check-only run,
or `POST /api/checks/preview` with the same identifiers and saved revision
to see current discrepancies.

### Offline check summary

For a report with SQL asset checks, open `latest_asset_checks.json` in
Notepad or another text editor. Under the default layout a full run writes
`<output-root>/monthly_sales/2026-10/monitoring/latest_asset_checks.json`.
For a variant, look under `<key>/monitoring/`. Custom layouts use
`monitoring` in the stage position. Shared reports keep their shared prefix.

Read `execution.status` and `quality.status` separately. A successful report
can still have discrepancies. The first applicable quality status wins.

| Quality | Meaning |
| --- | --- |
| `ERROR` | A check could not finish evaluating. See Run Activity for diagnostics. |
| `FAILED` | A blocking rule found discrepancies. |
| `WARNING` | A nonblocking rule found discrepancies. |
| `INCOMPLETE` | At least one rule was skipped. Look for `missing_inputs`. |
| `NOT_EVALUATED` | No rules were selected or execution stopped before any could run. |
| `PASSED` | Every planned rule passed. |

The `checks` list puts errors, failures and skipped rules before passes.
A discrepancy count of zero means a pass. A null count means no result
was available. Each workbook has a publication status and, when published,
a path relative to the output root at publication time. A failed run can
produce a partial workbook. A previous workbook still on disk does not
count as a new publication.

The latest file describes the most recent finalized **full report attempt**
for this location, period and variant, including failed attempts. Each run
of a report with checks also writes `monitoring/history/<launch_id>.json`.
Single-asset, selected and check-only runs update history only. Preview
writes nothing. Removing all checks takes effect on the next full run,
which removes the generated latest file and preserves history. Reports
without checks generate no summaries.

Workbench writes these files when it finishes collecting the run's events,
including any partial render. If the app was closed, open Run History to
refresh results. An export failure appears in Diagnostics and Workbench
retries on a later refresh after 30 seconds. Execution and delivery keep
their original outcomes. Leave generated files untouched. Workbench protects
an edited latest file or one whose matching history is missing.

Summaries exclude SQL, logs and discrepancy rows. Preview shows current
data. Workbench does not backfill old runs.

## Run selected

To rebuild a SQL model and its workbook using an existing import, Ctrl+click both
nodes on the canvas and choose **Run selected**. Dagster runs the model first,
regardless of click order. You can also select independent branches.

For API clients, send `POST /api/runs/selection` with the saved revision.
For a report with variants, also pass one explicit `variant` key.

```json
{
  "mode": "selected",
  "report_id": "monthly_sales",
  "location": "local",
  "month": "2026-10",
  "revision": "<saved revision>",
  "asset_ids": ["report", "summary"]
}
```

Source IDs use `source:NAME`. Workbench checks that saved inputs belong to
this report, location, period and variant. If a required input needs rebuilding,
or a step is missing between two selected nodes, the response is HTTP 409 with
`code` set to `upstream_rebuild_required` and the affected `asset_ids`.
Review the list and submit again with those nodes included.

A failed selected transform cannot supply an old table. A selected partial
workbook can still publish verified inputs and identify missing ones. Its
previous complete file is preserved. Strict workbooks require all inputs.
Only selected workbooks are eligible for rendering and delivery.

## Publication and freshness

Workbench generates **partial workbooks by default**. If `raw` succeeds and
`summary` fails, an Excel node with `depends_on: [raw, summary]` can still use
`raw`. With only `summary` connected, the workbook gets the built-ins and no
tables. A successful empty table is available and produces zero iterations.

Set these defaults under `attributes`. Each Excel node can override individual
settings. Omit an override to inherit the report setting.

```yaml
publication:
  mode: partial
  missing_output: preserve
  delivery: complete_only
```

| Report setting | Excel node override | Choices |
| --- | --- | --- |
| `mode` | `publication_mode` | `partial` renders available inputs. `strict` requires every direct table to be current. |
| `missing_output` | `missing_output` | `preserve` keeps missing output tags and repeat blocks, `blank` clears them, `error` rejects them. |
| `delivery` | `delivery_policy` | `complete_only` or `include_partial`. Both require a configured `delivery_folder` for a copy. |

A missing table and a missing expression are different checks. A disconnected
table referenced by the template can still cause a missing expression even when
every connected producer succeeded. To require both complete inputs and fully
resolved tags, use `strict` and `error` together. Invalid directives, malformed
templates and unknown conditions still fail. A render failure preserves both
previous files.

Workbench reserves `.partial.xlsx` for incomplete publications. For example,
`sales.xlsx` and `sales.partial.xlsx` are separate, replaceable files. Missing
inputs or writer diagnostics for missing values or null collections mark a
workbook partial. This also applies to configured blanks. Complete-only delivery
keeps partials local to the output folder. When enabled, partial delivery uses
the distinct partial filename. Downstream processors cannot consume a partial
workbook as a complete result.

### Which results are eligible?

- During a full Workbench run, normal Dagster dependencies block transforms on
  a failed branch. After upstream results settle, Workbench selects only skipped
  Excel nodes in partial mode for one render-only attempt. That attempt uses
  validated direct tables from the same run. A failed render is never retried
  as a partial. The original run stays failed even if a partial workbook succeeds.
  Cancellation prevents a new attempt.
- On a selected-node run, Workbench checks the latest attempt, node settings,
  SQL project and input versions in the same report location, period and variant.
  Replacing an input with changed data invalidates derived tables until rebuilt.
  A changed layout or an identical successful import can keep results eligible.
  Workbench verifies the actual DuckDB contents against saved fingerprints.
  The original external file is read again when its source runs.
- Existing results from before this feature lack validation records. Run the
  full report once after upgrading. A report-only run with no eligible inputs
  can still produce a partial file. Strict mode requires rebuilding missing inputs.
- The Workbench service coordinates partial runs. Calling Dagster materialization
  directly still follows Dagster's normal dependency rules. There is no automatic
  retry of failed producers or scheduled publication in this phase.

See [migrating SQL bindings](WORKBENCH-MIGRATION.md#excel-bindings) and
[report settings and run details](UI.md#publication-settings).

## Migrating standalone component configuration

Replace the old multi-document YAML with one report component. Move the shared
`report_name` value to `attributes.report_id`, use each former `asset_name` as a
key under `attributes.steps`, and replace the fully qualified component type with
the short step `type`. Change `upstream_asset_keys: [monthly_sales/raw]` to
`depends_on: [raw]`, then remove all per-step identity fields. Keep processing
settings such as workbook paths, table names, and dbt model names.

Standalone `ExcelTableComponent`, `DbtTableComponent`, and `ExcelReportComponent`
YAML declarations are replaced by this format. Python processing models are now
`ExcelTableStep`, `DbtTableStep`, and `ExcelReportStep`; direct calls use
`step.run(workspace, asset_name, base_path=report_folder)`. Normal Dagster execution
receives this context from `ReportComponent` automatically.
