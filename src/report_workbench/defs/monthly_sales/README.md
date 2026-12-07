# Monthly sales: minimal report bundle

Everything that defines this demo is in this folder:

- [defs.yaml](defs.yaml): one report component with raw, products, targets, summary,
  and report steps plus the shared sales_pack source.
- [source.xlsx](source.xlsx): three plain data blocks on worksheet `Sales`, located
  by header names through each input step's `columns` setting.
- [template.xlsx](template.xlsx): Monthly Sales, Product Catalog, and Regional
  Targets worksheets with descriptive table bindings.
- [dbt/models/summary.sql](dbt/models/summary.sql): the complete transformation.
- [dbt/dbt_project.yml](dbt/dbt_project.yml) and [dbt/profiles.yml](dbt/profiles.yml):
  the small required dbt setup. There is no schema.yml or dbt test configuration.

## Try it

From the repository root, follow the [sandbox instructions](../../../../README.md#run-the-demo).
Materialize all six assets for `2026-10-01`; the report totals 1400.
The `2026-11-01` partition totals 200. Outputs appear under
`resources/monthly_sales/{sources,inputs,processed,reports}/<month>/`. The working
database and dbt artifacts stay in `workspaces/monthly_sales/<month>/`.

Run immediately from the project root:

```bash
export DAGSTER_HOME="$PWD/sandbox"
uv run dg launch --assets '*' --partition 2026-10-01
```

The original workbook is fetched once to `sources/2026-10/sales_pack.xlsx` before
the three selections run. Rerunning only extraction assets reuses the saved copy;
include the source asset to refresh it. `storage_path: null` uses the local
resources folder automatically, so no network share setup is needed.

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
workbook and are used by the final report. The report depends on summary,
products, and targets, so the graph demonstrates branches joining at rendering.

## Template names and worksheets

Binding names are names you choose for query results, not special renderer words:

| Worksheet | Binding | One item in its loop | What it shows |
| --- | --- | --- | --- |
| Monthly Sales | `regional_sales` | `sale` | Completed sales by region, plus `total_sales` |
| Product Catalog | `product_catalog` | `product` | All three product codes, names, and list prices |
| Regional Targets | `regional_targets` | `target` | Region owner, target, actual sales, and actual minus target |

For example, `{% for sale in regional_sales %}` repeats the authored row once
for each region returned by the query. `sale.region` and `sale.sales_amount`
refer to fields in that one record. The old `rows` and `row` names were simply
generic collection/item names; the example now uses these descriptive names.

The target comparison LEFT JOINs all four target regions to the monthly sales
summary. October is 50 below target in each region. In November, South and West
still appear with zero actual sales. The Product Catalog is a reference listing;
list prices do not replace the actual transaction prices used by the dbt model.

`columns` selects and orders fields. `column_types` only constrains their types.
Required headers must occur together on one row; multiple matching blocks fail
explicitly. Two consecutive blank rows in the selected columns end a discovered
block. Moving a block while preserving its headers and separation keeps selection
working.

Change the local SQL file and rerun summary/report. Removing its status filter
produces October 1500. Change `sources.sales_pack.path` or `template_path` in defs.yaml to use
other files; relative paths resolve against this folder. Absolute external paths
remain supported. Copy the whole folder to keep another report's files together;
change only its `report_id` when registering both copies. Its step names and
`depends_on` references stay local to that report. Renaming this folder preserves
the configured report identity.

Polars infers unlisted column types. Each input overrides its money column as
DECIMAL(18,2). No full schema definition is needed. The existing renderer reads
the three named tables and `total_sales` through the YAML's query bindings.

The optional developer helpers regenerate the source and template workbooks:

```bash
uv run python src/report_workbench/defs/monthly_sales/build_source.py
uv run python src/report_workbench/defs/monthly_sales/build_template.py
```

See [minimal dbt behavior](../../../../docs/DBT.md) and
[ingestion rules](../../../../docs/INGESTION.md) for additional details.
