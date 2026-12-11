# dbt runtime optimization

## Changes

Workbench now shares successful dbt preflight manifests across the Excel and SQL
assets in one Dagster report run. The cache identifies the effective snapshot
project and the exact dbt variables, including the DuckDB path and report period.
Every report run and rerun creates a fresh cache.

Each asset applies its existing destination and collision checks to the resolved
relations. SQL transforms still materialize individually, verify the resulting
relation, and publish their own outputs. Projects with custom destination naming
macros or detected invocation-dependent Jinja use fresh preflights. The standard
dbt naming macros and Workbench's generated schema macro remain eligible for
reuse.

[Preflight implementation](src/report_workbench/components/dbt_table.py) ·
[Dagster resource binding](src/report_workbench/report_workspace.py)

## Benchmark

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

## Verification

The focused 31-test suite covered report definition loading, SQL destination
collisions, isolated partitions, selected-asset reruns, and native dbt
cancellation. The monthly sales regression verified one preflight per execution
across first runs, reruns, and different partitions. The final changes passed
both fresh-parse regression tests and the end-to-end benchmark above.
