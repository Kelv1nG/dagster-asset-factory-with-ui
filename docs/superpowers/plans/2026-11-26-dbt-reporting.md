# Minimal dbt Report Bundle Implementation Plan

> Use superpowers:executing-plans with TDD and final independent review.

**Goal:** One minimal report folder with Dagster YAML, a dbt SQL model, and Excel files.
**Spec:** [Revised design](../specs/2026-11-26-dbt-reporting-design.md).
**Architecture:** Preserve raw → summary → report; replace only the transformation
runner with real dbt and resolve authored paths relative to the report folder.

## Constraints

Python 3.12 and uv; no sibling-library changes; no schema.yml or dbt data tests;
no extra staging/totals models; retain partition workspaces outside the bundle;
move workbooks without modifying their binary contents; retain the workspace/ledger
because Git metadata is unavailable.

## Task 1: Bare report bundle and dbt runner

- [x] Write failing tests for real monthly dbt materialization/reruns and invalid SQL preserving results.
- [x] Move source/template/builder into the existing monthly_sales definition folder.
- [x] Replace the shared dbt scaffold with local dbt_project.yml, profiles.yml, and models/summary.sql.
- [x] Implement DbtTableComponent(report_name, asset_name, upstream_asset_keys, dbt_model, project_dir='dbt'). Resolve project_dir relative to context.path in build_defs; direct tests pass an absolute path. Use DbtCliResource.cli(...).wait(), per-invocation artifacts, manifest relation lookup, and existing inspection export.
- [x] Remove superseded SqlTableComponent and migrate its tests/helpers to real dbt.

## Task 2: Local paths, real YAML, and documentation

- [x] Write a failing copy-and-run bundle test using altered copied source/template/SQL.
- [x] Resolve relative source/template paths against context.path in component build_defs.
- [x] Change defs.yaml to source.xlsx, template.xlsx, and a summary model reference; retain renderer query bindings and three asset keys.
- [x] Rewrite current README/DBT docs and sample guide around the minimal folder; update all active sample references and runtime ignores.
- [x] Run focused tests and the full suite; dg check defs; Ruff check/format and ty.
- [x] Obtain independent review, fix important issues with regression tests, and record final verification.
