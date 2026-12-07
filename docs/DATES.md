# Report dates and business days

The report date describes the report's business reference, such as October 31.
A source may use a business date derived from that reference while the report
keeps its original date.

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

Date substitutions, wildcard file discovery, and UI date-rule controls are future
integration work; this helper does not change current report execution.
