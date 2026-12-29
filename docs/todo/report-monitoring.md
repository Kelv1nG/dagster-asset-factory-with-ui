# Report monitoring

**JSON export implemented** · [Roadmap](README.md#report-monitoring) · [Design and example JSON](../superpowers/specs/2026-12-30-report-run-summaries-design.md) · [Implementation plan](../superpowers/plans/2026-12-30-report-run-summaries.md)

An analyst can open `monitoring/latest_asset_checks.json` in
Notepad and see when the full report last ran, which checks need attention
and where that run published its workbooks.

## First release - JSON summaries

- [x] Build the summary from the existing run journal and committed workbook
  receipts. Keep execution status, check results and publication outcomes
  separate. Include the report, period, variant, timestamps and launch ID.
- [x] Write indented UTF-8 JSON. Put the quality summary near the top, then
  list errors, failed checks and skipped checks before passing checks.
  Include discrepancy counts, blocking behavior and known missing inputs.
  Exclude row samples, SQL, logs and credentials.
- [x] With checks configured, save each finalized launch to `monitoring/history/<launch_id>.json`.
  Update `latest_asset_checks.json` only for the newest finalized full
  attempt in that report location, period and variant.
- [x] Respect custom output layouts and folder ownership. Surface export
  failures separately and retry without rerunning the report or delivery.
- [x] Document where analysts can find the file and how to interpret it.

## Acceptance checks

| Scenario | Expected result |
| --- | --- |
| A full run succeeds with a warning and a skipped comparison | Show success, the discrepancy count, the missing input and the published workbook path together. |
| A blocking check prevents a workbook from being published | Update the latest summary. Identify the blocked workbook and leave the previous file untouched. |
| An upstream failure triggers partial rendering | Record one launch with the execution failure and the partial workbook path. |
| A check passes on a later check-only run | Save its history. Keep the full report summary unchanged. Apply the same rule to single-asset and selected runs. |
| No checks configured | A full run clears only the previous generated latest file in this scope. Preserve history. |
| Checks configured but execution fails before evaluation | Write a summary marked `NOT_EVALUATED`. Explicitly skipped comparisons retain their missing inputs. |
| The output folder becomes available again | Repair the missing export without replacing a newer full summary with an older one. |

## Deferred

- A dashboard across reports, periods and variants. Show the latest full
  attempt, last publication and later check activity separately.
- Historical discrepancy samples and Excel exports, pending decisions on
  access, redaction and retention.
- An optional HTML view if analysts find the JSON difficult to review.
