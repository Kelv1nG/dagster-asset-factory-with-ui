# Polars Inference Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan task by task. Steps use checkbox syntax for tracking.

**Goal:** Infer Excel table types through Polars by default and accept optional per-column overrides.

**Architecture:** Keep named-table extraction in the reader. Convert typed records into an eager frame, register it with DuckDB, and replace the destination transactionally. Keep rendering unchanged.

**Tech Stack:** CPython 3.12, uv, Polars, Arrow PyCapsule streams, DuckDB, Dagster, the existing sibling Excel libraries.

**Spec:** [Design](../specs/2026-11-26-polars-inference-design.md) and [ingestion contract](../../INGESTION.md).

## Global constraints

- Documentation precedes code; maintain executable examples and contract-level tests.
- Use CPython 3.12 and uv; update pyproject.toml and uv.lock together.
- Do not change sibling libraries, source workbooks, or authored templates.
- Retain DuckDB-style override declarations; all extracted columns stay present.
- Preserve destination tables and inspection exports on validation failure.
- Git metadata is unavailable in this workspace; preserve changes and a progress ledger without commits or worktrees.

## Review focus

- Later fractional rows must influence inference beyond Polars' normal sample prefix.
- Empty/all-null columns retain headers and use documented types.
- Partial overrides must retain unlisted columns, order, and names containing spaces.
- Invalid integer/decimal values and invalid type declarations cannot publish rounded or truncated results.
- The real YAML pipeline must preserve monthly totals and typed numeric report output.

## Task 1: Inference and transactional DataFrame ingestion

**Files:** `src/my_project/components/excel_table.py`, new `src/my_project/table_frames.py`, `tests/test_excel_table.py`, new `tests/test_table_frames.py`, `pyproject.toml`, `uv.lock`.

**Interfaces:** `table_frame(table: TableData, column_types: dict[str, str]) -> pl.DataFrame` preserves all source columns and coordinates in diagnostics. `ExcelTableComponent.column_types` defaults to an empty mapping.

- [x] Write failing tests for omitted/empty overrides, partial money overrides, full-row inference, empty/null tables, source order/names, and invalid declarations/values preserving a previous table/export.
- [x] Run focused tests and observe missing/default/partial-inference behavior fail.
- [x] Add Polars with uv. Implement type validation, strict DataFrame construction, and transactional registered-frame loading through the public Arrow stream interface.
- [x] Run focused tests, then the full unittest suite. Expected: all pass, including the existing lossless numeric regression.

## Task 2: Analyst examples, documentation, and final verification

**Files:** `src/my_project/defs/monthly_sales/defs.yaml`, `README.md`, `docs/INGESTION.md`, `docs/DEVELOPMENT.md`, `tests/test_monthly_sales.py`.

**Interfaces:** Real YAML uses only `unit_price: DECIMAL(18,2)`; remaining columns are inferred. Existing asset keys and report paths remain the same.

- [x] Extend the real-YAML test to assert inferred BIGINT/TIMESTAMP and overridden DECIMAL input types; observe the current full schema fail that expectation.
- [x] Reduce the YAML to one override and update README examples/documentation links.
- [x] Run `uv run python -m unittest discover -s tests -v` and `DAGSTER_HOME="$PWD/sandbox" uv run dg check defs`; expect a passing suite and successful YAML/definition validation.
- [x] Run available quality tools, review the whole change with a fresh reviewer, fix important findings with regression tests, and record results and limitations in the ledger.
