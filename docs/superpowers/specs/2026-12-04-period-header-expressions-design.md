# Reporting-period header expressions

Users type date expressions directly into `excel_table.columns`, for example
`my HEADER {{ (reporting_period - 1M).business_end:MMDDYYYY }} - {{ reporting_period.business_end:MMDDYYYY }}`.
The selected monthly partition is the reference, independent of execution time.

## Approaches and decision

Named current/previous-month placeholders were considered, but "current" was
ambiguous for historical runs. Natural-language expressions were also considered.
The user chose explicit period arithmetic: shift a reporting period by an integer
number of months, choose `business_end` or `calendar_end`, then format the date.
The user authorized implementation of this syntax in the conversation.

## Contract

- Support `reporting_period` and `(reporting_period +/- nM)` with whitespace.
  Shift the month first, then choose its end date. Support year boundaries and leap years.
- Require `:<format>` using `YYYY`, `YY`, `MM`, `DD` and separators `/`, `-`, `.`,
  spaces, or underscores. Tokens may be combined, e.g. `MMDDYYYY` or `YYYY-MM`.
  Reject unknown expressions, malformed delimiters, unsupported formats and out-of-range dates.
- Resolve in the report layer at execution, before Excel table discovery. Do not
  modify excel-data-reader or introduce arbitrary expression evaluation.
- Preserve reporting-period placeholders during Dagster configuration loading,
  while retaining existing scoped templates for columns and type overrides.
- Resolved names become the DuckDB and inspection workbook headers, consistent
  with existing header selection. Resolve `column_types` keys too; reject collisions.
- Use the existing `BusinessCalendar`, defaulting to weekdays. The helper accepts
  an injected calendar for supplied holidays/custom calendars; this change does not
  add calendar configuration or a holiday-provider UI.
- Keep literal headers, native Excel Tables, source coordinates, and failure
  preservation working. Errors identify the original header and bad placeholder.
- Document the syntax and add a short example to the existing header-field help.

## Implementation choices

A small, allowlisted parser lives in `period_headers.py`. A field-specific Dagster
resolver protects runtime expressions from its Jinja pass. The table step resolves
selectors and override keys using `workspace.partition_start` and retains the
original configuration for subsequent reporting periods. No new dependencies.
