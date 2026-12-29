# Upgrade Report Workbench and saved reports

Start with a backup. Stop active runs, close Workbench and coordinate with
anyone editing a shared folder. Back up the report folders, external SQL
models, templates and launcher files. Leave sandbox history, snapshots and
`execution/active.json` intact. Workbench loads the saved definition on the
next run.

| What you have | What to change |
| --- | --- |
| SQL checks with `compare_with` | [Remove the manual list](#sql-asset-checks) |
| Old `my_project` component or launcher | [Package name](#package-name) and [Windows deployment](#windows-deployment-and-scripts) |
| Combined `api_table` steps | [Split the source and extraction](#combined-api-imports) |
| Manual table, row or scalar bindings | [Excel bindings](#excel-bindings) |
| One add-on registration per file format | [Typed sources and steps](REPORTS.md#migrate-saved-reports) |
| Local provider records containing only a file type | [Provider filenames](#provider-filenames) |
| Missing or incompatible schema version | [Check the version](#check-the-version) after the applicable changes |

## SQL asset checks

**Breaking change.** Workbench rejects `compare_with`, including an empty
list. The report catalog identifies the affected check. Open the report's
`defs.yaml` and find the named rule under `attributes.checks`. Make sure its
SQL references each intended comparison table by its `schema.table`
destination, then remove the `compare_with` line and any list entries.
Leave the target and `on_failure` unchanged. Reopen the report and review
**Detected dependencies** before running it.

For example, a rule previously listing `targets` must refer to the physical
table (such as `inputs.targets`) in the query. If the query already does
this, only the manual list needs removing. Workbench never rewrites the SQL.

## Combined API imports

The combined `api_table` step has been removed. Edit the report's `defs.yaml`
before opening it. Create a named source under `sources` and move `url` and
`params` under its `api` key. Change the existing step to `type: json_table`
and give it `depends_on: ["source:feed"]`, substituting your source name.
Keep the original step name, target table, records path and fields so SQL
and report references continue to work. Review storage permissions for the
full response, then run both nodes. See the [worked example](REPORTS.md#api-source-and-json-table).

## Package name

Check `reports/<report_id>/defs.yaml` in every local and shared folder,
including copies of bundled examples. Replace the top-level
`type: my_project.components.report.ReportComponent` with

```yaml
type: report_workbench.components.report.ReportComponent
```

The rename leaves `attributes` and `settings.json` unchanged. The new
package requires a matching launcher. Use the original release to load
an older snapshot directly.

## Provider filenames

Existing managed publication receipts remain usable. Older local runs
may have saved only the provider's file type. Refresh each affected
source once before a downstream-only rerun so Workbench records its actual
filename, type and checksum. Workbench does not migrate type-only records.

## Workbook asset names

Existing workbook paths such as `processed.regional_sales` still work.
To adopt asset names, open **Available tables** on the report node and
match each destination to its producer. If `summary` writes
`processed.regional_sales`, change `{% for sale in processed.regional_sales %}`
to `{% for sale in data.summary %}`. Leave `{{ sale.region }}`, the closing
tag and downstream SQL alone. A blanket replacement of the schema would
give the wrong name here.

Check direct inputs that already use a schema called `data`. A producer
named `sales` may write `data.sales`. A producer named `raw` writing
`data.sales` would make the same expression ambiguous, so Workbench blocks
that connection. Move its destination to another schema such as
`inputs.sales`, update dependent SQL and use `data.raw` in Excel. Alternatively,
align the asset name with the table after checking other dependencies.
Test the changes on a copy with delivery disabled before replacing shared files.

## Excel bindings

Remove `table_bindings`, `row_bindings` and `scalar_bindings` from every
`excel_report`, including empty maps. Update the corresponding Excel templates
manually. For a source checkout, use a sibling `../excel-template-writer`
that supports preserving missing repeat blocks. Refresh the installation
with `uv sync --locked --reinstall-package excel-template-writer`. Packaged
users need a build that includes that writer.

### Replace each query

| Old binding | Action | New workbook expression |
| --- | --- | --- |
| Table selecting a whole import | Connect the `raw` import directly to the report | `{% for row in data.raw %}` ... `{{ row.region }}` ... `{% endfor %}` |
| Table filtering, sorting or joining | Create a `summary` SQL transform with each input connected and `expected_output: table` | `{% for row in data.summary %}` ... `{% endfor %}` |
| Row selecting one region | Set `expected_output: single_row` on the filtered transform | `{{ data.selected_region.actual_sales }}` |
| Scalar summing sales | Give the aggregate a column alias and set `expected_output: single_row` | `{{ data.totals.total_sales }}` |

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
use the same step IDs under `data`. Only direct inputs are
visible. If separate consumers need different shapes, use separate transforms.
For lookups, avoid `LIMIT 1` when duplicates should fail validation. SQL models
use dbt variables `partition_start`, `partition_end` and, for a configured variant,
`variant` in place of `$partition_start`, `$partition_end` and `$variant`.
See [the dbt profile and model setup](DBT.md). Excel retains `{{ report_name }}`,
`{{ partition }}` and, for variants, `{{ run.variant }}`.

## Windows deployment and scripts

- Update Python imports and `python -m` commands to use
  `report_workbench.components.report`, `report_workbench.ui`, and
  `report_workbench.packaging_smoke`. Source checkouts can use `uv sync --locked`
  and the existing `launch-ui.bat`.
- Back up the deployment bootstrap and each user's cached launcher. Install the
  matching `Workbench.psm1`, `launcher.ps1`, and `Open Workbench.cmd` from
  `packaging/launcher/` in the deployment folder. Keep `deployment.json` and
  existing releases. Publishing a ZIP leaves these scripts unchanged, and
  `releases init` refuses to overwrite a different bootstrap.
- With the app closed, move the old cached `Launcher` folder to a backup.
  The default location is `%LOCALAPPDATA%\ReportWorkbench\Launcher`. Open
  `Open Workbench.cmd` from the updated deployment using the same sandbox and
  cache root to recreate the cached launcher. Verify online and offline launch.
- The [delivery test](PACKAGING.md#maintainer-publication-and-rollback) expects
  both archives to support the Workbench module paths. Its JSON receipt now
  reports `saved_report_type` in place of `saved_report_compatible`.

## Check the version

Review the [report configuration](REPORTS.md#configuration-versions).
After updating the definition, set `schema_version: "0.1"` under `attributes`
in `defs.yaml`. Verify the report opens after **Reports → Refresh reports**.
Workbench leaves unversioned reports read-only. Test in a separate sandbox.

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

## Rollback

Changing the release pointer alone does not restore report files or launcher
scripts. If the target release requires the old package, restore its matching
bootstrap, cached launcher, and backed-up definitions together. Preserve any
newer edits before restoring backups.
