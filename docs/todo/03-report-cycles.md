# Phase 3 — Report cycles, retries and revisions

## Goal

Group multiple Dagster attempts and workbook revisions under one reporting
cycle. Allow a manual cycle before adding a scheduler.

## Work

- [ ] Apply the [Phase 2.1 compatibility check](../REPORTS.md#configuration-versions)
  before starting or resuming a cycle. Surface incompatible configurations for
  manual correction and exclude them from automatic retries.
- [ ] Persist the cycle ID, report revision, location, period, variant, window,
  policy snapshot, attempts, eligible input versions and publications. Reconcile
  interrupted or ambiguous attempts before resubmitting. Never retry a cancelled
  cycle automatically.
- [ ] Reuse the [Phase 2.2 selection rules](02.2-selective-asset-execution.md)
  for automatic retries. Apply cycle policy to failed branches and affected
  descendants, including previously partial reports. Reuse verified independent
  results and retain the original cycle scope.
- [ ] Put retry defaults in **Report settings → Execution**. Let each node inherit,
  disable or override interval, maximum attempts and eligible failure types.
  Retry temporary unavailability. Surface invalid SQL, invalid templates and
  cardinality errors for correction. Allow a missing email to be retryable.
- [ ] Track collection start, publication deadline and cutoff independently.
  Publish early on completion when enabled. At the deadline publish the best
  eligible result even if a retry is running. Reserve time for rendering and
  isolate validated inputs from active writes. Respect [Phase 2.3 reservations
  and shared versions](02.3-variant-concurrency.md) when attempts overlap.
- [ ] After the deadline, coalesce arrivals and successes. Regenerate only when
  eligible inputs change. Stop retries on complete publication or cutoff.
  Track a failed render separately from a cycle closed incomplete.
- [ ] Show the current cycle, attempts, next retry, missing inputs and downloadable
  revisions under **Runs**. Offer **Retry now**, **Publish now** and **Stop cycle**.
  Support complete-only, deadline-only and deadline-plus-updates delivery.
  Deduplicate delivery by publication and destination.

## Acceptance

- [ ] With a simulated clock, start at 07:00, publish partial at 09:00, accept
  inventory at 09:40, publish the completed revision and stop before noon.
- [ ] Verify early success, a slow retry crossing the deadline, simultaneous
  arrivals, no changes, permanent absence at cutoff, restart and cancellation.
- [ ] Confirm retries retain the original period and variant. A configuration
  edit must be explicit about starting a new revision and invalidating old data.

Decide how to handle a job still running at cutoff and how long to retain revisions.
