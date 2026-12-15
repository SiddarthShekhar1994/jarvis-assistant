"""The weekly review's numbers (part 2, weekly_review.py): the week, time booked by kind, done, slipped, next week, the counts and the
spoken line. Everything is invented (names, addresses, dates); nothing real is reached: the events, to-dos and cards are
fixtures, the ledger lives in a temporary folder, and no Qt, Google or Notion is used.

Zone: America/Los_Angeles. Week 1 is Mon 2026-12-07 to Sun 2026-12-13 (PST); the DST week is Mon 2027-03-08 to Sun 2027-03-14
(clocks go forward at 02:00 on the 14th).
"""

from __future__ import annotations

import re
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from briefing_reader import agenda, todo_notion, weekly_review
from briefing_reader.autonomy_log import Done
from briefing_reader.gcal import EventBrief, Guest
from briefing_reader.todo_notion import NotionTodo, NotionView
from briefing_reader.week_ledger import WeekLedger

ZONE = "America/Los_Angeles"
UTC = timezone.utc
PST, PDT = timezone(timedelta(hours=-8)), timezone(timedelta(hours=-7))
SUNDAY_EVENING = datetime(2026, 12, 13, 18, 0)           # a wall time in the zone (the week that ends today)
OWN = ("me@example.test",)
_ids = iter(range(1, 10_000))


def pid(number: int) -> str:
    return f"{number:032x}"


def row(number: int, title: str, due: date | None, kind: str = "", status: str = "Not started", **extra) -> NotionTodo:
    return NotionTodo(pid(number), title, status, due, kind=kind, server=status, **extra)


def view(*rows: NotionTodo, note: str = "", replaces: bool = True) -> NotionView:
    return NotionView(tuple(rows), note, replaces)


def pst(day: int, hour: int, minute: int = 0, month: int = 12, year: int = 2026) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=PST)


def event(title: str, start: datetime | None, end: datetime | None, *, guests: tuple[str, ...] = (), recurring: bool = False,
          declined: bool = False, free: bool = False, kind: str = "", all_day: date | None = None) -> EventBrief:
    return EventBrief(
        event_id=f"e{next(_ids)}", calendar_id="primary", title=title, start=start, end=end, all_day_start=all_day,
        all_day_end=all_day, guests=tuple(Guest(email=address) for address in guests), recurring=recurring,
        transparent=free, event_type=kind, self_response="declined" if declined else "accepted")


class Clock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now


class ReviewCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.clock = Clock(datetime(2026, 11, 1, 9, 0, tzinfo=UTC))          # the ledger began long before the week
        self.ledger = WeekLedger(Path(tmp.name), clock=self.clock)

    def review(self, last_week=(), next_week=(), now: datetime = SUNDAY_EVENING, **extra) -> weekly_review.Review:
        extra.setdefault("ledger", self.ledger)
        extra.setdefault("notion", view())
        return weekly_review.build(now=now, zone=ZONE, last_week=last_week, next_week=next_week, own=OWN, **extra)

    def tick_at(self, moment: datetime, ref: str, kind: str = "notion", title: str = "Invented task") -> None:
        self.clock.now = moment
        self.ledger.tick(ref, kind, title)


class WeekBoundsTests(unittest.TestCase):
    def test_sunday_and_monday_review_the_week_that_ended(self) -> None:
        self.assertEqual(weekly_review.week_bounds(datetime(2026, 12, 13, 18, 0), ZONE),
                         (date(2026, 12, 7), date(2026, 12, 13), False))
        self.assertEqual(weekly_review.week_bounds(datetime(2026, 12, 14, 9, 0), ZONE),
                         (date(2026, 12, 7), date(2026, 12, 13), False))

    def test_any_other_day_is_this_week_so_far(self) -> None:
        for day in (8, 9, 10, 11, 12):
            self.assertEqual(weekly_review.week_bounds(datetime(2026, 12, day, 12, 0), ZONE),
                             (date(2026, 12, 7), date(2026, 12, 13), True), day)

    def test_an_aware_moment_is_read_in_the_zone(self) -> None:
        late_sunday_utc = datetime(2026, 12, 14, 3, 0, tzinfo=UTC)           # Sunday 7 PM in Los Angeles, Monday in UTC
        self.assertEqual(weekly_review.week_bounds(late_sunday_utc, ZONE), (date(2026, 12, 7), date(2026, 12, 13), False))

    def test_the_week_with_a_daylight_saving_change_is_a_day_less_one_hour(self) -> None:
        first, last, partial = weekly_review.week_bounds(datetime(2027, 3, 15, 8, 0), ZONE)
        self.assertEqual((first, last, partial), (date(2027, 3, 8), date(2027, 3, 14), False))
        start = weekly_review.instant(datetime(2027, 3, 8), ZONE)
        end = weekly_review.instant(datetime(2027, 3, 15), ZONE)
        self.assertEqual(end - start, timedelta(hours=7 * 24 - 1))
        self.assertEqual(start, datetime(2027, 3, 8, 8, 0, tzinfo=UTC))
        self.assertEqual(end, datetime(2027, 3, 15, 7, 0, tzinfo=UTC))


