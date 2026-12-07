# Row bindings design

## Intent

An analyst who has already reduced a SQL transform to one row should bind that row once and reference its columns by name in an Excel template. The template should use `{{ selected_region.actual_sales }}` rather than a list index or three separate scalar queries.

## Approaches

- Three scalar bindings work today and enforce one cell per query, but repeat the same relation and make every new report field another configuration entry.
- One table binding with `selected_region[0]` uses the current API, but the index is unclear to analysts and silently selects the first row when more than one appears.
- A **Row** binding is the chosen approach. It makes the expected cardinality explicit, exposes a named mapping to the template, and keeps the transformation in the existing SQL node.

## Contract

Add optional `row_bindings: {name: SELECT query}` to an `excel_report` step. Existing report YAML without it remains valid. A Row binding executes through the platform's existing read-only SELECT validation and monthly query parameter handling. It must return exactly one row and at least one column. Duplicate output column names are rejected. Its columns become one template mapping: `{{ name.column }}`. A column that is not a simple template identifier can use key access unless it starts with `_`; analysts can alias columns in SQL for readable dot access.

Binding names must be valid platform identifiers, unique across Table, Row, and Scalar groups, and distinct from built-in `report_name` and `partition`. A Row name also cannot start with `_` or be one of the template expression words `true`, `false`, `none`, `null`, `and`, `or`, or `not`; the writer cannot reference those names. Keep existing Table and Scalar name behavior for compatibility. If a Row query returns zero or multiple rows, rendering fails with the binding name and expected cardinality. The previous published report remains intact on query or template failure. Table bindings continue to return lists of rows; scalar bindings continue to require one row and one column. No template-library change or new graph node is needed. The report step still declares `depends_on` for the SQL step it reads.

For the bundled example, the saved declaration is:

```yaml
row_bindings:
  selected_region: SELECT * FROM processed.selected_region
```

The Report node displays it as `Name: selected_region · Type: Row · SQL: SELECT * FROM processed.selected_region`. The template cells contain `{{ selected_region.actual_sales }}`, `{{ selected_region.sales_target }}`, and `{{ selected_region.variance }}`.

## Editor

The Report node displays a binding list. Each entry has **Name**, **Type** (Table, Row, Scalar), **SQL**, and **Remove**, plus **Add binding**. Add binding creates a Row entry with a unique suggested name and blank SQL; Save stays blocked until SQL is supplied. A Type change moves the query between the stored binding maps without changing its name or SQL. The editor validates identifiers, reserved or duplicate names, and empty SQL before Save. Invalid text remains visible for correction and is never silently saved or discarded. Older reports with Table or Scalar bindings populate the same list. If any binding map is a templated expression rather than a literal map, the binding list becomes read-only and explains that bindings must be edited in YAML. All three original map values remain untouched by unrelated UI edits.

The saved YAML and API payload continue to use three maps (`table_bindings`, `row_bindings`, `scalar_bindings`). New Report nodes start with all three empty. The template and source workbooks remain authored files; the editor does not generate placeholders or infer SQL from graph edges.

## Example and scope

Update the bundled `single_row_report` example to bind `processed.selected_region` once and render its three fields with dot access. Do not replace analyst-owned copies already in sandboxes. Update the report contract and UI guide to explain the three binding types and the one-row error. Work stays in the workbench platform and its bundled example; `excel-template-writer` and `excel-data-reader` remain unchanged.
