# Migrate Excel reports to connected tables

This change affects every `excel_report` with `table_bindings`, `row_bindings`
or `scalar_bindings`, including empty maps. Workbench does not rewrite saved
reports or Excel templates. The Python [package rename](WORKBENCH-MIGRATION.md)
is a separate change.

## Prepare

1. Finish active runs and close Workbench. Back up each local and shared report
   folder, including any copied examples, external SQL models and templates.
   Coordinate shared edits with other users.
2. For source installs, use a sibling `../excel-template-writer` checkout that
   supports preserving missing repeat blocks. Refresh the installed package with
   `uv sync --locked --reinstall-package excel-template-writer`. Packaged users
   need a build that includes that writer.
3. Leave the sandbox's `execution/active.json`, snapshots and run history
   intact. Workbench loads a report only when you run it. Migrate the saved
   definition and workbook before running that report.

After converting the queries and templates, check the [current report
format](REPORTS.md#configuration-versions) and set `attributes.schema_version`
to `"0.1"`. Workbench keeps unversioned reports read-only.

## Replace each query

| Old binding | Action | New workbook expression |
| --- | --- | --- |
| Table selecting a whole import | Connect the import directly to the report | `{% for row in inputs.sales %}` ... `{{ row.region }}` ... `{% endfor %}` |
| Table filtering, sorting or joining | Create a SQL transform with each input connected and `expected_output: table` | `{% for row in processed.regional_sales %}` ... `{% endfor %}` |
| Row selecting one region | Set `expected_output: single_row` on the filtered transform | `{{ processed.selected_region.actual_sales }}` |
| Scalar summing sales | Give the aggregate a column alias and set `expected_output: single_row` | `{{ processed.totals.total_sales }}` |

For example, move the query for `{{ total_sales }}` to `dbt/models/totals.sql`.

```sql
select coalesce(sum(sales_amount), 0) as total_sales
from processed.regional_sales
```

If `summary` produces `processed.regional_sales` and the report needs the rows
as well as their total, include both direct dependencies under `attributes.steps`.

```yaml
totals:
  type: dbt_table
  dbt_model: totals
  target_table: processed.totals
  depends_on: [summary]
  expected_output: single_row

report:
  type: excel_report
  depends_on: [summary, totals]
  template_path: template.xlsx
  output_filename: monthly_sales.xlsx
  missing_output: preserve
```

Remove all three old binding keys. Dependencies use step IDs. Excel expressions
use the exact destination names, including the schema. Only direct inputs are
visible. If separate consumers need different shapes, use separate transforms.
For lookups, avoid `LIMIT 1` when duplicates should fail validation. SQL models
use dbt variables `partition_start`, `partition_end` and, for a configured variant,
`variant` in place of `$partition_start`, `$partition_end` and `$variant`.
See [the dbt profile and model setup](DBT.md). Excel retains `{{ report_name }}`,
`{{ partition }}` and, for variants, `{{ run.variant }}`.

## Verify before delivery

- Run the complete graph in a test copy with delivery disabled. Expand
  **Available tables** in the report node and compare the columns with each
  workbook sheet. Try `missing_output: error` to catch leftover names.
- Compare row counts, order, totals and Excel types with a known good period.
  The updated [monthly example](../src/report_workbench/examples/monthly_sales)
  produces nine workbooks including the source copy and previews. October 2026
  totals 1400 and November totals 200.
- Check zero and duplicate matches for single-row lookups. Both fail the SQL
  node and skip dependent transforms. Workbench can still publish a partial
  workbook. Staging and rollback can temporarily require space for two extra
  copies of the period database.
- Choose the missing-output policy before enabling delivery. The default
  `preserve` leaves unresolved output tags and repeat blocks in the workbook.
  `blank` clears them and `error` fails the render. Check the
  [publication defaults](REPORTS.md#publication-and-freshness). Workbench
  reserves `.partial.xlsx` for incomplete reports and delivers complete files
  only by default. Rebuild old tables with a full run to record their versions.
