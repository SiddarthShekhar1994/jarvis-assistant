"""The weekly review's frame, part 3: the app's side (no page). Carry to Mon on NextUp (one toast, one Undo, nothing written),
next_up_time's start-day and day options with the old defaults unchanged, the CALENDAR screen's start day and a Keep from the review's
own blocks, the app's holder of the review and the ledger's "this week's review was closed" marker. Every name is invented."""

from __future__ import annotations

import json
import unittest
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from briefing_reader import day_strip, next_up_time, ui, week_ledger, week_view
from briefing_reader.gcal import CalendarEvent
from briefing_reader.week_ledger import WeekLedger
from tests import test_week_ui as weekui
from tests.test_week_ui import REF_A, REF_B, WeekCase, setUpModule  # noqa: F401 - the module's Qt app

SUNDAY = datetime(2026, 10, 4, 13, 52)                 # (the harness's clock is a Sunday)


class CarryDayTests(unittest.TestCase):
    def test_the_first_monday_nine_after_now(self) -> None:
        mon = datetime(2026, 10, 5)
        self.assertEqual(next_up_time.carry_monday(SUNDAY), mon.replace(hour=9))                       # Sunday: tomorrow
        self.assertEqual(next_up_time.carry_monday(datetime(2026, 10, 7, 20, 0)), mon.replace(hour=9, day=12))
        self.assertEqual(next_up_time.carry_monday(mon.replace(hour=8, minute=30)), mon.replace(hour=9))   # Monday early: today
        self.assertEqual(next_up_time.carry_monday(mon.replace(hour=9)), mon.replace(hour=9, day=12))      # at 9 sharp: the next one
        self.assertEqual(next_up_time.carry_monday(mon.replace(hour=15)), mon.replace(hour=9, day=12))
        self.assertEqual(next_up_time.carry_words(mon.replace(hour=9)), "Mon 9 AM")
        self.assertEqual(next_up_time.carry_words(mon.replace(hour=9), True), "Mon 09:00")

    def test_a_pick_reaches_7_days_and_a_carry_8(self) -> None:
        now = datetime(2026, 10, 5, 15, 0)
        far = datetime(2026, 10, 12, 9, 0)
        self.assertFalse(next_up_time.valid_pick(far, now))
        self.assertTrue(next_up_time.valid_pick(far, now, days=next_up_time.CARRY_DAYS))
        self.assertTrue(next_up_time.valid_pick(datetime(2026, 10, 6, 9, 0), now))                      # the default is as it was
        self.assertFalse(next_up_time.valid_pick(datetime(2026, 10, 13, 9, 0), now, days=next_up_time.CARRY_DAYS))


class SlotOptionTests(unittest.TestCase):
    def test_the_defaults_are_the_old_three_days_from_today(self) -> None:
        plain = next_up_time.offer_slots([], SUNDAY)
        same = next_up_time.offer_slots([], SUNDAY, start_day=None, days=next_up_time.SLOT_DAYS)
        self.assertEqual(plain, same)
        self.assertTrue(plain)
        self.assertLessEqual({slot.at.date() for slot in plain}, {SUNDAY.date() + timedelta(days=n) for n in range(3)})

    def test_next_week_slots_start_on_the_given_day_and_stay_in_its_five_days(self) -> None:
        monday = date(2026, 10, 5)
        found = next_up_time.offer_slots([], SUNDAY, start_day=monday, days=5, limit=8)
        self.assertTrue(found)
        for slot in found:
            self.assertTrue(monday <= slot.at.date() < monday + timedelta(days=5), slot.at)
        self.assertEqual(found[0].at.date(), monday)
        self.assertEqual(found[0].at.time(), time(8, 0))
        self.assertEqual(found, sorted(found, key=lambda slot: slot.at))

    def test_a_busy_morning_is_not_offered_and_a_day_before_now_never_is(self) -> None:
        tue = date(2026, 10, 6)
        busy = [CalendarEvent("Contoso block", start=datetime(2026, 10, 6, 8, 0, tzinfo=weekui.PDT),
                              end=datetime(2026, 10, 6, 12, 0, tzinfo=weekui.PDT))]
        found = next_up_time.offer_slots(busy, SUNDAY, start_day=tue, days=1, limit=8)
        self.assertTrue(found)
        self.assertTrue(all(slot.at >= datetime(2026, 10, 6, 12, 0) for slot in found), [slot.at for slot in found])
        past = next_up_time.offer_slots([], SUNDAY, start_day=date(2026, 10, 1), days=3)
        self.assertEqual(past, [])


