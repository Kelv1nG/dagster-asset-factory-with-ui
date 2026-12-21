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

The `selected_region` SQL step declares `expected_output: single_row`.
If the filter matches zero or multiple rows, the transform fails and Workbench
publishes a separate `region_snapshot.partial.xlsx` with unresolved fields.
The previous table, preview and complete report stay intact. Strict publication
mode skips the dependent report instead.

The template uses `{{ processed.selected_region.actual_sales }}`,
`{{ processed.selected_region.sales_target }}` and `{{ processed.selected_region.variance }}` in
separate cells. Copy the entire `single_row_report` folder into the reports folder
shown in **Report folders**, then reopen Workbench and run it for a month.
With the default layout, the workbook is published to
`output/single_row_report/<YYYY-MM>/reports/region_snapshot.xlsx` in the workspace.
The source values do not depend on the selected month.
