"""Business dates are derived without changing the report's reference date."""

import unittest
from datetime import date

from report_workbench.domain.business_calendar import BusinessCalendar


class BusinessCalendarTest(unittest.TestCase):
    def test_default_calendar_includes_weekdays_and_excludes_weekends(self):
        calendar = BusinessCalendar()
        for day in range(26, 31):
            self.assertTrue(calendar.is_business_day(date(2026, 10, day)))
        self.assertFalse(calendar.is_business_day(date(2026, 10, 31)))
        self.assertFalse(calendar.is_business_day(date(2026, 11, 1)))

    def test_on_or_before_preserves_a_business_reference_date(self):
        reference = date(2026, 10, 30)
        self.assertEqual(BusinessCalendar().on_or_before(reference), reference)

    def test_weekend_report_dates_use_friday_without_changing_the_reference(self):
        reference = date(2026, 10, 31)
        calendar = BusinessCalendar()
        self.assertEqual(calendar.on_or_before(reference), date(2026, 10, 30))
        self.assertEqual(calendar.on_or_before(date(2026, 11, 1)), date(2026, 10, 30))

    def test_supplied_holidays_are_skipped_across_a_year_boundary(self):
        calendar = BusinessCalendar(holidays=[date(2027, 1, 1), date(2026, 12, 31)])
        self.assertFalse(calendar.is_business_day(date(2027, 1, 1)))
        self.assertEqual(calendar.on_or_before(date(2027, 1, 3)), date(2026, 12, 30))

    def test_holiday_iterable_is_copied_when_the_calendar_is_created(self):
        holidays = {date(2026, 10, 30)}
        calendar = BusinessCalendar(holidays=iter(holidays))
        holidays.clear()
        self.assertEqual(calendar.on_or_before(date(2026, 10, 31)), date(2026, 10, 29))

    def test_custom_calendar_can_supply_its_own_business_day_rules(self):
        class TeamCalendar(BusinessCalendar):
            def is_business_day(self, day: date) -> bool:
                return super().is_business_day(day) and day != date(2026, 10, 30)

        self.assertEqual(
            TeamCalendar().on_or_before(date(2026, 10, 31)), date(2026, 10, 29)
        )


if __name__ == "__main__":
    unittest.main()