class TimeTests(ReviewCase):
    def test_each_kind_by_structure_only(self) -> None:
        week = [
            event("Planning call", pst(8, 9), pst(8, 10), guests=("pat@example.test",)),            # another guest: a meeting
            event("Algebra lecture", pst(9, 10), pst(9, 11, 30), recurring=True),                    # repeats, nobody else: a class
            event("Weekly sync", pst(10, 13), pst(10, 14), guests=("pat@example.test",), recurring=True),   # repeats WITH a guest
            event("Gym", pst(11, 7), pst(11, 7, 45)),                                                # the rest
            event("Own calendar copy", pst(11, 8), pst(11, 9), guests=("me@example.test",)),         # only the owner: not a meeting
        ]
        review = self.review(week)
        self.assertEqual((review.meetings_min, review.classes_min, review.blocks_min, review.other_min),
                         (120, 90, 0, 105))
        self.assertEqual(review.total_min, 315)
        self.assertTrue(review.time_read)

    def test_all_day_declined_free_and_working_location_take_no_time(self) -> None:
        week = [
            event("Holiday", None, None, all_day=date(2026, 12, 9)),
            event("Declined talk", pst(8, 9), pst(8, 10), declined=True, guests=("pat@example.test",)),
            event("Maybe-busy block", pst(8, 11), pst(8, 12), free=True),
            event("Home", pst(8, 8), pst(8, 18), kind="workingLocation"),
            event("Real one", pst(9, 9), pst(9, 10)),
        ]
        review = self.review(week)
        self.assertEqual(review.total_min, 60)
        self.assertEqual(review.other_min, 60)

    def test_overlapping_events_are_counted_once_and_the_first_kind_wins(self) -> None:
        week = [
            event("One-off A", pst(8, 9), pst(8, 10)),
            event("One-off B", pst(8, 9, 30), pst(8, 10, 30)),                                       # 9:00 to 10:30 once: 90
            event("Algebra lecture", pst(9, 10), pst(9, 12), recurring=True),                       # 10:00 to 12:00
            event("Advisor", pst(9, 11), pst(9, 13), guests=("pat@example.test",)),                  # 11:00 to 13:00 wins over the class
        ]
        review = self.review(week)
        self.assertEqual(review.other_min, 90)
        self.assertEqual(review.classes_min, 60)             # 10:00 to 11:00 only
        self.assertEqual(review.meetings_min, 120)
        self.assertEqual(review.total_min, 270)

    def test_events_outside_the_week_are_cut_or_left_out(self) -> None:
        week = [
            event("Late Sunday into Monday", pst(13, 23), pst(14, 1)),                               # only the first hour is in
            event("Before the week", pst(6, 9), pst(6, 10)),
            event("Before and into the week", pst(6, 23), pst(7, 1)),                                # only the last hour
        ]
        self.assertEqual(self.review(week).total_min, 120)

    def test_a_week_with_a_daylight_saving_change_counts_the_hours_lived(self) -> None:
        week = [
            event("Night shift", datetime(2027, 3, 13, 23, 0, tzinfo=PST), datetime(2027, 3, 14, 3, 0, tzinfo=PDT)),   # 3 hours
            event("Sunday brunch", datetime(2027, 3, 14, 10, 0, tzinfo=PDT), datetime(2027, 3, 14, 11, 0, tzinfo=PDT)),
            event("Next week's", datetime(2027, 3, 15, 0, 30, tzinfo=PDT), datetime(2027, 3, 15, 1, 30, tzinfo=PDT)),  # not this week
            event("Monday start", datetime(2027, 3, 8, 0, 0, tzinfo=PST), datetime(2027, 3, 8, 1, 0, tzinfo=PST)),
        ]
        review = self.review(week, now=datetime(2027, 3, 15, 8, 0))
        self.assertEqual(review.other_min, 180 + 60 + 60)

    def test_a_jarvis_block_from_the_ledger_is_a_block_not_other(self) -> None:
        self.clock.now = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
        self.ledger.block_made("card1", "nt-" + pid(1), "Write report", datetime(2026, 12, 9, 14, 0), datetime(2026, 12, 9, 15, 0))
        week = [event("Write report", pst(9, 14), pst(9, 15)),                                     # the event the block made
                event("Standup", pst(9, 14, 30), pst(9, 14, 45), guests=("pat@example.test",))]    # a meeting inside it wins
        review = self.review(week)
        self.assertEqual((review.blocks_min, review.other_min, review.meetings_min), (45, 0, 15))

    def test_a_block_that_never_stood_is_not_booked(self) -> None:
        self.clock.now = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
        self.ledger.block_made("card1", "nt-" + pid(1), "Write report", datetime(2026, 12, 9, 14, 0), datetime(2026, 12, 9, 15, 0))
        self.ledger.block_status("card1", "undone")
        self.assertEqual(self.review([]).blocks_min, 0)

    def test_an_empty_calendar_is_zero_not_missing(self) -> None:
        review = self.review([])
        self.assertTrue(review.time_read)
        self.assertEqual(review.total_min, 0)
        self.assertIn("no time booked", weekly_review.say_line(review))

    def test_a_calendar_that_is_not_signed_in_says_so(self) -> None:
        review = self.review(None, None, calendar_note=weekly_review.NOTE_SIGNED_OUT)
        self.assertFalse(review.time_read)
        self.assertEqual(review.time_note, weekly_review.NOTE_SIGNED_OUT)
        self.assertFalse(review.next_read)
        self.assertEqual(review.next_note, weekly_review.NOTE_SIGNED_OUT)
        self.assertEqual(review.total_min, 0)
        self.assertNotIn("booked", weekly_review.say_line(review))
        found = weekly_review.counts(review)
        self.assertNotIn("booked_min", found)
        self.assertNotIn("next_events", found)
        self.assertIn("done", found)

    def test_a_read_that_failed_is_a_failure_by_default(self) -> None:
        review = self.review(None, [])
        self.assertEqual(review.time_note, weekly_review.NOTE_FAILED)
        self.assertTrue(review.next_read)


