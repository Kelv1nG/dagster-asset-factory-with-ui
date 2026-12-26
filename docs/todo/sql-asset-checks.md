# SQL asset checks

**Design proposal for Report Workbench.** Start with the monthly sales example.
An analyst should be able to answer both “Does the total tie out?” and “Which
regions are wrong?” without creating another transform or exporting a table.

## What the analyst sees

Select a table-producing asset, choose **Add check**, then pick **Compare a
value**, **Compare rows** or **Custom SQL**. These are editable SQL starters.
They all run the same way. Offer key, amount and tolerance fields for the
comparison starters. Show the generated query before saving. Once the analyst
edits SQL, never overwrite it silently when the starter changes.

Draw a compact dotted box under the asset. Keep the normal data arrows intact.
Show a dotted line to each comparison input only when the check is focused.
The check has no output port. Collapse multiple checks into a count on the
asset, with failures visible first.

```mermaid
flowchart TD
    R["Raw sales"] --> S["Regional sales"]
    S --> T["Totals"]
    S --> W["Excel report"]
    T --> W
    S -.- C["Sales by region · 2 mismatches"]
    R -. "compares with" .-> C
    T -.- D["Total ties out · Passed"]
    S -. "compares with" .-> D
    classDef check stroke-dasharray: 2 4
    class C,D check
```

Click a box for its SQL, failure policy, period, variant, last evaluation and
**Run check**. Show **Not run**, **Running**, **Passed**, **Failed**, **Error**
or **Stale** separately from the asset's materialization status. Show the count
and a small preview of discrepancies. For example, moving 10.00 from South to
North leaves the October total at 1,400.00 but produces two mismatches.

| Region | Actual | Expected | Difference |
| --- | ---: | ---: | ---: |
| North | 360.00 | 350.00 | +10.00 |
| South | 190.00 | 200.00 | -10.00 |

## One execution contract

**Write a query that returns only the problems.** Zero rows pass. Each returned
row is a discrepancy. Invalid SQL, unavailable inputs or a timeout mean the
check could not run. A bare `SELECT TRUE` still returns one row. Explain this
in the editor and offer a preview. A successful check creates no table, dbt
model, inspection workbook or downstream data dependency.

Use one read-only DuckDB query over the verified tables for this report,
location, period and variant. Use the existing table names from **Available
tables**. Bind the reporting window as typed dates when referenced. The end
is exclusive. Keep dbt for transformations. Checks can also run on imports in
a report with no dbt project.

### Compare a single value

Attach `total_ties_out` to `totals` and compare it with `summary`. The existing
`single_row` setting enforces output shape. This check verifies the number
inside that row. Match the demo model's rule that an empty summary totals zero.

```sql
WITH comparison AS (
    SELECT count(*) AS actual_rows, min(total_sales) AS actual,
           (SELECT coalesce(sum(sales_amount), 0)
            FROM processed.regional_sales) AS expected
    FROM processed.totals
)
SELECT actual_rows, actual, expected, actual - expected AS difference
FROM comparison
WHERE actual_rows <> 1 OR actual IS DISTINCT FROM expected
```

The aggregate always produces one candidate, even when the totals table is
empty. A missing row, duplicate row or null total cannot accidentally pass.
For a fixed control value, replace the subquery with a decimal literal and
remove the comparison dependency. For an inclusive tolerance of 0.01, keep
the row-count guard and use `actual IS NULL OR expected IS NULL OR
abs(actual - expected) > 0.01` for the value test.

### Compare two tables by key

Attach `sales_by_region` to `summary` and compare it with `raw`. Recompute
the control amounts from completed transactions in the selected period.
Group the actual side first so duplicate regions cannot multiply join rows.

```sql
WITH expected AS (
    SELECT region, sum(quantity * unit_price) AS expected_amount
    FROM inputs.sales
    WHERE transaction_date >= $partition_start
      AND transaction_date < $partition_end
      AND status = 'completed'
    GROUP BY region
), actual AS (
    SELECT region, count(*) AS actual_rows, min(sales_amount) AS actual_amount
    FROM processed.regional_sales
    GROUP BY region
)
SELECT coalesce(a.region, e.region) AS region, a.actual_rows,
       a.actual_amount AS actual, e.expected_amount AS expected,
       a.actual_amount - e.expected_amount AS difference
FROM actual a FULL OUTER JOIN expected e ON a.region = e.region
WHERE a.region IS NULL OR e.region IS NULL OR a.actual_rows <> 1
   OR a.actual_amount IS NULL OR e.expected_amount IS NULL
   OR a.actual_amount IS DISTINCT FROM e.expected_amount
```

