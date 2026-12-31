# Shared variant assets implementation plan

**Goal** — Fetch and compute once per report, location and period, then reuse verified results across accounts.

**Architecture** — Keep exact asset selection in Dagster. Full launches omit current shared nodes and record their input versions. Route shared work to _shared and use read-only DuckDB attachments at the boundary.

**Tech stack** — Python 3.12, Dagster, DuckDB, dbt-duckdb, Angular.

## Design and constraints

Use explicit scope on sources and transformations. Avoid guessing from SQL. Keep delivery workbooks per account. Require at least two variants. Use bare keys for variant directories. Explain incompatible settings in the UI without migrating anything.

## Implementation and verification

- [x] Test scope validation and paths in tests/reports/test_shared_assets.py, then implement graph rules and output routing.
- [x] Exercise a shared extraction and per-account consumers with real DuckDB and Dagster. Wire the workspace, dbt profile, checks and Excel readers.
- [x] Test reuse and invalidation. Update projections, launch selection and batch refresh policy. Verify a failed shared refresh cannot fall back to old data.
- [x] Test propagation and cancellation in the editor, then add node badges, scope controls and per-report refresh choices.
- [x] Run Python and frontend suites and document the change.

## Review focus

Check shared and local report roots, redirects, failed refresh, SQL checks and mixed selections. Never infer refresh from variant count. Keep prior work in the checkout intact.

## Verification notes

- A shared workbook source can run without an account. The first account then extracts its table. A second account reuses both for dbt, and an explicit refresh rebuilds both.
- A two-account batch pins the first account’s shared versions. A later account must fail if they have changed or are incomplete.
- Tests cover failed shared inputs, stale versions, DuckDB write rejection, preserving old variant relations and opening invalid configurations without rewriting them.
- The scope checkbox confirms changes to connected nodes. Batch review and the workflow toolbar send explicit refresh choices.
