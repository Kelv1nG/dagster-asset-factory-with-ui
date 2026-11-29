# Scattered tables selected by columns

The user requested a richer sample workbook with two or three tables using
different headers at scattered worksheet positions, selected by declaring columns.

## Approach

Use the existing reader's header discovery API. Three plain tabular blocks on the
Sales sheet demonstrate selection without native Excel Table names or fixed cell
ranges. Keep native `table_name` selection available for existing configurations.
Header discovery fits this request better than three more named Excel Tables,
which would leave the actual selection mechanism unchanged.

## Contract

- `excel_table` accepts exactly one selector: `table_name` or `columns`.
- `columns` is a nonempty ordered list of required logical headers. Use
  `find_tables(columns, sheet=sheet).require_one()` and `extract(match)`.
- Retain the reader's normalization, nonadjacent-column support, requested output
  order, and default two-blank-row body boundary. Missing/ambiguous matches fail;
  they must not replace existing database tables or inspection exports.
- Header selection publishes configured logical names, including when normalized
  source spelling differs; overrides use those names and retain source coordinates.
- `column_types` remains independent: it constrains selected columns' types rather
  than locating a table. Existing native-table inference behavior is preserved.
- The sample uses three plain blocks: transactions at B5:H15, product prices at
  K3:M6, and regional targets at C21:E25. Distinct headers and blank space separate
  them. A developer helper regenerates the authored source workbook with openpyxl.
- Add raw/products/targets ingestion steps, writing inputs.sales, inputs.products,
  and inputs.targets. Each selects its own headers from the same workbook.
- Summary still depends on raw, and report on summary. Extra inputs demonstrate
  discovery and inspection without introducing new business calculations.
- Preserve the ten sales transactions, October total 1400, November total 200,
  existing raw/summary/report asset keys, and report layout. The demo now has five
  assets and additional input inspection files.
- Update fixture coordinates, copy-bundle checks, examples, and current docs.
  Do not modify sibling libraries or add dependencies.

## Verification

Test real extraction of three scattered blocks, projected/reordered/nonadjacent
columns, invalid selectors, missing/ambiguous matches with preservation, native
table compatibility, and complete five-asset report materialization. Reopen source
and inspection workbooks. Run the full suite and project checks.