This catches missing, extra, null, duplicate and changed regions. For duplicate
keys, the displayed minimum is diagnostic only. Two empty sets agree. If an
empty month is invalid, add a separate check using `HAVING count(*) = 0`.
For exact row equality without a key, a later starter can use `EXCEPT ALL` in
both directions to preserve duplicates. Use an independent control file when
the goal is to catch an incorrect business rule shared by both calculations.

## Proposed configuration

Add an optional `attributes.checks` mapping keyed by target step and check
name, beside `steps`. Keep SQL inline initially so each check travels with
the saved report and execution snapshot. This example uses a short rule.

```yaml
attributes:
  checks:
    summary:
      region_has_target:
        compare_with: [targets]
        on_failure: warn
        sql: |
          SELECT s.region
          FROM processed.regional_sales s
          WHERE NOT EXISTS (
              SELECT 1 FROM inputs.targets t WHERE t.sales_region = s.region
          )
```

Use step IDs for references. Validate unique names per target, known table
producers, no self-reference, and no dependency cycles introduced by blocking.
Renames update references. Flag SQL that still names an old table. Deleting
a referenced producer must surface the affected checks. Reports without
checks retain their current behavior.

## Execution and publication

Create one native Dagster `@asset_check` per rule. Use the target's asset key
and partition context, and map comparison inputs to `additional_deps`. Return
`AssetCheckResult` with the outcome and discrepancy count. Keep raw financial
rows out of Dagster logs and durable metadata. Limit the on-demand preview
to 20 rows and label it with the evaluated input revisions.

| Action | Proposed behavior |
| --- | --- |
| Run report | Evaluate all applicable checks after their inputs are ready. |
| Run asset or Run selected | Include checks on selected targets. Show checks separately from the selected asset count. Validate any reused comparison inputs. Never silently rebuild an unselected asset. |
| Run check | Verify the saved target and comparison inputs, then evaluate just this check. No import, transform, render or delivery. |
| Run only a downstream asset | Before allowing a blocking rule to be bypassed through reuse, require a matching passing result or re-evaluate it against verified inputs. If inputs are unavailable, identify what needs rebuilding. |

Start with **Warn** for the pilot. A discrepancy records a failed check with
`WARN` severity and allows publication. A technical error is a separate
execution error. Never record it as a pass.

Add **Block downstream** only after testing every publication path. A blocking
check uses `blocking=True` and `ERROR`. On failure or missing evidence, stop
affected consumers, including partial workbook recovery and delivery. Keep the
last good workbook intact. Unrelated branches remain eligible. The target
table itself has already materialized and stays available for diagnosis.
Dagster's in-run protection alone cannot cover a later render-only launch.

## Implementation order

1. **Prove the SQL contract.** Build a DuckDB evaluator with no Dagster
   dependency. Accept a single read-only query, restrict accessible relations
   to the declared inputs, disable external access and bound execution time.
   Compute the full discrepancy count with a limited sample in one consistent
   read. Test both queries above with the monthly sales fixture.
2. **Wire one warning through the stack.** Extend report load, save, copy,
   validation and snapshots. Align check references with the planned R3
   domain graph. Build checks alongside assets in `ReportComponent.build_defs`.
   Exercise explicit GraphQL `assetCheckSelection` and
   `AssetCheckEvaluationEvent` in the Workbench job, including check-only runs.
   Record evaluation history separately from materializations. A changed
   rule or input invalidates the prior verdict without invalidating a good
   table just because its check SQL changed.
3. **Add the canvas and editor.** Extend the Angular workflow canvas and
   settings panel. Verify dotted cards, focus, keyboard navigation, check-only
   runs, preview, stale results and unchanged Ctrl+click asset selection.
4. **Enforce blocking.** Test primary runs, selected runs, workbook-only
   reuse, failed-graph recovery in `_finish_failed_graph`, and delivery.
   Match evidence to the report, location, period, variant, check definition
   and exact target and comparison materializations. Test missing evaluations,
   stale tables, changed controls, cancellations and unrelated workbooks.

**Pilot acceptance test.** October passes both checks. Offset two regions by
10.00 in opposite directions. The total passes and the regional check lists
exactly the two discrepancies. Change only the total by 0.01 and verify one
scalar discrepancy. Re-run the checks without regenerating the workbook.

See [Workbench SQL models](../DBT.md), [selection and publication](../REPORTS.md),
[Dagster asset checks](https://docs.dagster.io/api/dagster/asset-checks)
and [dbt data tests](https://docs.getdbt.com/docs/build/data-tests).
