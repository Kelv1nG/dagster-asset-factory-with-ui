"""Business-day rules independent of report dates and source-file discovery."""

from collections.abc import Iterable
from datetime import date, timedelta


class BusinessCalendar:
    """A weekday calendar with optional holidays supplied by the caller.

    Override ``is_business_day`` to integrate a different calendar provider.
    """

    def __init__(self, holidays: Iterable[date] = ()) -> None:
        self.holidays = frozenset(holidays)

    def is_business_day(self, day: date) -> bool:
        """Return whether the date is a weekday outside the supplied holidays."""
        return day.weekday() < 5 and day not in self.holidays

    def on_or_after(self, reference: date) -> date:
        """Return the first business day on or after the reference."""
        day = reference
        while not self.is_business_day(day):
            day += timedelta(days=1)
        return day

    def on_or_before(self, reference: date) -> date:
        """Return the latest business day, including the reference when eligible."""
        day = reference
        while not self.is_business_day(day):
            day -= timedelta(days=1)
        return day
