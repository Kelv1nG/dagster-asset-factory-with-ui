# Report dates and business days

Open **Dates, quarters and variants** in the Excel Report settings to
copy expressions. They use the selected reporting period, even on a rerun.
For a daily report on February 26, 2026 with variant `PH`, this workbook title

```text
{{ run.variant }} | {{ run.quarter.label }} | As of {{ run.period.calendar_end | date("MMMM D, YYYY") }}
```

renders as **PH | Q1 2026 | As of February 26, 2026**.

## Infer a template from a sample path

From the repository root in PowerShell, start the
[standalone script](../tools/infer_path.py). You can also copy it anywhere
and run it with Python 3.10+ and no packages.

```powershell
.\.venv\Scripts\python.exe tools\infer_path.py
```

At `Path >`, paste a path and press **Enter**. Explorer's **Copy as path**
works with the surrounding quotes. The prompt stays open for the next path.
Type `exit` or press **Ctrl+C** to finish.

On Windows, each changed suggestion replaces your clipboard so you can paste
it directly into Workbench. Start with `--no-copy` to leave the clipboard alone.
The script infers the month separately for each path unless you start it with
`--period YYYY-MM` to use one report month for the whole session.

For a single result, pass a quoted path directly. This skips automatic copying.

```powershell
.\.venv\Scripts\python.exe tools\infer_path.py '2018/assdsfsdfsdf/file_20261001_20261031.xlsx'
```

The two dates point to October 2026. The script keeps the unrelated year
folder and prints this suggestion for a monthly report.

```text
2018/assdsfsdfsdf/file_{{ reporting_period.calendar_start:YYYYMMDD }}_{{ reporting_period.calendar_end:YYYYMMDD }}.xlsx
```

You can also pipe in one line. This example explicitly sends the result back
to the clipboard. Notes go to standard error.

```powershell
Get-Clipboard -Raw | .\.venv\Scripts\python.exe tools\infer_path.py | Set-Clipboard
```

The script recognizes numeric dates such as `20261031`, `10-31-2026` and
`31.10.2026`, year-month values such as `202610` or `2026\10`, and years
from 1900 through 2099. It uses the latest clear month boundary, falling
back to a year-month value, and expresses other months as offsets.
Use `--period 2026-10` to set the report month or help interpret an ambiguous
date such as `01-10-2026`.

Review the suggestion before saving. Calendar boundaries take priority when
they coincide with business boundaries. Business dates assume Monday through
Friday. Unresolved dates, mid-month dates and existing placeholders stay
literal. A numeric identifier that looks like a date may also be converted.

## Choose a date

Every group below has a `key` and four date fields. The example uses
February 2026 as a **monthly** period and a weekday calendar.

| Group | Key | `calendar_start` | `calendar_end` | `business_start` | `business_end` |
| --- | --- | --- | --- | --- | --- |
| `run.period` | 2026-02 | Feb 1 | Feb 28 | Feb 2 | Feb 27 |
| `run.quarter` | 2026-Q1 | Jan 1 | Mar 31 | Jan 1 | Mar 31 |
| `run.previous_quarter` | 2025-Q4 | Oct 1 | Dec 31 | Oct 1 | Dec 31 |

Calendar end is inclusive. SQL's `partition_end` remains exclusive.
The period's last calendar day determines the quarter, so an annual
report uses Q4. Both quarter groups also provide `year`, `number` and
`label`. Combine them with text to customize the display.

| Expression | Result |
| --- | --- |
| `{{ run.quarter.label }}` | Q1 2026 |
| `{{ run.quarter.number }}Q{{ run.quarter.year }}` | 1Q2026 |
| `{{ run.previous_quarter.key }}` | 2025-Q4 |
| `{{ run.previous_quarter.calendar_end \| date("MMM D, YYYY") }}` | Dec 31, 2025 |

Business start moves forward and business end moves backward to the nearest
business day. For a daily report on a weekend those days can fall outside
the selected period. The default calendar excludes weekends only.

## Choose a format

For a native Excel date, put `{{ run.period.calendar_end }}` alone in a
cell and set its number format to a date. Excel can then sort the dates
and use them in formulas. A cell formatted as General may show a serial number.
In settings, an unfiltered date produces ISO text such as `2026-02-26`.

For text, append `| date("...")`. These examples use the daily report above.

| Format | Text |
| --- | --- |
| `MMMM D, YYYY` | February 26, 2026 |
| `MMM D, YYYY` | Feb 26, 2026 |
| `MM-DD-YYYY` | 02-26-2026 |
| `D/M/YY` | 26/2/26 |
| `DDDD, MMMM D, YYYY` | Thursday, February 26, 2026 |
| `MMM YYYY` | Feb 2026 |
| `YYYYMMDD` | 20260226 |

Use `M` or `MM` for unpadded or padded months, `MMM` or `MMMM` for abbreviated
or full English month names. Use `D`, `DD`, `DDD`, `DDDD` for the day number,
padded day number, short weekday or full weekday. Years use `YY` or `YYYY`.
Fields are case-insensitive. In workbooks the filter also accepts typed
dates from data, such as `{{ row.trade_date | date("MMM D, YYYY") }}`.
Convert date strings to dates upstream.

## Use the same expressions in settings

Runtime settings include workbook source paths, Excel selectors and headers,
Outlook subject and attachment patterns, API parameter values and Excel
output filenames. For example, the daily report above produces
`Exposure_PH_2026-Q1_20260226.xlsx` with this setting.

```yaml
output_filename: 'Exposure_{{ run.variant }}_{{ run.quarter.key }}_{{ run.period.calendar_end | date("YYYYMMDD") }}.xlsx'
```

Use filename-safe separators. Settings accept the listed run fields and
one quoted date filter on a date field. Existing
[reporting_period expressions and month offsets](INGESTION.md) still work
in settings. Output folder layout tokens and SQL parameters retain their
own syntax.

`{{ run.variant }}` gives the selected key for each individual run. If the
report has no variants, settings that reference it fail. Workbook cells
follow the configured missing-output policy.

## Business calendar for Python callers

`report_workbench.business_calendar.BusinessCalendar` provides calendar calculations
independently of file lookup, report configuration, and the UI. Monday through
Friday are business days by default. Supply an iterable of `datetime.date`
holidays to exclude additional dates; the calendar keeps a frozen copy so later
changes to the caller's collection do not change its results.

```python
from datetime import date

from report_workbench.business_calendar import BusinessCalendar

report_date = date(2026, 10, 31)
calendar = BusinessCalendar()
source_date = calendar.on_or_before(report_date)  # October 30

# Later, holidays can come from a file, database, or another provider.
calendar = BusinessCalendar(holidays=[date(2026, 10, 30)])
source_date = calendar.on_or_before(report_date)  # October 29
```

`is_business_day(day)` checks a date. `on_or_before(reference)` includes the
reference itself when it is a business day, otherwise searches backward. Both
use dates without time zones or times of day. A subclass can override
`is_business_day` to consult a different calendar provider.