class DoneTests(ReviewCase):
    def test_ticks_in_the_week_count_and_a_refused_one_still_does(self) -> None:
        ref = "nt-" + pid(1)
        self.tick_at(datetime(2026, 12, 9, 18, 0, tzinfo=UTC), ref)
        self.tick_at(datetime(2026, 12, 10, 18, 0, tzinfo=UTC), "dl-0123456789ab", "deadline")
        self.tick_at(datetime(2026, 12, 20, 18, 0, tzinfo=UTC), "nt-" + pid(9))                   # after the week
        # Notion refused the first write: the row is back to open, due Tuesday ...
        review = self.review([], notion=view(row(1, "Invented task", date(2026, 12, 8))))
        self.assertEqual(review.done_ticks, 2)
        self.assertEqual(review.slipped, ())                        # ... and it is not a slip: the owner did it

    def test_an_untick_is_not_done(self) -> None:
        ref = "nt-" + pid(1)
        self.tick_at(datetime(2026, 12, 9, 18, 0, tzinfo=UTC), ref)
        self.ledger.untick(ref)
        self.assertEqual(self.review([]).done, 0)

    def test_cards_carried_out_own_entries_and_runs(self) -> None:
        cards = {
            "c-sent": {"status": "sent", "at": "2026-12-09T10:00:00-08:00", "kind": "reply"},
            "c-rsvp": {"status": "sent", "at": "2026-12-09T11:00:00-08:00", "kind": "rsvp"},
            "c-denied": {"status": "denied", "at": "2026-12-09T11:00:00-08:00", "kind": "reply"},
            "c-todo": {"status": "created", "at": "2026-12-09T11:00:00-08:00", "kind": "todo"},          # a block for a to-do
            "c-late": {"status": "sent", "at": "2026-12-15T11:00:00-08:00", "kind": "reply"},           # next week
            "c-done": {"status": "done", "at": "2026-12-09T11:00:00-08:00", "kind": "reply"},           # a tick: the ledger's
            "c-own": {"status": "created", "at": "2026-12-09T12:00:00-08:00", "kind": "calendar"},      # done on its own: below
        }
        mine = [Done("c-own", "calendar", datetime(2026, 12, 9, 12, 0, tzinfo=PST), "Invented event"),
                Done("c-undone", "calendar", datetime(2026, 12, 9, 13, 0, tzinfo=PST), "Taken back", undone=True),
                Done("c-failed", "calendar", datetime(2026, 12, 9, 14, 0, tzinfo=PST), "Did not go", failed=True),
                Done("c-old", "calendar", datetime(2026, 12, 2, 14, 0, tzinfo=PST), "Last week's")]
        review = self.review([], cards=cards, autonomy=mine, standing_runs=3)
        self.assertEqual((review.done_cards, review.done_own, review.done_runs, review.done_ticks), (2, 1, 3, 0))
        self.assertEqual(review.done, 6)

    def test_a_schedule_block_is_not_done_work_whoever_made_it(self) -> None:
        self.clock.now = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
        self.ledger.block_made("b1", "nt-" + pid(1), "Write report", datetime(2026, 12, 9, 14, 0), datetime(2026, 12, 9, 15, 0))
        cards = {"b1": {"status": "created", "at": "2026-12-09T09:00:00-08:00", "kind": "calendar"}}
        mine = [Done("b1", "calendar", datetime(2026, 12, 9, 9, 0, tzinfo=PST), "Write report")]
        self.assertEqual(self.review([], cards=cards, autonomy=mine).done, 0)

    def test_the_first_week_says_since_when(self) -> None:
        self.clock.now = datetime(2026, 12, 9, 18, 0, tzinfo=UTC)                  # 10 AM Wednesday in Los Angeles
        fresh = WeekLedger(self.ledger.path.parent / "fresh", clock=self.clock)
        review = self.review([], ledger=fresh)
        self.assertEqual(review.done_since, datetime(2026, 12, 9, 10, 0))
        self.assertIsNone(self.review([]).done_since)                              # the main ledger began before the week

    def test_a_week_so_far_is_partial_and_counts_up_to_now(self) -> None:
        self.tick_at(datetime(2026, 12, 9, 18, 0, tzinfo=UTC), "nt-" + pid(1))
        self.tick_at(datetime(2026, 12, 11, 18, 0, tzinfo=UTC), "nt-" + pid(2))
        review = self.review([event("Past", pst(8, 9), pst(8, 10)), event("Still to come", pst(12, 9), pst(12, 10))],
                             now=datetime(2026, 12, 10, 12, 0))                    # Thursday noon
        self.assertTrue(review.partial)
        self.assertEqual(review.done_ticks, 1)
        self.assertEqual(review.total_min, 60)                                     # only what is behind now
        self.assertIn("Week so far", weekly_review.say_line(review))