class CarryTests(WeekCase):
    def test_a_carry_puts_the_rows_off_to_monday_with_one_toast_one_undo_and_nothing_written(self) -> None:
        self.week_app()
        outcome = self.next_up.carry([REF_A, REF_B])
        self.assertEqual((outcome.ok, outcome.text), (True, "Later: Mon 9 AM"))
        plan = self.next_up.plan()
        self.assertTrue(plan.hidden(REF_A) and plan.hidden(REF_B))
        self.assertEqual(self.next_up.store.label(REF_A), "Mon 9 AM")
        self.assertEqual(self.next_up.store.label(REF_B), "Mon 9 AM")
        self.assertEqual(self.writes(self.personal), [])                                  # Google is not touched
        self.assertEqual(self.ask(), [])                                                  # and no card is made
        self.assertTrue(outcome.undo)
        self.assertTrue(self.next_up.undo(outcome.undo))                                  # ONE Undo brings both back
        plan = self.next_up.plan()
        self.assertFalse(plan.hidden(REF_A) or plan.hidden(REF_B))
        self.assertFalse(self.next_up.undo(outcome.undo))

    def test_a_row_already_put_off_is_left_and_nothing_to_carry_says_so(self) -> None:
        self.week_app()
        first = self.next_up.carry([REF_A])
        self.assertTrue(first.ok)
        again = self.next_up.carry([REF_A])
        self.assertFalse(again.ok)
        both = self.next_up.carry([REF_A, REF_B])                                         # only B is new
        self.assertTrue(both.ok)
        self.assertTrue(self.next_up.undo(both.undo))
        self.assertTrue(self.next_up.plan().hidden(REF_A))                                # A stays put off
        self.assertFalse(self.next_up.plan().hidden(REF_B))
        self.assertFalse(self.next_up.carry([]).ok)

    def test_a_carry_on_a_monday_afternoon_goes_to_the_next_monday(self) -> None:
        self.week_app()
        monday = datetime(2026, 10, 5, 15, 0)
        with mock.patch.object(type(self.c), "_plan_now_wall", lambda _self: monday):
            outcome = self.next_up.carry([REF_A])
            self.assertEqual((outcome.ok, outcome.text), (True, "Later: Mon 9 AM"))
            self.assertTrue(self.next_up.plan().hidden(REF_A))
        later = datetime(2026, 10, 12, 9, 5)
        with mock.patch.object(type(self.c), "_plan_now_wall", lambda _self: later):
            self.assertFalse(self.next_up.plan().hidden(REF_A))                           # it is back when its Monday comes


