# Polars inference design

The user approved inference by default with optional column overrides, and requested
documentation-first work following the sibling Excel libraries' conventions.

The current ingestion component requires a complete type map and inserts Python
rows into a declared DuckDB schema. Replace this with reader records → eager Polars
DataFrame → registered Arrow-backed DuckDB relation. Infer across every row and
retain every source column. Keep `column_types` as optional DuckDB-style overrides
for compatibility, including lossless numeric validation. The normative behavior
is in [INGESTION.md](../../INGESTION.md).

## Approaches

- **Chosen in conversation:** Polars constructs the typed frame; DuckDB persists it.
  This retains the custom reader's named-table extraction and the user's prior flow.
- DuckDB's Excel reader can infer directly, but would bypass the existing reader.
- Keep mandatory schema declarations: predictable, but conflicts with the requested
  default and forces analysts to specify every column.

## Scope and implementation decisions

Use Python 3.12, `uv`, Polars, the Arrow PyCapsule stream interface, and existing DuckDB. Leave the sibling
libraries unchanged. Sorting, grouping, and business rounding remain SQL concerns.
Preserve source header order and names. Empty/all-null untyped columns become
VARCHAR; require overrides only when a particular type is needed. These edge-case
defaults are implementation decisions, documented explicitly for the user.

Reject invalid overrides before replacement; preserve earlier tables/exports on
validation failure. Keep report/month isolation and the current export failure
contract. Update the sample YAML to override only `unit_price`, the README, and
developer guidance. Add real integration tests rather than mocking conversion.

No renderer language, workbook layout, external discovery, concurrency, or sibling
package behavior changes are part of this task.
