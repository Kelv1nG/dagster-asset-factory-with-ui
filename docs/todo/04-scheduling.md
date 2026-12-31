# Phase 4 — Scheduling and unattended execution

## Goal

Start the Phase 3 coordinator from a saved schedule. Multiple schedules can
target one shared report without changing its definition or creating duplicate
deliveries across analysts.

## Work

- [ ] Check the target report's schema before each scheduled occurrence. If
  incompatible, record the reason and skip that occurrence without modifying
  the definition or interrupting unrelated schedules.
- [ ] Add **Schedules** beside **Reports** and **Run history**. Show enabled state,
  owner, report, next start, deadline, cutoff and last outcome. Support creating,
  editing, pausing, running now and previewing upcoming periods.
- [ ] Store schedules separately from shared definitions. Specify location, report,
  variants, recurrence, timezone, business calendar, reporting-period offset,
  collection start, deadline, cutoff and missed-run policy. Validate the timeline
  including overnight windows and daylight-saving transitions.
- [ ] Resolve the period and variants once per occurrence. Record a unique
  occurrence key per schedule, intended start and variant. Use the same
  [workspace limits and shared preparation](02.3-variant-concurrency.md)
  as manual batches. Prevent duplicate launches after restarts.
- [ ] Decide how the runner stays available with the UI closed. Evaluate Windows
  Task Scheduler, a resident process and Dagster's daemon against local workspace
  ownership, Outlook sessions, access to shared folders and offline operation.
- [ ] Expose workspace defaults for timezone and notifications. Report a missed
  window, unavailable runner or delivery failure clearly. Make schedule ownership
  explicit so two machines cannot silently deliver the same occurrence.

## Acceptance

- [ ] Test a first-business-day schedule for the previous month across year-end,
  a holiday, clock changes, a sleeping machine and a restart after cutoff.
- [ ] Verify overlapping schedules and manual runs are queued predictably.
  Replaying the same trigger must not create another cycle or delivery.
- [ ] Exercise unattended launch with a closed editor, disconnected share and
  unavailable Outlook session. Verify the same publication rules as manual cycles.

## Next milestone

After scheduling is complete, review the [stable configuration baseline](stable-configuration-baseline.md)
before declaring report schema v1.0.