class WeekStartTests(WeekCase):
    def monday(self) -> date:
        return self.wall().date() + timedelta(days=1)                                      # (the harness's Sunday)

    def test_the_week_view_from_a_day_to_come_has_seven_days_from_it_and_no_today(self) -> None:
        self.week_app()
        monday = self.monday()
        self.assertEqual(week_view.days(SUNDAY), [SUNDAY.date() + timedelta(days=n) for n in range(7)])
        self.assertEqual(week_view.days(SUNDAY, monday), [monday + timedelta(days=n) for n in range(7)])
        self.assertEqual(week_view.days(SUNDAY, SUNDAY.date()), week_view.days(SUNDAY))     # today or past: as ever
        self.assertEqual(week_view.days(SUNDAY, SUNDAY.date() - timedelta(days=3)), week_view.days(SUNDAY))
        made = week_view.build([], SUNDAY, start=monday)
        shown = made.body["days"]
        self.assertEqual([day["date"] for day in shown], [day.isoformat() for day in week_view.days(SUNDAY, monday)])
        self.assertFalse(any(day["today"] for day in shown))
        plain = week_view.build([], SUNDAY).body["days"]
        self.assertEqual([day["today"] for day in plain], [True] + [False] * 6)

    def test_the_default_screen_is_unchanged_and_the_button_again_still_closes_it(self) -> None:
        self.week_app()
        self.open()
        self.assertEqual(self.reads[0][0].date(), self.wall().date() - timedelta(days=1))
        self.assertTrue(self.week.go_calendar())
        self.assertIsNone(self.board.screen())

    def test_open_next_week_reads_that_week_and_is_not_toggled_away(self) -> None:
        self.week_app()
        monday = self.monday()
        self.assertTrue(self.week.go_calendar(monday))
        self.assertIsNotNone(self.board.screen())
        first, last = self.reads[0][0], self.reads[0][1]
        self.assertEqual(first.date(), monday - timedelta(days=1))
        self.assertGreaterEqual(last.date(), monday + timedelta(days=7))
        self.assertTrue(self.week.go_calendar(monday))                                     # again: still up, not taken away
        self.assertIsNotNone(self.board.screen())
        self.assertEqual(self.writes(self.personal), [])
        self.week.close()
        self.assertIsNone(self.board.screen())
        self.assertTrue(self.week.go_calendar())                                           # the next plain opening is this week's
        self.assertEqual(self.reads[-1][0].date(), self.wall().date() - timedelta(days=1))

    def test_a_start_that_is_today_or_past_is_this_week(self) -> None:
        self.week_app()
        self.assertTrue(self.week.go_calendar(self.wall().date()))
        self.assertEqual(self.reads[0][0].date(), self.wall().date() - timedelta(days=1))

    def test_keep_takes_a_block_the_review_holds_and_not_one_it_does_not(self) -> None:
        self.week_app()
        start = datetime.combine(self.monday(), time(10, 0))
        block = day_strip.Suggestion(REF_A, "Prepare the Contoso demo", "", start, 60)
        found = self.week.keep([REF_A], suggestions=[block])
        self.assertEqual(len(found), 1)
        card = self.ask()[0]
        self.assertEqual((card.kind, card.title, card.start), ("calendar", "Prepare the Contoso demo", start))
        self.assertEqual(card.recipients(), ())
        self.assertEqual(self.week.keep([REF_B], suggestions=[block]), [])                 # a ref the review did not suggest
        self.assertEqual(len(self.ask()), 1)

    def test_keep_without_blocks_still_uses_the_screens_own(self) -> None:
        self.week_app()
        self.open()
        mine = self.suggested()
        self.assertTrue(mine)
        self.assertEqual(self.week.keep([REF_C_UNKNOWN]), [])


REF_C_UNKNOWN = "nt-" + "e" * 32


