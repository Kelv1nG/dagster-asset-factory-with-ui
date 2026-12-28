# Monthly sales: minimal report bundle

Everything that defines this demo is in this folder:

- [defs.yaml](defs.yaml) defines one source, three imports, four SQL transforms
  and one report.
- [source.xlsx](source.xlsx) has three blocks on the `Sales` worksheet.
  Each import selects one block by its headers.
- [template.xlsx](template.xlsx) has Monthly Sales, Product Catalog and
  Regional Targets worksheets.
- [dbt/models](dbt/models) contains the four transformations.
- [dbt/dbt_project.yml](dbt/dbt_project.yml) and [dbt/profiles.yml](dbt/profiles.yml)
  configure how dbt runs the models against the selected period database.

## Try it

Copy the entire `monthly_sales` folder into the reports folder shown in
**Report folders**, then reopen Workbench and select the report. Run the report
for October 2026 to see a total of 1400, or November 2026 for 200. With the
default layout, the October workbook is at
`output/monthly_sales/2026-10/reports/monthly_sales.xlsx` in the workspace.

Rerunning only extraction assets reuses the saved source copy. Run the source
asset to fetch it again.

The sample has eight October transactions (one cancelled) and two November
transactions. Seven completed October transactions group to:

| Region | Sales amount |
| --- | ---: |
| East | 400 |
| North | 350 |
| South | 200 |
| West | 450 |
| **Total** | **1400** |

## Scattered source tables

| Step | Position | Selected headers | Destination |
| --- | --- | --- | --- |
| raw | B5:H15 | transaction_id, transaction_date, region, product, quantity, unit_price, status | inputs.sales |
| products | K3:M6 | sku, product_name, list_price | inputs.products |
| targets | C21:E25 | sales_region, monthly_target, owner | inputs.targets |

The positions describe this sample; configuration uses header names, so no ranges
or native Excel Table names need to be maintained. Product prices and regional
targets have three and four rows respectively. They each receive an inspection
workbook and are used by the final report. Connect all four SQL transformations to the report.

## Template names and worksheets

| Worksheet | Workbook reference | DuckDB table | Loop variable |
| --- | --- | --- | --- |
| Monthly Sales | `data.summary` | `processed.regional_sales` | `sale` |
| Product Catalog | `data.product_catalog` | `processed.product_catalog` | `product` |
| Regional Targets | `data.regional_targets` | `processed.regional_targets` | `target` |

`{% for sale in data.summary %}` repeats the authored row once per
region. `{{ sale.region }}` and `{{ sale.sales_amount }}` read each record.
The `totals` node guarantees exactly one row, so the workbook can print
`{{ data.totals.total_sales }}` outside the loop.

The target comparison LEFT JOINs all four target regions to the monthly sales
summary. October is 50 below target in each region. In November, South and West
still appear with zero actual sales. The Product Catalog is a reference listing;
list prices do not replace the actual transaction prices used by the dbt model.

`columns` selects and orders fields. `column_types` only constrains their types.
Required headers must occur together on one row; multiple matching blocks fail
explicitly. Two consecutive blank rows in the selected columns end a discovered
block. Moving a block while preserving its headers and separation keeps selection
working.

Change `dbt/models/summary.sql` and rerun the complete report. Removing its status filter
produces October 1500. Change `sources.sales_pack.path` or `template_path` in defs.yaml to use
other files; relative paths resolve against this folder. Absolute external paths
remain supported. Copy the whole folder to keep another report's files together;
change only its `report_id` when registering both copies. Its step names and
`depends_on` references stay local to that report. Renaming this folder preserves
the configured report identity.

Polars infers unlisted column types. Each input overrides its money column as
DECIMAL(18,2). No full schema definition is needed.

The optional developer helpers regenerate the source and template workbooks:

```bash
uv run python src/report_workbench/examples/monthly_sales/build_source.py
uv run python src/report_workbench/examples/monthly_sales/build_template.py
```

See [minimal dbt behavior](../../../../docs/DBT.md) and
[ingestion rules](../../../../docs/INGESTION.md) for additional details.
