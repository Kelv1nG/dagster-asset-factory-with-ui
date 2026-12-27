# Template data by asset name implementation plan

**Status** - Proposed. No runtime changes yet.

**Goal** - An analyst reading `data.summary` in Excel can find the exact
`summary` node on the canvas without looking up a DuckDB destination.

**Architecture** - Use the local step key from the report's direct dependencies
as the public workbook name. Resolve the physical relation through the existing
artifact and share the resulting Python value with compatible legacy paths.
Generate the same public name from the connected node ID in Angular.

**Stack** - Python 3.12, unittest, DuckDB, Dagster, excel-template-writer,
openpyxl, Angular 19, Node 20 and jsdom.

**Design** - [Workbook contract](#workbook-contract) below. The current
[Excel report inputs](../../REPORTS.md#excel-report-inputs) describe the
behavior being extended. Ship D1 and D2 together, then D3 in the same release.

## Workbook contract

The monthly sales example deliberately keeps its different names. The SQL
model `summary` writes `processed.regional_sales`. Connecting the `summary`
asset gives the author `data.summary`. This is the main acceptance case.

| Canvas asset | DuckDB destination | What the editor copies |
| --- | --- | --- |
| `summary` | `processed.regional_sales` | `{% for row in data.summary %}` then `{{ row.region }}` |
| `totals` | `processed.totals` | `{{ data.totals.total_sales }}` |
| `raw` when connected directly | `inputs.sales` | `{% for row in data.raw %}` |

For a report with variants, these expressions can appear together.

```jinja
{{ run.variant }}
{{ data.totals.total_sales }}
{% for row in data.summary %}
    {{ row.region }}
{% endfor %}
```

The row variable belongs to the loop. Change the collection reference in
an existing loop and leave its local variable and field expressions alone.
Use `{{ data.totals["Total Sales"] }}` for a field containing spaces.

### Global constraints

- `data` contains only available, directly connected table outputs for this
  report, period and variant. Use exact local keys, including case. No
  report prefix, alias field, extra connection or saved binding map.
- Preserve `report_name`, `partition`, `run.variant` and future `run` fields.
  Date and quarter work can ship independently. Keep `data` workbook-only.
- Preserve table versus single-row semantics, native types, private field
  restrictions, missing-output policies, partial publication and diagnostics.
  Keep physical table names in SQL, checks, fingerprints and run history.
- Keep the editor defaults `inputs.<name>` and `processed.<name>`, custom
  destinations and externally controlled dbt aliases. No YAML change, automatic
  workbook rewrites, extra queries per alias or changes to the writer.

### Review focus

1. The asset, dbt model and destination can all differ. Only the asset
   supplies the key after `data.` (D1).
2. A failed input can still have a previous run's rows on
   disk. Neither path may expose them (D1).
3. An existing DuckDB schema called `data` can make an old expression select
   the wrong producer. Detect ambiguity before binding values (D1).
4. An asset rename changes references in external XLSX files. Show the
   affected report nodes before accepting the rename (D2).
5. A dbt destination or dynamic header may be unknown until a successful
   run. The loop name is known immediately. Stale columns stay hidden (D2).

## D1 - Bind direct inputs once

**Files** - `src/report_workbench/components/excel_report.py`,
`src/report_workbench/components/report.py`, `tests/components/test_excel_report.py`,
`tests/components/test_report_component.py` and
`tests/outputs/test_partial_publication.py`.

**Interface** - Keep `ExcelReportStep._context(workspace) -> dict`. Add
`validate_template_input(asset_name: str, table: str) -> tuple[str, str]`
beside `template_table` for checks requiring both names. Return the validated
schema and relation. Use it at definition load and when the actual relation
is known at render time.

- [ ] Extend the report-only dbt alias test. Name the step `regional`, keep
  model `summary` and destination `processed.regional_sales`. Render
  `{{ data.regional.amount }}` and `{{ processed.regional_sales.amount }}`
  in adjacent cells. Reopen the XLSX and assert both equal numeric `77`.
  Assert neither `summary` nor `regional_sales` is a key in `context["data"]`.
- [ ] In `ExcelReportTest`, use the existing sales fixture to check a loop
  over `data.raw` yields 12 and 38, `data.summary.total` yields 50 and
  `data.info["sales amount"]` yields 7. Assert object identity between
  each new and legacy value. Cover empty lists, a one-record list, zero
  and two rows for single-row output, and no connections without a database.
  Verify an indirect input stays hidden even when its table exists. Render
  the same template for two variants with distinct values and assert that
  `run.variant` and `data` always refer to the same run.
- [ ] Add a partial run with one valid producer and a stale or failed
  producer whose previous table still exists. Assert both names for the
  unavailable producer are absent. Verify preserve, blank and error policies,
  partial filename, strict blocking and protection of the last complete file.
- [ ] Add tests for the compatibility rules below, including a dbt relation
  discovered at runtime and the same inputs connected in reverse order.
  Run the focused command and confirm the new paths fail before implementation.

```powershell
uv run python -m unittest tests.components.test_excel_report tests.components.test_report_component tests.outputs.test_partial_publication -v
```

- [ ] Initialize an empty `data` mapping before the no-input return. Keep the
  existing input plan filter, physical table validation and row-count checks.
  Load each result once, then assign the same list or record to both paths.
  Preserve duplicate physical table detection. Never look up a missing asset
  by searching the database for a similarly named relation.
- [ ] Apply these compatibility rules to workbook inputs only.

| Existing configuration | Proposed behavior |
| --- | --- |
| `summary` writes `processed.regional_sales` | Resolve both `data.summary` and `processed.regional_sales`. |
| `sales` writes `data.sales` | Bind once. The two paths are identical. |
| `raw` writes `data.sales` | Block this workbook connection with an actionable error. Reserve `data` for exact asset names even when `sales` is absent or failed. Show the producer, destination and how to migrate. |
| `_internal` writes `inputs.sales` | Keep the legacy expression available. The writer forbids private members. Explain that a public asset name is needed for a `data` expression. |
| A schema or relation already forbidden by `template_table` | Preserve the current validation error. |

  Validate declared destinations before filtering unavailable inputs. Check
  resolved dbt destinations and any known plan table names before binding.
  A mismatch under the literal `data` schema is a deliberate compatibility
  exception. Check saved reports for it before rollout. No implicit fallback
  from a missing `data` key to a physical table.

- [ ] Rerun the focused command. Expect all tests to pass, including the
  original schema-based fixtures. Commit the renderer and coverage together.

## D2 - Make the canvas name visible in Excel authoring

**Files** - Under `frontend/src/`, update
`components/available-tables.component.ts` and its HTML,
`components/name-dialog.component.ts` and its HTML, and
`lib/workbench.js`. Test in `frontend/tests/app.test.mjs`.

**Interface** - Extend `AvailableTablesComponent.describe(id)` with
`reference: string` for the workbook path. Keep `name` as the physical
table for schema discovery and existing selectors. Pass
`affectedReports: string[]` in the rename dialog request.

- [ ] Extend the connected-tables and individual-values tests. Verify the
  clipboard receives `{% for row in data.raw %}`, `{{ row.region }}`,
  `{{ data.raw.balance }}` and `{{ data.raw["Total Assets"] }}` for their
  respective shapes. Assert the destination stays visible as secondary text.
  Verify disconnect removes the entry and saving adds no binding fields.
- [ ] Test a dbt step with no declared destination before its first run.
  Allow copying its loop immediately. Keep unknown columns pending, and
  reject stale schema metadata after a destination, period or variant change.
  Check private names and conflicting `data` destinations show guidance
  instead of offering an unusable expression.
- [ ] Test renaming `summary` to `regional_sales` with two direct report
  consumers and one indirect report. Expect only the two direct consumers
  in the warning. Verify cancel keeps the old name and confirm updates
  dependencies and copied references while preserving SQL, model and target.
  Run `npm --prefix frontend test` and confirm the new assertions fail.
- [ ] Lead each Available tables entry with `data.<id>`. Show destination,
  shape and status below it. Generate loops and single-row references from
  `reference`, keeping row expressions, quoting and private-column rules.
  Separate availability of a loop from availability of discovered columns.
- [ ] In `rename(node)`, collect direct `excel_report` consumers from
  `depends_on`. When present, preview the change in the existing dialog,
  for example, “Update data.summary to data.regional_sales in the templates
  for monthly_report and audit_report. Workbench updates connections only.”
  For private names, explain the restriction. Never edit XLSX files or
  retain old asset keys as aliases. A destination-only edit leaves the
  public path unchanged.
- [ ] Add a renderer regression for a renamed producer with the same physical
  destination. The new key resolves, the old key follows the missing-output
  policy, and the legacy physical path still works. If renaming would make
  an existing `data.sales` destination conflict, show the D1 error before
  save and explain how to change the destination first.
- [ ] Rerun `npm --prefix frontend test`. Expect the build and jsdom suite
  to pass. Check the generated UI changes belong to this feature before
  committing the frontend increment.

## D3 - Migrate the examples and demonstrate the upgrade

**Files** - Under `src/report_workbench/examples/`, update
`monthly_sales/build_template.py`, both example `template.xlsx` files and
`single_row_report/README.md`. Update `README.md`, `docs/REPORTS.md`,
`docs/UI.md`, `docs/WORKBENCH-MIGRATION.md` and `CHANGELOG.md`.

- [ ] In `tests/integration/test_monthly_sales.py`, check the three loop
  paths are `data.summary`, `data.product_catalog` and `data.regional_targets`,
  plus `data.totals.total_sales` in B5. In
  `tests/integration/test_single_row_report_example.py`, check all three
  fields use `data.selected_region`. Update preserved-tag expectations in
  `tests/runtime/test_ui.py` and `tests/outputs/test_partial_publication.py`.
  Keep explicit legacy fixtures and physical SQL assertions. Confirm the
  new example tests fail against the old templates.
- [ ] Regenerate monthly sales with
  `uv run python src/report_workbench/examples/monthly_sales/build_template.py`.
  Edit only the three authored expressions in the bundled single-row workbook.
  Reopen both files and check styles, worksheet names, native numbers and
  formulas. Leave all user workbooks and example SQL untouched.
- [ ] Document the upgrade using `processed.regional_sales` to `data.summary`.
  Look up the connected producer before replacing a path. Preserve loop
  variables. For conflicting physical `data` destinations, either align the
  asset key after checking dependencies or move the destination to another
  schema and update dependent SQL and legacy tags. Test in an isolated copy
  with delivery disabled. Keep ordinary legacy paths supported without
  scheduling their removal.
- [ ] Run the full checks below. Confirm monthly sales totals and the North
  example's 1,250 actual, 1,000 target and 250 variance are unchanged.
  Commit the bundled workbooks, expectations and migration guidance together.

```powershell
uv run python -m unittest discover -s tests -t . -v
uv run ruff check src tests
uv run ruff format --check src tests
uv run ty check src tests
npm --prefix frontend test
```

**Release check** - Start with the tag `data.summary` in Excel, find
`summary` on the canvas, copy its loop from Available tables and render the
same results after redirecting the producer to an equivalent destination.
Verify a rename warns before saving and a stale input never supplies old data.

**Separate follow-up** - Consider moving destination overrides into Advanced
and inferring omitted model and table settings in YAML. That changes how
saved definitions and external dbt projects resolve names. It is independent
of exposing the asset key to Excel.
