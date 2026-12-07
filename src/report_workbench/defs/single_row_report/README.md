# Single-row report example

This report shows the path from one source workbook table to three values in an
Excel report:

```text
source.xlsx (Metrics!RegionMetrics: three region rows)
  → raw (inputs.region_metrics: all three rows)
  → selected_region (processed.selected_region: North only)
  → report (actual sales, target, variance)
```

The `raw` step extracts the native Excel Table. The SQL model in
`dbt/models/selected_region.sql` selects the North row and calculates variance.
For the sample data, that row is `North | 1,250 | 1,000 | 250`.

The report depends on the `selected_region` SQL step. The `selected_region` Row
binding in `defs.yaml` reads `processed.selected_region` once. A Row binding must
return exactly one row. If the filter matches zero or multiple rows, the report
step fails and names the binding.

The template uses `{{ selected_region.actual_sales }}`,
`{{ selected_region.sales_target }}`, and `{{ selected_region.variance }}` in
separate cells. Run all four assets in the
`single_row_report` group for a month in Dagster or the workbench UI. The output
is published at `resources/single_row_report/reports/<YYYY-MM>/region_snapshot.xlsx`
with default storage settings. The source values are example inputs and do not
depend on the selected month.

Dagster loads this folder from the repository's `defs` directory. On startup,
the analyst workbench copies this example into a sandbox if the
`reports/single_row_report` folder is missing. Restart the workbench after
updating its application code to see the example in an existing sandbox. It does
not replace an existing report folder or edits made to that copy.
