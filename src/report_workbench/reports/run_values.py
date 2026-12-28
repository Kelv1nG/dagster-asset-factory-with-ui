"""Typed run values shared by Excel cells and restricted settings expressions."""

from calendar import monthrange
from datetime import date, timedelta

from report_workbench.domain.business_calendar import BusinessCalendar
from report_workbench.domain.periods import ReportPeriod, quarter_bounds
from report_workbench.domain.variants import validate_variant

type Fields = dict[str, str | int | date]
type RunValues = dict[str, str | Fields]


def _boundaries(start: date, last: date, calendar: BusinessCalendar) -> Fields:
    return {
        "calendar_start": start,
        "calendar_end": last,
        "business_start": calendar.on_or_after(start),
        "business_end": calendar.on_or_before(last),
    }


def _quarter(start: date, last: date, calendar: BusinessCalendar) -> Fields:
    number = (start.month - 1) // 3 + 1
    return {
        **_boundaries(start, last, calendar),
        "key": f"{start.year:04d}-Q{number}",
        "label": f"Q{number} {start.year:04d}",
        "year": start.year,
        "number": number,
    }


def run_values(
    period: ReportPeriod | date,
    variant: str | None,
    calendar: BusinessCalendar | None = None,
) -> RunValues:
    """A bare date retains the original header resolver's monthly semantics."""
    calendar = calendar if calendar is not None else BusinessCalendar()
    if isinstance(period, ReportPeriod):
        key, start, last = period.key, period.start, period.last_day
    else:
        key = period.isoformat()[:7]
        start = period.replace(day=1)
        last = period.replace(day=monthrange(period.year, period.month)[1])

    first, end = quarter_bounds(last)
    values: RunValues = {
        "period": {"key": key, **_boundaries(start, last, calendar)},
        "quarter": _quarter(first, end, calendar),
    }
    if first > date.min:
        previous = quarter_bounds(first - timedelta(days=1))
        values["previous_quarter"] = _quarter(*previous, calendar)
    if variant is not None:
        values["variant"] = validate_variant(variant)
    return values
