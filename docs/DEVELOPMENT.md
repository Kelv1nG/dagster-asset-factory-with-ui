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

## Documentation lifecycle

| Location | What belongs here |
| --- | --- |
| [README](../README.md) and `docs/` | Current behavior, setup, [architecture](ARCHITECTURE.MD), contracts and [upgrade instructions](WORKBENCH-MIGRATION.md) |
| [Roadmap](todo/README.md) | Open decisions, acceptance criteria and deferred work |
| `docs/superpowers/plans/` | Active implementation tasks |
| `docs/superpowers/specs/` | Active designs and explicitly deferred designs linked from the roadmap |
| [Changelog](../CHANGELOG.md) | Shipped features, breaking changes, migration links and relevant commit or PR IDs |

Before implementation, mark proposed behavior as planned. When a feature
ships, update the applicable guides, examples and tests. Record the change
in the changelog and transfer unfinished decisions to the roadmap. Remove
completed plans and superseded specs once their useful details are preserved.
Check links and references in scripts before removing files. Git retains
committed versions. Preserve any unique local notes before removing a draft.

The [historical records](history/) retained from the initial cleanup include
deployment evidence and earlier design decisions. Their checklists describe
the work at the time. Use the roadmap to decide what remains open.
To inspect a removed tracked file, run `git log --all -- path/to/file.md`
and `git show <commit>:path/to/file.md` with a commit that contains it.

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

## Pull requests

### PR titles

Use `<type>: <description>` with one lowercase prefix and a space after the
colon. Start the description with an action verb and name what changes.

| Prefix | Use for | Example title |
| --- | --- | --- |
| `feat:` | New capabilities | `feat: run report variants concurrently` |
| `fix:` | Incorrect behavior | `fix: preserve drawings on static Excel sheets` |
| `refactor:` | Internal restructuring that preserves behavior | `refactor: separate batch planning from Dagster submission` |
| `docs:` | Documentation only | `docs: explain how to name pull requests` |
| `test:` | Adding or updating tests only | `test: cover retries after Outlook timeouts` |
| `perf:` | Speed or resource improvements | `perf: reduce memory use during workbook extraction` |
| `build:` | Dependencies, builds or packaging | `build: update the Windows installer dependencies` |
| `ci:` | Automated checks or delivery workflows | `ci: validate Dagster definitions on pull requests` |
| `chore:` | Other repository maintenance | `chore: ignore local profiling logs` |
| `revert:` | Undoing an earlier change | `revert: restore sequential variant execution` |

Choose the prefix that describes the PR's main purpose. A bug fix with
regression tests is still `fix:`. If a PR only reorganizes existing code,
use `refactor:` even when it is part of a larger feature. Put roadmap IDs
and phase numbers in the description so the title stands on its own.

### PR descriptions

Use the [pull request template](../.github/pull_request_template.md) for every
PR, including drafts, documentation changes and PRs created through the CLI
or API. Always include both sections in the PR description.

- **Breaking changes** — Identify who is affected, what worked before and
  what changes after the upgrade. If nothing breaks, write **None.**
- **Migration** — Give numbered steps to update affected reports, settings
  or integrations and explain how to verify the result. Link to the relevant
  [upgrade guide](WORKBENCH-MIGRATION.md) section when available. If there
  is no direct migration, describe the workaround or required rebuild.
  If no action is needed, write **No migration required.**

For example, a PR that removes a report setting should name the old setting,
show its replacement and explain how to validate an updated report.

## Python package conventions

Use the [repository map](ARCHITECTURE.MD#repository-map) to find the package
that owns a change. Import from that package directly. Keep `domain/` free of
third-party dependencies, I/O and application startup. Use `runtime/filesystem.py`
for shared path resolution and atomic text replacement.

Existing report YAML still names `report_workbench.components.report.ReportComponent`.
Workplace code can keep importing `report_workbench.addons`,
`report_workbench.report_workspace` and `report_workbench.business_calendar`.
The package also searches `_compat/` for older flat imports. Those aliases share
the same module objects as the current implementations. Add new code in the
owning package and keep compatibility files free of application logic.

Group tests by responsibility under `tests/`. Put reusable fixtures in
`tests/support/` so tests can run independently. To run a focused group,
use `uv run python -m unittest discover -s tests/domain -t . -v`.

## Checks

```bash
uv sync --locked
uv run python -m unittest discover -s tests -t . -v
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
