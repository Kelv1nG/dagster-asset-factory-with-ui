# Phase 2 — Partial publication and freshness

## Goal

When a transformation fails, an Excel report connected to both the original
table and the transformation can still show the original data. Missing inputs
stay visible and a prior DuckDB result cannot silently fill the gap.

## Work

- [ ] Record validated outputs by report location and ID, period, variant, node,
  configuration revision and input versions. Track the latest attempt separately
  from the last good output. Invalidate affected descendants when an input changes.
- [ ] Distinguish successful, explicitly reused, failed, skipped and stale inputs.
  Treat a successful empty collection as available. Check reuse eligibility on
  selected-node runs. A table existing in DuckDB is insufficient evidence.
- [ ] Coordinate rendering after the selected upstream attempts settle. Keep
  Dagster's normal blocking dependencies for transforms. Use a separate render
  attempt with an explicit set of eligible direct inputs if a branch failed.
  Preserve the original errors and prevent duplicate renders.
- [ ] Evaluate publication readiness, completeness and retry eligibility separately.
  Initially allow partial publication with all inputs optional. Reserve per-report
  input requirements for later, since different reports may share a producer.
- [ ] Replace **Output settings** with **Report settings**. Keep storage controls,
  add publication defaults and show inherited overrides on Excel nodes. Expose
  strict vs partial behaviour, missing-value policy and delivery choices.
- [ ] Show missing tables, causes and renderer diagnostics in run details. Save
  partial workbooks separately from the last complete workbook. Default to
  complete-only delivery. Keep genuine template errors fatal.

## Acceptance

- [ ] Seed an older successful table, fail its producer, and confirm that no old
  values leak into the partial workbook. Verify independent branches still render.
- [ ] Test an empty table, a disconnected table, a missing loop, no available
  inputs, invalid directives, variants and a failed single-row validation.
- [ ] Confirm that an incomplete workbook never overwrites the last complete
  result or gets delivered without an explicit policy.

Decide whether a future hard requirement can be waived at the deadline. Show
any waiver on the publication record.
