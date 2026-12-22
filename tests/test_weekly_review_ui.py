"""Weekly review part 4: when the review shows and how it is made (briefing_reader.weekly_review_ui), its [review] settings, the Settings
> On and off switches and ActionStore.entries. Qt offscreen; the host is a stand-in (the real holder methods of ui.AppController are used
for show / close), the calendar is a fake, the files are temporary, nothing real is reached. Every name is made up.

Covered: shows on the day at or after the time and not before; once a week (also across a restart); not after Close; the catch-up at the next
open that day or the next, once; Monday 04:00 takes it away (a catch-up on a Monday: the next 04:00); the off switch and the live switch;
the spoken line once with each hold, with speak off, and not again later; a calendar read that failed or has no sign-in still shows the review
with its flag; the week's counts go to the ledger (counts only, never a title) when the week is over; nothing logged holds a title; the asked
review on any day (so far, last week, an asked review closed does not stop Sunday's); the read runs off the GUI thread and is delivered on it;
a review that fails is tried again later; the settings defaults without a [review] table.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import actions, config, config_edit, gcal, settings_switches, ui, weekly_review, weekly_review_ui
from briefing_reader.week_ledger import WeekLedger
from tests.test_config_edit import OWNER
from tests.test_next_up_say import GateCase
from tests.test_weekly_review import event, pst, row, view
from tests.ui_fakes import fonts, wait_for

_app: QApplication | None = None
ZONE = "America/Los_Angeles"
SUN = datetime(2026, 12, 13, 18, 0)             # Sunday 6 PM: the week Mon Dec 7 to Sun Dec 13 has just ended
MONDAY = date(2026, 12, 7)
UTC = timezone.utc
SECRET = "Zebra Quasar assessment"              # a title that must never reach a log or the ledger's counts


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_weekly_review_ui", "-platform", "offscreen"])
    fonts()


class FakeCalendar:
    """list_event_briefs as the app calls it: the first read of a review is last week's, the second next week's."""

    def __init__(self, last=(), upcoming=(), error: Exception | None = None) -> None:
        self.last, self.upcoming, self.error = list(last), list(upcoming), error
        self.reads: list[tuple[datetime, datetime, tuple[str, ...]]] = []
        self.threads: list[int] = []

    def list_event_briefs(self, start, end, calendars):
        self.reads.append((start, end, tuple(calendars)))
        self.threads.append(threading.get_ident())
        if self.error is not None:
            raise self.error
        return list(self.last if len(self.reads) % 2 == 1 else self.upcoming)


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.clock = [SUN]
        self.hold = ""
        self.said: list[tuple[str, str]] = []
        self.shown: list[tuple[object, object]] = []
        self.ledger = WeekLedger(self.dir, clock=lambda: datetime(2026, 11, 1, 9, 0, tzinfo=UTC))
        self.calendar = FakeCalendar(last=[event("Planning call", pst(8, 9), pst(8, 10), guests=("pat@example.test",))],
                                     upcoming=[event("Lab", pst(15, 9), pst(15, 11))])
        self.notion = view(row(1, SECRET, date(2026, 12, 9), kind="Career"))
        self.host = self.make_host()
        self.controller = self.make_controller()

    # ---- stand-ins -----------------------------------------------------------------------------------------------------------

    def make_host(self, **review_settings) -> SimpleNamespace:
        here = SimpleNamespace(
            config=SimpleNamespace(review=config.ReviewConfig(**review_settings), todo=SimpleNamespace(notion_database=""),
                                   agenda=SimpleNamespace(deadline_days=14, deadline_keywords=("exam",))),
            calendar=self.calendar, week_ledger=self.ledger, weekly_review_shown=None, weekly_review_events=None, look=None,
            standing=None, _page_deadlines=[], _agenda_events=[], _store=actions.ActionStore(self.dir / "actions.json"),
            _al=SimpleNamespace(done={}), _todo_done=SimpleNamespace(keys=lambda: frozenset()))
        here._plan_now_wall = lambda: self.clock[0]
        here._plan_zone = lambda: ZONE
        here._now = lambda: self.clock[0]
        here.todo_notion_view = lambda: self.notion
        here._coder_owner_emails = lambda: ("me@example.test",)
        here._career_daily_holds = lambda now: self.hold
        here._say_review = lambda text, key: self.said.append((key, text)) or True
        here._tell_now_group = lambda method: None
        here.show_weekly_review = lambda review, events=None: (
            self.shown.append((review, events)), ui.AppController.show_weekly_review(here, review, events))[0]
        here.close_weekly_review = lambda refresh=True: ui.AppController.close_weekly_review(here, refresh)
        return here

    def make_controller(self, host=None, **kwargs) -> weekly_review_ui.WeeklyReviewController:
        marks = kwargs.pop("marks", weekly_review_ui.Marks(self.dir / weekly_review_ui.MARKS_FILE))
        controller = weekly_review_ui.WeeklyReviewController(host or self.host, marks=marks, inline=kwargs.pop("inline", True), **kwargs)
        self.addCleanup(controller.shutdown)
        return controller

    def tick(self, when: datetime | None = None, controller=None) -> None:
        if when is not None:
            self.clock[0] = when
        (controller or self.controller).tick()

    def at(self, day: int, hour: int, minute: int = 0) -> datetime:
        return datetime(2026, 12, day, hour, minute)

    def shown_count(self) -> int:
        return len(self.shown)


# --------------------------------------------------------------------------
class WhenTests(Case):
    def test_it_comes_on_the_day_at_the_time_and_not_before(self) -> None:
        for when in (self.at(13, 17, 59), self.at(12, 18, 0), self.at(11, 20, 0), self.at(9, 9, 0)):
            self.tick(when)
            self.assertEqual(self.shown_count(), 0, when)
        self.assertEqual(self.calendar.reads, [])                              # nothing was even read
        self.tick(self.at(13, 18, 0))
        self.assertEqual(self.shown_count(), 1)
        review, events = self.shown[0]
        self.assertEqual((review.week_start, review.week_end, review.partial), (MONDAY, date(2026, 12, 13), False))
        self.assertIs(self.host.weekly_review_shown, review)
        self.assertEqual([item.title for item in events], ["Lab"])               # next week's events, for the Schedule times

    def test_the_calendar_is_read_twice_the_primary_one_for_exactly_the_two_weeks(self) -> None:
        self.tick()
        self.assertEqual(len(self.calendar.reads), 2)
        spans = [(start.astimezone(UTC), end.astimezone(UTC), ids) for start, end, ids in self.calendar.reads]
        self.assertEqual(spans, [(datetime(2026, 12, 7, 8, 0, tzinfo=UTC), datetime(2026, 12, 14, 8, 0, tzinfo=UTC), ("primary",)),
                                 (datetime(2026, 12, 14, 8, 0, tzinfo=UTC), datetime(2026, 12, 21, 8, 0, tzinfo=UTC), ("primary",))])

    def test_the_review_is_built_from_what_was_read(self) -> None:
        self.tick()
        review = self.shown[0][0]
        self.assertEqual((review.meetings_min, review.total_min, review.next_events), (60, 60, 1))
        self.assertEqual([item.title for item in review.slipped], [SECRET])
        self.assertEqual(review.slipped_career, 1)

    def test_once_a_week_also_across_a_restart(self) -> None:
        self.tick()
        self.tick(self.at(13, 18, 1))
        self.tick(self.at(13, 22, 0))
        self.assertEqual(self.shown_count(), 1)
        again = self.make_controller(marks=weekly_review_ui.Marks(self.dir / weekly_review_ui.MARKS_FILE))
        self.host.weekly_review_shown = None
        self.tick(self.at(13, 22, 5), again)
        self.assertEqual(self.shown_count(), 1)
        self.assertEqual(json.loads((self.dir / weekly_review_ui.MARKS_FILE).read_text(encoding="ascii"))["shown"], "2026-12-07")
        self.tick(self.at(20, 18, 0))                                            # the next Sunday is the next week
        self.assertEqual(self.shown_count(), 2)
        self.assertEqual(self.shown[1][0].week_start, date(2026, 12, 14))

    def test_not_again_after_close_and_not_when_closed_before(self) -> None:
        self.tick()
        self.host.close_weekly_review()
        self.assertTrue(self.ledger.review_closed(MONDAY))
        self.tick(self.at(13, 18, 30))
        self.tick(self.at(14, 9, 0))
        self.assertEqual(self.shown_count(), 1)
        other = self.make_controller(marks=weekly_review_ui.Marks(None))         # even a fresh memory: the ledger says closed
        self.tick(self.at(14, 10, 0), other)
        self.assertEqual(self.shown_count(), 1)

    def test_a_closed_week_in_the_ledger_stops_it_before_it_comes(self) -> None:
        self.ledger.close_review(MONDAY)
        self.tick()
        self.assertEqual((self.shown_count(), self.calendar.reads), (0, []))

    def test_catch_up_at_the_next_open_that_night_once(self) -> None:
        self.tick(self.at(13, 21, 40))                                           # Jarvis was closed at 18:00
        self.assertEqual(self.shown_count(), 1)
        self.tick(self.at(13, 21, 41))
        self.assertEqual(self.shown_count(), 1)

    def test_catch_up_the_next_day_once_and_not_the_day_after(self) -> None:
        self.tick(self.at(14, 9, 15))
        self.assertEqual(self.shown_count(), 1)
        self.assertEqual(self.shown[0][0].week_start, MONDAY)                    # still last week's review, not "this week so far"
        self.assertFalse(self.shown[0][0].partial)
        self.tick(self.at(14, 9, 16))
        self.assertEqual(self.shown_count(), 1)
        late = self.make_controller(marks=weekly_review_ui.Marks(None))
        self.tick(self.at(15, 9, 0), late)                                       # Tuesday: too late for the catch-up
        self.assertEqual(self.shown_count(), 1)

    def test_monday_04_00_takes_it_away_and_it_does_not_come_back(self) -> None:
        self.tick()
        review = self.host.weekly_review_shown
        self.tick(self.at(14, 3, 59))
        self.assertIs(self.host.weekly_review_shown, review)
        self.tick(self.at(14, 4, 0))
        self.assertIsNone(self.host.weekly_review_shown)
        self.assertTrue(self.ledger.review_closed(MONDAY))
        self.tick(self.at(14, 4, 30))
        self.assertEqual(self.shown_count(), 1)

    def test_a_review_the_owner_closed_is_not_taken_away_again(self) -> None:
        self.tick()
        self.host.close_weekly_review()
        with mock.patch.object(self.host, "close_weekly_review", side_effect=AssertionError("closed twice")):
            self.tick(self.at(14, 4, 0))

    def test_a_catch_up_on_a_monday_stays_until_four_the_next_morning(self) -> None:
        self.tick(self.at(14, 9, 0))
        review = self.host.weekly_review_shown
        self.tick(self.at(14, 23, 59))
        self.assertIs(self.host.weekly_review_shown, review)
        self.tick(self.at(15, 4, 0))
        self.assertIsNone(self.host.weekly_review_shown)

    def test_the_off_switch_and_the_live_switch(self) -> None:
        self.host.config.review.set_live("enabled", False)
        self.tick()
        self.assertEqual((self.shown_count(), self.calendar.reads), (0, []))
        self.host.config.review.set_live("enabled", True)
        self.tick(self.at(13, 18, 1))
        self.assertEqual(self.shown_count(), 1)

    def test_another_day_and_time_from_the_settings(self) -> None:
        host = self.make_host(day="fri", time="16:30")
        controller = self.make_controller(host, marks=weekly_review_ui.Marks(None))
        self.tick(self.at(11, 16, 29), controller)
        self.assertEqual(self.shown_count(), 0)
        self.tick(self.at(11, 16, 30), controller)
        self.assertEqual(self.shown_count(), 1)
        review = self.shown[0][0]
        self.assertTrue(review.partial)                                          # a Friday review is the week so far
        self.assertEqual(self.ledger.history(), {})                              # ... and is not kept as the week's final counts

    def test_a_week_that_is_not_the_scheduled_days_is_not_reviewed(self) -> None:
        host = self.make_host(day="mon", time="09:00")                           # Monday's catch-up on a Tuesday would be this week
        controller = self.make_controller(host, marks=weekly_review_ui.Marks(None))
        self.tick(self.at(15, 10, 0), controller)
        self.assertEqual(self.shown_count(), 0)
        self.tick(self.at(14, 9, 30), controller)
        self.assertEqual((self.shown_count(), self.shown[0][0].week_start), (1, MONDAY))

    def test_the_first_notion_read_is_waited_for_ten_minutes_at_most(self) -> None:
        self.host.config.todo = SimpleNamespace(notion_database="x" * 32)
        self.notion = None
        self.tick(self.at(13, 18, 0))
        self.tick(self.at(13, 18, 9))
        self.assertEqual(self.shown_count(), 0)
        self.notion = view(row(1, "Invented task", date(2026, 12, 9)))           # it was read in the meantime
        self.tick(self.at(13, 18, 9, ) + timedelta(seconds=30))
        self.assertEqual(self.shown_count(), 1)
        self.assertTrue(self.shown[0][0].todos_read)

    def test_no_notion_read_in_ten_minutes_shows_it_with_the_flag(self) -> None:
        self.host.config.todo = SimpleNamespace(notion_database="x" * 32)
        self.notion = None
        self.tick(self.at(13, 18, 0))
        self.tick(self.at(13, 18, 10))
        review = self.shown[0][0]
        self.assertEqual((review.todos_read, review.todos_note), (False, weekly_review.NOTE_UNREAD))


# --------------------------------------------------------------------------
class SpokenLineTests(Case):
    def test_said_once_with_the_reviews_own_line(self) -> None:
        self.tick()
        review = self.shown[0][0]
        self.assertEqual(self.said, [("weekly-review:20261207", weekly_review.say_line(review))])
        self.assertTrue(self.said[0][1].startswith("Week in review: 1 hour booked, nothing done, 1 slipped, 1 of them career."))
        self.tick(self.at(13, 18, 1))
        self.tick(self.at(14, 9, 0))
        self.assertEqual(len(self.said), 1)

    def test_a_restart_does_not_say_it_again(self) -> None:
        self.tick()
        self.shown.clear()
        self.host.weekly_review_shown = None
        self.controller.marks.shown = ""                                         # (as if only the said mark survived)
        self.tick(self.at(13, 18, 5))
        self.assertEqual((self.shown_count(), len(self.said)), (1, 1))

    def test_each_hold_keeps_it_unsaid_the_frame_shows_and_it_is_not_said_later(self) -> None:
        for why in ("locked", "a meeting records", "focus mode", "on a call", "quiet hours", "the briefing plays",
                    "Jarvis is speaking", "no audio device", "Remote Desktop without audio"):
            with self.subTest(why=why):
                self.said.clear()
                self.shown.clear()
                self.hold = why
                self.host.weekly_review_shown = None
                controller = self.make_controller(marks=weekly_review_ui.Marks(None))
                with self.assertLogs("briefing_reader.weekly_review_ui", "INFO") as logs:
                    self.tick(SUN, controller)
                self.assertEqual((len(self.shown), self.said), (1, []))
                self.assertTrue(any(f"held ({why})" in line for line in logs.output))
                self.hold = ""
                self.tick(SUN + timedelta(minutes=5), controller)
                self.tick(self.at(13, 21, 0), controller)
                self.assertEqual((len(self.shown), self.said), (1, []))          # not said later

    def test_speak_off_shows_the_frame_and_says_nothing(self) -> None:
        self.host.config.review.set_live("speak", False)
        self.tick()
        self.assertEqual((self.shown_count(), self.said), (1, []))

    def test_the_live_speak_switch_is_read_each_time(self) -> None:
        self.host.config.review.set_live("speak", False)
        self.tick()
        self.host.config.review.set_live("speak", True)
        self.tick(self.at(13, 18, 1))                                            # the week was shown: nothing more happens
        self.assertEqual(self.said, [])

    def test_the_line_leaves_out_what_could_not_be_read(self) -> None:
        self.calendar.error = gcal.CalendarNotSignedIn("nope")
        self.tick()
        self.assertNotIn("booked", self.said[0][1])
        self.assertIn("slipped", self.said[0][1])


# --------------------------------------------------------------------------
class ReadFailureTests(Case):
    def test_a_calendar_that_is_not_signed_in_still_shows_with_its_flag(self) -> None:
        self.calendar.error = gcal.CalendarNotSignedIn("nope")
        self.tick()
        review, events = self.shown[0]
        self.assertEqual((review.time_read, review.time_note), (False, weekly_review.NOTE_SIGNED_OUT))
        self.assertEqual((review.next_read, review.next_note), (False, weekly_review.NOTE_SIGNED_OUT))
        self.assertTrue(review.todos_read)
        self.assertEqual([item.title for item in review.slipped], [SECRET])      # the to-dos did not need the calendar
        self.assertIsNone(events)                                                # no free times offered

    def test_a_read_that_fails_says_failed(self) -> None:
        self.calendar.error = RuntimeError("boom")
        self.tick()
        review = self.shown[0][0]
        self.assertEqual((review.time_read, review.time_note, review.next_note), (False, weekly_review.NOTE_FAILED, "failed"))

    def test_no_calendar_at_all_is_signed_out(self) -> None:
        self.host.calendar = None
        self.tick()
        self.assertEqual(self.shown[0][0].time_note, weekly_review.NOTE_SIGNED_OUT)

    def test_a_calendar_that_is_not_set_up_is_signed_out(self) -> None:
        self.calendar.error = gcal.CalendarSetupError("no client")
        self.tick()
        self.assertEqual(self.shown[0][0].time_note, weekly_review.NOTE_SIGNED_OUT)

    def test_only_one_week_failing_flags_only_that_section(self) -> None:
        class Half(FakeCalendar):
            def list_event_briefs(self, start, end, calendars):
                result = super().list_event_briefs(start, end, calendars)
                if len(self.reads) == 2:
                    raise RuntimeError("second read failed")
                return result

        self.host.calendar = Half(last=[event("Planning call", pst(8, 9), pst(8, 10))])
        self.tick()
        review = self.shown[0][0]
        self.assertEqual((review.time_read, review.next_read, review.total_min), (True, False, 60))

    def test_no_notion_rows_view_is_flagged(self) -> None:
        self.notion = None
        self.tick()
        self.assertEqual((self.shown[0][0].todos_read, self.shown[0][0].todos_note), (False, weekly_review.NOTE_UNREAD))

    def test_a_review_that_cannot_be_built_is_tried_again_in_five_minutes(self) -> None:
        with mock.patch.object(weekly_review, "build", side_effect=ValueError(SECRET)), \
                self.assertLogs("briefing_reader.weekly_review_ui", "WARNING") as logs:
            self.tick()
            self.tick(self.at(13, 18, 4))
        self.assertEqual(self.shown_count(), 0)
        self.assertEqual(len(self.calendar.reads), 2)                            # (not read again at once)
        self.assertIn("(ValueError)", "\n".join(logs.output))
        self.assertNotIn(SECRET, "\n".join(logs.output))
        self.tick(self.at(13, 18, 6))
        self.assertEqual(self.shown_count(), 1)


# --------------------------------------------------------------------------
class LedgerAndLogTests(Case):
    def test_the_weeks_counts_are_recorded_counts_only(self) -> None:
        self.ledger.tick("nt-" + "f" * 32, "notion", SECRET + " ticked")          # a tick in the week (the ledger clock is long before)
        with mock.patch.object(self.ledger, "record_week", wraps=self.ledger.record_week) as record:
            self.tick()
        review = self.shown[0][0]
        record.assert_called_once_with(MONDAY, weekly_review.counts(review))
        counts = record.call_args.args[1]
        self.assertTrue(all(isinstance(key, str) and isinstance(value, int) for key, value in counts.items()))
        self.assertNotIn(SECRET, json.dumps(counts))
        self.assertEqual(self.ledger.history()[MONDAY], weekly_review.counts(review))
        self.assertNotIn(SECRET, json.dumps({str(key): value for key, value in self.ledger.history().items()}))

    def test_nothing_logged_holds_a_title(self) -> None:
        with self.assertLogs("briefing_reader", logging.DEBUG) as logs:
            logging.getLogger("briefing_reader").debug("start")
            self.tick()
            self.host.close_weekly_review()
        text = "\n".join(logs.output)
        self.assertIn("Weekly review: shown (auto)", text)
        for title in (SECRET, "Planning call", "Lab", "pat@example.test"):
            self.assertNotIn(title, text)

    def test_the_marks_file_is_ascii_lf_and_an_unreadable_one_is_empty(self) -> None:
        self.tick()
        raw = (self.dir / weekly_review_ui.MARKS_FILE).read_bytes()
        self.assertTrue(raw.endswith(b"\n") and b"\r" not in raw)
        raw.decode("ascii")
        (self.dir / weekly_review_ui.MARKS_FILE).write_text("{not json", encoding="utf-8")
        with self.assertLogs("briefing_reader.weekly_review_ui", "WARNING"):
            marks = weekly_review_ui.Marks(self.dir / weekly_review_ui.MARKS_FILE)
        self.assertFalse(marks.was_shown(MONDAY))
        (self.dir / weekly_review_ui.MARKS_FILE).write_text('{"version": 9, "shown": "2026-12-07"}', encoding="utf-8")
        self.assertFalse(weekly_review_ui.Marks(self.dir / weekly_review_ui.MARKS_FILE).was_shown(MONDAY))


# --------------------------------------------------------------------------
class AskedTests(Case):
    def ask(self, when: datetime, **kwargs):
        self.clock[0] = when
        got: list[tuple[object, str]] = []
        self.assertTrue(self.controller.ask(lambda review, line: got.append((review, line)), **kwargs))
        self.assertEqual(len(got), 1)
        return got[0]

    def test_asked_in_the_middle_of_the_week_it_is_the_week_so_far(self) -> None:
        review, line = self.ask(self.at(10, 14, 0))
        self.assertTrue(review.partial)
        self.assertEqual(review.week_start, MONDAY)
        self.assertTrue(line.startswith("Week so far: "))
        self.assertTrue(line.endswith("It's on your board."))
        self.assertIs(self.host.weekly_review_shown, review)
        self.assertEqual(self.ledger.history(), {})                              # a week still going is not kept as the week's counts
        self.assertEqual(self.said, [])                                          # the Ask's own reply is spoken by the app, not here

    def test_asked_on_a_sunday_or_a_monday_it_is_the_week_that_ended(self) -> None:
        for when in (self.at(13, 11, 0), self.at(14, 11, 0)):
            review, line = self.ask(when)
            self.assertEqual((review.week_start, review.partial), (MONDAY, False))
            self.assertTrue(line.startswith("Week in review: "))
        self.assertIn(MONDAY, self.ledger.history())

    def test_last_week_in_the_middle_of_the_week_is_the_one_before(self) -> None:
        review, line = self.ask(self.at(10, 14, 0), last=True)
        self.assertEqual((review.week_start, review.week_end, review.partial), (date(2026, 11, 30), date(2026, 12, 6), False))
        self.assertTrue(line.startswith("Week in review: "))
        self.assertEqual([start.astimezone(UTC).date() for start, _end, _ids in self.calendar.reads],
                         [date(2026, 11, 30), date(2026, 12, 7)])          # (that week, then the week after it)
        self.assertIn(date(2026, 11, 30), self.ledger.history())

    def test_asked_works_with_the_automatic_one_off(self) -> None:
        self.host.config.review.set_live("enabled", False)
        review, _line = self.ask(self.at(9, 9, 0))
        self.assertIsNotNone(review)

    def test_asked_without_a_calendar_still_answers(self) -> None:
        self.calendar.error = gcal.CalendarNotSignedIn("nope")
        review, line = self.ask(self.at(9, 9, 0))
        self.assertFalse(review.time_read)
        self.assertNotIn("booked", line)

    def test_closing_a_week_so_far_does_not_stop_sundays_review(self) -> None:
        review, _line = self.ask(self.at(10, 14, 0))
        self.host.close_weekly_review()
        self.assertFalse(self.ledger.review_closed(MONDAY))
        self.tick(SUN)
        self.assertEqual(self.shown_count(), 2)                                  # the asked one, then Sunday's own

    def test_an_asked_review_expires_at_the_next_monday_04_00(self) -> None:
        review, _line = self.ask(self.at(10, 14, 0))
        self.controller.marks.mark_shown(MONDAY)                                 # (Sunday's own review came and went: it is not made again)
        self.tick(self.at(14, 3, 59))
        self.assertIs(self.host.weekly_review_shown, review)
        self.tick(self.at(14, 4, 0))
        self.assertIsNone(self.host.weekly_review_shown)

    def test_a_review_that_cannot_be_built_answers_with_none(self) -> None:
        with mock.patch.object(weekly_review, "build", side_effect=ValueError("x")), self.assertLogs("briefing_reader", "WARNING"):
            review, line = self.ask(self.at(9, 9, 0))
        self.assertEqual((review, line), (None, ""))

    def test_a_closed_controller_does_not_ask(self) -> None:
        self.controller.shutdown()
        self.assertFalse(self.controller.ask(lambda review, line: None))
        self.controller.tick()
        self.assertEqual(self.shown_count(), 0)


# --------------------------------------------------------------------------
class ThreadTests(Case):
    def test_the_calendar_is_read_off_the_gui_thread_and_delivered_on_it(self) -> None:
        gate = threading.Event()

        class Slow(FakeCalendar):
            def list_event_briefs(self, start, end, calendars):
                gate.wait(5)
                return super().list_event_briefs(start, end, calendars)

        self.host.calendar = Slow(last=self.calendar.last, upcoming=self.calendar.upcoming)
        controller = self.make_controller(inline=False)
        delivered: list[int] = []
        original = self.host.show_weekly_review

        def show(review, events=None):
            delivered.append(threading.get_ident())
            original(review, events)

        self.host.show_weekly_review = show
        self.tick(controller=controller)
        self.assertEqual(self.shown_count(), 0)                                  # the GUI thread is not held: the read waits on its worker
        gate.set()
        self.assertTrue(wait_for(lambda: self.shown_count() == 1))
        self.assertEqual(len(self.host.calendar.threads), 2)
        self.assertTrue(all(ident != threading.get_ident() for ident in self.host.calendar.threads))
        self.assertEqual(delivered, [threading.get_ident()])

    def test_a_tick_while_a_read_is_on_its_way_starts_no_second_read(self) -> None:
        gate = threading.Event()

        class Slow(FakeCalendar):
            def list_event_briefs(self, start, end, calendars):
                gate.wait(5)
                return super().list_event_briefs(start, end, calendars)

        self.host.calendar = Slow()
        controller = self.make_controller(inline=False)
        self.tick(controller=controller)
        self.tick(self.at(13, 18, 1), controller)
        self.tick(self.at(13, 18, 2), controller)
        gate.set()
        self.assertTrue(wait_for(lambda: self.shown_count() == 1))
        self.assertEqual(len(self.host.calendar.reads), 2)

    def test_a_shutdown_review_in_flight_is_not_shown(self) -> None:
        gate = threading.Event()

        class Slow(FakeCalendar):
            def list_event_briefs(self, start, end, calendars):
                gate.wait(5)
                return super().list_event_briefs(start, end, calendars)

        self.host.calendar = Slow()
        controller = self.make_controller(inline=False)
        self.tick(controller=controller)
        controller.shutdown()
        gate.set()
        wait_for(lambda: False, timeout=0.3)
        self.assertEqual(self.shown_count(), 0)


# --------------------------------------------------------------------------
class PureTests(unittest.TestCase):
    def test_scheduled_at_is_the_latest_time_at_or_before_now(self) -> None:
        clock = weekly_review_ui.clock_of("18:00")
        self.assertEqual(weekly_review_ui.scheduled_at(datetime(2026, 12, 13, 18, 0), 6, clock), datetime(2026, 12, 13, 18, 0))
        self.assertEqual(weekly_review_ui.scheduled_at(datetime(2026, 12, 13, 17, 59), 6, clock), datetime(2026, 12, 6, 18, 0))
        self.assertEqual(weekly_review_ui.scheduled_at(datetime(2026, 12, 15, 8, 0), 6, clock), datetime(2026, 12, 13, 18, 0))

    def test_expiry(self) -> None:
        self.assertEqual(weekly_review_ui.expiry(datetime(2026, 12, 13, 18, 0)), datetime(2026, 12, 14, 4, 0))
        self.assertEqual(weekly_review_ui.expiry(datetime(2026, 12, 14, 2, 0)), datetime(2026, 12, 14, 4, 0))
        self.assertEqual(weekly_review_ui.expiry(datetime(2026, 12, 14, 9, 0)), datetime(2026, 12, 15, 4, 0))
        self.assertEqual(weekly_review_ui.expiry(datetime(2026, 12, 9, 12, 0)), datetime(2026, 12, 14, 4, 0))

    def test_the_day_and_time_words(self) -> None:
        self.assertEqual([weekly_review_ui.day_index(word) for word in ("mon", "Sun", "FRI", "sunday", "", "xyz")], [0, 6, 4, 6, 6, 6])
        self.assertEqual(weekly_review_ui.clock_of("07:05").hour, 7)
        self.assertEqual(weekly_review_ui.clock_of("nonsense").hour, 18)


# --------------------------------------------------------------------------
class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)

    def load(self, toml: str) -> config.Config:
        (self.root / "config.toml").write_bytes(toml.encode("utf-8"))
        return config.load_config(self.root, environ={"NOTION_TOKEN": "", "LOCALAPPDATA": str(self.root / "l")})

    def test_the_defaults_hold_without_a_review_table(self) -> None:
        self.assertNotIn("[review]", OWNER)
        loaded = self.load(OWNER)
        self.assertEqual(loaded.review, config.ReviewConfig(enabled=True, day="sun", time="18:00", speak=True))
        self.assertEqual(config.ReviewConfig(), config.ReviewConfig(True, "sun", "18:00", True))

    def test_the_table_is_read_and_bad_values_fall_back_with_a_warning(self) -> None:
        loaded = self.load(OWNER + '\n[review]\nenabled = false\nday = "Fri"\ntime = "9:05"\nspeak = false\n')
        self.assertEqual(loaded.review, config.ReviewConfig(enabled=False, day="fri", time="09:05", speak=False))
        with self.assertLogs("briefing_reader.config", "WARNING") as logs:
            bad = self.load(OWNER + '\n[review]\nday = "someday"\ntime = "evening"\nspeak = "yes"\nextra = 1\n')
        self.assertEqual(bad.review, config.ReviewConfig())
        text = "\n".join(logs.output)
        for word in ("review.day", "review.time", "review.speak", "review.extra"):
            self.assertIn(word, text)

    def test_review_is_a_known_table(self) -> None:
        self.assertIn("review", config._KNOWN_TABLES)                              # noqa: SLF001

    def test_set_live_takes_the_two_switches_only(self) -> None:
        review = config.ReviewConfig()
        review.set_live("enabled", False)
        review.set_live("speak", False)
        self.assertEqual((review.enabled, review.speak, review.day), (False, False, "sun"))
        with self.assertRaises(ValueError):
            review.set_live("day", True)
        with self.assertRaises(ValueError):
            review.set_live("enabled", "no")  # type: ignore[arg-type]


class SwitchTests(ConfigTests):
    def test_the_switches_are_listed_under_on_and_off(self) -> None:
        names = {item.name: item for item in settings_switches.SWITCHES}
        self.assertEqual(names["review.enabled"].label, "Weekly review")
        self.assertEqual(names["review.speak"].label, "Weekly review said out loud")
        self.assertTrue(names["review.enabled"].live and names["review.speak"].live)

    def test_state_is_on_by_default_without_the_table_and_flip_adds_the_table(self) -> None:
        loaded = self.load(OWNER)
        switch = settings_switches.by_label("Weekly review")
        state = settings_switches.state(loaded, switch)
        self.assertEqual((state.on, state.writable, state.pending), (True, True, False))
        self.assertTrue(settings_switches.flip(loaded, switch, False))
        self.assertIs(config_edit.read_bool(self.root / "config.toml", "review", "enabled"), False)
        self.assertFalse(loaded.review.enabled)                                   # the running app follows at once
        self.assertTrue(loaded.review.speak)
        self.assertEqual(self.load((self.root / "config.toml").read_text(encoding="utf-8")).review.enabled, False)
        self.assertTrue(settings_switches.flip(loaded, switch, True))
        self.assertTrue(loaded.review.enabled)

    def test_the_speak_switch_flips_alone(self) -> None:
        loaded = self.load(OWNER)
        switch = settings_switches.by_label("Weekly review said out loud")
        self.assertTrue(settings_switches.flip(loaded, switch, False))
        self.assertEqual((loaded.review.enabled, loaded.review.speak), (True, False))
        self.assertEqual(self.load((self.root / "config.toml").read_text(encoding="utf-8")).review.speak, False)


class RealAppTests(GateCase):
    """The real window (fake calendars, Ask on): the Ask bar's gate answers "weekly review" with the frame and one line, no planner run."""

    def test_the_ask_bar_answers_the_words_and_the_tick_is_wired(self) -> None:
        self.go()
        self.assertIsInstance(self.c.weekly_review, weekly_review_ui.WeeklyReviewController)
        self.assertEqual(self.c.ask._next_up_gate.__func__, ui.AppController._words_gate)
        self.c.ask.submit("how was my week")
        wait_for(lambda: self.c.weekly_review_shown is not None)
        review = self.c.weekly_review_shown
        self.assertIsNotNone(review)
        self.assertTrue(review.partial)                                          # the app's clock is a Thursday: the week so far
        shown = [text for _role, _when, text, _sub in self.reading.conversation.entries()]
        self.assertIn("how was my week", shown)
        self.assertTrue(any(text.startswith("Week so far: ") for text in shown), shown)
        runner = self.app.factory.runner
        self.assertTrue(runner is None or runner.started == [])                  # no Claude run
        with mock.patch.object(self.c.weekly_review, "tick") as tick:
            self.c._weekly_review_tick()
        tick.assert_called_once_with()

    def test_other_words_still_reach_the_next_up_gate_and_ask(self) -> None:
        self.go()
        self.assertFalse(self.c._words_gate("what's the weather like", False))
        self.assertIsNone(self.c.weekly_review_shown)

    def test_closing_a_week_so_far_is_not_noted_in_the_ledger(self) -> None:
        self.go()
        self.c.ask.submit("weekly review")
        wait_for(lambda: self.c.weekly_review_shown is not None)
        week_start = self.c.weekly_review_shown.week_start
        self.c.close_weekly_review()
        self.assertIsNone(self.c.weekly_review_shown)
        self.assertFalse(self.c.week_ledger.review_closed(week_start))


