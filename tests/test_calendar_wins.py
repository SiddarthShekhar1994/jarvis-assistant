"""Bug hunt 2026-12-08, batch 1 item 1: a meeting's time is the calendar's, not the page's stale one (a call the
owner rebooked kept the page's 4:30 PM on the board while the calendar said 2:00 PM)."""

from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from briefing_reader import rundown
from briefing_reader.agenda import ORIGIN_CALENDAR, Deadline, calendar_wins
from briefing_reader.models import HEADING, Briefing, FlatLine
from briefing_reader.notion_client import parse_header

PST = timezone(timedelta(hours=-8))
NOW = datetime(2026, 12, 8, 18, 30, tzinfo=PST)
TOMORROW = date(2026, 12, 9)


def event(title: str, hour: int, minute: int = 0, day: date = TOMORROW) -> SimpleNamespace:
    start = datetime(day.year, day.month, day.day, hour, minute, tzinfo=PST)
    return SimpleNamespace(title=title, start=start, end=start + timedelta(minutes=30), all_day_start=None)


def at(hour: int, minute: int = 0, day: date = TOMORROW) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute)


STALE = Deadline("Fabrikam call with Dana Whitfield", at(16, 30), "calendar")


class CalendarWinsTests(unittest.TestCase):
    def test_rebooked_call_takes_the_calendar_time(self) -> None:
        moved = calendar_wins([STALE], [event("30 min with Dana (Owner Name)", 14)], NOW)
        self.assertEqual(moved[0].due, at(14))
        self.assertEqual(moved[0].moved_from, "4:30 PM")
        self.assertEqual(moved[0].title, STALE.title)

    def test_a_date_only_meeting_gets_the_time(self) -> None:
        moved = calendar_wins([Deadline("Interview with Contoso", TOMORROW)], [event("Contoso panel", 9, 30)], NOW)
        self.assertEqual(moved[0].due, at(9, 30))
        self.assertEqual(moved[0].moved_from, "")

    def test_same_time_is_left_alone(self) -> None:
        kept = calendar_wins([STALE], [event("Dana / owner", 16, 30)], NOW)
        self.assertEqual(kept, [STALE])

    def test_not_a_meeting_is_never_moved(self) -> None:
        form = Deadline("Fabrikam next-step form", at(17))
        self.assertEqual(calendar_wins([form], [event("Fabrikam call", 14)], NOW), [form])

    def test_kind_words_alone_are_no_match(self) -> None:
        call = Deadline("Call with the recruiter", at(16))
        self.assertEqual(calendar_wins([call], [event("Weekly team call", 11), event("30 min call", 13)], NOW), [call])

    def test_two_candidates_mean_no_change(self) -> None:
        kept = calendar_wins([STALE], [event("Dana prep", 10), event("30 min with Dana", 14)], NOW)
        self.assertEqual(kept, [STALE])

    def test_another_day_is_no_match(self) -> None:
        kept = calendar_wins([STALE], [event("30 min with Dana", 14, day=TOMORROW + timedelta(days=1))], NOW)
        self.assertEqual(kept, [STALE])

    def test_all_day_events_and_calendar_deadlines_are_skipped(self) -> None:
        all_day = SimpleNamespace(title="Dana offsite", start=None, all_day_start=TOMORROW)
        from_calendar = Deadline("Fabrikam call with Dana", at(16, 30), "Calendar", ORIGIN_CALENDAR)
        self.assertEqual(calendar_wins([STALE], [all_day], NOW), [STALE])
        self.assertEqual(calendar_wins([from_calendar], [event("Dana", 14)], NOW), [from_calendar])


def page() -> Briefing:
    header, body = parse_header([FlatLine(HEADING, "Updated: 2026-12-08 18:02 PST", 0, 0),
                                 FlatLine(HEADING, "Run: PM", 0, 0),
                                 FlatLine(HEADING, "Daily Briefing (auto)", 0, 1)])
    return Briefing("0" * 32, header, tuple(body), NOW)


class RundownUsesTheCalendarTimeTests(unittest.TestCase):
    def request(self) -> rundown.RundownRequest:
        events = rundown.calendar_entries([event("30 min with Dana", 14)])
        return rundown.build_request(page(), deadlines=(STALE,), events=events, now=NOW)

    def test_board_row_and_prompt_say_the_calendar_time(self) -> None:
        request = self.request()
        row = next(row for row in rundown.deadline_rows(request) if "Fabrikam" in row.label)
        self.assertEqual((row.date, row.time, row.moved_from), (TOMORROW, "2 PM", "4:30 PM"))
        self.assertIn("2026-12-09 14:00 | Fabrikam call with Dana Whitfield", request.prompt)
        self.assertIn("time from the calendar (the page said 4:30 PM)", request.prompt)
        self.assertNotIn("2026-12-09 16:30 | Fabrikam", request.prompt)

    def test_fallback_says_the_calendar_time(self) -> None:
        fallback = rundown.fallback_rundown(self.request(), reason="test")
        item = next(item for item in fallback.items if "Fabrikam" in item.title)
        self.assertIn("2 PM", item.when)
        self.assertNotIn("4:30", fallback.say)

    def test_prompt_tells_the_model_the_calendar_wins(self) -> None:
        self.assertIn("the calendar is right", rundown.PROMPT_FILE.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