class SlippedTests(ReviewCase):
    def test_career_first_then_by_due_and_only_the_open_ones_due_in_the_week(self) -> None:
        notion = view(
            row(1, "Read chapter 4", date(2026, 12, 7)),
            row(2, "Reply to the recruiter", date(2026, 12, 9), kind="Career"),
            row(3, "Online assessment", date(2026, 12, 10), kind="Career"),
            row(4, "Pay the invoice", date(2026, 12, 8)),
            row(5, "Due next week", date(2026, 12, 15)),
            row(6, "Already done", date(2026, 12, 8), status="Done"),
            row(7, "A mail shows it done", date(2026, 12, 8), kind="Career", looks_done="2026-12-09"),
            row(8, "Before the week", date(2026, 12, 6)),
            row(9, "No day", None))
        review = self.review([], notion=notion, links={"nt-" + pid(3): "https://example.test/assessment"})
        self.assertEqual([item.title for item in review.slipped],
                         ["Reply to the recruiter", "Online assessment", "Read chapter 4", "Pay the invoice"])
        self.assertEqual([item.career for item in review.slipped], [True, True, False, False])
        self.assertEqual(review.slipped_career, 2)
        self.assertEqual(review.slipped[1].go, "https://example.test/assessment")
        self.assertEqual(review.slipped[0].ref, "nt-" + pid(2))
        self.assertEqual(review.slipped[0].kind, weekly_review.ROW_TODO)

    def test_deadlines_slip_unless_ticked_or_the_database_replaces_them(self) -> None:
        late = agenda.Deadline("Lab report", date(2026, 12, 10), link="https://example.test/lab")
        ticked = agenda.Deadline("Poster", date(2026, 12, 9))
        key = agenda.deadline_key("Poster", date(2026, 12, 9), SUNDAY_EVENING)
        shared = self.review([], notion=view(replaces=False), deadlines=[late, ticked], done_keys={key})
        self.assertEqual([item.title for item in shared.slipped], ["Lab report"])
        self.assertEqual(shared.slipped[0].kind, weekly_review.ROW_DEADLINE)
        self.assertEqual(shared.slipped[0].go, "https://example.test/lab")
        replaced = self.review([], notion=view(replaces=True), deadlines=[late])
        self.assertEqual(replaced.slipped, ())
        # a deadline ticked in the week ledger is not a slip either
        self.tick_at(datetime(2026, 12, 9, 18, 0, tzinfo=UTC), agenda.deadline_key("Lab report", date(2026, 12, 10), SUNDAY_EVENING),
                     "deadline")
        self.assertEqual(self.review([], notion=view(replaces=False), deadlines=[late]).slipped, ())

    def test_a_block_that_passed_with_its_to_do_still_open_is_a_slip(self) -> None:
        ref = "nt-" + pid(1)
        self.clock.now = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
        self.ledger.block_made("b1", ref, "Write report", datetime(2026, 12, 9, 14, 0), datetime(2026, 12, 9, 15, 0))
        self.ledger.block_made("b2", "nt-" + pid(2), "Plan trip", datetime(2026, 12, 9, 16, 0), datetime(2026, 12, 9, 17, 0))
        notion = view(row(1, "Write report", date(2026, 12, 18)),                  # due next week: only the block says it slipped
                      row(2, "Plan trip", date(2026, 12, 18)))
        self.tick_at(datetime(2026, 12, 9, 18, 0, tzinfo=UTC), "nt-" + pid(2))     # but this one was ticked afterwards
        review = self.review([], notion=notion)
        self.assertEqual([item.title for item in review.slipped], ["Write report"])
        self.assertEqual(review.slipped[0].kind, weekly_review.ROW_BLOCK)
        self.assertEqual(review.slipped[0].missed, datetime(2026, 12, 9, 14, 0))
        self.assertEqual(review.slipped[0].due, date(2026, 12, 18))

    def test_a_block_that_has_not_happened_yet_is_no_slip(self) -> None:
        self.clock.now = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
        self.ledger.block_made("b1", "nt-" + pid(1), "Write report", datetime(2026, 12, 11, 14, 0), datetime(2026, 12, 11, 15, 0))
        review = self.review([], notion=view(row(1, "Write report", date(2026, 12, 18))), now=datetime(2026, 12, 10, 12, 0))
        self.assertEqual(review.slipped, ())

    def test_a_row_due_today_is_not_a_slip_while_the_week_is_not_over(self) -> None:
        notion = view(row(1, "Due today", date(2026, 12, 10)), row(2, "Due yesterday", date(2026, 12, 9)))
        review = self.review([], notion=notion, now=datetime(2026, 12, 10, 12, 0))
        self.assertEqual([item.title for item in review.slipped], ["Due yesterday"])
        self.assertEqual([item.title for item in self.review([], notion=notion).slipped], ["Due yesterday", "Due today"])

    def test_a_block_and_a_due_row_make_one_slip_with_the_missed_time(self) -> None:
        self.clock.now = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
        self.ledger.block_made("b1", "nt-" + pid(1), "Write report", datetime(2026, 12, 9, 14, 0), datetime(2026, 12, 9, 15, 0))
        review = self.review([], notion=view(row(1, "Write report", date(2026, 12, 9))))
        self.assertEqual(len(review.slipped), 1)
        self.assertEqual(review.slipped[0].kind, weekly_review.ROW_TODO)
        self.assertEqual(review.slipped[0].missed, datetime(2026, 12, 9, 14, 0))

    def test_notion_not_shared_says_so_instead_of_a_zero(self) -> None:
        review = self.review([], notion=view(note=todo_notion.NOTE_SHARE, replaces=False))
        self.assertFalse(review.todos_read)
        self.assertEqual(review.todos_note, weekly_review.NOTE_SHARE)
        self.assertNotIn("slipped", weekly_review.say_line(review))
        found = weekly_review.counts(review)
        self.assertNotIn("slipped", found)
        self.assertNotIn("next_due", found)

    def test_a_database_not_read_yet_is_unread(self) -> None:
        review = self.review([], notion=None)
        self.assertFalse(review.todos_read)
        self.assertEqual(review.todos_note, weekly_review.NOTE_UNREAD)


