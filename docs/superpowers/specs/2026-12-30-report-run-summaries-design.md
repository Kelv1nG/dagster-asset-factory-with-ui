# Report run summaries

**JSON export implemented · 30 December 2026** · [Checklist](../../todo/report-monitoring.md) · [Implementation plan](../plans/2026-12-30-report-run-summaries.md)

An analyst opening a report folder should be able to answer four questions.
When did the report run? Which workbooks did that attempt produce? Which
checks need attention? What can I do next?

## Example analyst experience

Open `latest_asset_checks.json` in a text editor without starting Workbench.
The file includes execution details and published workbook paths alongside
check results. Here is how to interpret a run with two checks needing attention.

> **Monthly Sales · 2026-10 · Account 001**
>
> Ran 29 Dec 2026 at 09:00 UTC+08:00 · 42 seconds · Full report
>
> **Execution succeeded** · **1 warning, 1 skipped** · **1 workbook published**
>
> Workbook at publication — `monthly_sales/2026-10/variant=account_001/reports/monthly_sales.xlsx`

| Asset and check | Outcome | Next step |
| --- | --- | --- |
| `totals.total_ties_out` | Warning · 3 discrepancy rows | Preview the rule against current data. |
| `processtab.compare_tab1` | Skipped · input `tab1` unavailable | Run the producer for this period and variant, then run the check. |

Use indented JSON with the quality summary and checks before asset details.
List errors, failed checks and skipped checks before passes. Include the
launch ID and revision for support. A null
count means there was no evaluation. A count of zero means the check passed.
Counts belong to individual queries and can refer to the same business rows.

## Source and scope

Workbench already stores a private JSON journal for each launch. The
[SQL check contract](../../REPORTS.md#sql-asset-checks) describes the results
visible in Run Activity. Reuse these records and committed workbook receipts.
The summaries are derived files. Deleting one cannot change run history,
asset freshness, blocking, publication, delivery or a subsequent selection.

- Cover new Workbench launches, including each batch child. Group a partial
  render recovery with its parent under the original launch ID. No summary
  for Preview, an unsaved draft or a request rejected before a journal exists.
- Summarize only the nodes and checks in that launch. A selected run can
  include blocking checks on reused ancestors. Preserve those evaluations.
- Keep the reporting period separate from execution timestamps. Retain the
  original location, period, variant, revision and output policy on retries.
  Label creation time as submission time when actual start is unavailable.
- Generate after final event collection and receipt reconciliation, including
  unsuccessful runs. A run completed while the UI is closed gets its summary
  on the next backend reconciliation. No scheduler is required.

## Files and reruns

Use the launch's output layout with the dedicated folder `monitoring` in
the stage position. For example, the default local variant folder is
`<output-root>/monthly_sales/2026-10/variant=account_001/monitoring/`.
Honor custom templates and the shared prefix. Keep these files outside the
workbook listing and delivery flow.

| File under monitoring | Contents |
| --- | --- |
| `history/<launch_id>.json` | Versioned summary for each finalized launch of a report with configured checks |
| `latest_asset_checks.json` | Most recent finalized **full report attempt** in this scope |

| Action | What changes |
| --- | --- |
| Full run succeeds with a warning | Update `latest_asset_checks.json` with the workbook and the warning together. |
| Full rerun fails before publishing | Update `latest_asset_checks.json` with no new workbook. Leave the earlier workbook and its history intact. |
| Full run publishes a partial workbook after an upstream failure | Show execution failure and identify the partial workbook by name. |
| A single asset, selection or check runs | Write its own history files only, even if the selection produces a workbook. |
| Older run is reconciled late | Fill missing history without rolling back the latest full attempt. |
| Full run with no configured checks | Remove only the previous generated latest file for this scope. Preserve history. Write no summary. |
| Failure before any check can run | Keep the configured rules visible and mark quality `NOT_EVALUATED`. |

The latest summary describes a specific attempt. A subsequent passing
check does not certify an earlier workbook. A recorded path describes the
destination at publication time. A newer run may have replaced its contents.
Print paths relative to the captured output root, with no live file links.

## Version 1 contract

Example for a full report with one nonblocking discrepancy check.

```json
{
  "schema_version": 1,
  "launch_id": "ad1ab27c410047c4aaa36fbeed686865",
  "report_id": "monthly_sales",
  "location": "local",
  "period": "2026-10",
  "variant": "account_001",
  "revision": "example-revision",
  "scope": "full",
  "execution": {
    "status": "SUCCESS",
    "submitted_at": "2026-12-29T00:59:58Z",
    "started_at": "2026-12-29T01:00:00Z",
    "ended_at": "2026-12-29T01:00:42Z",
    "duration_seconds": 42
  },
  "quality": {"status": "WARNING", "passed": 0, "warnings": 1, "blocking_failures": 0, "errors": 0, "skipped": 0},
  "checks": [
    {"target": "totals", "name": "total_ties_out", "blocking": false, "status": "FAILED", "count": 3, "missing_inputs": []}
  ],
  "nodes": {"totals": "SUCCESS", "book": "SUCCESS"},
  "outputs": [
    {"asset_id": "book", "status": "PUBLISHED", "path": "monthly_sales/2026-10/variant=account_001/reports/monthly_sales.xlsx"}
  ]
}
```

- Use UTC ISO 8601 timestamps in JSON. Missing times, duration, variant,
  unevaluated counts and absent paths are null. Preserve the journal's
  terminal execution status.
- Classify scope as `check`, `selected`, `asset` or `full` in that precedence.
  Use the original request mode even if a selection covers the entire graph.
- Keep check statuses `PASSED`, `FAILED`, `ERROR` and `SKIPPED`. Quality
  precedence is `ERROR` (query error), `FAILED` (blocking discrepancy),
  `WARNING` (nonblocking discrepancy), `INCOMPLETE` (skipped), then `PASSED`.
  Always display all nonzero counts. With no planned checks use `NOT_EVALUATED`.
  A skipped blocking rule can prevent publication without a discrepancy.
- For each in-scope Excel report show `PUBLISHED` or `PARTIAL` only with a
  matching committed receipt. Otherwise use `BLOCKED` for a confirmed gate,
  `NOT_PUBLISHED` for a known unsuccessful or skipped output, or `UNKNOWN`
  for missing evidence of a reported success. Show no outputs for check-only
  runs. Exclude inspection files, mail and delivery destinations.
- Use a field allowlist. Exclude SQL, configuration, source data, exception
  text, logs, credentials and discrepancy samples.
  Summary errors must be visible separately from the report result and
  recoverable without rerunning SQL or delivering a workbook again.

## Later decisions

1. **Historical discrepancies.** If analysts need evidence of the exact rows,
   add an explicit per-report opt-in after deciding access, redaction and
   retention. Capture the sample at evaluation time using the existing limit
   of 20 rows, 32 columns and 256 characters per cell. Record truncation and
   total count. Preview always queries current data. Old samples cannot be
   reconstructed reliably. Keep Excel export separate.
2. **Dashboard.** Reuse the same summary builder over journal and receipt
   records. Group by location, report, period and variant. Show latest full
   attempt, last publication and later check activity separately. Include
   never-run reports from the catalog. Support filtering by warnings,
   blocking failures, errors and skipped checks. The existing recent runs
   list is capped at 30 and cannot serve as the complete index.
3. **Operations.** Measure history growth before adding retention, a shared
   index, notifications or scheduled monitoring. No automatic deletion or
   bulk export of old journals in the first release.
