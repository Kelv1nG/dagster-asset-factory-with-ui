# Development

## Sources of truth

- [Report configuration contract](REPORTS.md): report identity, named steps,
  local dependencies, and migration from standalone components.
- [Excel ingestion contract](INGESTION.md): inference, overrides, and failure behavior.
- [Minimal dbt contract](DBT.md): report-local model execution and runtime artifacts.
- [README](../README.md): supported analyst workflow and runnable examples.
- `pyproject.toml` and `uv.lock`: dependencies and pinned development environment.
- The sibling libraries' `SPEC.md` and `AGENTS.md`: reader and renderer contracts.

Document a public behavior change before implementing it. Keep examples, tests,
and the specification consistent with the final behavior. Historical plans record
the decisions that produced a change; they do not supersede the current contract.

## Workflow

1. Read the relevant specifications and repository instructions. Use the applicable
   superpowers skills for design, planning, test-driven implementation, review,
   and verification; keep a recoverable progress record for multi-step work.
2. Use CPython 3.12 and `uv`. Add dependencies with `uv add`, update `uv.lock`, and
   execute project commands with `uv run`.
3. Write the smallest contract test that reproduces a missing behavior; observe it
   fail before implementation. Prefer real reader, Polars, DuckDB, and writer calls.
4. Keep inference and SQL preparation in this integration. Preserve the sibling
   libraries' public API boundaries and the source coordinates supplied by the reader.
5. Build narrow temporary workbook fixtures programmatically. Never patch checked-in
   XLSX ZIP/XML or binary files by hand. Reopen outputs and assert values and types;
   check presentation when a change affects rendering or styles.
6. Verify failures preserve previously published results. Run focused tests, then the
   full project suite and definition validation before handoff.
7. Review the complete change; report checks, limitations, and documentation links.

This project uses `unittest`; the sibling libraries use pytest. Keep the existing
test runner here. Ruff and ty are declared in the development dependency group;
run the checks after synchronizing the environment.

## Checks

```bash
uv sync --locked
uv run python -m unittest discover -s tests -v
DAGSTER_HOME="$PWD/sandbox" uv run dg check defs
uv run ruff check src tests
uv run ruff format --check src tests
uv run ty check src tests
```

For inference changes, inspect both the Polars schema/scalars and persisted DuckDB
types, rows, ordering, and null values. Assert the final workbook after save/reload
for the representative report graph. A floating-point inference test does not
establish exact decimal arithmetic or parity with desktop Excel calculations.

The sandbox requires permission to bind local gRPC sockets. When the execution
environment prohibits this, report that browser verification is unavailable and
run the real definitions in process instead.