class NextWeekTests(ReviewCase):
    def test_events_due_busiest_day_free_hours_and_a_suggested_block(self) -> None:
        week = [
            event("Planning call", pst(14, 9), pst(14, 17), guests=("pat@example.test",)),       # Monday: a long meeting
            event("Dentist", pst(15, 10), pst(15, 11)),                                          # Tuesday
            event("Holiday", None, None, all_day=date(2026, 12, 16)),                            # all-day: not counted
            event("Declined", pst(16, 9), pst(16, 12), declined=True),                           # no time
        ]
        notion = view(row(1, "Write the report", date(2026, 12, 15)),
                      row(2, "Sign up", date(2026, 12, 20), kind="Career"),
                      row(3, "Not next week", date(2026, 12, 25)),
                      row(4, "Late one", date(2026, 12, 11)))
        review = self.review([], week, notion=notion)
        self.assertEqual(review.next_start, date(2026, 12, 14))
        self.assertEqual((review.next_events, review.next_due), (2, 2))
        self.assertEqual((review.busiest_day, review.busiest_min), (date(2026, 12, 14), 480))
        # free time 8 AM to 10 PM: Monday around the meeting (10 minutes kept either side), Tuesday around the dentist, 5 whole days
        self.assertEqual(review.free_min, (50 + 290) + (120 + 660) + 5 * 14 * 60)
        self.assertEqual(len(review.suggested), 2)
        self.assertEqual({item.ref for item in review.suggested}, {"nt-" + pid(1), "nt-" + pid(2)})
        report = next(item for item in review.suggested if item.ref == "nt-" + pid(1))
        self.assertEqual(report.start.date(), date(2026, 12, 14))                                # before its due day

    def test_a_row_that_already_has_its_block_is_not_suggested_again(self) -> None:
        self.clock.now = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
        self.ledger.block_made("b1", "nt-" + pid(1), "Write the report", datetime(2026, 12, 14, 9, 0), datetime(2026, 12, 14, 10, 0))
        review = self.review([], [], notion=view(row(1, "Write the report", date(2026, 12, 16))))
        self.assertEqual(review.next_due, 1)
        self.assertEqual(review.suggested, ())

    def test_on_a_monday_next_week_is_the_week_that_began_today(self) -> None:
        review = self.review([], [event("Standup", datetime(2026, 12, 14, 10, 0, tzinfo=PST), datetime(2026, 12, 14, 10, 30, tzinfo=PST))],
                             now=datetime(2026, 12, 14, 9, 0), notion=view(row(1, "Write the report", date(2026, 12, 16))))
        self.assertEqual((review.week_start, review.next_start), (date(2026, 12, 7), date(2026, 12, 14)))
        self.assertEqual(review.next_events, 1)
        self.assertEqual(len(review.suggested), 1)

    def test_next_week_not_read_is_flagged_and_has_no_suggestions(self) -> None:
        review = self.review([], None, notion=view(row(1, "Write the report", date(2026, 12, 16))),
                             calendar_note=weekly_review.NOTE_FAILED)
        self.assertFalse(review.next_read)
        self.assertEqual(review.suggested, ())
        self.assertEqual(review.next_due, 1)            # what is due is known without the calendar


