# Execution ledger — docs/superpowers/plans/2026-11-26-polars-inference.md

- User approved the Polars inference flow and requested documentation as the priority.
- Documentation first: wrote INGESTION.md, DEVELOPMENT.md, the short design, and the implementation plan before changing application code.
- Ruling: use the supplied workspace and a retained ledger because .git is empty/read-only; commits and worktrees are unavailable.
- Ruling: preserve every source column and use VARCHAR for empty/all-null untyped columns; these defaults keep inference usable without inventing a numeric contract.
- Pre-flight: task 2 consumes task 1's optional-override component and registered-frame ingestion; the sample's money override retains fixed-decimal aggregation.
- Task 1: complete — missing-field and partial-map tests failed before implementation; 13 focused frame/ingestion tests and all 23 project tests pass. Registered Arrow-frame loading preserves typed values and transaction behavior.
- Ruling: use a small wrapper over Polars' public Arrow PyCapsule stream method; DuckDB 1.5's direct Polars registration imports PyArrow, unavailable in the offline cache, while its documented generic stream path works without it. Verified Int64/string registration locally before choosing this boundary; tests will cover the full supported schema. Cost: a small integration adapter instead of the optional PyArrow dependency.
- Dependency setup: network DNS is unavailable and registry metadata is incomplete. Used `uv add --frozen polars==1.43.2`, carried the exact Polars/runtime registry entries from the sibling writer's lockfile, and validate the combined portable lock with `uv sync --offline --locked`. Copied cached Polars distributions into the writable temporary uv cache; no cache paths enter project configuration.

- Task 2: complete — real-YAML schema assertion failed with the original INTEGER declaration, then passed after reducing column_types to the price override. README now links the normative ingestion contract and contributor workflow.
- Compatibility finding: Polars does not directly construct a Date column from reader datetime scalars; normalize an explicit DATE override with datetime.date() before strict construction, preserving the previous DuckDB ingestion behavior.
- Quality checks: use cached Ruff 0.16.3 and ty 0.0.72 binaries through uv run; these tools are available locally without adding unrelated dev dependencies.

- Final review: a separate read-only reviewer identified four Important findings in the original implementation. All were fixed in one review pass with failing regressions observed before fixes:
  - Normalize every supported override explicitly: DATE rejects numeric epoch casts and accepts ISO/native dates; BOOLEAN uses zero/nonzero and supported text semantics; DOUBLE rejects temporal values; VARCHAR formats supported temporal/Boolean scalars. Regression tests verify values persisted through DuckDB, with source-cell errors on invalid inputs.
  - Null-column fallback uses exact Series names, preventing `*` and `^price$` headers from selecting and corrupting neighboring columns. The new special-header regression failed, then passed.
  - Return the validated, quantized Decimal so excess trailing zeros do not falsely exceed Decimal128 precision. The 38-digit DECIMAL(38,0) text regression failed, then passed through Polars and DuckDB.
  - Store inspection headers as explicit string cells. A real component fixture with `=2+2` and `#N/A` failed (formula/error types), then passed when reopened in both formula and data-only modes.
- Documentation priority: updated the contract before normalizing additional override types; corrected the executable-test catalog to identify table_frames tests. No known inaccurate example references remain.
- Review scope: verified on the pinned local Python/Polars/DuckDB environment. Cross-platform installation and desktop Excel behavior are not established by these tests. Browser startup remains subject to the previously documented socket restriction.
- Final verification: full unittest suite 31/31, OK; Dagster component YAML validated and definitions loaded; Ruff check and format --check passed across src/tests/example_worksheets (21 Python files); ty check src/tests passed; uv lock --offline and uv sync --offline --locked passed; relative documentation links verified.
- Demo: real YAML generated October 1400 and November 200, with a temporary SQL edit yielding October 1500 before restoring 1400. Persistent history and unchanged source/template bytes were checked. The final full suite rechecked the real graph, stored types, monthly totals, reruns, and reopened report output after the review fixes.
- Finish: preserve implementation, documentation, lockfile, and ledger in the supplied workspace. No Git integration or sibling-library modifications were performed.
