# Concurrent variants and shared asset preparation

**Phase 2.3 design.** Workspace settings, reservations, shared preparation
and concurrent variant scheduling are implemented. Until Outlook throttling
is available, reports with per-variant Outlook searches run one variant at a time.
[Current execution](../../ARCHITECTURE.MD#shared-assets-in-a-batch)
· [Implementation checklist](../../todo/02.3-variant-concurrency.md)

Five accounts should be able to use the same sales extract without waiting
for the first account's workbook. Prepare the shared data once per report
and period, then run as many variants as the workspace allows. Every variant
in that batch must see the same verified inputs.

## Analyst experience

Keep [Share across variants](../../REPORTS.md#share-work-across-variants),
the confirmation for connected nodes, badges and refresh choices. Sharing
stays opt-in on sources and transformations. Shared nodes can depend only
on shared nodes. Final workbooks stay per variant. There is no new YAML,
migration, dependency setting or selectable `_shared` account.

Add **Execution settings** to workspace navigation. Store positive integers
locally in the sandbox. Capture both values when creating a batch. A change
takes effect on the next new batch, including a retry. Resume retains the
original limits.

| Setting | Proposed default | What it limits |
| --- | ---: | --- |
| Maximum concurrent runs (`max_concurrent_runs`) | 3 | Active Workbench launches in this sandbox, including shared preparation. Set to 1 for sequential runs. |
| Maximum concurrent Outlook operations (`max_concurrent_outlook`) | 1 | Simultaneous mailbox searches and captures across workers in this sandbox. |

Start with 1–8 for both controls and benchmark before finalizing defaults.
One report snapshot and one reporting period may be active at a time.
A mixed batch processes reports in order. This phase leaves multi-period
batches, concurrent unrelated reports, parallel steps inside a run and
separate dbt or API limits for later.

This change applies to **All variants** and batches launched from **Reports**.
An individual **Run report** keeps its single-launch behavior, including
normal shared reuse or explicit refresh. It uses the same workspace limits.

## One report in a batch

`BatchRuns` persists the refresh request and verified versions in a separate
preparation record for each report with shared assets. A **pin** records the exact
version of each shared asset that consumers must use.

```mermaid
flowchart TD
    Start["Load saved report and period"] --> Shared{"Any shared nodes?"}
    Shared -->|No| Queue["Admit waiting variants up to the run limit"]
    Shared -->|Yes| Plan["Verify local outputs and apply refresh choice"]
    Plan --> Work{"Shared work required?"}
    Work -->|Yes| Prepare["Run only required shared nodes"]
    Work -->|No| Verify["Verify complete shared versions"]
    Prepare -->|Success| Verify
    Prepare -->|Failure| Stop["Show shared failure and block affected runs"]
    Verify -->|Invalid| Stop
    Verify -->|Valid| Pin["Save versions before launching consumers"]
    Pin --> Queue
    Queue --> Finish["Reconcile launches and refill slots until done"]
```

1. Freeze the selected variants, report location, revision, period, refresh
   choice and execution limits. Record the resolved snapshot identity before
   submitting work. Reject incompatible changes to the saved report.
2. Use [ReportGraph](../../../src/report_workbench/domain/report_graph.py)
   and [freshness rules](../../../src/report_workbench/dagster_backend/freshness.py)
   to separate reusable inputs, shared work and per-variant work.
   During preparation, `shared_selection()` returns only shared nodes that
   need work and the versions of reusable shared inputs.
3. If work is required, submit one internal `_shared` partition through
   the existing launch journal. Wait for final events, checks and receipts.
   Combine verified reused and newly produced versions. Persist the complete
   map before admitting consumers. Skip the preparation launch entirely
   when all shared data is current.
4. Submit each variant with its own launch ID and the pinned versions.
   Only per-variant nodes can materialize in this phase. For a shared-only
   graph, record reuse without an empty native run. Keep preparation visible
   separately from the count of requested variants.
5. Track every active item. Refill capacity as each finishes. Keep the
   snapshot active through cancellation, reconciliation and any render-only
   follow-up. Then advance to the next report.

For five variants and three slots, A, B and C start as soon as the inputs
are ready. If B finishes first, D can start while A and C continue.
If shared assets need work, expect one preparation run plus five variant
runs for a report with per-account work. With verified inputs, expect five.

## Refresh, recheck and reuse

A freshness check asks whether a saved output is still usable. A source
refresh reads the original data again. A SQL check evaluates a rule against
the data available to it. These actions have different costs and results.

| Action or condition | Shared behavior | Effect on variants |
| --- | --- | --- |
| No shared nodes | Skip planning shared work. | Fill available run slots immediately. |
| Ordinary batch, all outputs valid | Verify local history, settings, upstream versions and stored artifacts. Pin the results without contacting the original sources. | Run each requested variant against those versions. |
| Missing, failed, changed or stale shared node | Rebuild the affected shared nodes and their shared descendants in dependency order. Reuse intact independent branches. | Wait for a complete verified set. |
| **Refresh shared assets** | Reacquire shared sources and rebuild shared transformations once for that report, including shared mail. Ignore previously reusable results for this attempt. | All selected variants use the new results. Do not repeat the refresh per account. |
| **Run this asset** or **Run selected** | Execute the explicit selection with existing upstream requirements and normal mail caching. A shared-only selection needs no account. | Leave unselected consumers untouched. Revalidate dependencies on their next run. |
| **Refresh from Outlook** or **Reread MSG** | Refresh only the chosen Mail node. Preserve [mail capture and fallback rules](../../UI.md#run-and-refresh). | Attachment nodes and dependent transforms need a subsequent run. |
| **Preview** or **Run check** | Read verified inputs. Preview creates no run. Run check records a check-only evaluation. Neither action fetches a source or rebuilds a table. | A missing input needs a rebuild. Rechecking alone cannot fix it. |
| Resume a paused batch | Reconcile launch IDs and verify saved pins. Continue unfinished work with the original refresh decision. | Never repeat an accepted refresh or rerun completed variants. |
| **Retry failed** | Create a new batch using the latest saved report. Revalidate shared state and default to reuse unless refresh is explicitly selected again. | Review failed or blocked variants only. Rerun all accounts together if they must share a newly corrected version. |

**Example.** A shared workbook feeds a shared table and then per-account SQL.
Changing the shared extraction rebuilds the table from the verified workbook.
Changing only account SQL leaves both shared inputs reusable. If the upstream
team replaces the original workbook at the same path, local verification
cannot discover that correction. Choose **Refresh shared assets**.

### SQL checks and failures

- Run checks on materialized shared targets during preparation. Preserve
  [blocking checks on reused ancestors](../../REPORTS.md#sql-asset-checks)
  for each downstream variant that consumes a checked ancestor. A shared
  blocking check may therefore run more than once even though its table
  was built once. Reusing that table alone does not rerun warning checks.
  Keep checks that require account data on per-variant targets.
- A warning discrepancy allows downstream execution. Preserve the skipped
  warning result for missing external comparisons. A blocking failure
  prevents affected publication, including partial renders and delivery.
  Distinguish a query error from a discrepancy.
- A failed or canceled preparation cannot supply a complete pin. Show one
  shared cause and identify affected variants as blocked, without inventing
  failed native launches. Preserve previous files for inspection. Never
  substitute an earlier version to complete a failed refresh.
- If a pin fails validation before launch or when read, stop affected work,
  prevent publication from invalid inputs and explain how to retry together.
  Never rebuild shared data midway through a batch. A variant-local failure
  leaves other variants eligible. Keep successful outputs and their provenance.

## Coordination and recovery

**Run capacity.** Keep one unfinished batch per sandbox. Reserve capacity
atomically before submission, keyed by location, report, period and variant.
Reject duplicate writers even across revisions. Serialize snapshot activation
and submissions as needed while native workers overlap. Keep manual runs
and mixed selections exclusive with a running batch. Guard edits, previews
and manual refreshes while they could conflict with reserved work.

**Shared storage.** Give preparation exclusive write access to `_shared`.
Protect it from writes until all consumers release it, including between
launches. Each worker writes only its own DuckDB database, dbt artifacts,
receipts and workbook destinations. Use [read-only attachments](../../../src/report_workbench/execution/shared_tables.py)
for shared data. Check output and delivery collisions before concurrent writes.
A version record alone cannot prevent a concurrent overwrite.

**Outlook.** Coordinate permits across worker processes, including the
preparation run. Hold a permit only for a live search or capture. Cached
reads, local MSG parsing, extraction, SQL and rendering need none. A waiting
worker retains its run slot. Support cancellation while waiting and reclaim
capacity on timeout, failure or worker exit after the operation has stopped.

**Restart.** Journal the preparation launch ID, state, refresh intent,
pinned versions and each variant launch ID before depending on them.
Keep unknown submissions reserved until reconciled against Dagster. On
reopen, pause new admissions, reconcile all in-flight launches and require
**Resume batch** for waiting work. A changed snapshot or lost version
requires a new reviewed batch. For older paused batches, retain the original
sequential path and first-variant pins until completion.

**Monitoring.** Show shared preparation, reuse, failure and the reason for
waiting separately from each account's status. Show occupied run slots and
distinguish waiting for capacity from waiting for Outlook. Canceling one
variant should leave its siblings running. Keep shared diagnostics accessible
from affected variants and record the versions each consumed.
