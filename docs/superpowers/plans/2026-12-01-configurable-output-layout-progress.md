# Configurable output layout implementation record

Updated: 2026-12-02. Status: complete, with all local checks passing. Plan: [configurable output layout](2026-12-01-configurable-output-layout.md). Design approved by the user on 2026-12-01; implementation continued in the same chat and checkout.

## Implemented

- Workbench defaults to `output/{report}/{period}/{stage}`. Folder settings supports an absolute root and optional template customization, reset, and a backend-validated preview.
- Monthly and quarterly reports retain `YYYY-MM` labels and existing monthly partition variables. Quarterly SQL examples cover October–December for `2026-12` without rewriting existing SQL.
- Output policy is pinned in native snapshots and launch journals. Working databases stay at their existing paths.
- Native workers record successful file publications. Files retain explicit asset/stage/report/location/period/run identities; downloads, historical run views, and source reuse work across root/layout changes. Existing `resources` files and links remain readable.
- Source reads require a matching fetched-source receipt or scoped legacy copy. Direct extraction copies cannot impersonate a named-source fetch. Source reads and publications have separate metadata.
- Launch reservation shares the workspace mutation lock with save/copy; settings cannot change during active/preparing/uncertain execution.
- Durable `.wb-owner` directory claims identify the sandbox and report/period/stage. Unknown existing workbooks and another sandbox's folders cannot be adopted; exclusive marker creation arbitrates simultaneous first writers.
- Downloads verify the opened file's final Windows path and stream that same handle. Legacy downloads use the same guard.
- Recovery reads the receipt index once per pass and avoids resolving old destinations when all publications are already recorded.
- UI shows full asset paths, unavailable files, report-period wording, accurate footer destination, and run-specific links that update during polling. Bundled UI and concise usage/architecture docs are updated.

## Verification so far

| Check | Evidence |
| --- | --- |
| Resolver/settings and existing library/workspace/listing | 27 passed; `.cache/output-layout-task1-green.log` |
| Native full run and selected reruns after layout changes | Passed, including changed live source, existing database, new root, source-only refresh and reopening; `.cache/output-layout-review-native.log` |
| Execution cancellation/recovery/library contracts | 32 passed after review fixes; `.cache/output-layout-review-native.log` |
| Review source/ownership/locking/performance cases | 24 core cases passed; `.cache/output-layout-review-core-green.log` |
| Directory swap during download, both routes | Passed; 10 download/store/API cases; `.cache/output-layout-downloads-green.log` |
| Frontend build and behavior | 33 passed; `.cache/output-layout-ui-final.log` |
| Ruff, formatting, types | Passed on 96 Python files before final full suite |
| Full suite before review fix pass | 207 passed; `.cache/output-layout-suite-final.log` |
| Full suite after review fix pass | 219 passed in 906.632s; `.cache/output-layout-post-review-suite.log` |
| Fresh portable build | Passed with unique ID `0.1.0-20261202.1`; `.cache/output-layout-build.log` |
| Windows PowerShell 5.1 launcher | 11 passed; `.cache/output-layout-launcher-ps51.log` |
| Local delivery/update/offline/rollback | 10 passed; release `delivery-acceptance.json`; UNC not run |
| Originals, prior work, Git index/HEAD | 11 protected files unchanged; index empty; HEAD unchanged |
| Acceptance process cleanup | No task-owned acceptance processes remain |

The initial 203-test suite exposed two compatibility failures (a test adapter not forwarding snapshot kwargs, and direct native launches using non-UUID tags). Both were reproduced/fixed and independently verified before the 207-test green run. They are not outstanding failures.

## Final review and decisions

One fresh read-only reviewer assessed the change against its saved before-change files, approved design, plan, and review focus. Its first attempt hit an account usage limit before producing a review; the same review was retried after the user resumed. Six substantive findings and two initially minor findings were reproduced with failing tests, then corrected in one fix pass. No second review was dispatched.

Decisions made during execution:

- Continued through the plan under the user's explicit implementation authorization. Changes remain reviewable and reversible; no second approval round was needed.
- Reused the existing feature checkout and saved a before-change baseline. This preserves prior uncommitted work; the cost is that the work shares the checkout.
- Retained ignored evidence because no commits were authorized. The cost is extra local cache files rather than relying on nonexistent commits as the record.
- Preserved explicit component-only `storage_path`/`REPORT_STORAGE_ROOT` callers on their existing layout. Workbench uses the new policy; component-only consumers must opt into it to get the new layout.
- Treated legal roots containing braces and the inaccurate all-output-is-local footer as compatibility/UI-accuracy fixes rather than optional polish. Both directly affect the approved customization feature.
- Left unrelated pre-existing changes intact. Real UNC/SMB, manual desktop/browser, and clean analyst-PC rollout checks remain separate; the user has no test share. The cost is that share-specific acceptance cannot be claimed from these local checks.

No workbook originals were intentionally modified, files migrated, releases overwritten, branches merged, commits created, or releases published. The user's running application was not restarted.

## Local portable artifact

`dist/releases/0.1.0-20261202.1/workbench-win-x64.zip` — 230,214,616 bytes. SHA-256:

```text
1959f4f3d0505e5e3e45f22f1c65063d9ca23fe71582b4afbe8583b9e15b595a
```

Sibling files include `acceptance.json`, `manifest.json`, `release.json`,
`delivery-acceptance.json`, and `implementation-verification.json`.
Portable acceptance produced six workbooks with total 1400, reran one asset,
canceled a running query in 1.313s, reran successfully, and verified the payload
was unchanged. Engine startup was 15.656s; full report execution was 30.656s.

The first delivery attempt exposed the managed host's PowerShell 7 module paths
being inherited by a Windows PowerShell child. Actual Windows PowerShell 5.1
with standard per-process module paths passed all checks. User environment and
execution policy were not changed. No review findings remain deferred.
