# Excel ingestion contract

This document defines the Dagster integration's selection and type-inference behavior. Update it
before changing that public contract. The reader's [extraction specification](../../excel-data-reader/SPEC.md)
and the writer's [rendering specification](../../excel-template-writer/SPEC.md)
remain authoritative for their respective libraries.

## Read, infer, persist

The `excel_table` step selects a workbook-authored Excel Table by name, a
worksheet block by its headers or individual values beside labels. It converts the extracted, typed Python records into an
eager Polars DataFrame, then registers that frame with DuckDB and replaces the
destination table with `CREATE OR REPLACE TABLE … AS SELECT …` inside a transaction.
The public Arrow PyCapsule stream interface supplies the interchange boundary;
the PyArrow Python package is not required.

Polars determines column types; DuckDB consumes that typed frame. SQL transformations
and business rounding stay in the application. Rendering continues to receive
ordinary records and scalars from DuckDB through the existing writer API.

The integration wraps the frame's public `__arrow_c_stream__` method so DuckDB uses
its generic [Arrow stream ingestion](https://duckdb.org/docs/1.5/clients/python/data_ingestion)
path. This avoids DuckDB 1.5's special Polars registration path, which imports
PyArrow. Contract tests exercise the resulting schema and values in the pinned
environment.

## Email body tables

The `email_table` step takes one Outlook Mail source. It reads the verified
HTML revision saved for that run. Use separate steps for multiple tables.

```yaml
sources:
  close_mail:
    outlook:
      folder: Inbox
      subject: [Monthly close]
steps:
  sales:
    type: email_table
    depends_on: ["source:close_mail"]
    required_headers: [Region, Sales, Target]
    mappings:
      - source: Region
        output: region
      - source: Sales
        output: sales_amount
        data_type: DECIMAL(18,2)
    target_table: inputs.sales
```

At least one unique nonblank header is mandatory. All required headers must
match, ignoring case and whitespace differences. Omit `header_row` for
automatic detection. Set `header_row: 2` for a single row, or add
`header_row_end: 3` to combine rows 2 through 3. Start and end are inclusive
and one-based. Horizontal merges supply each child with its parent label.
Vertical merges contribute once. Nonblank labels join with `_` before
matching, mapping and occurrence selection. Data starts after the last
selected row. A multi-row header must produce unique nonblank names.
The optional `occurrence` starts at 1, counts only matching tables and is required when
multiple tables match. The selector never uses absolute table position.
Use period and variant expressions in `required_headers` and mapping
`source` fields. Every imported label must occur exactly once in the table.

Omit `mappings` to import the required headers in order. Otherwise, mappings
define the output order. Each output defaults to its resolved source label.
Cells contain text by default, with empty cells stored as null. Use the same
type declarations as workbook overrides to convert columns. The preview
shows parsed values before conversion. Matching and conversion finish
before the destination table or Excel inspection copy is replaced.

## Configuration

Named sources are fetched before table extraction. The original `sources.<name>.path`
resolves relative to the folder containing `defs.yaml`; absolute paths are also
supported. Each import uses one workbook from a named `source`, a direct
`source_path`, or a single processor in `depends_on`. Header discovery and exact
column layouts support both Excel 97-2003 BIFF (`.xls`) and OOXML (`.xlsx`).
`table_name` requires `.xlsx` because the BIFF reader cannot expose native tables.
For [typed add-ons](REPORTS.md#typed-sources-and-processing-nodes), Workbench
checks the published artifact type before opening its file.
`column_types` is optional. Omit it, or supply `{}`, to
infer every selected column. Supply exactly one of `columns`, `column_pattern`, `table_name` or `individual_values`.

```yaml
type: report_workbench.components.report.ReportComponent
attributes:
  schema_version: "0.1"
  report_id: monthly_sales
  storage_path: null
  sources:
    sales_pack:
      path: source.xlsx
      filename_mode: original
  steps:
    raw:
      type: excel_table
      source: sales_pack
      sheet: Sales
      columns: [transaction_id, transaction_date, region, product, quantity, unit_price, status]
      target_table: inputs.sales
```

`source: sales_pack` automatically depends on the monthly source-fetch asset.
With `filename_mode: original`, the fetch copies the original once to the
report's `sources/<month>/source.xlsx`; all selections read that same copy.
Use `filename_mode: custom` with `output_filename: saved-copy.xlsx` to choose a
different name for the published copy. The output filename must be a plain,
Windows-safe filename with the original `.xls` or `.xlsx` extension and no folder
path. Without a filename mode, Workbench uses the source asset name and the
original extension. Table-only reruns reuse
the latest successful fetch even if the original has changed or is unavailable.
After changing the configured filename, fetch the source again before running
its table steps. A full run includes the fetch and refreshes it.

Direct `source_path: source.xlsx` remains supported instead of `source`. It stages
an individual `<step>_source.xls` or `<step>_source.xlsx` in `sources/<month>` on each ingestion attempt. A direct step's generated
snapshot name cannot collide with a named report source's selected filename.

Original workbook paths can use the same reporting-period date expressions as
`columns`. For example, a named source can use
`'\\server\share\{{ reporting_period.calendar_end:MMDD }}\sales.xlsx'`, or a
filename can include `sales_{{ reporting_period.business_end:MMDDYYYY }}.xlsx`.
Direct `source_path` accepts the same syntax. The selected run month determines
the path, including historical reruns and shifted expressions. A source using
`filename_mode: original` publishes the resolved workbook basename for that
month; default and custom saved-copy names stay fixed. A bare expression such
as `{{ reporting_period:MMDD }}` is invalid. Choose a calendar or business start
or end explicitly. The column-header examples below describe the grammar and
supported formats.

For variant reports, use `{{ run.variant }}` in a named or direct workbook
path, Excel sheet name, Excel Table name, or configured header. For example,
`source-{{ run.variant }}.xlsx` loads `source-B.xlsx` when the variant is B.
Outlook subjects, attachment filenames, and attachment fallback paths also
accept the token. Per-variant sources keep separate workbook copies,
Outlook archives and attachment receipts. A [shared source](REPORTS.md#share-work-across-variants)
uses `_shared` for the period and cannot reference `{{ run.variant }}`.

`columns` declares the required header names, not their cell positions. The reader
finds matching headers on one row, requires a unique match by default, then
extracts only those columns in the configured order. Physical columns may be
reordered or separated by unrelated columns. Matching uses the reader's exact
normalization (case, whitespace, underscores/hyphens), without fuzzy guesses.
The configured names become DuckDB and inspection-workbook headers, so type
overrides use those same names even when the source spelling differs. Source-cell
coordinates remain available for conversion errors.

For side-by-side tables with repeated headers, select **Require consecutive
columns** under **Column headers** (`require_consecutive_columns: true` in YAML).
The selected columns must sit next to each other, with no blank or unrelated
column between them. They can appear in any order on the sheet. If two blocks
still match, the import fails as ambiguous unless an occurrence is specified.
The checkbox is off by default.

### Fetching individual values

Under **What to extract**, choose **Individual values**. Each
lookup becomes a column in one row, in configuration order. Leave the
alias empty to use the resolved anchor text as the header. Set an alias
for a stable name when the label changes by period or to distinguish
repeated labels.

```yaml
type: excel_table
source: sales_pack
sheet: Summary
individual_values:
  - anchor: Total Assets
    data_type: DECIMAL(18,2)
  - anchor: Total
    output: liabilities
    within: A1:F50
    occurrence: 3
    data_type: DECIMAL(18,2)
  - anchor: Net Assets
    output: net_assets
    row_offset: 1
    column_offset: 0
target_table: inputs.balance_sheet_summary
```

Only `anchor` is required for each lookup. It supports period and variant
expressions and uses the reader's normalized exact text match. The default
target is one column right. Positive offsets move down or right, negative
offsets move up or left. Both offsets cannot be zero.
Open **Options** for offsets, matching and data type. Output names must be
unique ignoring case. A heading with spaces works in SQL with double quotes
and in a template with `{{ inputs.balance_sheet_summary["Total Assets"] }}`.
The editor converts earlier `single_value` settings to one lookup and
preserves the original column name and type.

The optional `within` range must contain both cells. Omit `occurrence` to
require one match, or choose `first`, `last` or a number starting at 1.
Count eligible labels left to right across each row, then top to bottom.
Adding a label can shift that position. A blank or invalid target at the
chosen position fails the import without skipping to another match.
Incomplete scans, missing matches and out-of-range positions also fail.

Zero and false are valid. Formula cells use the workbook's cached value,
which may be stale. Recalculate and save in Excel if the cache is missing.
Blank cells and Excel errors fail before publication. The result is a
one-row DuckDB table for SQL checks and a single record for
direct [Excel report inputs](REPORTS.md#excel-report-inputs). Table body
settings do not apply. Inspect run metadata for each pair of cell addresses.
If any lookup fails, the previous row and inspection copy remain intact.

### Choosing between repeated tables

For a workbook-authored Excel Table, prefer its stable `table_name`. For
`columns` and `column_pattern`, open **Table selection** and optionally set
either or both fields. Omit both to keep the unique-match requirement.

```yaml
type: excel_table
source: sales_pack
sheet: Sales
columns: [ID, Amount, Region]
within: "A3:C500"
occurrence: 2
target_table: inputs.actuals
```

1. **Search within** (`within`) limits discovery, body rows and stop markers to
   an inclusive A1 rectangle on this sheet. Include the header and leave room
   for future rows. An ordinary block can be truncated at the bottom edge.
   Include the full authored bounds of a native Excel Table.
2. **Matching occurrence** (`occurrence`) counts only matching blocks inside
   that area, starting at 1, top to bottom and then left to right on the same
   row. With matches at A3:C10, A15:C25 and A30:C45, the example selects
   A15:C25. The position can change when blocks are added, removed or reordered.

An incomplete scan, missing position or overlapping matches prevents occurrence
selection. For side-by-side tables, use **Exact column layout** to avoid
combining headers across blocks, or narrow the range to the desired columns.
For stacked tables, set the correct blank-row count or scope the range to a
single section if several sections repeat the same stop marker.

### Troubleshoot a failed header search

Open the failed run's **Diagnostics** tab and look for **Header search**.
If no table matches or several tables match, Workbench shows up to three
candidate rows, the cells matching each requested header, and the reason the
search failed. A repeated header alone does not rule out a valid block.
For example, if `region` matches A12 and I12 but `deviation` appears only in
O12, check the header in G12 before importing the seven columns starting at A12.
For an exact layout, check the reported mismatch cell. For a stop marker,
check the selected marker column. Successful imports skip this extra scan.

### Body boundaries

For header-discovered blocks, two consecutive rows blank across the selected
columns end the data body by default. Set `blank_rows` to a positive integer
to change that count. For example, `blank_rows: 3` waits for three consecutive
blank rows across the selected columns. An explicit count requires a discovered
header block; it fails if selection resolves to a native Excel Table. Trailing
blank rows are excluded. This separates the sample's vertically scattered
blocks. Missing or ambiguous matches fail before destination replacement. An
empty `columns` list is invalid.

For a native Excel Table, set `table_name: SalesTransactions`. Workbench keeps
the authored table bounds and full source column order.

### Exact column layout

In the **Import workbook data** node, choose **Exact column layout** under
**Extraction method**. Each entry represents one consecutive worksheet column,
from left to right. Drag cards to change the order, or focus a card and use
Alt+Up or Alt+Down. The whole layout can move anywhere on the selected worksheet.

- **Match header** finds a named Excel header and keeps the column.
- **Capture blank** requires an empty header cell and keeps the column under the output name you enter.
- **Skip blank** requires an empty header cell and omits the column. Values underneath that header are ignored.

The pattern needs at least one named header. In `defs.yaml`, the example below
produces `someId`, `definedcol1`, and `definedcol2` in that order.

```yaml
      column_pattern:
        - {type: capture, name: someId}
        - {type: skip_blank}
        - {type: skip_blank}
        - {type: header, name: definedcol1}
        - {type: header, name: definedcol2}
```

`blank_rows` counts consecutive rows that are blank across the kept columns.
`column_types` and `marker_header` can refer to a captured name such as `someId`.
The names in the layout can use the reporting-period placeholders described below.

### Stop markers in selected columns

Set `stop_before` to exclude the marker row, or `stop_at` to include it.
Set exactly one of these fields and supply `marker_header` with a selected column
from `columns` or `column_pattern`.

```yaml
      columns: [transaction_id, region]
      stop_before: END
      marker_header: transaction_id
```

The marker is literal text. The reader compares whole text cells using the same
normalization as header matching. It searches only the selected header's physical
column, starting below the header and continuing to the worksheet's apparent
bottom. The report step offers no row range. A missing or repeated marker rejects
that header projection, including repeats farther down the worksheet. Another
matching header block can still be chosen if its projection has one valid marker.

`stop_before` trims blank selected-column rows immediately before the marker and
keeps internal blank rows. `stop_at` keeps every row through the marker. In
`stop_at` mode the marker text is part of the output and can fail a strict type
override on its column. Native Excel Tables always use their authored bounds.
Marker settings require a header-discovered block and fail for both `table_name`
selection and header selection that resolves to a native Excel Table. Configure
either `blank_rows` or a marker rule, not both.

### Reporting-period dates in column headers

Type runtime date placeholders directly into header strings:

```yaml
      columns:
        - region
        - "my HEADER {{ (reporting_period - 1M).business_end:MMDDYYYY }} - {{ reporting_period.business_end:MMDDYYYY }}"
      column_types:
        "my HEADER {{ (reporting_period - 1M).business_end:MMDDYYYY }} - {{ reporting_period.business_end:MMDDYYYY }}": DECIMAL(18,2)
```

`reporting_period` is the selected reporting month, including historical reruns;
it never refers to the machine's current date. For October 2026, the example
selects `my HEADER 09302026 - 10302026`.

Headers and paths also accept [run fields and date filters](DATES.md).
For example, `{{ run.quarter.label }}` renders as `Q4 2026` in October 2026,
and `{{ run.period.calendar_end | date("MMM D, YYYY") }}` gives `Oct 31, 2026`.

For an Excel anchor such as `Qtr Return (7/26 - 9/26)` in Q3 2026, enter
`Qtr Return ({{ run.quarter.calendar_start | date("M/YY") }} - {{ run.quarter.calendar_end | date("M/YY") }})`.

The month-offset grammar is `{{ reporting_period.<rule>:<format> }}` or
`{{ (reporting_period +/- nM).<rule>:<format> }}`. `n` is a nonnegative integer;
`M` means calendar months. Whitespace around expressions is optional. Shift to
the target month first, then choose `calendar_start`, `business_start`,
`calendar_end` or `business_end`. Without a shift, start and end refer to the
selected report period. Business dates advance from the start or move back
from the end to the nearest business day. A nonzero month shift counts from
the period's closing month. Month arithmetic crosses year boundaries and
accounts for leap years. The default business calendar excludes weekends only;
no regional holidays are assumed. The resolver helper accepts an existing
`BusinessCalendar` for callers supplying holidays or custom business-day rules.

Formats use uppercase `YYYY`, `YY`, `MM`, and `DD`, with optional `/`, `-`, `.`,
space, or `_` separators. Examples: `MMDDYYYY`, `DD/MM/YYYY`, `YYYY-MM-DD`,
`YYYY-MM`. A format must contain at least one token. Unknown tokens, unsupported
expressions, missing formats, unbalanced delimiters, and out-of-range month shifts
fail with the offending header. These placeholders do not evaluate Python or
arbitrary expressions.

Placeholders resolve in the report integration before reader discovery, not
during Dagster definition loading. Existing Dagster scoped templates still work.
Literal headers and native named-table selection keep their existing behavior.
For a marker boundary on a reporting-period column, copy the configured column
expression into `marker_header`. It resolves to the same header for each run.
Resolved names become the DuckDB and inspection-workbook headers. `column_types`
keys can use the same placeholders or the resolved text. Duplicate resolved
selectors or override keys fail before replacement, as do missing/ambiguous
matches; previous table data and inspection output are preserved.

To constrain selected columns, add `column_types` under the raw step using the
existing DuckDB type names:

```yaml
      column_types:
        quantity: INTEGER
        unit_price: DECIMAL(18,2)
```

`columns` and `column_pattern` select and order fields. `column_types` constrains their types. Type
overrides never select, drop, or reorder extracted fields. Unknown override columns
and unsupported type declarations fail. Full-column overrides remain supported.
See [report configuration](REPORTS.md) for migrating the surrounding YAML shape.

| Declaration | Polars type | DuckDB destination type |
| --- | --- | --- |
| `VARCHAR` | String | VARCHAR |
| `DATE` | Date | DATE |
| `INTEGER` | Int32 | INTEGER |
| `BIGINT` | Int64 | BIGINT |
| `DOUBLE` | Float64 | DOUBLE |
| `BOOLEAN` | Boolean | BOOLEAN |
| `DECIMAL(p,s)` | Decimal(p,s) | DECIMAL(p,s) |

Decimal precision must be 1–38 and scale must be 0–precision. Integer and decimal
overrides reject fractional integers, overflow, nonfinite values, and excess scale;
they never silently round those inputs. Integer and decimal numeric strings may
be converted when an explicit override is present. A `DATE` override explicitly
takes the date part of a Python datetime and accepts native dates or ISO date
strings. Numeric values are never treated as epoch-day dates. A `BOOLEAN` override
accepts booleans, finite numbers (zero is false, nonzero is true), and the
case-insensitive strings `true`/`false`, `t`/`f`, `yes`/`no`, `y`/`n`, and `1`/`0`.
Other values fail with source-cell diagnostics. These explicit rules preserve the
previous supported date/Boolean conversions rather than depending on Polars'
constructor-specific casts. `DOUBLE` accepts numeric scalars or numeric strings,
and rejects date/time values instead of reinterpreting them as epoch units.
`VARCHAR` converts supported scalar values to text, including ISO date/time text
and lowercase Boolean text. Other incompatible overridden values fail through
strict Polars construction.

## Excel attachments from Outlook

Connect each **Outlook Attachment** to an **Outlook Mail** source and
connect an Excel attachment to **Import workbook data**. Automatic Outlook
and manual MSG inputs share the same connections. Mail captures the requested
files when it reads the email. The HTML body is a separate download and is
not an Excel workbook input.

An import-only rerun checks the attachment checksum, attachment settings and
mail revision selected for the run. After a fresh acquisition, run the
attachment nodes before importing. For older MSG registrations, place a
manually saved MSG in Sources, set the override and run Mail and the attachment
nodes to populate the new cache.

Each requested filename must match exactly once, ignoring case. One failed
attachment leaves its previous publication intact and allows siblings to run.
If an automatic search finishes with zero matches, **Continue with attachment
fallbacks** lets each attachment check for a file in Sources or at a full UNC
path. **Fail the mail node** skips all dependent attachments. Search errors
never trigger attachment fallbacks.
See the [configuration example](REPORTS.md#outlook-mail-and-outlook-attachment-sources).

## Inference and empty data

- Scan all extracted rows (`infer_schema_length=None`), rather than a sampled prefix.
- Preserve the reader's Python values. Inference does not parse date-looking or
  number-looking strings as an application cleanup step.
- Integers normally infer Int64; fractional numbers infer Float64; Python datetimes
  infer Datetime. Use `DATE` when the destination must contain dates without time.
- Polars chooses a common type for mixed values where supported. An integer/text
  column may become String. Unsupported combinations fail explicitly; do not turn
  invalid values into null with `strict=False`.
- A column with only null values has no observable type: use String/VARCHAR unless
  overridden. An empty extracted table retains its selected headers with the same fallback.
  Supply an override when an empty column needs numeric or temporal SQL behavior.
- Native selection preserves source column names. Header selection uses the
  configured logical names and requested order. Preserve spaces and quote names when referenced in
  generated SQL. Destination schema/table names retain the existing identifier rules.
  Inspection workbook headers are stored as literal text, including names beginning
  with `=` or matching Excel error tokens such as `#N/A`.

## Numeric meaning and failure behavior

Inference describes observed values, not business intent. An inferred fractional
quantity is valid Float64 data; an `INTEGER` override makes it invalid. Ordinary
Excel floating-point values remain floating-point; fixed decimal money requires an
override or explicit SQL cast. Display formats alone do not establish a financial
scale. These rules follow the writer's [numeric fidelity notes](../../excel-template-writer/docs/handoffs/numeric-fidelity/NUMERIC_FIDELITY.md).

Complete extraction and DataFrame validation precede destination replacement.
Invalid ingestion preserves the previous DuckDB table and inspection workbook.
Errors identify the workbook, worksheet, and table name or requested columns; numeric override errors
also identify the source cell and logical data row/column where available.

Named source snapshots retain the latest successful fetch per month; a later
extraction failure does not replace them. Direct-path staging records the latest
ingestion attempt, including rejected data. Failed copies preserve the previous
complete snapshot, and originals are never overwritten. A
database commit and an inspection export are separate operations: an export error
after commit fails the asset and requires a rerun. Source workbooks and reusable
report templates are never written by ingestion.

## Executable examples

The monthly sales YAML selects three blocks from the same sheet by different
header sets, with fixed-decimal overrides for their money columns.
`tests/components/test_header_selection.py` covers scattered blocks, column projection/order,
native selection, templated selectors, and missing/ambiguous match preservation.
`tests/components/test_excel_table.py` exercises omitted and partial overrides, invalid input
preservation, and inspection exports. `tests/ingestion/test_table_frames.py` covers full-table
inference, empty/null data, literal headers, and supported override conversions.
`tests/integration/test_monthly_sales.py` loads the real YAML and verifies October/November
totals, reruns, and rendered workbook values after reopening.
