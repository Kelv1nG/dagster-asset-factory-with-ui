# Scattered Table Selection Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans for inline execution.
> The user has authorized the sample and selection edits.

**Goal:** Demonstrate three scattered worksheet tables selected by their columns.

**Architecture:** Extend ExcelTableStep with an exclusive columns selector backed
by the reader's existing discovery/extraction API. Regenerate the source workbook
from a developer helper and configure three independent ingestion steps.

**Tech Stack:** Existing Python 3.12, Dagster/Pydantic, reader, openpyxl, unittest.

**Spec:** `docs/superpowers/specs/2026-11-28-scattered-tables-design.md`

## Global Constraints

- No new dependencies or sibling-library edits.
- Preserve sales records, 1400/200 monthly totals, report layout, and named selection.
- Header list selects columns; column_types constrains their types separately.
- Missing and ambiguous discovery must preserve prior published data/exports.
- Five demo assets: raw, products, targets, summary, report.

## Review Focus

- Nonadjacent/reordered selection must yield only the requested columns in order.
- A second matching header signature must fail rather than select an arbitrary table.
- Body bounds must stop before another block below the selected columns.
- Sample source coordinates and copied-bundle mutations must target real data cells.
- Native selectors and Dagster-templated column lists must remain valid.

### Task 1: Select and demonstrate scattered tables

**Files:** Modify ExcelTableStep, defs.yaml, fixture helpers and affected tests,
README and current ingestion/report docs. Create build_source.py and
tests/test_header_selection.py.

**Interfaces:** `ExcelTableStep.columns: list[str] | None = None`,
`table_name: str | None = None`, exactly one supplied. Its existing run signature
and metadata shape remain. `build_source(path: Path) -> None` creates the sample.

- [x] Add real workbook extraction, invalid selector, ambiguity/preservation, and
  native-compatibility tests. Extend sample graph/materialization expectations to
  three inputs and five assets, including additional tables/exports.
- [x] Run focused tests and confirm missing columns selection causes failure.
- [x] Implement the selector and workbook generator; regenerate source.xlsx with
  openpyxl, migrate YAML/helpers/coordinate references, and update current docs.
- [x] Run focused tests, full unittest discovery, Ruff lint/format, ty, and dg check
  defs. Inspect reopened workbooks and request one read-only code review.
- [x] Resolve material review findings with failing regression tests first; record
  final verification and finish the authorized edits in place. Git metadata is
  unavailable in this managed workspace; commits/worktrees are not available.

## Progress

- Plan/spec recorded before implementation; native/header selection semantics read
  from the sibling reader's README and SPEC. Existing annotation/report-scope edits
  are retained. Execution is inline with test-first changes.
- RED: new selection tests failed because `columns` was rejected and table_name
  was required. The extended sample graph test failed because products/targets
  were absent. Logs are in `/tmp/scattered-tables-review/`.
- GREEN: 24 focused tests pass, covering header selection/projection, native table
  compatibility, selector validation, Dagster templates, ingestion preservation,
  report-scoped configuration, and the five-asset sample graph.
- Reopened sample source: no native Excel Tables; discovered B5:H15 (10 rows),
  K3:M6 (3 rows), C21:E25 (4 rows). Headers, last records, and date/money formats
  match the documented layout. Checked-in XLSX was generated through openpyxl.
- Ruff lint, formatting, and ty pass. Full suite, final Dagster definition checks,
  and independent read-only review are running.
- Initial full suite: 48 tests pass; Dagster definition checks and static checks
  pass. Independent review found one Important issue: normalized matches retained
  source spellings, contradicting the configured logical-name/type-override contract.
- Review fix RED→GREEN: header selection now replaces only ColumnInfo.name with
  the requested name before extraction, retaining raw metadata and coordinates.
  The regression exercises header-discovered and native-backed matches, reordered
  names, exact exported headers, decimal overrides, and original-cell diagnostics.
- Review found no Critical/Minor issues and declined no behaviors. Six header
  selection tests and all static checks pass after the fix. Final full suite and
  definition validation are being rerun with this change.
- Task 1: complete. Final suite: 49 tests pass in 85.576 seconds. Dagster YAML and
  definitions validate; Ruff lint, all 27 Python files' formatting, and ty pass.
  Final logs: `/tmp/scattered-tables-review/final-tests.log` and
  `/tmp/scattered-tables-review/final-definitions.log`.
- The sole Important review finding is fixed with RED→GREEN coverage and a green
  full suite. No unresolved findings or deferred changes. Existing October and
  November totals remain 1400 and 200; all three input tables and inspection
  exports are covered by complete five-asset materializations.
