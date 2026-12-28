"""Calendar periods and the keys used for report databases and outputs."""

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

PeriodType = Literal["daily", "monthly", "quarterly", "annual"]
PERIOD_PATTERN = r"^[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?|-Q[1-4])?$"


def quarter_bounds(day: date) -> tuple[date, date]:
    """Inclusive bounds, including the quarter ending on date.max."""
    first_month = ((day.month - 1) // 3) * 3 + 1
    last_month = first_month + 2
    return (
        date(day.year, first_month, 1),
        date(day.year, last_month, monthrange(day.year, last_month)[1]),
    )


@dataclass(frozen=True)
class ReportPeriod:
    key: str
    period_type: PeriodType
    start: date
    end: date

    @property
    def last_day(self) -> date:
        return self.end - timedelta(days=1)

    @classmethod
    def containing(cls, day: date, period_type: PeriodType) -> "ReportPeriod":
        year = f"{day.year:04d}"
        keys = {
            "daily": day.isoformat(),
            "monthly": f"{year}-{day.month:02d}",
            "quarterly": f"{year}-Q{(day.month - 1) // 3 + 1}",
            "annual": year,
        }
        return cls.parse(keys[period_type])

    @classmethod
    def parse(cls, key: str) -> "ReportPeriod":
        if not re.fullmatch(PERIOD_PATTERN, key):
            raise ValueError(f"Invalid report period {key!r}")
        try:
            if len(key) == 10:
                start = date.fromisoformat(key)
                return cls(key, "daily", start, start + timedelta(days=1))
            year = int(key[:4])
            if "-Q" in key:
                month = (int(key[-1]) - 1) * 3 + 1
                return cls(
                    key, "quarterly", date(year, month, 1), _shift(year, month, 3)
                )
            if len(key) == 4:
                return cls(key, "annual", date(year, 1, 1), date(year + 1, 1, 1))
            month = int(key[-2:])
            return cls(key, "monthly", date(year, month, 1), _shift(year, month, 1))
        except (ValueError, OverflowError) as error:
            raise ValueError(f"Invalid report period {key!r}") from error


def _shift(year: int, month: int, months: int) -> date:
    years, remainder = divmod(month - 1 + months, 12)
    return date(year + years, remainder + 1, 1)
