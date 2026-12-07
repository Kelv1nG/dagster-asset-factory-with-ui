# Reporting-period Header Expressions Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan inline. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Select Excel table columns whose headers contain dates relative to the selected reporting period.

**Architecture:** Parse a restricted expression language in the report layer. Defer these expressions during Dagster loading, then resolve header names and override keys before discovery.

**Tech Stack:** Python 3.12, Dagster, unittest, existing BusinessCalendar, Svelte.

**Spec:** `docs/superpowers/specs/2026-12-04-period-header-expressions-design.md`

## Global Constraints

- No new dependencies or changes to excel-data-reader.
- The selected monthly partition is the reference, independent of execution time.
- Keep existing scoped templates, literal/native selection, and failure preservation working.
- Default business calendar is weekdays; no holiday-configuration UI in this change.

## Review Focus

- Eager Jinja parsing must not consume runtime expressions, including headers from scoped lists.
- Calendar shift must precede business adjustment, including leap years and year boundaries.
- Malformed expressions and formats must fail explicitly without expression evaluation.
- Resolved selector/override collisions must fail before replacing existing data.
- The same configured step must work for multiple reporting periods without mutation.

### Task 1: Parser and ingestion

**Files:** Create `src/report_workbench/period_headers.py` and `tests/test_period_headers.py`; modify `src/report_workbench/components/excel_table.py` and `tests/test_header_selection.py`.

**Interfaces:** `resolve_period_header(header: str, reporting_period: date, calendar: BusinessCalendar | None = None) -> str`; `resolve_header_templates(context, value)` for the field-specific Dagster resolver.

- [x] Write tests for literal/multiple placeholders, both rules, signed offsets, leap/year boundaries, injected holidays, malformed syntax/formats/ranges, and non-evaluation.
- [x] Add real Excel/DuckDB tests for resolved names/types across periods, scoped/Dagster-loaded selectors, collision rejection, and preservation of previous results on failure.
- [x] Run these tests and confirm failures demonstrate the missing behavior.
- [x] Implement the parser, deferred resolver and ingestion integration.
- [x] Run targeted tests until passing.

### Task 2: Documentation and verification

**Files:** Modify `docs/INGESTION.md` and `frontend/src/components/SettingField.svelte`; rebuild bundled UI assets.

- [x] Document grammar, formats, calendar defaults, output names and override-key examples; add a typed example to header help.
- [x] Run Python unittest discovery, Ruff lint/format, type checks and frontend tests/build.
- [x] Review the diff against the spec and report results and any limitations. Leave changes in the current checkout for review.

## Progress record

- Reused the clean existing feature checkout; no new worktree or commits requested.
- Red: new workbook tests failed on unresolved date text; Dagster loading failed
  on `1M`; duplicate/diagnostic assertions failed before implementation.
- Green: all 18 parser/header tests pass. Existing scoped collection templates
  also pass. Ruff lint/format and ty checks pass.
- Definition validation passes. Frontend build and all 38 frontend tests pass.
- Independent reviewer found no actionable issues. All 240 Python tests pass
  (`python -m unittest discover -s tests -v`, 561 seconds).
- The initial uv cache location was unwritable; commands use a local UV_CACHE_DIR.
  A sandboxed existing materialization test stalled and was stopped; the full
  suite runs with local subprocess/socket access through approved escalation.
