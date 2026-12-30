"""The time words of a typed follow-up question, read in code (briefing_reader.followup_window)."""

from __future__ import annotations

import unittest
from datetime import datetime

from briefing_reader.followup_window import MAX_WINDOW_DAYS, only_filler, split_window, window_days

SUNDAY = datetime(2026, 12, 20, 10, 0)       # a Sunday


class WindowDaysTests(unittest.TestCase):
    def test_last_n_units(self) -> None:
        for text, days in (("who am I waiting on, last 3 weeks", 21), ("from the last 3 weeks", 21),
                           ("in the past 10 days", 10), ("over the last two weeks", 14), ("the last week", 7),
                           ("last month", 30), ("past 2 months", 60), ("last couple of weeks", 14),
                           ("in the last few days", 3), ("last 1 day", 1)):
            with self.subTest(text=text):
                self.assertEqual(window_days(text, SUNDAY), days)

    def test_more_than_90_days_is_90(self) -> None:
        self.assertEqual(window_days("last 6 months", SUNDAY), MAX_WINDOW_DAYS)
        self.assertEqual(window_days("past 400 days", SUNDAY), 90)

    def test_this_week_this_month_today_yesterday(self) -> None:
        self.assertEqual(window_days("this week", SUNDAY), 7)                      # Monday to Sunday
        self.assertEqual(window_days("this week", datetime(2026, 12, 21)), 1)      # a Monday
        self.assertEqual(window_days("this month", SUNDAY), 20)
        self.assertEqual(window_days("today", SUNDAY), 1)
        self.assertEqual(window_days("since yesterday", SUNDAY), 2)

    def test_since_a_weekday_or_a_date(self) -> None:
        self.assertEqual(window_days("since Monday", SUNDAY), 7)
        self.assertEqual(window_days("since Sunday", SUNDAY), 8)                   # a week ago, that Sunday
        self.assertEqual(window_days("since Dec 1", SUNDAY), 20)
        self.assertEqual(window_days("since 1 December", SUNDAY), 20)
        self.assertEqual(window_days("since March 3rd", SUNDAY), MAX_WINDOW_DAYS)  # capped
        self.assertEqual(window_days("since Dec 31", SUNDAY), MAX_WINDOW_DAYS)     # a future day is last year's
        self.assertIsNone(window_days("since Feb 31", SUNDAY))                     # not a date

    def test_no_time_words_is_none(self) -> None:
        for text in ("who am I waiting on", "any follow-ups?", "check my sent emails", "waiting on a reply from Ana",
                     "last", "weeks", ""):
            with self.subTest(text=text):
                self.assertIsNone(window_days(text, SUNDAY))

    def test_split_takes_the_phrase_out(self) -> None:
        days, rest = split_window("check my sent emails from the last 3 weeks", SUNDAY)
        self.assertEqual((days, rest), (21, "check my sent emails"))

    def test_filler(self) -> None:
        self.assertTrue(only_filler("check my sent emails"))
        self.assertFalse(only_filler("draft an email to Ana"))
        self.assertTrue(only_filler("please", polite_only=True))
        self.assertFalse(only_filler("check my emails", polite_only=True))


if __name__ == "__main__":
    unittest.main()
