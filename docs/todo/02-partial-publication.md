# Phase 2 — Partial publication and freshness

Implemented in Workbench. See [the configuration guide](../REPORTS.md#publication-and-freshness) and [the UI guide](../UI.md#publication-settings).

## Goal

When a transformation fails, an Excel report connected to both the original
table and the transformation can still show the original data. Missing inputs
stay visible and a prior DuckDB result cannot silently fill the gap.

## Work

- [x] Record validated outputs by report location and ID, period, variant, node,
  configuration revision and input versions. Track the latest attempt separately
  from the last good output. Invalidate affected descendants when an input changes.
- [x] Distinguish successful, explicitly reused, failed, skipped and stale inputs.
  Treat a successful empty collection as available. Check reuse eligibility on
  selected-node runs. A table existing in DuckDB is insufficient evidence.
- [x] Coordinate rendering after the selected upstream attempts settle. Keep
  Dagster's normal blocking dependencies for transforms. Use a separate render
  attempt with an explicit set of eligible direct inputs if a branch failed.
  Preserve the original errors and prevent duplicate renders.
- [x] Evaluate publication readiness, completeness and retry eligibility separately.
  Partial publication defaults to all inputs optional. Retry coordination is deferred to Phase 3. Reserve per-report
  input requirements for later, since different reports may share a producer.
- [x] Replace **Output settings** with **Report settings**. Keep storage controls,
  add publication defaults and show inherited overrides on Excel nodes. Expose
  strict vs partial behaviour, missing-value policy and delivery choices.
- [x] Show missing tables, causes and renderer diagnostics in run details. Save
  partial workbooks separately from the last complete workbook. Default to
  complete-only delivery. Keep genuine template errors fatal.

## Acceptance

- [x] Seed an older successful table, fail its producer, and confirm that no old
  values leak into the partial workbook. Verify independent branches still render.
- [x] Test an empty table, a disconnected table, a missing loop, no available
  inputs, invalid directives, variants and a failed single-row validation.
- [x] Confirm that an incomplete workbook never overwrites the last complete
  result or gets delivered without an explicit policy.

Decide whether a future hard requirement can be waived at the deadline. Show
any waiver on the publication record.
