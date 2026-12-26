# Excel Column Pattern Implementation Plan

> **For agentic workers:** Use `superpowers:executing-plans` to implement this plan task by task. Steps use checkboxes for tracking.

**Goal** Let users describe the ordered worksheet columns to extract in the existing **Import workbook data** node, including data columns with blank headers and blank-header spacers.

**Architecture** Add **Exact column layout** to the node's existing extraction-method selector. Store the ordered entries in `defs.yaml` and let `excel-data-reader` match the physical layout. Reuse the current source, body rules, type overrides, DuckDB destination, and inspection export.

**Tech stack** Angular, Dagster/Pydantic, `excel-data-reader`, DuckDB, OpenPyXL.

**Spec** [Proposed behavior](#proposed-behavior) in this plan.

## Proposed behavior

The extraction methods are **Excel Table** for a workbook-authored table, **Column headers** for the current flexible header lookup, and **Exact column layout** for a contiguous left-to-right layout that can appear anywhere on the selected worksheet. Existing `table_name` and `columns` definitions keep their current interpretation. A step selects exactly one method.

The pattern editor lives under **How to extract**. Each card represents one worksheet column, with a type selector, a name field when needed, and a remove button on one line. The type selector fits its selected label. Drag cards to reorder them, or focus a card and press Alt+Up or Alt+Down. **Add column** adds another card.

| Entry | Name | Result |
| --- | --- | --- |
| Capture blank | `someId` | Keep this column as `someId` |
| Skip blank | | Omit this column |
| Skip blank | | Omit this column |
| Match header | `definedcol1` | Keep the column with this header |
| Match header | `definedcol2` | Keep the column with this header |

Both blank-header entries require an empty cell in the header row. Values beneath a spacer are allowed and ignored. If the workbook literally has a header named `someId`, its entry uses **Match header**. At least one **Match header** entry is required to locate the pattern. Selected output names must be nonempty and unique under the reader's header normalization. Reporting-period placeholders in names use the existing resolution rules. Each capture supplies a name for body markers and type overrides, and spacers are omitted from the output count, marker choices, DuckDB columns, and inspection workbook.

Proposed `defs.yaml` shape for the five entries:

```yaml
column_pattern:
  - {type: capture, name: someId}
  - {type: skip_blank}
  - {type: skip_blank}
  - {type: header, name: definedcol1}
  - {type: header, name: definedcol2}
```

Save and reload preserve the order and entry types. Switching between methods preserves the user's inactive entries for the current editing session and writes only the active selector. When opened from a plain header list, an untouched pattern starts with those headers as **Match header** entries. The UI indicates that matching now requires adjacent columns. Switching between the two header methods keeps the body settings and asks for a new marker column if the previous choice no longer belongs to the active selection. Native Excel Tables retain their authored bounds and Workbench's current rejection of custom body boundaries for them.

## Implementation

### 1. Connect the report configuration to the reader

Files: `src/report_workbench/components/excel_table.py`, `tests/test_header_selection.py`.

- [x] Add a `ColumnPatternEntry` model. Use `type: Literal["header", "capture", "skip_blank"]` and `name: str | None`. Reject unknown fields, require the name for `header` and `capture`, and require no name for `skip_blank`.
- [x] Add `ExcelTableStep.column_pattern` as an optional nonempty list of `ColumnPatternEntry`. Validate one selector, at least one named header, and unique normalized output names. Resolve name templates on the existing run path and recheck output names after resolution. Continue accepting Dagster expressions in the existing `columns` field.
- [x] Translate the active pattern into header strings, `Capture(name)`, and `SkipBlank()` in order and pass it to `TableQuery(column_pattern=...)`. Use the existing body policies and `require_one()`. Derive output and marker names from the selected entries in order, excluding spacers. Keep original workbook coordinates and configured output names through extraction. Include the pattern and reader error in failure messages.
- [x] Verify Dagster YAML resolution, ordered DuckDB and inspection-workbook output, markers and type overrides on captured columns, missing headers, occupied spacers, repeated matches, and names that become duplicates after period resolution in `tests.test_header_selection`.

### 2. Add the pattern editor to the current inspector

Files: `frontend/src/components/node-settings.component.html`, `frontend/src/components/node-settings.component.ts`, `frontend/src/components/node-settings.component.css`, `frontend/src/lib/settings.js`, `frontend/src/lib/workbench.js`, `frontend/tests/app.test.mjs`.

- [x] Extend `excelSelectionMode(settings)` and `fieldsFor(node)` to recognize `column_pattern`. Add the ordered editor under **How to extract**, with draggable cards, keyboard reordering, remove buttons, and inline validation for incomplete rows. Show the number of selected output columns in the summary.
- [x] Route pattern edits through the existing settings update and draft validation flow. Preserve inactive selector drafts when toggling modes. Reuse the **Body rules** disclosure for both header methods, derive marker choices from named and captured entries, and clear an invalidated choice when its output is removed. Continue using the existing save payload and API.
- [x] Verify editing, moving, saving, and reloading the five-entry example in the compiled frontend tests. Verify method switching, rejection of incomplete patterns, and marker options in `npm --prefix frontend test`.

### 3. Document and verify release readiness

Files: `docs/INGESTION.md`, `docs/REPORTS.md`, `docs/PACKAGING.md`, `src/report_workbench/packaging_smoke.py`, `tests/test_release_build.py`.

- [x] Document the three editor row types, their YAML form, and how pattern matching and body rules work from a user's perspective.
- [x] Add a bundled-reader capability check that constructs `TableQuery(column_pattern=(Capture("id"), SkipBlank(), "header"))`. Help maintainers identify an older sibling checkout even if the reader's version string matches. Extend the release smoke test to cover the check.
- [x] Run `tests.test_release_build`. Verify the real report API round trip and materialize the persisted definitions with Dagster. Inspect the output workbook and run the existing `columns`-based report tests.