class SayLineAndCountsTests(ReviewCase):
    def test_the_spoken_line_with_slips(self) -> None:
        review = weekly_review.Review(
            date(2026, 12, 7), date(2026, 12, 13), False, meetings_min=29 * 60, done_ticks=12,
            slipped=(weekly_review.SlippedRow("a", "A", None, "todo", True), weekly_review.SlippedRow("b", "B", None, "todo", True),
                     weekly_review.SlippedRow("c", "C", None, "todo")))
        self.assertEqual(weekly_review.say_line(review),
                         "Week in review: 29 hours booked, 12 things done, 3 slipped, 2 of them career. It's on your board.")

    def test_the_spoken_line_with_nothing_slipped(self) -> None:
        review = weekly_review.Review(date(2026, 12, 7), date(2026, 12, 13), False, other_min=29 * 60, done_ticks=12)
        self.assertEqual(weekly_review.say_line(review),
                         "Week in review: 29 hours booked, 12 things done, and nothing slipped. It's on your board.")

    def test_singulars_and_short_weeks(self) -> None:
        one = weekly_review.Review(date(2026, 12, 7), date(2026, 12, 13), False, other_min=60, done_ticks=1,
                                   slipped=(weekly_review.SlippedRow("a", "A", None, "todo"),))
        self.assertEqual(weekly_review.say_line(one), "Week in review: 1 hour booked, 1 thing done, 1 slipped. It's on your board.")
        short = weekly_review.Review(date(2026, 12, 7), date(2026, 12, 13), False, other_min=45)
        self.assertEqual(weekly_review.say_line(short),
                         "Week in review: 45 minutes booked, nothing done, and nothing slipped. It's on your board.")

    def test_counts_hold_numbers_only_and_no_title_or_ref(self) -> None:
        secret = "Contoso assessment"
        self.tick_at(datetime(2026, 12, 9, 18, 0, tzinfo=UTC), "nt-" + pid(5), title=secret)
        notion = view(row(1, secret, date(2026, 12, 8), kind="Career"), row(2, "Write the report", date(2026, 12, 15)))
        review = self.review([event(secret, pst(8, 9), pst(8, 10))], [event(secret, pst(15, 9), pst(15, 10))], notion=notion)
        found = weekly_review.counts(review)
        self.assertTrue(found)
        for name, value in found.items():
            self.assertRegex(name, r"[a-z][a-z0-9_]{0,31}")
            self.assertIs(type(value), int)
        self.assertNotIn(secret.casefold(), repr(found).casefold())
        self.assertNotIn("nt-", repr(found))
        self.assertLessEqual(len(found), 24)
        self.assertEqual((found["slipped"], found["slipped_career"], found["done"], found["booked_min"]), (1, 1, 1, 60))
        # ... and the ledger takes them as they are
        self.assertTrue(self.ledger.record_week(review.week_start, found))
        self.assertEqual(self.ledger.history()[review.week_start], found)

    def test_a_review_is_frozen(self) -> None:
        review = self.review([])
        with self.assertRaises(Exception):
            review.other_min = 5                                                       # type: ignore[misc]
        self.assertTrue(re.fullmatch(r"Week in review: .*It's on your board\.", weekly_review.say_line(review)))


class DayplanAliasTests(unittest.TestCase):
    def test_other_guest_is_public_and_the_old_name_still_works(self) -> None:
        from briefing_reader.ask import dayplan

        brief = event("Call", pst(8, 9), pst(8, 10), guests=("pat@example.test",))
        self.assertTrue(dayplan.other_guest(brief, OWN))
        self.assertFalse(dayplan.other_guest(brief, ("pat@example.test",)))
        self.assertIs(dayplan._other_guest, dayplan.other_guest)


if __name__ == "__main__":
    unittest.main()
