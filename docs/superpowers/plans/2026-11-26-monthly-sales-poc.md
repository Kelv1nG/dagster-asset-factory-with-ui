# Monthly Sales POC Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan task by task after the design has been reviewed. Steps use checkbox syntax for tracking.

**Goal:** Produce one monthly Excel report from a configurable source workbook, using one report YAML and a separate DuckDB file for each report and month.

**Architecture:** Three reusable component types create ingestion, SQL transformation, and rendering assets. A shared workspace helper derives all working paths from the report name and selected partition. Components exchange persisted DuckDB tables through explicit dependencies.

**Tech Stack:** Python 3.12, Dagster, DuckDB, the sibling `excel-data-reader` and `excel-template-writer` packages, and OpenPyXL for inspection exports and sample fixtures.

**Spec:** [Proposed design](#proposed-design) in this document, based on the agreed report-and-partition workflow. The component implementation and verification are complete; see the execution ledger for decisions, checks, and the browser verification limitation.

## Proposed design

### Scope and approaches

Keep the POC small: one source workbook, one SQL transformation, one authored Excel template, and three assets configured in a single multi-document `defs.yaml`.

For extraction, use a native Excel Table selected by name. The sample workbook contains the `SalesTransactions` table on the `Sales` sheet. A known range is another deterministic option; header discovery accommodates less structured files but introduces matching and ambiguity settings. Start with the named-table method accepted for this example. Add other extraction strategies later as separately validated configurations, while preserving the downstream table contract.

Expose a report YAML that configures the three component types directly. Dagster already loads the component documents separated by `---`; a custom report dispatcher is unnecessary.

### Component boundaries

| Component | Configurable responsibilities | Persisted result |
| --- | --- | --- |
| `ExcelTableComponent` | Source path, worksheet, native table name, explicit column types, destination table | `inputs.sales` and `inputs/raw.xlsx` |
| `SqlTableComponent` | Upstream asset keys, one SELECT query, destination table | `processed.regional_sales` and `processed/summary.xlsx` |
| `ExcelReportComponent` | Upstream asset keys, template path, context bindings, output filename | `reports/monthly_sales.xlsx` |

Each component also declares `report_name` and `asset_name`. These produce asset keys such as `monthly_sales/raw`, `monthly_sales/summary`, and `monthly_sales/report`. The same `SqlTableComponent` can be instantiated multiple times to add intermediate transformations, each with its own table and dependencies. Multiple upstream dependencies permit branching and joins within the same report partition.

The ingestion component stages a source copy under `inputs/source.xlsx` before extracting it. The configured source can be local or on an already mounted network share visible to the sandbox. Relative source and template paths resolve against the project root. Remote protocols, authentication, retries, and network discovery are outside this POC.

### Workspace and partition contract

Use Dagster monthly partitions beginning October 2026, including the current month for experimentation (`end_offset=1`). Keep Dagster's default date keys, such as `2026-10-01`; derive the directory name `2026-10` from the partition's time window. Bind the time-window start and exclusive end as SQL parameters.

```text
workspaces/monthly_sales/2026-10/
├── data.duckdb
├── inputs/
│   ├── source.xlsx
│   └── raw.xlsx
├── processed/
│   └── summary.xlsx
└── reports/
    └── monthly_sales.xlsx
```

`ReportWorkspace` provides the database path and these directories from a local root, a validated report name, and the partition window. Every component uses the same derivation. Report names and filenames cannot escape the workspace. Changing the selected partition must change the workspace and database paths.

DuckDB holds the datasets used by subsequent steps. Excel inspection exports are snapshots for people to view. The template is a reusable input outside the partition workspace; rendering must not overwrite it. Dagster's SQLite history remains separate under `DAGSTER_HOME`.

For the POC, rerunning a step replaces only its named destination table and corresponding export. Earlier tables remain available. Downstream steps must be rematerialized to reflect an upstream change. A partition's database is never deleted as part of rerunning one step.

Run the report job with Dagster's in-process executor. Configure the sandbox's queued run coordinator with `max_concurrent_runs: 1` for the POC so separate runs cannot interleave writes to the same report partition. Each database connection is closed before the step completes. Keep working databases on local disk; the network location supplies source files. See [DuckDB's in-process concurrency model](https://duckdb.org/docs/stable/connect/concurrency).

### Data and rendering contract

The reader's `TableData` becomes typed rows stored in `inputs.sales`. Declare the sample's column types explicitly in YAML: transaction ID, region, product, and status are strings; transaction date is a date; quantity is an integer; unit price is a fixed-precision decimal. Reject missing configured columns or incompatible values rather than guessing.

The SQL component accepts one SELECT query and persists its result under the declared destination name. Schema and table identifiers are validated and quoted. Wrap destination-table replacement in a transaction; use parameter binding for values. It supports `$partition_start` and `$partition_end` parameters supplied from the selected partition.

The first transformation is:

```sql
SELECT
    region,
    SUM(quantity * unit_price) AS sales_amount
FROM inputs.sales
WHERE transaction_date >= $partition_start
  AND transaction_date < $partition_end
  AND status = 'completed'
GROUP BY region
ORDER BY region
```

The rendering component binds template names to read-only queries: `rows` is a list of region/amount records, and `total` is the single value from `SELECT SUM(sales_amount) FROM processed.regional_sales`. A scalar binding must return exactly one row and one column. Empty aggregates produce an explicitly handled zero total; report rows can be empty. Business transformations remain in SQL; the renderer resolves bindings and calls `render_workbook`.

Build a simple template with a report title, a repeating region/amount block, and a total. Write outputs through temporary files and publish them only after successful generation. Failures identify the report, partition, asset, and source/table involved. Asset metadata records paths and row counts where applicable.

## Global constraints

- One YAML file per report; SQL and context bindings stay in that file.
- One local DuckDB database per report and partition.
- Keep the sibling libraries unchanged; wrap their public APIs.
- Target Python `>=3.12,<3.13`, matching both Excel libraries.
- Use `uv` for dependency changes and commands; update `uv.lock`.
- Use local path dependencies for the sibling Excel libraries in this development POC; distribution comes later.
- Keep `workspaces/` and `.dagster_home/` out of version control.
- Defer additional reader methods, email integration, sandbox packaging, external configuration discovery, scheduling, and an authoring UI.

## Review focus

- A report or month change must select a different database and output directory.
- A missing source, wrong table name, or invalid column must fail ingestion clearly.
- Failed SQL must leave an existing destination table intact.
- Repeated materializations must replace results without duplicating rows.
- Rendering failures must preserve the template and any previously published report.

## Implementation tasks

### Task 1: Shared report workspace and monthly partitions

**Files:** Create `src/my_project/report_workspace.py` and `tests/test_report_workspace.py`; modify `pyproject.toml`, `uv.lock`, `.gitignore`; add a minimal `sandbox/dagster.yaml` and document its startup configuration.

**Interfaces:** `ReportWorkspace(root: Path, report_name: str, partition_start: datetime, partition_end: datetime)` exposes `database_path`, `inputs_dir`, `processed_dir`, and `reports_dir`. Shared partition construction uses `MonthlyPartitionsDefinition(start_date="2026-10-01", end_offset=1)`.

- [x] Write tests for October/November and two report names selecting different database paths, plus rejection of traversal in report names.
- [x] Run `uv run python -m unittest tests.test_report_workspace -v` and confirm the missing workspace implementation fails.
- [x] Add compatible runtime dependencies, implement workspace creation and identifier validation, and configure one queued run at a time.
- [x] Run the focused tests and the existing suite; verify workspace state is excluded from version control.

### Task 2: Excel table ingestion and inspection export

**Files:** Create `src/my_project/components/excel_table.py`, `src/my_project/inspection_exports.py`, and `tests/test_excel_table.py`.

**Interfaces:** `ExcelTableComponent` consumes the fields in the component table above, plus `report_name` and `asset_name`; it returns partitioned definitions from `build_defs`. `export_table(connection, table_name: str, output_path: Path) -> int` writes an inspection workbook and returns its row count. It is shared with SQL components.

- [x] Write tests using `example_worksheets/monthly_sales_source.xlsx`: the raw destination has 10 rows, dates and numeric values retain usable types, and the inspection workbook has matching headers and values.
- [x] Add missing-source, wrong-native-table, missing-column, and ingestion-rerun cases; confirm the tests fail before implementing the component.
- [x] Stage the source, call `ExcelReader.get_table`, insert parameterized typed rows into the partition database, and export `inputs/raw.xlsx`.
- [x] Run `uv run python -m unittest tests.test_excel_table -v` and verify rerunning leaves 10 rows rather than 20.

### Task 3: Reusable SQL transformation

**Files:** Create `src/my_project/components/sql_table.py` and `tests/test_sql_table.py`; reuse workspace and inspection-export helpers.

**Interfaces:** `SqlTableComponent` consumes `report_name`, `asset_name`, `upstream_asset_keys`, `target_table`, and `sql`. It builds a partitioned asset that reads and writes the current partition database.

- [x] Write tests expecting October rows `[("East", 400), ("North", 350), ("South", 200), ("West", 450)]` and a total of 1400. November must total 200 in its own database.
- [x] Add failed-query preservation and rerun-without-duplication cases; confirm the tests fail before implementation.
- [x] Execute the configured SELECT with bound partition parameters, replace the destination transactionally, and publish `processed/summary.xlsx`.
- [x] Run `uv run python -m unittest tests.test_sql_table -v`; verify October remains unchanged after processing November.

### Task 4: Template rendering and the complete report YAML

**Files:** Create `src/my_project/components/excel_report.py`, `tests/test_excel_report.py`, and `example_worksheets/monthly_sales_template.xlsx`; modify `src/my_project/defs/monthly_sales/defs.yaml`, `tests/test_monthly_sales.py`, and `README.md`. Remove placeholder component implementations after replacing all their uses.

**Interfaces:** `ExcelReportComponent` consumes `report_name`, `asset_name`, `upstream_asset_keys`, `template_path`, `output_filename`, and typed table/scalar context bindings. It builds the final partitioned asset and calls the existing writer's `render_workbook` API.

- [x] Write tests for the four sorted October region rows and a numeric total of 1400 in the rendered workbook; cover an empty-result report, an invalid scalar binding, and a failed render preserving existing files.
- [x] Confirm those tests fail, then implement query bindings and atomic report publication; create the minimal authored template.
- [x] Replace the existing report YAML's placeholders with the three real component instances. Retain the asset keys `monthly_sales/raw`, `monthly_sales/summary`, and `monthly_sales/report`.
- [x] Extend the existing monthly-sales test to materialize the complete graph for October and verify database tables, inspection workbooks, final report, and retained run history.
- [x] Run `uv run dg check defs` and `uv run python -m unittest discover -s tests -v`.
- [x] Verify October/November materialization, inspect report totals, and reload modified YAML to rerun downstream assets in process. Removing the status filter changes October from 1400 to 1500; restoring it returns 1400. **Environment substitution:** sandbox startup was attempted but gRPC socket binding is denied (`Operation not permitted`); interactive browser verification remains unperformed.

## Completion criteria

An analyst can change the source path, native-table selector, transformation SQL, and template bindings through one YAML file. Running October produces a separate DuckDB workspace and a report totaling 1400; running November produces another workspace totaling 200. The source workbook and reusable template remain unchanged.
