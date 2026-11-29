# Execution ledger — docs/superpowers/plans/2026-11-26-monthly-sales-poc.md

- Plan approved for execution by the user.
- Baseline: one existing graph test passes.
- Ruling: Work in the supplied directory without commits or worktrees because `.git` is empty and read-only. Git-dependent skill bookkeeping is replaced by this ledger; changes remain directly reviewable in the workspace.
- Pre-flight: tasks 2–4 consume task 1's workspace paths and monthly partition window; no interface conflicts.
- Pre-flight: task 3 consumes task 2's inspection export helper; task 4 reads the tables written by tasks 2–3 and calls the existing template writer API; no interface conflicts.
- Ruling: With network unavailable, seed uv's writable temporary cache and lock from existing local registry metadata, then run `uv lock --offline` and `uv sync --offline --locked`. The resulting lock retains normal registry URLs and portable relative sibling paths; no cache paths enter project configuration.
- Task 1: complete — workspace tests RED→GREEN; full suite 3/3 passes; offline locked dependency sync succeeds.
- Ruling: Source snapshots use `<asset_name>_source.xlsx` instead of a shared `source.xlsx`, preventing separate ingestion components from overwriting each other's source copies. The illustrative filename changes; the input/processed/report layout stays intact.
- Task 2: complete — ingestion tests RED→GREEN; full suite 6/6 passes, including invalid numeric input retaining the previous table.
- Task 3: complete — SQL tests RED→GREEN; full suite 8/8 passes, covering monthly isolation, reruns, invalid queries, and destination preservation.
- Task 4: complete — renderer, real report YAML, template, documentation, and full graph integration verified; initial 13/13 tests and `dg check defs` pass. Browser walkthrough substituted as recorded below.
- Empty-result check: the writer's documented behavior retains one blank formatted repeat row. Updated the test's incorrect assumption that an empty repeat removes that row; zero total and successful report generation remain required.

- Resume: recovered the existing implementation and ledger; tasks 1–3 were not reimplemented.
- Task 4: Ruling: substitute in-process materialization and fresh native YAML loading for the interactive browser walkthrough — `dg dev --port 3000` cannot bind its local gRPC Unix socket in this restricted environment (`Operation not permitted`) — UI startup and clicking through materialization remain unverified outside this environment.
- Task 4: demo: materialized October (1400) and November (200) into `workspaces/monthly_sales/2026-10` and `2026-11`; a temporary YAML copy without the completed-status filter produced October 1500 when only summary/report were selected. Restored the authored baseline to 1400. Reopened the configured sandbox instance and confirmed successful persistent run history; source workbook, template, and authored YAML bytes stayed unchanged.
- Final review: separate read-only reviewer inspected the complete implementation against the plan and verified that the YAML's implicit asset job uses the in-process executor. One Important finding: DuckDB silently rounds fractional integers and fixed decimals instead of rejecting incompatible source values.
- Final: fixed lossy numeric ingestion — `test_lossy_numeric_input_is_rejected_without_replacing_data` failed for numeric/text fractional quantities and excess decimal places before the fix, then passed. Conversion validation now reports data row and column and preserves the existing table and inspection export. Full suite 14/14 passes.
- Final: minor (deferred): the staged source snapshot reflects the latest attempt, including rejected inputs; the previous committed table and inspection copy remain intact. Documented in README.
- Final: minor (deferred): inspection export rescans worksheet cells per row and can be slow for large inputs; acceptable for this small POC, documented in README.
- Final: Ruling: deployment-dependent remote-share access and launchers outside the sandbox coordinator remain outside this local POC — the approved scope accepts visible local/mounted paths and serial sandbox runs — these deployment behaviors need verification before broader use.
- Final verification: `UV_CACHE_DIR=/tmp/monthly-sales-uv-cache uv run --offline --locked python -m unittest discover -s tests -v` → 14 tests, OK; `DAGSTER_HOME="$PWD/sandbox" UV_CACHE_DIR=/tmp/monthly-sales-uv-cache uv run --offline --locked dg check defs` → YAML validated and definitions loaded; post-fix demo smoke → 1400 / 200 / 1500 / 1400 with successful persistent history.
- Finish: preserve all deliverables and this ledger in the supplied workspace; Git metadata remains unavailable, so no commit, merge, push, or worktree cleanup is applicable.
