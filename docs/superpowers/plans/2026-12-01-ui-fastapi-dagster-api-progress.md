# Native Dagster integration verification

Branch: `codex/ui-fastapi-dagster-api-integration`. Implementation and local
verification completed on December 1, 2026. No commits, live deployment changes,
or previous archive replacement were made. Delivery publication used disposable
test feeds only.

## Delivered behavior

- The custom UI calls FastAPI; the workspace delegates execution to a private
  native Dagster GraphQL service. Dagster's UI is not needed.
- Run report selects the whole graph. Run this asset selects one source,
  extraction, SQL, or rendering asset for the chosen month.
- Dirty drafts save before execution. Local/shared identity and revision checks
  remain intact. Immutable definitions are pinned during an execution.
- Cancel run requests native safe termination. Uncertain cancellation keeps a
  visible warning and offers Retry cancel. Polling and cancellation reconcile
  serially, preserving journal cursors and avoiding duplicate requests.
- Unknown launch responses reconcile by a unique submission tag, without retrying
  the launch. Recovery of a stopped owner requires its recorded process identity,
  empty Windows Job, and matching native generation tag.
- Final events are consumed before dependent-only asset reuse; interrupted inputs
  require rebuilding. Untouched monthly asset statuses remain visible. Captured
  logs continue through their last diagnostic while displayed text stays bounded.
- Existing outputs and legacy history remain available. Temporary workbook files
  are excluded from downloads, including while atomic replacement is in progress.

## Evidence

The execution ledger is `.cache/ui-fastapi-dagster-api-progress.md`; the saved
baseline manifest is `.cache/ui-fastapi-dagster-api-baseline/manifest.json`.
All 59 baseline files were independently hash-verified after implementation.

| Check | Evidence |
| --- | --- |
| Full Python suite | 186/186 passed in 581.467 seconds: `.cache/native-verified-suite.log`. |
| Frontend | 28/28 passed, including asset selection, dirty save, stale polls, cancellation and retry. |
| Lint, formatting, types | Ruff check, Ruff format check and ty check passed for `src tests`. |
| Definitions | `uv run --locked dg check defs` passed with isolated `DAGSTER_HOME`. |
| Real native execution | Full report, summary-only rerun, real dbt cancellation, owner crash/recovery and rerun passed. |
| Python assets | Source-only run, cancellation checkpoints in extraction/render assets, and successful reruns passed. |
| Browser | Full report, SQL edit and summary-only run, cancel, rerun, output links and offline `/docs` verified. |
| Windows ownership | Root crash, unrelated-tree isolation, job termination and descendant-handle waits passed. |
| Launcher | 11/11 passed on final `.6`, including real installation and cache reuse. |
| Portable runtime | `0.1.0-20261201.6` passed real relocation, build identity, full/selected runs, cancellation and rerun, six outputs/1400 total, and payload hashes. |
| Two-release delivery | All 10 local checks passed for `.5` to `.6`; receipt: `dist/releases/0.1.0-20261201.6/delivery-acceptance.json`. |
| Original workbooks | No tracked `.xlsx` changes. |
| Process cleanup | No remaining app, native service host, webserver or dbt processes in the final process inventory. |

The one independent review used a fresh reviewer. Its three important findings
were reproduced with failing tests and fixed: final-event reuse gating, complete
compute-log drainage, and cancellation/polling races. Later final-event pagination
coverage also verified that success before cancellation stays reusable.

## Decisions and limits

1. Use a Windows execution ledger and hash-preserved baseline instead of Bash
   helper scripts or commits. This omits helper-generated commit accounting;
   explicit command receipts provide the record.
2. Bring dbt interruption cleanup forward into feasibility testing. Bounded waits
   and own-child cleanup were needed for Windows cancellation; real dbt reruns
   and the regression suite cover the risk to normal execution.
3. Use the first 24 digest characters for snapshot directories and verify the
   full digest in metadata. This avoids a reproduced Windows path-length failure;
   a disk-key collision fails explicitly instead of reusing another snapshot.
4. Use mark-canceled recovery only after proving the old owner/tree stopped and
   checking its generation tag. Live cancellation always uses safe termination.
   Unprovable ownership leaves recovery blocked rather than certifying stopped work.
5. The reviewer did not repeat portable acceptance. The implementer owns that
   gate and records actual runtime, launcher and delivery receipts below; source
   tests alone cannot establish that the package starts.
6. Allow 300 seconds for the once-per-install import probe. A fresh ZIP's probe
   completed in 147.672 seconds, exceeding the old 90-second limit. A broken
   installation can therefore take longer to fail. Cached launches skip this
   probe; app/backend readiness limits remain 90/75 seconds.
7. Treat legacy terminal cancellation as required API compatibility rather than
   optional polish. Exact historical lookup returns its terminal state without a
   native mutation. Native cancel gains one small journal read; this preserves
   the promised idempotent response for users exploring `/docs`.

The legacy terminal-cancel finding was regraded as a required compatibility fix:
the agreed API contract promises the historical terminal state. A failing-then-
passing regression now verifies the response and absence of native mutation.
No review findings remain deferred.

Multi-selection, scheduling, queues and remote execution remain outside this
increment. Real UNC/SMB acceptance is pending because no test share was available.
Manual desktop-shortcut/default-browser checks and an analyst PC without developer
tools or internet remain rollout checks, separate from local portable acceptance.
Existing deployment bootstraps are preserved by publication and need a separate
refresh before rollout of this branch's updated launcher limits.

## Timing receipts

On this PC, the source feasibility check measured service readiness at 6.390
seconds and repeated launch-to-first-asset times of 2.827–3.278 seconds. These are
startup overhead measurements, excluding the asset's processing time.

| Portable build | Engine start | Whole report | Summary-only | Cancel |
| --- | ---: | ---: | ---: | ---: |
| Previous worker build `0.1.0-20261129.5` | Not recorded | Not recorded | Unsupported | Unsupported |
| Native `0.1.0-20261201.3` | 11.703 s | 20.422 s | 15.063 s | 1.266 s |
| Final `0.1.0-20261201.6` | 12.266 s | 22.109 s | 16.031 s | 1.297 s |

Native build `.3` passed relocated full-report, selected rerun, cancellation and
rerun acceptance, verified six workbooks and total 1400, and left the runtime
unchanged. The final build additionally includes the last pagination correction.
These timings do not establish a speedup over the previous worker architecture;
Dagster still creates per-run workers. First-install verification is separate.

Final archive: `dist/releases/0.1.0-20261201.6/workbench-win-x64.zip`,
230,201,743 bytes (219.54 MiB). SHA-256:
`9fac36ce99bc1441cc108b078d38f2ae368a509c4a0d424ae1fd4fb1efe94167`.
The sibling `acceptance.json` and `manifest.json` are the native receipts.
`delivery-acceptance.json` records the 10 local deployment checks, and
`implementation-verification.json` records the final receipt/hash audit.
