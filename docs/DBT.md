# Minimal dbt report integration

The monthly-sales example keeps four SQL models beside its report YAML and
Excel files. Each transform publishes one table for downstream nodes.

## One report, one folder

The full example is under [`src/report_workbench/examples/monthly_sales/`](../src/report_workbench/examples/monthly_sales/).
Its `dbt/` subfolder contains `dbt_project.yml`, `profiles.yml` and models for
the regional summary, product catalog, target comparisons and totals.
When the first SQL transform is saved in a new report, the app creates a minimal
`dbt/dbt_project.yml` and `dbt/profiles.yml` beside `defs.yaml`. Existing project
files are preserved.

Within the report's `steps` mapping, the transformation references the model:

```yaml
summary:
  type: dbt_table
  depends_on: [raw]
  dbt_model: summary
  target_table: processed.regional_sales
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

When you save after removing a SQL transform, the editor removes its
`dbt/models/<name>.sql` file if no other step uses that model and the file
still matches the editor's last write. You can then reuse the model name.
The report's `.ui-sql-models.json` tracks files created by the editor in the
default project. Older files, files edited outside the editor and custom
projects are left alone. If one of those files blocks a name, check for dbt
references before moving it outside the models folder, or choose a different
model name under Advanced settings.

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

## Output shape and publication

Set **Expected output** on the SQL transform. The default `table` accepts any
number of records. A `single_row` result must contain exactly one record, with
one or more fields. For example, the `totals` model uses `coalesce(sum(...), 0)`
so even a period with no sales yields one record. A filtered lookup should
return all matches so duplicate records trigger validation.

Single-row models run against a temporary copy of the period database. Allow
disk space for the copy and use the supplied `duckdb_path` variable in the
profile. The transform validates the row count before publishing the database
and preview. A failed validation preserves both previous outputs.

Connect the SQL step directly to each report that needs it. The template uses
the destination, for example `{{ processed.totals.total_sales }}`. After changing
a destination, update downstream SQL and workbook expressions. Previously
materialized databases may still contain the old table.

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

Each dbt step selects one model. The Workbench graph controls dependencies
between these steps. Declare the inputs explicitly in `depends_on`.

## Failures and verification

Missing period databases fail before dbt runs. A skipped model or an empty
SQL file fails the step even if dbt exits successfully. A materialized table
with zero rows is valid in `table` mode. Invalid SQL fails the asset and
blocks dependent transforms. Workbench can still publish a
[partial report](REPORTS.md#publication-and-freshness) from available inputs.
If a preview export fails, rerun the SQL step.
In `table` mode dbt may have already committed its table. In `single_row` mode
Workbench discards the staged database and keeps the prior preview.

`tests/components/test_dbt_table.py` runs real dbt against October/November databases, checks
reruns and SQL failure preservation, and inspects exports. The complete graph tests
verify numeric workbook totals and persistent run history. `tests/reports/test_report_bundle.py`
copies the whole report folder, changes its source/SQL/template, and verifies that
the copy's files determine the result. These are developer integration tests, not
extra configuration that report authors maintain.

Run checks with the commands in [DEVELOPMENT.md](DEVELOPMENT.md). The locked
environment includes dbt-core 1.12.7, dbt-duckdb 1.11.1, and dagster-dbt 0.29.30.

## Preflight reuse and benchmark

Workbench shares successful dbt preflight manifests across the Excel and SQL
assets in one Dagster report run. The cache identifies the effective snapshot
project and the exact dbt variables, including the DuckDB path and report period.
Every report run and rerun creates a fresh cache.

Each asset applies its existing destination and collision checks to the resolved
relations. SQL transforms still materialize individually, verify the resulting
relation, and publish their own outputs. Projects with custom destination naming
macros or detected invocation-dependent Jinja use fresh preflights. The standard
dbt naming macros and Workbench's generated schema macro remain eligible for
reuse.

[Preflight implementation](../src/report_workbench/components/dbt_table.py) ·
[Dagster resource binding](../src/report_workbench/execution/asset_factory.py)

### Windows benchmark

The Windows benchmark used the normal Workbench run API, two local workbooks
with four native Excel tables of 200 rows each, four dbt models, and one rendered
workbook. The baseline came from the same fixture on the benchmark branch. This
comparison uses one first run and one rerun per configuration. The harness verified
all 11 published workbooks and checked rendered row counts and totals.

| Run | Baseline | Optimized | Reduction | dbt preflight parses |
|---|---:|---:|---:|---:|
| First run | 48.48 s | 34.98 s | 28% | 4 to 1 |
| Rerun | 64.34 s | 31.05 s | 52% | 8 to 1 |

The rerun saved 33.28 seconds. It still launched four dbt
materialization subprocesses. The benchmark used local storage and synthetic
data, so the timings do not include network-share costs.

### Benchmark verification

The focused 31-test suite covered report definition loading, SQL destination
collisions, isolated partitions, selected-asset reruns, and native dbt
cancellation. The monthly sales regression verified one preflight per execution
across first runs, reruns, and different partitions. The final changes passed
both fresh-parse regression tests and the end-to-end benchmark above.
