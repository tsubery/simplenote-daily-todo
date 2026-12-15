import unittest
from datetime import date, datetime

from simplenote_daily_todo.cli import day_ended
from simplenote_daily_todo.fincal import MarketCalendar


class DayEndedTest(unittest.TestCase):
    def test_night_run_archives_yesterday(self):
        self.assertEqual(day_ended(datetime(2026, 12, 16, 3, 7)), date(2026, 12, 15))

    def test_evening_run_archives_today(self):
        self.assertEqual(day_ended(datetime(2026, 12, 15, 22, 0)), date(2026, 12, 15))

    def test_dst_nights(self):
        # Local wall-clock times: the 23- and 25-hour days in America/Chicago still map to the day before.
        self.assertEqual(day_ended(datetime(2026, 3, 8, 3, 7)), date(2026, 3, 7))
        self.assertEqual(day_ended(datetime(2026, 11, 1, 3, 7)), date(2026, 10, 31))

    def test_year_boundary(self):
        self.assertEqual(day_ended(datetime(2027, 1, 1, 3, 7)), date(2026, 12, 31))


class MarketCalendarTest(unittest.TestCase):
    def test_weekends_need_no_request(self):
        calendar = MarketCalendar("key", base_url="http://127.0.0.1:9")  # nothing listens there
        self.assertFalse(calendar.is_open(date(2026, 12, 19)))
        self.assertFalse(calendar.is_open(date(2026, 12, 20)))


if __name__ == "__main__":
    unittest.main()
