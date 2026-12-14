# Minimal dbt report integration

The active monthly-sales example keeps one dbt SQL model beside its report YAML
and Excel files. It replaces the former inline transformation SQL while preserving
raw → summary → report and read-only renderer query bindings.

## One report, one folder

The full example is under [`src/report_workbench/examples/monthly_sales/`](../src/report_workbench/examples/monthly_sales/).
Its `dbt/` subfolder contains `dbt_project.yml`, `profiles.yml`, and `models/summary.sql`.
There is no schema.yml, source metadata, additional staging/totals model, or dbt
model-test directory. The two small setup files are required dbt scaffolding.
When the first SQL transform is saved in a new report, the app creates a minimal
`dbt/dbt_project.yml` and `dbt/profiles.yml` beside `defs.yaml`. Existing project
files are preserved.

Within the report's `steps` mapping, the transformation references the model:

```yaml
summary:
  type: dbt_table
  depends_on: [raw]
  dbt_model: summary
```

The containing report declares `report_id` once; `depends_on` refers to local step
names. See [report configuration](REPORTS.md) for the complete container shape.

`project_dir` defaults to `dbt`, relative to this `defs.yaml`. `dbt_model: summary`
selects `models/summary.sql`. The project config materializes a table with alias
`regional_sales`; the profile targets schema `processed`. The SQL reads
`inputs.sales` directly, so no dbt `source()` declaration is needed.
New SQL transforms use the asset name for `dbt_model` and `models/<name>.sql`.
Their starter SQL reads the first workbook import and runs after that asset.
They also start with an editable destination such as
`target_table: processed.summary`. This is the actual DuckDB `schema.table`
created by dbt, and can be changed independently of the asset or model name.
The project folder and model name remain editable under Advanced settings.
Custom project folders need their own dbt project and profile files.
Renaming an asset does not rename its SQL model or file, which may be referenced
by other dbt models, or its destination table.

The workbench configures explicit destinations for models in its default
report-local `dbt` folder. It writes model settings and a schema macro beside
`dbt_project.yml`, leaving that project file intact. Existing transforms without
`target_table` still use their dbt project configuration; the example's
`summary` continues to create
`processed.regional_sales`. For an independently maintained dbt project, configure
the same schema and alias in that project. If its manifest reports a different
relation from the requested destination, the transform fails with both names.
Destination names use two simple identifiers and must not duplicate another
Excel or SQL output in the report, ignoring case.
Later report bindings can query an explicitly named SQL output directly, for
example `SELECT * FROM somePreheader.table_name`; keep the report step dependent
on that SQL step so the table is ready before rendering.
After changing a destination, update queries that use its previous name.
Previously materialized monthly databases may still contain the old table.

Business filtering, multiplication, and aggregation live in the model. The renderer
keeps read-only SELECT bindings for `regional_sales`, `product_catalog`,
`regional_targets`, and `total_sales`; it does not introduce extra dbt models for
those bindings. The example target query compares the regional summary with
`inputs.targets`, and the catalog query lists `inputs.products`. Model names are
local to this report's project.

## Runtime contract

The `dbt_table` step invokes the real dbt CLI through the current Python
interpreter (`sys.executable -m report_workbench.dbt_cli`). The wrapper invokes dbt's
exported CLI entry point once. This keeps relocated application
bundles independent of installed `dbt` executables and build-machine paths.
It supplies CLI variables for the absolute partition database path and inclusive
`partition_start` / exclusive `partition_end` ISO dates. The profile reads the
path through `var('duckdb_path', 'data.duckdb')`; the SQL reads the date variables.
Variant runs also supply `var('variant')` and point dbt to that variant's DuckDB
file for the selected period. Use `var('variant', none)` in models shared
with period-only reports.

Ingestion closes its DuckDB connection before dbt starts. The component first
parses the project to resolve the model's relation and checks the requested
destination, other declared report outputs, and other SQL models before
materialization. It then
waits for dbt to finish, verifies the resulting manifest, and exports the rows
to the report storage folder's
`processed/<period>/<asset_name>.xlsx`. dbt owns model
replacement. Python handles ingestion, inspection exports, and report rendering.
Excel extraction also checks an existing destination against the report's dbt
models before replacing that table.

Manifests, run results, and logs go to a unique
`workspaces/<report>/<period>/dbt/<invocation>/` directory. They are runtime artifacts,
not author-maintained configuration. No manifest generation is needed to load the
report's Dagster asset graph.

Each dbt step selects one model. This example intentionally has no multi-model
selection, source discovery, or native per-model Dagster assets. Those features
can be introduced when there is a concrete need; analysts do not maintain their
metadata for this demo.

## Failures and verification

Missing partition databases fail before dbt runs; dbt reports missing input relations.
Empty or non-materialized models fail even when dbt exits successfully: the
integration requires a successful model execution in this invocation's run results
before exporting. Invalid SQL fails the summary asset, preserving
its previous materialized table/export; downstream rendering does not run.
Inspection-export failure after successful materialization fails the asset and
requires a rerun. Rendering still publishes atomically and preserves the template.

`tests/test_dbt_table.py` runs real dbt against October/November databases, checks
reruns and SQL failure preservation, and inspects exports. The complete graph tests
verify numeric workbook totals and persistent run history. `tests/test_report_bundle.py`
copies the whole report folder, changes its source/SQL/template, and verifies that
the copy's files determine the result. These are developer integration tests, not
extra configuration that report authors maintain.

Run checks with the commands in [DEVELOPMENT.md](DEVELOPMENT.md). The locked
environment includes dbt-core 1.12.7, dbt-duckdb 1.11.1, and dagster-dbt 0.29.30.
