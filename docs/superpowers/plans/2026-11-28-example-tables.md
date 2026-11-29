# Example report tables

User requested descriptive template names and use of the other sample tables,
limited to the example. Replace `rows`/`row`/`total` with `regional_sales`/`sale`/
`total_sales`. Add Product Catalog and Regional Targets worksheets using named
query bindings. Show actual sales and variance beside each target, retaining
regions with no sales. Connect products and targets to the report asset.

- [x] Add tests for named bindings, all three rendered sheets, and dependencies.
- [x] Update sample YAML and template generator; regenerate the XLSX normally.
- [x] Align test fixtures and documentation with the expanded example.
- [x] Upgrade the current sandbox example only if its settings/template match the
      previous sample, preserving analyst layout and input files.
- [x] Run real October/November/empty-month reports and the complete test suite.

The report engine, template language, and dbt aggregation are unchanged. October
sales remain 1400 and November sales remain 200. Product prices are a reference
table; target comparisons join the current month's regional summary.

Verified the current sandbox's configuration was semantically identical to the
old example and its template/source/SQL matched before upgrading its report
bindings and template. Analyst layout, inputs, SQL, and existing outputs were
preserved. Focused real rendering tests passed for October, November, reruns,
and an empty December. An independently rendered October workbook was reopened
and inspected: three product entries, all four target regions at -50 variance,
and total sales 1400. Independent review found no important defects. Definition
validation, lint, formatting, and type checks pass. Full regression was restarted
after the execution environment reset removed the previous process and logs;
all 72 tests passed in 135.389 seconds.