class ActionEntriesTests(unittest.TestCase):
    def test_entries_is_a_read_only_copy_of_every_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = actions.ActionStore(Path(tmp) / "actions.json")
            self.assertEqual(store.entries(), {})
            store.set("a1", actions.STATUS_SENT, kind="reply", account="personal")
            store.set("a2", actions.STATUS_CREATED, kind="calendar")
            found = store.entries()
            self.assertEqual(set(found), {"a1", "a2"})
            self.assertEqual((found["a1"]["status"], found["a1"]["kind"], found["a2"]["status"]), ("sent", "reply", "created"))
            self.assertIn("at", found["a1"])
            found["a1"]["status"] = "denied"                                      # a change to the copy changes nothing
            found.pop("a2")
            self.assertEqual(store.get("a1")["status"], "sent")
            self.assertEqual(set(store.entries()), {"a1", "a2"})

    def test_the_entries_feed_the_reviews_done_cards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = actions.ActionStore(Path(tmp) / "actions.json", clock=lambda: datetime(2026, 12, 9, 12, 0, tzinfo=UTC))
            store.set("a1", actions.STATUS_SENT, kind="reply")
            store.set("a2", actions.STATUS_DENIED, kind="reply")
            review = weekly_review.build(now=SUN, zone=ZONE, last_week=[], next_week=[], cards=store.entries())
            self.assertEqual(review.done_cards, 1)


if __name__ == "__main__":
    unittest.main()
