# Workbook period paths design

## Intent

Analysts can select a workbook from a month-specific folder or filename without editing the report before each run. Named Workbook sources and direct Excel table `source_path` use the same reporting-period expressions already supported in Excel column headers.

## Behavior

- A path can contain `{{ reporting_period.calendar_end:MMDD }}`, `{{ reporting_period.business_end:MMDDYYYY }}`, or a shifted expression such as `{{ (reporting_period - 1M).calendar_end:YYYY-MM-DD }}`. Bare `{{ reporting_period:MMDD }}` remains invalid because a month has no implicit day.
- Expressions resolve from the selected run month, including historical reruns. Literal paths and existing Dagster scoped templates continue to work.
- Date expressions survive report loading, copying, and immutable run snapshots. The source fetch or direct import resolves the complete path before filesystem access. An `original` source filename follows the resolved workbook basename; custom and default published names remain unchanged.
- Runtime path collision checks and output-folder policy validation compare resolved originals and published filenames for each relevant month. Invalid path expressions identify the workbook path. A failed path resolution or missing workbook does not overwrite a prior published copy.
- The Workbook path field explains the canonical syntax, for named sources and direct imports. The ingestion guide gives a network-share example and documents the selected-month behavior.

## Scope

Reuse the restricted period-header parser. Do not evaluate arbitrary expressions or change the report configuration format. No new date grammar or frontend parser is added.