class HolderTests(unittest.TestCase):
    """AppController.show_weekly_review / close_weekly_review on a stand-in (the methods only use the holder, the ledger, the group)."""

    def make(self, tmp: str):
        told: list[str] = []
        ledger = WeekLedger(Path(tmp), clock=lambda: datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc))
        now = SimpleNamespace(review_changed=lambda: told.append("review_changed"), refresh=lambda: told.append("refresh"))
        here = SimpleNamespace(weekly_review_shown=None, weekly_review_events=None, week_ledger=ledger,
                               look=SimpleNamespace(desk=SimpleNamespace(canvas=SimpleNamespace(now=now))))
        here._tell_now_group = lambda method: ui.AppController._tell_now_group(here, method)  # noqa: SLF001
        return here, ledger, told

    def test_the_holder_shows_a_review_and_close_notes_the_week_in_the_ledger(self) -> None:
        with TemporaryDirectory() as tmp:
            here, ledger, told = self.make(tmp)
            review = SimpleNamespace(week_start=date(2026, 12, 7), slipped=[1, 2])
            ui.AppController.show_weekly_review(here, review, [])
            self.assertIs(here.weekly_review_shown, review)
            self.assertEqual((here.weekly_review_events, told), ([], ["review_changed"]))
            self.assertFalse(ledger.review_closed(date(2026, 12, 7)))
            ui.AppController.close_weekly_review(here)
            self.assertIsNone(here.weekly_review_shown)
            self.assertIsNone(here.weekly_review_events)
            self.assertTrue(ledger.review_closed(date(2026, 12, 7)))
            self.assertFalse(ledger.review_closed(date(2026, 12, 14)))
            self.assertEqual(told, ["review_changed", "refresh"])
            ui.AppController.close_weekly_review(here)                                     # nothing held: nothing more
            self.assertEqual(told, ["review_changed", "refresh"])

    def test_a_close_from_the_groups_own_sync_does_not_refresh_again_and_none_clears(self) -> None:
        with TemporaryDirectory() as tmp:
            here, ledger, told = self.make(tmp)
            ui.AppController.show_weekly_review(here, SimpleNamespace(week_start=date(2026, 12, 7), slipped=[]), None)
            self.assertIsNone(here.weekly_review_events)
            ui.AppController.close_weekly_review(here, refresh=False)
            self.assertEqual(told, ["review_changed"])
            self.assertTrue(ledger.review_closed(date(2026, 12, 7)))
            ui.AppController.show_weekly_review(here, None)
            self.assertIsNone(here.weekly_review_shown)

    def test_a_missing_group_or_ledger_never_raises(self) -> None:
        here = SimpleNamespace(weekly_review_shown=None, weekly_review_events=None, week_ledger=None, look=None)
        here._tell_now_group = lambda method: ui.AppController._tell_now_group(here, method)  # noqa: SLF001
        ui.AppController.show_weekly_review(here, SimpleNamespace(week_start=date(2026, 12, 7), slipped=[]))
        ui.AppController.close_weekly_review(here)
        self.assertIsNone(here.weekly_review_shown)


class ClosedMarkerTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.now = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)
        self.ledger = self.open()

    def open(self) -> WeekLedger:
        return WeekLedger(self.dir, clock=lambda: self.now)

    def test_a_closed_week_is_kept_across_a_restart_and_cleared_with_the_rest(self) -> None:
        monday = date(2026, 12, 7)
        self.assertFalse(self.ledger.review_closed(monday))
        self.assertTrue(self.ledger.close_review(monday))
        self.assertTrue(self.ledger.review_closed(monday))
        self.assertTrue(self.ledger.close_review(datetime(2026, 12, 7, 12, 0)))               # a datetime is its date
        self.assertTrue(self.open().review_closed(monday))                                    # the file has it
        self.assertFalse(self.ledger.close_review("2026-12-07"))                              # not a date: nothing
        self.assertTrue(self.ledger.clear())
        self.assertFalse(self.ledger.review_closed(monday))
        self.assertFalse(self.open().review_closed(monday))

    def test_only_the_last_weeks_are_kept_and_the_file_holds_no_title(self) -> None:
        start = date(2026, 1, 5)
        for n in range(week_ledger.HISTORY_WEEKS + 3):
            self.ledger.close_review(start + timedelta(days=7 * n))
        self.assertFalse(self.ledger.review_closed(start))
        self.assertTrue(self.ledger.review_closed(start + timedelta(days=7 * (week_ledger.HISTORY_WEEKS + 2))))
        text = (self.dir / week_ledger.LEDGER_FILE).read_text(encoding="utf-8")
        self.assertNotIn("\r", text)
        data = json.loads(text)
        self.assertLessEqual(len(data["closed"]), week_ledger.HISTORY_WEEKS)

    def test_an_old_file_without_the_marker_loads(self) -> None:
        self.ledger.close_review(date(2026, 12, 7))
        path = self.dir / week_ledger.LEDGER_FILE
        data = json.loads(path.read_text(encoding="utf-8"))
        data.pop("closed")
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertFalse(self.open().review_closed(date(2026, 12, 7)))


if __name__ == "__main__":
    unittest.main()
