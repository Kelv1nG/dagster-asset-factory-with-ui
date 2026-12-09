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
separate cells. Copy the entire `single_row_report` folder into the reports folder
shown in **Report folders**, then reopen Workbench and run it for a month.
With the default layout, the workbook is published to
`output/single_row_report/<YYYY-MM>/reports/region_snapshot.xlsx` in the workspace.
The source values do not depend on the selected month.
