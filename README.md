# Report Workbench

Build and run recurring Excel reports locally. Start with the monthly sales
demo below or open the [analyst guide](docs/UI.md) to create a report.

[Architecture](docs/ARCHITECTURE.MD) · [Upgrade guide](docs/WORKBENCH-MIGRATION.md) · [Roadmap](docs/todo/README.md) · [Changelog](CHANGELOG.md)

## Start Workbench

See the [Windows quick start](docs/WINDOWS_QUICKSTART.md) for starting the app,
publishing an update, rollback, and offline launch.

For the packaged Windows app, use **Open Workbench.cmd** from the deployment
share, then the local desktop shortcut. The package includes Python and its
dependencies. See [Windows packaging](docs/PACKAGING.md) for build, publication,
and native acceptance instructions. Local Windows automation has passed;
UNC/SMB and manual desktop/browser acceptance remain pending.

From a source checkout, run `uv run python -m report_workbench` to open the
editor in `./analyst-sandbox`. Use `--workspace <folder>` to choose another sandbox
or `--help` for all options. The [startup guide](docs/ARCHITECTURE.MD#application-startup)
traces the Python entry point through to the first report run.
On Windows, double-click `launch-ui.bat` after installing
the project dependencies. For a private plugin in a sibling checkout,
[configure local add-ons once](docs/REPORTS.md#local-add-ons) and use the same
launcher after pulling updates. Copy an archived example into your workspace to try it.
Workbench supports editable nodes and dependencies and runs reports with progress,
asset outputs, and persistent history. **Run report** runs the graph; select a node
and choose **Run this asset** to rerun just that step, or **Cancel run** to stop
active work. FastAPI delegates execution to a private local Dagster service.
The Angular UI includes dark and light
themes; its built assets are included, so analysts do not need npm. See the
[UI guide](docs/UI.md) for launch and frontend development instructions.

Workbench now expects `attributes.schema_version: "0.1"` in each report's
`defs.yaml`. Older and unversioned definitions open for inspection only.
See [manual configuration updates](docs/REPORTS.md#configuration-versions)
and the [five-state demo](docs/UI.md#configuration-compatibility-demo).

Use **Report folders** in the sidebar to select a shared network folder for
configurations and templates. Local copies remain available, and each analyst's
run data stays in their own sandbox.

Each report folder holds the configuration, SQL models, source workbook and
Excel template. A single source feeds three imports. The report reads four
directly connected SQL outputs.

```mermaid
flowchart LR
    sales_pack --> raw --> summary --> report
    sales_pack --> products --> product_catalog --> report
    sales_pack --> targets --> regional_targets --> report
    summary --> regional_targets
    summary --> totals --> report
```

## The complete report folder

```text
src/report_workbench/examples/monthly_sales/
├── defs.yaml
├── source.xlsx
├── template.xlsx
├── README.md
├── build_template.py           # Optional developer helper
├── build_source.py             # Regenerate three scattered source tables
└── dbt/
    ├── dbt_project.yml         # Minimal dbt setup
    ├── profiles.yml           # Runtime DuckDB path and schema
    └── models/
        ├── summary.sql
        ├── product_catalog.sql
        ├── regional_targets.sql
        └── totals.sql
```

Start with the [report guide](src/report_workbench/examples/monthly_sales/README.md),
[configuration](src/report_workbench/examples/monthly_sales/defs.yaml), or
[SQL model](src/report_workbench/examples/monthly_sales/dbt/models/summary.sql).
Workbench publishes a separate `.partial.xlsx` workbook by default when a
connected table fails or becomes stale. The last complete workbook stays
available. Delivery defaults to complete workbooks only. Use **Report settings**
to require all tables or change the missing-value and delivery policies.

See [publication and freshness](docs/REPORTS.md#publication-and-freshness),
[the binding migration](docs/WORKBENCH-MIGRATION.md#excel-bindings) and the
[roadmap for selective execution, retries, scheduling and schema v1.0](docs/todo/README.md).

For a smaller workflow with one native Excel Table, a SQL step that keeps one
row, and three report values, see the
[single-row report example](src/report_workbench/examples/single_row_report/README.md).

Relative input, template, and dbt project paths resolve against the folder
containing `defs.yaml`. Absolute workbook paths and mounted network-share paths
remain supported. Copying the folder keeps its report files together; change only
the copy's `report_id` to register an additional report. Local dependencies such
as `depends_on: [raw]` stay the same. Moving or renaming the folder preserves the
report's identity.

To turn a sample path into a reusable monthly template, run
[`tools/infer_path.py`](docs/DATES.md#infer-a-template-from-a-sample-path)
and paste paths at the prompt. You can also pass a quoted path or pipe in a
single line.

## Report configuration

`defs.yaml` declares `type: report_workbench.components.report.ReportComponent`. Its
attributes contain one stable `report_id`, named `sources`, and a `steps` mapping.
For existing reports and Windows launchers, follow the
[migration handoff](docs/WORKBENCH-MIGRATION.md).
The demo's three inputs use `source: sales_pack` and share one saved workbook.
`storage_path: null` uses the local default `resources/<report_id>`; an explicit
path selects a complete report storage folder. Step names become
asset names; each step declares its processing `type` and settings. `depends_on`
lists local step names and defaults to an empty list. For example, summary's
`depends_on: [raw]` produces the dependency
`monthly_sales/raw → monthly_sales/summary` automatically.

See the [report configuration contract](docs/REPORTS.md) for the complete shape,
validation rules, and migration from separate component instances.

## Run the demo

Use Python 3.12 and uv. Keep the sibling repositories `../excel-data-reader`,
`../excel-template-writer` and `../email-handler` alongside this project.
The Outlook integration uses the `email-extractor` distribution from
`email-handler`. Use a checkout with `OutlookProvider.latest_messages`,
`OutlookProvider.capture_message_by_id` and `email_handler.capture.capture_msg`.
Run `uv sync --locked` for an initial installation. After updating the sibling
checkout, refresh just this package in the existing environment with
`uv pip install --no-deps --reinstall ../email-handler`. Restart Workbench.
See [Outlook Mail](docs/UI.md#outlook-mail-and-outlook-attachment-sources) for
automatic capture, manual overrides and historical reruns.

Copy the entire [monthly sales example](src/report_workbench/examples/monthly_sales) into your workspace’s reports folder. Open it in Workbench and run it for October 2026 to see a total of **1400**, or November 2026 for **200**.

Change `dbt/models/summary.sql` inside the report folder and rerun the complete report.
For example, removing the completed-status filter increases October's total to
1500. The YAML references `dbt_model: summary`; the transformation SQL stays in its
own file. Reload Dagster definitions after changing YAML configuration.

## Configuration responsibilities

- **Source:** `sources.sales_pack.path` points to the original workbook. A fetch
  asset copies it once into the report's `sources/<month>` folder before extraction.
- **Input:** three blocks on the saved copy's Sales sheet, selected by `columns` rather than
  fixed ranges or table names. Transactions occupy B5:H15, product prices K3:M6,
  and regional targets C21:E25. Each ingestion step uses different headers and
  writes its own DuckDB table and inspection workbook. `column_types` optionally
  constrains money values; other selected columns are inferred.
- **Transformation** runs four SQL models to aggregate completed sales, list
  products, compare targets with actual sales and calculate a single-row total.
- **Rendering** reads those four destinations through the report connections.
  The template uses the asset names shown on the canvas. It loops over
  `data.summary`, `data.product_catalog` and `data.regional_targets`.
  It prints `{{ data.totals.total_sales }}`
  directly. `report_name` and `partition` are built in.

One source add-on can fetch both `.xls` and `.xlsx` files. See the
[typed node contract](docs/REPORTS.md#typed-sources-and-processing-nodes) and
[saved report migration](docs/REPORTS.md#migrate-saved-reports).

See [ingestion rules](docs/INGESTION.md) for empty/null columns, supported overrides,
and conversion failures, and [minimal dbt integration](docs/DBT.md) for execution details.

## Generated files

Published workbooks stay outside the reusable configuration folder:

```text
resources/monthly_sales/
├── sources/2026-10/sales_pack.xlsx
├── inputs/2026-10/
│   ├── raw.xlsx
│   ├── products.xlsx
│   └── targets.xlsx
├── processed/2026-10/
│   ├── summary.xlsx
│   ├── product_catalog.xlsx
│   ├── regional_targets.xlsx
│   └── totals.xlsx
└── reports/2026-10/monthly_sales.xlsx

workspaces/monthly_sales/2026-10/
├── data.duckdb
└── dbt/<invocation>/           # dbt manifest, run results, and logs
```

DuckDB stores `inputs.sales`, `inputs.products`, `inputs.targets` and the four
`processed` tables above. The summary uses transaction prices; the report also
lists the product catalog and compares sales against all regional targets. Excel copies allow
inspection; downstream processing reads the database. `REPORT_STORAGE_ROOT`
optionally changes the default `resources` root; a configured `storage_path`
overrides that default. Relative storage paths use the project root, while original
source paths use the report configuration folder. `REPORT_WORKSPACE_ROOT` changes
the local database/dbt root. `DAGSTER_HOME` separately stores run history. All
default generated locations are ignored by version control.

Reruns replace stage results rather than appending duplicates. Failed dbt SQL
leaves the previous destination and inspection export intact. A failed render
preserves the authored template and previously published report. Export and database
publication are separate operations: an export error after a successful commit
fails the asset and requires a rerun. Source snapshots keep the latest successful
fetch per month, including data rejected by a later extraction. A full rerun
refreshes that snapshot; extracting from it alone does not reopen the original.
Large inspection exports need performance work.

The sandbox runs up to three variants of one report and period together by
default. Each variant writes its own database and reads shared tables after
preparation finishes. Keep working databases on local disk. See
[Execution settings](docs/UI.md#execution-settings) for limits and Outlook behavior.

## Verify and develop

```bash
uv run python -m unittest discover -s tests -v
DAGSTER_HOME="$PWD/sandbox" uv run dg check defs
uv run ruff check src tests
uv run ruff format --check src tests
uv run ty check src tests
```

Tests use the real reader, Polars, dbt CLI, DuckDB, and renderer. They cover
monthly isolation, reruns, failures, copied report bundles, and reopened output.
See [development guidance](docs/DEVELOPMENT.md) for the documentation-first workflow.
