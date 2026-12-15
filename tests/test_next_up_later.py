"""The "Next up" plan, part 3a: Later and Schedule on the board's NEXT UP rows.

Covered: the later store (next_up_time.LaterStore: a round trip, a file that is not valid, entries past their time, the Undo, the
atomic write); the Later choices across times of day and the weekend; the free times for Schedule against fake events (no
overlap, the 8 AM to 11 PM window, the length of a block, the days); the rows and body board.frames.from_todos makes with a Plan
(refs, hidden rows, "back from later" first in its bucket, the calendar mark) and what the page's checker takes; the protocol's
"later" / "schedule" / "next_undo" requests and its "toast" message; and the app (AppHarness: Qt offscreen, fake calendars that
only record): a Schedule pick goes through the app's own cards (calendar_auto, [autonomy] calendar, owner_rules, the 10-minute
Undo), the event carries the row's Go link and Notion is never written. Every name is made up."""

from __future__ import annotations

import ast
import dataclasses
import json
import tempfile
import types
import unittest
import unittest.mock
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import actions, atomic, desk_ui, gcal, go_links, hud, next_up_time, owner_rules
from briefing_reader.board import frames, protocol
from briefing_reader.board.frames import NextUpItem
from briefing_reader.gcal import EventBrief
from briefing_reader.go_links import GoLinks, TodoGo
from briefing_reader.next_up_time import LaterStore, Plan
from briefing_reader.todo_notion import NotionTodo
from tests import test_calendar_auto as auto
from tests.ui_fakes import PDT, fonts, settle, wait_for

_app: QApplication | None = None

NOW = datetime(2026, 12, 10, 9, 41)                  # a Thursday
PAGE = "0123456789abcdef0123456789abcdef"
PAGE2 = "fedcba9876543210fedcba9876543210"
FORM = "https://forms.example.com/abc123/viewform"


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_next_up_later", "-platform", "offscreen"])
    fonts()


def brief(start: datetime, end: datetime, **fields) -> EventBrief:
    return EventBrief(event_id="e", calendar_id="primary", title="Busy", start=start, end=end, **fields)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute)


# --------------------------------------------------------------------------
class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / next_up_time.LATER_FILE

    def test_a_row_put_off_is_hidden_until_its_time_then_back_then_forgotten(self) -> None:
        store = LaterStore(self.dir)
        self.assertTrue(store.hide("nt-" + PAGE, at(10, 19), "Tonight 7 PM", NOW))
        again = LaterStore(self.dir)                                        # (a restart)
        for kept in (store, again):
            self.assertTrue(kept.hidden("nt-" + PAGE, at(10, 18, 59)))
            self.assertFalse(kept.back("nt-" + PAGE, at(10, 18, 59)))
            self.assertFalse(kept.hidden("nt-" + PAGE, at(10, 19)))
            self.assertTrue(kept.back("nt-" + PAGE, at(10, 19)))
            self.assertTrue(kept.back("nt-" + PAGE, at(11, 18, 59)))
            self.assertFalse(kept.back("nt-" + PAGE, at(11, 19)))          # BACK_HOURS later it is an ordinary row
        self.assertEqual(again.label("nt-" + PAGE), "Tonight 7 PM")
        self.assertEqual(again.count_hidden(NOW), 1)

    def test_the_file_is_ascii_lf_and_holds_no_word_of_a_title(self) -> None:
        store = LaterStore(self.dir)
        store.hide("ti-" + "ab" * 10, at(11, 9), "Tomorrow 9 AM", NOW)
        store.block("a1b2c3d4e5f60718", "a1b2c3d4e5f60718", at(12, 10), at(12, 11), "✓ Sat 10 AM"[2:])
        raw = self.path.read_bytes()
        self.assertNotIn(b"\r", raw)
        raw.decode("ascii")
        data = json.loads(raw)
        self.assertEqual(data["version"], 1)
        self.assertEqual(set(data), {"version", "later", "blocks"})

    def test_a_save_is_atomic_and_leaves_no_temporary_file(self) -> None:
        store = LaterStore(self.dir)
        for number in range(5):
            store.hide(f"ti-{number:020d}", at(11, 9), "Tomorrow 9 AM", NOW)
        self.assertEqual([item.name for item in self.dir.iterdir()], [next_up_time.LATER_FILE])
        replaced: list[str] = []
        real = atomic.replace

        def spy(part, path, **kw):
            replaced.append(Path(part).name)
            self.assertTrue(Path(part).exists())                           # written whole before it is put in place
            return real(part, path, **kw)

        with mock.patch.object(atomic, "replace", spy):
            store.release("ti-" + "0" * 19 + "1")
        self.assertEqual(len(replaced), 1)
        self.assertEqual([item.name for item in self.dir.iterdir()], [next_up_time.LATER_FILE])

    def test_a_save_that_fails_is_kept_for_this_run_and_raises_nothing(self) -> None:
        store = LaterStore(self.dir)
        with mock.patch.object(atomic, "replace", side_effect=PermissionError("held")):
            self.assertFalse(store.hide("ti-" + "a" * 20, at(11, 9), "Tomorrow 9 AM", NOW))
        self.assertTrue(store.hidden("ti-" + "a" * 20, NOW))
        self.assertEqual([item.name for item in self.dir.iterdir()], [])   # and no temporary file stays

    def test_a_file_that_is_not_valid_is_an_empty_store(self) -> None:
        good = json.dumps({"version": 1, "later": {"ti-" + "a" * 20: {"until": "2026-12-11T09:00", "label": "x", "set": ""}},
                           "blocks": {}})
        for text in ("{not json", "[]", "null", '{"version": 2, "later": {}}', '{"later": {}}', "", "﻿" + good[:-3]):
            self.path.write_text(text, encoding="utf-8")
            store = LaterStore(self.dir)
            self.assertEqual(len(store), 0, text)
            self.assertFalse(store.hidden("ti-" + "a" * 20, NOW))
        self.path.write_bytes(b"\xff\xfe\x00bad")
        self.assertEqual(len(LaterStore(self.dir)), 0)
        self.assertTrue(LaterStore(self.dir).hide("ti-" + "b" * 20, at(11, 9), "Tomorrow 9 AM", NOW))   # and it is written over
        self.assertEqual(len(LaterStore(self.dir)), 1)

    def test_entries_that_are_not_well_formed_are_dropped_on_reading(self) -> None:
        ok = {"until": "2026-12-11T09:00", "label": "Tomorrow 9 AM", "set": "2026-12-10T09:41"}
        self.path.write_text(json.dumps({"version": 1, "later": {
            "ti-" + "a" * 20: ok, "has space": ok, "ti-" + "b" * 20: {"until": "soon"}, "ti-" + "c" * 20: "no",
            "ti-" + "d" * 20: {"until": "2026-12-11T09:00+02:00"}, "x" * 41: ok},
            "blocks": {"ti-" + "e" * 20: {"card": "a1b2", "start": "2026-12-12T10:00", "end": "bad"},
                       "ti-" + "f" * 20: {"card": "a1b2c3d4e5f60718", "start": "2026-12-12T10:00",
                                          "end": "2026-12-12T11:00", "label": "Sat 10 AM"}}}), encoding="utf-8")
        store = LaterStore(self.dir)
        self.assertEqual(len(store), 2)
        self.assertTrue(store.hidden("ti-" + "a" * 20, NOW))
        self.assertIsNotNone(store.block_of("ti-" + "f" * 20, NOW))

    def test_what_is_past_goes_on_reading_with_a_clock_and_on_every_purge(self) -> None:
        store = LaterStore(self.dir)
        store.hide("ti-" + "a" * 20, at(10, 19), "Tonight 7 PM", NOW)
        store.block("ti-" + "b" * 20, "a1b2c3d4e5f60718", at(10, 15), at(10, 16), "Today 3 PM")
        self.assertFalse(store.purge(at(10, 15, 30)))                       # the block is on, the row's time not yet past
        self.assertTrue(store.purge(at(10, 16)))                            # the block ended
        self.assertEqual(len(store), 1)
        self.assertFalse(store.purge(at(11, 18)))
        self.assertTrue(store.purge(at(11, 19)))                            # BACK_HOURS after its time
        self.assertEqual(len(store), 0)
        store.hide("ti-" + "a" * 20, at(10, 19), "Tonight 7 PM", NOW)
        self.assertEqual(len(LaterStore(self.dir)), 1)
        self.assertEqual(len(LaterStore(self.dir, now=lambda: at(12, 9))), 0)      # (past on reading, and saved so)
        self.assertEqual(len(LaterStore(self.dir)), 0)

    def test_an_undo_brings_the_row_back_at_once(self) -> None:
        store = LaterStore(self.dir)
        store.hide("ti-" + "a" * 20, at(12, 10), "This weekend Sat 10 AM", NOW)
        self.assertTrue(store.hidden("ti-" + "a" * 20, NOW))
        self.assertTrue(store.release("ti-" + "a" * 20))
        self.assertFalse(store.hidden("ti-" + "a" * 20, NOW))
        self.assertFalse(store.release("ti-" + "a" * 20))
        self.assertEqual(len(LaterStore(self.dir)), 0)

    def test_a_time_that_has_passed_or_a_bad_ref_is_not_kept(self) -> None:
        store = LaterStore(self.dir)
        self.assertFalse(store.hide("ti-" + "a" * 20, NOW, "now", NOW))
        self.assertFalse(store.hide("ti-" + "a" * 20, at(9, 9), "past", NOW))
        self.assertFalse(store.hide("a b", at(12, 9), "x", NOW))
        self.assertFalse(store.hide("", at(12, 9), "x", NOW))
        self.assertFalse(store.block("ti-" + "a" * 20, "a1b2c3d4e5f60718", at(12, 11), at(12, 10), "x"))
        self.assertEqual(len(store), 0)

    def test_a_block_is_kept_until_it_ends_and_found_by_its_card(self) -> None:
        store = LaterStore(self.dir)
        store.block("nt-" + PAGE, "a1b2c3d4e5f60718", at(12, 10), at(12, 11), "Sat 10 AM")
        self.assertEqual(store.block_of("nt-" + PAGE, at(12, 10, 59))["card"], "a1b2c3d4e5f60718")
        self.assertIsNone(store.block_of("nt-" + PAGE, at(12, 11)))
        self.assertEqual(store.ref_of_card("a1b2c3d4e5f60718"), "nt-" + PAGE)
        self.assertEqual(store.ref_of_card("0000000000000000"), "")
        self.assertTrue(store.unblock("nt-" + PAGE))
        self.assertFalse(store.unblock("nt-" + PAGE))

    def test_the_store_never_touches_notion(self) -> None:
        """Nothing of the two modules imports or names a Notion writer: the store is a file on this PC."""
        for name in ("next_up_time.py", "next_up_ui.py"):
            tree = ast.parse((Path(next_up_time.__file__).parent / name).read_text(encoding="utf-8"))
            imported = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
            imported |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
            attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
            self.assertFalse({item for item in imported if "notion" in item.casefold() or item.endswith("todo_auto")}, name)
            self.assertFalse(attributes & {"_tn", "_ta", "client", "create_page", "update_page"}, name)


# --------------------------------------------------------------------------
class ChoiceTests(unittest.TestCase):
    def words(self, now: datetime) -> dict[str, datetime]:
        return {choice.word: choice.at for choice in next_up_time.later_choices(now)}

    def test_a_weekday_morning_offers_tonight_tomorrow_and_saturday(self) -> None:
        found = self.words(NOW)
        self.assertEqual(found, {"tonight": at(10, 19), "tomorrow": at(11, 9), "weekend": at(12, 10)})
        self.assertEqual([choice.text for choice in next_up_time.later_choices(NOW)],
                         ["Tonight 7 PM", "Tomorrow 9 AM", "This weekend Sat 10 AM"])
        self.assertEqual(next_up_time.later_choices(NOW, hour24=True)[0].text, "Tonight 19:00")

    def test_tonight_is_not_offered_from_6_pm(self) -> None:
        self.assertIn("tonight", self.words(at(10, 17, 59)))
        self.assertNotIn("tonight", self.words(at(10, 18, 0)))
        self.assertNotIn("tonight", self.words(at(10, 23, 30)))
        self.assertIsNone(next_up_time.choice_for("tonight", at(10, 18)))
        self.assertIsNone(next_up_time.choice_for("later", NOW))
        self.assertEqual(next_up_time.choice_for("tomorrow", at(10, 18)).at, at(11, 9))

    def test_this_weekend_is_the_coming_saturday_and_on_a_weekend_the_next_one(self) -> None:
        expected = {7: 12, 8: 12, 9: 12, 10: 12, 11: 12,        # Mon to Fri: this Saturday, Dec 12
                    12: 19, 13: 19}                              # Saturday and Sunday: next Saturday, Dec 19
        for day, saturday in expected.items():
            choice = next_up_time.choice_for("weekend", at(day, 8))
            self.assertEqual(choice.at, at(saturday, 10), day)
            self.assertEqual(choice.at.weekday(), 5)
        self.assertEqual(next_up_time.choice_for("weekend", at(12, 8)).text, "This weekend Sat Dec 19 10 AM")
        self.assertEqual(next_up_time.choice_for("weekend", at(13, 20)).text, "This weekend Sat 10 AM")   # Sunday: 6 days

    def test_the_picker_offers_the_next_seven_days_with_the_first_half_hour_to_come(self) -> None:
        days = next_up_time.pick_days(NOW)
        self.assertEqual([day.day for day in days], [date(2026, 12, 10) + timedelta(days=n) for n in range(7)])
        self.assertEqual([day.text for day in days][:3], ["Today", "Tomorrow", "Sat"])
        self.assertEqual(days[0].first, "10:00")                            # 9:41: the next half hour
        self.assertEqual({day.first for day in days[1:]}, {"07:00"})
        self.assertEqual(next_up_time.pick_days(at(10, 9, 30))[0].first, "10:00")     # strictly after now
        self.assertEqual(next_up_time.pick_days(at(10, 6, 10))[0].first, "07:00")
        late = next_up_time.pick_days(at(10, 23, 5))                         # nothing left today: not offered
        self.assertEqual(late[0].day, date(2026, 12, 11))
        self.assertEqual(len(late), 6)

    def test_a_picked_time_is_on_the_half_hour_in_7_to_23_within_seven_days_and_to_come(self) -> None:
        self.assertTrue(next_up_time.valid_pick(at(10, 10), NOW))
        self.assertTrue(next_up_time.valid_pick(at(16, 23), NOW))           # the 7th day, 11 PM
        self.assertTrue(next_up_time.valid_pick(at(11, 7), NOW))
        for bad in (at(10, 9, 30), NOW, at(10, 10, 15), at(10, 23, 30), at(11, 6, 30), at(17, 9), at(9, 12),
                    datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc), at(11, 9).replace(second=1), "2026-12-11T09:00", None):
            self.assertFalse(next_up_time.valid_pick(bad, NOW), bad)
        self.assertEqual(next_up_time.parse_moment("2026-12-11T09:30"), at(11, 9, 30))
        for bad in ("2026-12-11 09:30", "2026-12-11T09:30:00", "2026-13-11T09:30", "", None, 7):
            self.assertIsNone(next_up_time.parse_moment(bad))

    def test_words_for_a_time(self) -> None:
        self.assertEqual(next_up_time.when_words(at(12, 10), NOW), "Sat 10 AM")
        self.assertEqual(next_up_time.when_words(at(11, 21, 30), NOW), "Tomorrow 9:30 PM")
        self.assertEqual(next_up_time.when_words(at(10, 12), NOW), "Today 12 PM")
        self.assertEqual(next_up_time.when_words(at(10, 0), NOW), "Today 12 AM")
        self.assertEqual(next_up_time.when_words(at(17, 8), NOW), "Thu Dec 17 8 AM")
        self.assertEqual(next_up_time.when_words(at(12, 14, 5), NOW, hour24=True), "Sat 14:05")
        self.assertEqual(next_up_time.range_words(at(11, 14), at(11, 15), NOW), "Tomorrow 2-3 PM")
        self.assertEqual(next_up_time.range_words(at(11, 11), at(11, 12), NOW), "Tomorrow 11 AM-12 PM")
        self.assertEqual(next_up_time.range_words(at(11, 10, 30), at(11, 11), NOW), "Tomorrow 10:30-11 AM")


# --------------------------------------------------------------------------
class SlotTests(unittest.TestCase):
    def slots(self, events=(), now: datetime = NOW, **kw) -> list[next_up_time.SlotOffer]:
        return next_up_time.offer_slots(list(events), now, **kw)

    def test_with_nothing_booked_the_earliest_time_of_each_of_three_days_is_offered(self) -> None:
        found = self.slots()
        self.assertEqual([(slot.at, slot.end) for slot in found],
                         [(at(10, 10), at(10, 11)), (at(11, 8), at(11, 9)), (at(12, 8), at(12, 9))])
        self.assertEqual([slot.text for slot in found], ["Today 10-11 AM", "Tomorrow 8-9 AM", "Sat 8-9 AM"])

    def test_an_event_is_never_overlapped_and_a_slot_starts_on_a_half_hour(self) -> None:
        events = [brief(at(10, 10), at(10, 12, 20)), brief(at(11, 8), at(11, 11, 10)), brief(at(11, 13), at(11, 17)),
                  brief(at(12, 8), at(12, 22, 30))]
        found = self.slots(events)
        for slot in found:
            self.assertEqual((slot.at.minute % 30, slot.at.second), (0, 0))
            self.assertEqual(slot.end - slot.at, timedelta(minutes=60))
            for event in events:
                self.assertTrue(slot.end <= event.start or slot.at >= event.end, (slot, event))
        self.assertEqual([slot.at for slot in found], [at(10, 12, 30), at(10, 15, 30), at(11, 11, 30)])   # day 3 is booked
        self.assertEqual(len({slot.at for slot in found}), len(found))
        ordered = sorted(found, key=lambda slot: slot.at)
        for first, second in zip(ordered, ordered[1:]):
            self.assertLessEqual(first.end, second.at)                       # none over another

    def test_every_slot_is_inside_8_am_to_11_pm_and_after_now(self) -> None:
        for now in (at(10, 7, 0), at(10, 9, 41), at(10, 21, 40), at(10, 22, 10), at(10, 23, 50), at(11, 3, 0)):
            for minutes in (30, 60):
                for slot in self.slots(now=now, minutes=minutes):
                    self.assertGreaterEqual(slot.at, now + timedelta(minutes=next_up_time.START_MARGIN_MIN), (now, slot))
                    self.assertGreaterEqual(slot.at.time(), next_up_time.SLOT_FIRST)
                    self.assertLessEqual(slot.end.time() if slot.end.date() == slot.at.date() else None,
                                         next_up_time.SLOT_LAST)
                    self.assertEqual(slot.end - slot.at, timedelta(minutes=minutes))
                    self.assertLessEqual((slot.at.date() - now.date()).days, 2)    # to the end of the day after tomorrow

    def test_the_day_is_looked_at_only_until_11_pm_and_a_late_hour_leaves_today_out(self) -> None:
        found = self.slots(now=at(10, 22, 10))                               # an hour does not fit before 11 PM
        self.assertEqual({slot.at.date() for slot in found}, {date(2026, 12, 11), date(2026, 12, 12)})
        self.assertEqual(self.slots(now=at(10, 22, 10), minutes=30)[0].at, at(10, 22, 30))

    def test_a_block_is_30_minutes_for_a_form_a_survey_or_a_reply_else_60(self) -> None:
        for title, summary, minutes in (("Fill the Harbor Lights survey", "", 30), ("Complete the intake form", "", 30),
                                        ("Reply to Dana Smith", "", 30), ("Prepare the Contoso demo", "Fill the FORM first.", 30),
                                        ("Prepare the Contoso demo", "Demo on Friday.", 60), ("Adatum online assessment", "", 60),
                                        ("Perform the task", "", 60), ("Transform it", "", 60)):
            self.assertEqual(next_up_time.block_minutes(title, summary), minutes, (title, summary))

    def test_a_declined_event_a_show_as_free_event_and_an_all_day_one_leave_their_time_free(self) -> None:
        events = [brief(at(10, 10), at(10, 11), self_response="declined"), brief(at(10, 11), at(10, 12), transparent=True),
                  EventBrief("e", "primary", "Away", all_day_start=date(2026, 12, 10), all_day_end=date(2026, 12, 10)),
                  brief(at(10, 12), at(10, 13), event_type="workingLocation")]
        self.assertEqual(self.slots(events)[0].at, at(10, 10))

    def test_a_calendar_event_from_the_window_is_read_too_aware_times_and_all(self) -> None:
        events = [gcal.CalendarEvent("Class", start=datetime(2026, 12, 10, 10, 0, tzinfo=PDT),
                                     end=datetime(2026, 12, 10, 11, 30, tzinfo=PDT)),
                  gcal.CalendarEvent("Skipped", start=datetime(2026, 12, 10, 12, 0, tzinfo=PDT),
                                     end=datetime(2026, 12, 10, 13, 0, tzinfo=PDT), declined=True),
                  gcal.CalendarEvent("Holiday", all_day_start=date(2026, 12, 11), all_day_end=date(2026, 12, 11))]
        found = self.slots(events, zone="")                                 # (no zone known: the event's own wall time)
        self.assertEqual(found[0].at, at(10, 11, 30))
        self.assertTrue(next_up_time.span_is_free(events, at(10, 12), 60))
        self.assertFalse(next_up_time.span_is_free(events, at(10, 10, 30), 30))
        self.assertTrue(next_up_time.span_is_free(events, at(10, 11, 30), 30))
        self.assertFalse(next_up_time.span_is_free(events, at(10, 11), 60))

    def test_a_full_calendar_offers_nothing_and_a_gap_that_is_too_short_none(self) -> None:
        full = [brief(at(day, 0), at(day + 1, 0)) for day in (10, 11, 12)]
        self.assertEqual(self.slots(full), [])
        gaps = [brief(at(10, 10), at(10, 10, 30)), brief(at(10, 11), at(10, 23))]          # only 10:30-11:00 is free today
        self.assertEqual(self.slots(gaps, minutes=60)[0].at, at(11, 8))                    # no hour fits today
        self.assertEqual(self.slots(gaps, minutes=30)[0].at, at(10, 10, 30))               # a half hour does

    def test_more_free_time_in_a_day_gives_later_times_three_hours_apart(self) -> None:
        events = [brief(at(11, 0), at(12, 0)), brief(at(12, 0), at(13, 0))]       # tomorrow and the day after: all booked
        found = self.slots(events + [brief(at(11, 8), at(11, 8, 1))], now=at(10, 9, 0))
        todays = [slot.at for slot in found if slot.at.date() == date(2026, 12, 10)]
        self.assertGreaterEqual(len(todays), 1)
        for first, second in zip(todays, todays[1:]):
            self.assertGreaterEqual(second - first, timedelta(hours=3))
        self.assertLessEqual(len(found), 3)

    def test_a_plan_offers_no_free_time_when_the_calendar_was_not_read_but_still_the_picker(self) -> None:
        plan = Plan(None, NOW, events=None)
        self.assertEqual(plan.slots("A survey", ""), [])
        self.assertEqual(len(plan.pick_days()), 7)
        self.assertEqual(len(plan.choices()), 3)


# --------------------------------------------------------------------------
def notion_row(title: str, page: str = PAGE, due: date | None = date(2026, 12, 11)) -> NotionTodo:
    return NotionTodo(page, title, "Not started", due, "", kind="Homework")


class FrameTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.store = LaterStore(Path(tmp.name))
        self.go = TodoGo(GoLinks())

    def plan(self, now: datetime = NOW, **kw) -> Plan:
        kw.setdefault("events", [])
        kw.setdefault("card_state", lambda _card: "")
        return Plan(self.store, now, **kw)

    def build(self, plan: Plan | None, rows=None, **kw) -> frames.Built:
        rows = rows if rows is not None else [notion_row("Adatum online assessment"),
                                              notion_row("Fill the Harbor Lights survey", PAGE2, date(2026, 12, 12))]
        return frames.from_todos([], [], frame_id="n1", now=NOW, go=self.go, notion=rows, next_up=True, plan=plan, **kw)

    def test_every_open_row_has_its_ref_and_the_body_the_choices_and_the_days(self) -> None:
        built = self.build(self.plan())
        rows = built.frame["body"]["rows"]
        self.assertEqual([row["ref"] for row in rows], ["nt-" + PAGE, "nt-" + PAGE2])
        body = built.frame["body"]
        self.assertEqual([item["word"] for item in body["later"]], ["tonight", "tomorrow", "weekend"])
        self.assertEqual(len(body["pick"]["days"]), 7)
        self.assertEqual(body["pick"]["days"][0], {"day": "2026-12-10", "text": "Today", "from": "10:00"})
        self.assertIs(body["pick"]["h24"], False)
        protocol.check_message(built.frame, set())
        self.assertEqual(protocol.next_up_rows(built.frame), {"nt-" + PAGE: 3, "nt-" + PAGE2: 3})

    def test_a_row_without_a_key_has_a_ref_from_its_words_the_same_on_every_build(self) -> None:
        item = NextUpItem(title="DUE: Prepare the Contoso demo!", key="c1", why="Demo on Friday.", when="Fri", token="0a1b2c3d")
        first = self.build(self.plan(), rows=[], briefing=[item]).frame["body"]["rows"][0]
        second = self.build(self.plan(), rows=[], briefing=[replace_why(item)]).frame["body"]["rows"][0]
        self.assertTrue(first["ref"].startswith("ti-"))
        self.assertEqual(first["ref"], second["ref"])
        self.assertEqual(first["ref"], next_up_time.ref_of("", "prepare the contoso demo"))
        self.assertEqual(next_up_time.ref_of("nt-" + PAGE, "anything"), "nt-" + PAGE)
        self.assertNotEqual(next_up_time.ref_of("", "Another task"), first["ref"])

    def test_a_row_put_off_leaves_the_list_and_is_counted_and_its_words_are_noted(self) -> None:
        self.store.hide("nt-" + PAGE, at(10, 19), "Tonight 7 PM", NOW)
        plan = self.plan()
        built = self.build(plan)
        self.assertEqual([row["text"] for row in built.frame["body"]["rows"]], ["Fill the Harbor Lights survey"])
        self.assertEqual(built.frame["meta"], "1 · 1 later")
        self.assertEqual(plan.hidden_titles, {go_links.title_key("Adatum online assessment")})
        self.assertEqual(self.build(self.plan(at(10, 19, 1))).frame["meta"], "2")      # its time came: back in
        self.assertEqual(self.build(None).frame["meta"], "2")                          # no plan: nothing is hidden

    def test_a_row_back_from_later_is_first_in_its_bucket_and_marked(self) -> None:
        rows = [notion_row("Adatum online assessment", PAGE, date(2026, 12, 11)),
                notion_row("Fill the Harbor Lights survey", PAGE2, date(2026, 12, 11)),
                notion_row("Lab write-up", "00112233445566778899aabbccddeeff", date(2026, 12, 14))]
        plain = [row["text"] for row in self.build(self.plan(), rows=rows).frame["body"]["rows"]]
        self.assertEqual(plain[:2], ["Adatum online assessment", "Fill the Harbor Lights survey"])
        self.store.hide("nt-" + PAGE2, at(10, 9, 50), "Today", NOW - timedelta(hours=1))
        built = self.build(self.plan(at(10, 10)), rows=rows)
        self.assertEqual([row["text"] for row in built.frame["body"]["rows"]],
                         ["Fill the Harbor Lights survey", "Adatum online assessment", "Lab write-up"])
        self.assertEqual([row.get("back") for row in built.frame["body"]["rows"]], [True, None, None])
        protocol.check_message(built.frame, set())

    def test_a_row_back_from_later_stays_in_its_own_bucket(self) -> None:
        rows = [notion_row("Adatum online assessment", PAGE, date(2026, 12, 10)),          # due today
                notion_row("Lab write-up", PAGE2, date(2026, 12, 20))]                      # a later day
        self.store.hide("nt-" + PAGE2, at(10, 9, 50), "Today", NOW - timedelta(hours=1))
        built = self.build(self.plan(at(10, 10)), rows=rows)
        self.assertEqual([row["text"] for row in built.frame["body"]["rows"]], ["Adatum online assessment", "Lab write-up"])

    def test_a_block_asked_for_shows_its_mark_in_place_of_schedule_and_waits_say_so(self) -> None:
        self.store.block("nt-" + PAGE, "a1b2c3d4e5f60718", at(12, 10), at(12, 11), "Sat 10 AM")
        rows = self.build(self.plan(card_state=lambda card: next_up_time.STATE_ADDED)).frame["body"]["rows"]
        self.assertEqual(rows[0]["sched"], "✓ Sat 10 AM")
        self.assertNotIn("sched_wait", rows[0])
        self.assertNotIn("slots", rows[0])                                          # no second block from here
        self.assertIn("slots", rows[1])
        waiting = self.build(self.plan(card_state=lambda card: next_up_time.STATE_WAITS)).frame["body"]["rows"][0]
        self.assertEqual((waiting["sched"], waiting["sched_wait"]), ("Sat 10 AM · waits", True))
        gone = self.build(self.plan(card_state=lambda card: "")).frame["body"]["rows"][0]
        self.assertNotIn("sched", gone)
        self.assertIn("slots", gone)
        for plan in (self.plan(card_state=lambda card: next_up_time.STATE_ADDED), self.plan(card_state=lambda c: "w")):
            protocol.check_message(self.build(plan).frame, set())

    def test_the_slots_are_the_rows_own_free_times_and_a_survey_gets_half_hours(self) -> None:
        events = [brief(at(10, 10), at(10, 12))]
        rows = self.build(self.plan(events=events)).frame["body"]["rows"]
        hour, half = rows[0]["slots"], rows[1]["slots"]                 # "Adatum online assessment" / "... survey"
        self.assertEqual(hour[0], {"at": "2026-12-10T12:00", "text": "Today 12-1 PM"})
        self.assertEqual(half[0], {"at": "2026-12-10T12:00", "text": "Today 12-12:30 PM"})
        self.assertEqual(len(hour), 3)
        self.assertEqual(self.build(self.plan(events=None)).frame["body"]["rows"][0].get("slots"), None)   # not read: none

    def test_a_done_row_and_a_row_that_waits_have_no_ref_and_the_cap_row_none(self) -> None:
        done = NotionTodo(PAGE, "Old task", "Done", date(2026, 12, 9), "", kind="Homework")
        rows = self.build(self.plan(), rows=[done, notion_row("New task", PAGE2)]).frame["body"]["rows"]
        self.assertEqual([("ref" in row, row["state"]) for row in rows], [(True, "open"), (False, "done")])
        many = [notion_row(f"Task {n}", f"{n:032x}", date(2026, 12, 11)) for n in range(1, 11)]
        built = self.build(self.plan(), rows=many)
        shown = built.frame["body"]["rows"]
        self.assertEqual(len(shown), 8)
        self.assertNotIn("ref", shown[-1])                                          # the "+N MORE" row
        protocol.check_message(built.frame, set())

    def test_a_long_list_carries_its_rest_for_open_big_and_the_board_frame_keeps_its_cap(self) -> None:
        many = [notion_row(f"Task {n}", f"{n:032x}", date(2026, 12, 11)) for n in range(1, 41)]
        built = self.build(self.plan(), rows=many)
        body = built.frame["body"]
        self.assertEqual(len(body["rows"]), protocol.ROWS_CAP)                             # the board-size frame: as before
        self.assertEqual(body["rows"][-1]["meta"], "+33 MORE")
        self.assertEqual(len(body["rest"]), 33)                                            # ... and the rest, in the same order
        self.assertNotIn("", [row["text"] for row in body["rest"]])
        shown = [row["text"] for row in body["rows"][:-1]] + [row["text"] for row in body["rest"]]
        self.assertEqual(sorted(shown), sorted(f"Task {n}" for n in range(1, 41)))        # every row, once
        self.assertEqual(built.frame["meta"], "40")                                        # the header counts what the list holds
        self.assertTrue(all(row.get("ref") and row.get("slots") for row in body["rest"]))  # Later and Schedule work on them too
        protocol.check_message(built.frame, set())
        self.assertEqual(len(protocol.next_up_rows(built.frame)), 40)

    def test_a_list_that_fits_has_no_rest_and_other_frames_never_have_one(self) -> None:
        few = [notion_row(f"Task {n}", f"{n:032x}", date(2026, 12, 11)) for n in range(1, 8)]
        self.assertNotIn("rest", self.build(self.plan(), rows=few).frame["body"])
        many = [notion_row(f"Task {n}", f"{n:032x}", date(2026, 12, 11)) for n in range(1, 21)]
        plain = frames.from_todos([], [], frame_id="n1", now=NOW, notion=many)           # (not NEXT UP)
        self.assertNotIn("rest", plain.frame["body"])

    def test_a_rest_that_is_too_long_ends_in_a_more_row_for_what_it_leaves_out(self) -> None:
        many = [notion_row(f"Task {n}", f"{n:032x}", date(2026, 12, 11)) for n in range(1, 41)]
        with unittest.mock.patch.object(frames, "TODO_REST_BYTES", 3000):
            built = self.build(self.plan(), rows=many)
        rest = built.frame["body"]["rest"]
        kept = [row for row in rest if row["text"]]
        self.assertTrue(0 < len(kept) < 33)
        self.assertEqual((rest[-1]["text"], rest[-1]["meta"]), ("", f"+{33 - len(kept)} MORE"))
        protocol.check_message(built.frame, set())

    def test_the_protocol_takes_a_rest_only_in_its_own_shape(self) -> None:
        many = [notion_row(f"Task {n}", f"{n:032x}", date(2026, 12, 11)) for n in range(1, 21)]
        frame = self.build(self.plan(), rows=many).frame
        for broken in ([], [{"text": "", "meta": "+1 MORE", "state": "open", "key": ""}, dict(frame["body"]["rest"][0])],
                       [dict(frame["body"]["rest"][0], link="https://example.org/")],
                       [dict(frame["body"]["rest"][0])] * (protocol.TODO_REST_CAP + 1)):
            with self.assertRaises(protocol.Refused):
                protocol.check_message(dict(frame, body=dict(frame["body"], rest=broken)), set())

    def test_a_press_on_a_row_of_the_rest_is_taken_as_one_of_the_frames_rows(self) -> None:
        many = [notion_row(f"Task {n}", f"{n:032x}", date(2026, 12, 11)) for n in range(1, 21)]
        frame = self.build(self.plan(), rows=many).frame
        last = frame["body"]["rest"][-1]
        desk = types.SimpleNamespace(feed=types.SimpleNamespace(frame_message=lambda _id: frame))
        found = desk_ui.DeskController._next_up_row(desk, "n1", last["ref"])      # noqa: SLF001
        self.assertEqual(found["text"], last["text"])
        self.assertIsNone(desk_ui.DeskController._next_up_row(desk, "n1", "nt-" + "f" * 32))   # noqa: SLF001

    def test_the_old_frame_is_unchanged_without_a_plan_or_outside_next_up(self) -> None:
        plain = self.build(None).frame
        self.assertNotIn("later", plain["body"])
        self.assertNotIn("ref", plain["body"]["rows"][0])
        other = frames.from_todos([], [], frame_id="n2", now=NOW, go=self.go, notion=[notion_row("Task one")],
                                  plan=self.plan())                                # not next_up: a To-dos frame
        self.assertNotIn("ref", other.frame["body"]["rows"][0])
        self.assertNotIn("later", other.frame["body"])

    def test_a_plan_that_fails_leaves_a_plain_list(self) -> None:
        class Broken(Plan):
            def hidden(self, ref: str) -> bool:
                raise RuntimeError("boom")

        built = self.build(Broken(self.store, NOW))
        self.assertEqual(len(built.frame["body"]["rows"]), 2)
        self.assertNotIn("ref", built.frame["body"]["rows"][0])
        protocol.check_message(built.frame, set())

    def test_the_page_refuses_what_a_plan_would_never_send(self) -> None:
        base = self.build(self.plan()).frame
        row = {"text": "x", "meta": "", "state": "open", "key": "a1b2c3d4e5f60718", "ref": "a1b2c3d4e5f60718"}
        slot = {"at": "2026-12-11T09:00", "text": "Tomorrow 9-10 AM"}
        bad = [dict(row, state="done"), dict(row, state="waits", key=""), dict(row, ref="bad ref"), dict(row, ref=""),
               dict(row, slots=[]), dict(row, slots=[slot] * 4), dict(row, slots=[dict(slot, at="2026-12-11T09:15")]),
               dict(row, slots=[dict(slot, at="tomorrow")]), dict(row, slots=[dict(slot, text="")]),
               dict(row, slots=[dict(slot, url="x")]), dict(row, slots=[slot, "x"]), dict(row, back=False), dict(row, back=1),
               dict(row, sched=""), dict(row, sched_wait=True), dict(row, sched="x", sched_wait=False),
               dict(row, text="", meta="+1 MORE"), {k: v for k, v in dict(row, slots=[slot]).items() if k != "ref"}]
        for item in bad:
            with self.assertRaises(protocol.Refused, msg=item):
                protocol.check_message(dict(base, body={"rows": [item]}), set())
        protocol.check_message(dict(base, body={"rows": [dict(row, slots=[slot], back=True, sched="x", sched_wait=True)]}), set())
        later = {"word": "tonight", "text": "Tonight 7 PM"}
        pick = {"days": [{"day": "2026-12-10", "text": "Today", "from": "10:00"}], "h24": False}
        body = {"rows": [row]}
        for item in (dict(body, later=[later] * 2), dict(body, later=[dict(later, word="soon")]), dict(body, later=[1]),
                     dict(body, later=[later] * 4), dict(body, later=[dict(later, text="")]), dict(body, pick={"days": []}),
                     dict(body, pick=dict(pick, h24=1)), dict(body, pick=dict(pick, days=[dict(pick["days"][0], day="today")])),
                     dict(body, pick=dict(pick, days=[dict(pick["days"][0], **{"from": "06:30"})])),
                     dict(body, pick=dict(pick, days=[dict(pick["days"][0], **{"from": "10:15"})])),
                     dict(body, pick=dict(pick, days=[pick["days"][0]] * 8)), dict(body, extra=1)):
            with self.assertRaises(protocol.Refused, msg=item):
                protocol.check_message(dict(base, body=item), set())
        protocol.check_message(dict(base, body=dict(body, later=[later], pick=pick)), set())

    def test_the_page_s_words_for_a_toast_are_checked(self) -> None:
        good = {"type": "toast", "text": "Later: Tonight 7 PM", "undo": "u0123456789ab"}
        protocol.check_message(good, set())
        protocol.check_message(dict(good, undo=""), set())
        for item in (dict(good, text=""), dict(good, text="x" * 61), dict(good, undo="u0123"), dict(good, undo="g0123456789ab"),
                     dict(good, undo=None), dict(good, extra=1), {k: v for k, v in good.items() if k != "undo"},
                     dict(good, text=7)):
            with self.assertRaises(protocol.Refused, msg=item):
                protocol.check_message(item, set())


def replace_why(item: NextUpItem) -> NextUpItem:
    return dataclasses.replace(item, why="Another why.")


# --------------------------------------------------------------------------
class RequestTests(unittest.TestCase):
    FRAME = "now-a1"
    REF = "nt-" + PAGE
    ROWS = {FRAME: {REF: 3, "ti-" + "a" * 20: 0}}

    def check(self, kind: str, payload: dict, rows=ROWS, known=(FRAME, "other")) -> protocol.Request:
        return protocol.check_request(kind, json.dumps(payload), set(known), next_up=rows)

    def refused(self, kind: str, payload: dict, **kw) -> str:
        with self.assertRaises(protocol.Refused) as caught:
            self.check(kind, payload, **kw)
        return caught.exception.reason

    def test_the_kinds_are_on_the_list(self) -> None:
        for kind in ("later", "schedule", "next_undo"):
            self.assertIn(kind, protocol.REQUEST_KINDS)
            self.assertEqual(protocol.kind_word(kind), kind)

    def test_a_later_press_names_a_choice_or_a_picked_time(self) -> None:
        found = self.check("later", {"id": self.FRAME, "ref": self.REF, "when": "tomorrow"})
        self.assertEqual((found.kind, found.frame_id, found.ref, found.when, found.at), ("later", self.FRAME, self.REF, "tomorrow", ""))
        found = self.check("later", {"id": self.FRAME, "ref": self.REF, "at": "2026-12-11T09:30"})
        self.assertEqual((found.when, found.at), ("", "2026-12-11T09:30"))
        for word in protocol.LATER_WORDS:
            self.check("later", {"id": self.FRAME, "ref": self.REF, "when": word})

    def test_a_later_press_that_is_not_one_the_app_sent_is_refused(self) -> None:
        good = {"id": self.FRAME, "ref": self.REF, "when": "tonight"}
        self.assertEqual(self.refused("later", dict(good, id="other")), protocol.R_ID)            # a frame that is not NEXT UP
        self.assertEqual(self.refused("later", dict(good, id="nowhere")), protocol.R_ID)          # a frame the app never sent
        self.assertEqual(self.refused("later", dict(good, ref="nt-" + PAGE2)), protocol.R_ID)     # a row that is not on it
        self.assertEqual(self.refused("later", dict(good, ref="bad ref")), protocol.R_ID)
        self.assertEqual(self.refused("later", good, rows=None), protocol.R_ID)                   # no NEXT UP frame at all
        self.assertEqual(self.refused("later", dict(good, when="soon")), protocol.R_FIELD)
        self.assertEqual(self.refused("later", {"id": self.FRAME, "ref": self.REF}), protocol.R_FIELD)       # neither
        self.assertEqual(self.refused("later", dict(good, at="2026-12-11T09:30")), protocol.R_FIELD)        # both
        self.assertEqual(self.refused("later", {"ref": self.REF, "when": "tonight"}), protocol.R_FIELD)
        self.assertEqual(self.refused("later", dict(good, url="https://example.org/")), protocol.R_FIELD)
        self.assertEqual(self.refused("later", dict(good, title="x")), protocol.R_FIELD)

    def test_a_picked_time_is_on_the_half_hour_between_7_and_23(self) -> None:
        for bad in ("2026-12-11T06:30", "2026-12-11T23:30", "2026-12-11T09:15", "2026-12-11T09:00:00", "2026-12-11 09:00",
                    "2026-13-11T09:00", "tomorrow 9", "", None, 5, "2026-12-11T24:00", "2026-12-11T09:60"):
            self.assertIn(self.refused("later", {"id": self.FRAME, "ref": self.REF, "at": bad}), (protocol.R_FIELD, protocol.R_SHAPE), bad)
            self.assertIn(self.refused("schedule", {"id": self.FRAME, "ref": self.REF, "at": bad}),
                          (protocol.R_FIELD, protocol.R_SHAPE), bad)
        for good in ("2026-12-11T07:00", "2026-12-11T23:00", "2026-12-11T12:30"):
            self.assertEqual(self.check("schedule", {"id": self.FRAME, "ref": self.REF, "at": good}).at, good)

    def test_a_schedule_press_takes_an_offered_slot_or_a_picked_time_and_never_a_url(self) -> None:
        found = self.check("schedule", {"id": self.FRAME, "ref": self.REF, "slot": 2})
        self.assertEqual((found.kind, found.ref, found.slot, found.at), ("schedule", self.REF, 2, ""))
        self.assertEqual(self.check("schedule", {"id": self.FRAME, "ref": self.REF, "slot": 0}).slot, 0)
        good = {"id": self.FRAME, "ref": self.REF, "slot": 1}
        self.assertEqual(self.refused("schedule", dict(good, slot=3)), protocol.R_SHAPE)         # the row was sent three
        self.assertEqual(self.refused("schedule", dict(good, slot=-1)), protocol.R_SHAPE)
        self.assertEqual(self.refused("schedule", dict(good, slot=True)), protocol.R_SHAPE)
        self.assertEqual(self.refused("schedule", dict(good, slot="1")), protocol.R_SHAPE)
        self.assertEqual(self.refused("schedule", dict(good, ref="ti-" + "a" * 20)), protocol.R_ID)     # a row with no slots
        self.assertEqual(self.refused("schedule", dict(good, at="2026-12-11T09:00")), protocol.R_FIELD)   # both
        self.assertEqual(self.refused("schedule", {"id": self.FRAME, "ref": self.REF}), protocol.R_FIELD)
        self.assertEqual(self.refused("schedule", dict(good, id="other")), protocol.R_ID)
        self.assertEqual(self.refused("schedule", dict(good, ref="nt-" + PAGE2)), protocol.R_ID)
        for extra in ("url", "link", "title", "when", "token"):
            self.assertEqual(self.refused("schedule", dict(good, **{extra: "https://example.org/"})), protocol.R_FIELD)
        self.assertEqual(self.check("schedule", {"id": self.FRAME, "ref": "ti-" + "a" * 20, "at": "2026-12-11T09:00"}).at,
                         "2026-12-11T09:00")                                                 # a picked time needs no slot

    def test_the_toast_s_undo_names_a_token_and_nothing_else(self) -> None:
        found = protocol.check_request("next_undo", json.dumps({"token": "u0123456789ab"}), set())
        self.assertEqual((found.kind, found.token), ("next_undo", "u0123456789ab"))
        for bad in ({"token": "u0123"}, {"token": "g0123456789abcdef0123"}, {"token": 1}, {}, {"token": "u0123456789ab", "id": "x"},
                    {"token": "U0123456789AB"}):
            with self.assertRaises(protocol.Refused, msg=bad):
                protocol.check_request("next_undo", json.dumps(bad), set())

    def test_the_bridge_hands_the_frames_rows_to_the_check(self) -> None:
        from briefing_reader.board.view import BoardBridge

        delivered: list[protocol.Request] = []
        bridge = BoardBridge(None, known=lambda: {self.FRAME}, deliver=delivered.append,
                             next_up=lambda: self.ROWS)
        bridge.post("later", json.dumps({"id": self.FRAME, "ref": self.REF, "when": "tomorrow"}))
        bridge.post("later", json.dumps({"id": self.FRAME, "ref": "nt-" + PAGE2, "when": "tomorrow"}))
        bridge.post("schedule", json.dumps({"id": self.FRAME, "ref": self.REF, "slot": 1}))
        self.assertEqual([item.kind for item in delivered], ["later", "schedule"])
        self.assertEqual(bridge.counts().get("accepted:later"), 1)


# --------------------------------------------------------------------------
# The app: a Schedule pick goes through the app's own cards
# --------------------------------------------------------------------------
class ScheduleFlowCase(auto.AutoCase):
    """AutoCase's app on fake calendars ([autonomy] calendar and rsvp on); the window's events are set by hand."""

    REF = "nt-" + PAGE

    def go(self, *lines: str, events=(), **kw) -> None:
        super().go(*lines, **kw)
        self.c._agenda_events = list(events)
        self.c._agenda_status = "ok"
        self.c._agenda_range = (self.now() - timedelta(days=1), self.now() + timedelta(days=14))
        self.next_up = self.c.next_up
        self.created: list[actions.ProposedAction] = []
        real = self.personal.create_event

        def spy(action, *args, **kw):
            self.created.append(action)
            return real(action, *args, **kw)

        self.personal.create_event = spy

    def now(self) -> datetime:
        return self.c._now()

    def wall(self) -> datetime:
        return self.c._plan_now_wall()

    def tomorrow(self, hour: int, minute: int = 0) -> datetime:
        return datetime.combine(self.wall().date() + timedelta(days=1), datetime.min.time()) + timedelta(hours=hour, minutes=minute)

    def ask(self) -> list[actions.ProposedAction]:
        return [card for card in self.c._actions if card.source == actions.SOURCE_ASK]


class ScheduleTests(ScheduleFlowCase):
    def test_a_pick_makes_a_calendar_block_at_once_with_the_row_s_title_its_link_and_its_undo(self) -> None:
        self.go()
        start = self.tomorrow(10)
        outcome = self.next_up.schedule(self.REF, "Fill the Harbor Lights survey", FORM, start, 30, offered=False)
        self.assertTrue(outcome.ok)
        self.assertTrue(outcome.text.startswith("Adding to Google Calendar: Tomorrow 10 AM"), outcome.text)
        card = self.ask()[0]
        self.assertEqual((card.kind, card.source, card.mode, card.title), ("calendar", "ask", "", "Fill the Harbor Lights survey"))
        self.assertEqual((card.start, card.end), (start, start + timedelta(minutes=30)))
        self.assertEqual(card.notes, FORM)
        self.assertEqual(card.recipients(), ())                                       # a calendar card has no guests at all
        self.done(card)
        self.assertEqual([call[0] for call in self.writes(self.personal)], ["create"])
        self.assertEqual(len(self.created), 1)
        body = gcal.build_event_body(self.created[0], "")
        self.assertEqual(body["summary"], "Fill the Harbor Lights survey")
        self.assertTrue(body["description"].startswith(FORM + "\n\n"), body["description"])     # the event opens the task
        self.assertNotIn("attendees", body)
        view = self.card(card)
        self.assertEqual((view.status(), view.undo_text()), (hud.CARD_ADDED, "Undo"))     # the existing Undo
        self.assertIn(card.id, self.c._undos)
        # the row's mark
        plan = self.next_up.plan()
        self.assertEqual(plan.mark(self.REF), ("✓ Tomorrow 10 AM", False))
        # the toast says it, with the card's own Undo
        told = self.next_up.on_card_result(card.id, True)
        self.assertTrue(told.ok)
        self.assertEqual(told.text, "Added to Google Calendar: Tomorrow 10 AM")
        self.assertRegex(told.undo, r"^u[0-9a-f]{12}$")

    def test_a_block_today_is_marked_with_its_time_alone_and_one_on_another_day_with_its_day(self) -> None:
        self.go()
        today = datetime.combine(self.wall().date(), datetime.min.time())
        self.next_up.schedule(self.REF, "Fill the Harbor Lights survey", FORM, today + timedelta(hours=19), 30, offered=False)
        card = self.ask()[0]
        self.done(card)
        self.assertEqual(self.next_up.plan().mark(self.REF), ("✓ 7 PM", False))          # "✓ 7 PM", not "✓ Today" or "✓ Today 7 PM"
        self.next_up.schedule(self.REF, "Fill the Harbor Lights survey", FORM, today + timedelta(days=3, hours=10), 30, offered=False)
        later = [one for one in self.ask() if one.id != card.id][0]
        self.done(later)
        day = next_up_time.day_words(self.wall().date() + timedelta(days=3), self.wall().date())
        self.assertEqual(self.next_up.plan().mark(self.REF), (f"✓ {day} 10 AM", False))   # three days on: the weekday and the time

    def test_the_toast_s_undo_is_the_cards_own_undo_and_removes_the_event_and_the_mark(self) -> None:
        self.go()
        self.next_up.schedule(self.REF, "Fill the Harbor Lights survey", FORM, self.tomorrow(10), 30, offered=False)
        card = self.ask()[0]
        self.done(card)
        token = self.next_up.on_card_result(card.id, True).undo
        self.c._undos[card.id].shown -= 5                                             # (past the double-click guard)
        self.assertTrue(self.next_up.undo(token))
        self.assertTrue(wait_for(lambda: card.id not in self.c._jobs, 10))
        settle()
        self.assertTrue(wait_for(lambda: any(call[0] == "undo_create" for call in self.personal.calls), 10))
        self.assertEqual((self.app.store.get(card.id) or {}).get("status"), actions.STATUS_DENIED)    # as an undone own card ends
        self.assertIsNone(self.next_up.plan().mark(self.REF))
        self.assertFalse(self.next_up.undo(token))                                    # a token is used once

    def test_a_row_with_no_link_makes_a_block_with_no_notes(self) -> None:
        self.go()
        self.next_up.schedule("ti-" + "a" * 20, "Print the poster", "", self.tomorrow(14), 60, offered=False)
        card = self.ask()[0]
        self.done(card)
        self.assertEqual(card.notes, "")
        self.assertNotIn("http", gcal.build_event_body(self.created[0], "")["description"])
        # and a link that is not a public https one is never carried
        self.next_up.schedule("ti-" + "b" * 20, "Other task", "http://192.168.0.1/x", self.tomorrow(16), 60, offered=False)
        self.assertEqual([card.notes for card in self.ask() if card.title == "Other task"], [""])

    def test_calendar_off_in_autonomy_leaves_a_card_for_a_click_and_the_row_says_it_waits(self) -> None:
        self.extra = "\n[autonomy]\ncalendar = false\nrsvp = true\n"
        self.go()
        outcome = self.next_up.schedule(self.REF, "Fill the Harbor Lights survey", FORM, self.tomorrow(10), 30, offered=False)
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.text, "Waiting for your OK in Approvals: Tomorrow 10 AM")
        card = self.ask()[0]
        self.waits(card)
        self.assertEqual(self.writes(self.personal), [])
        self.assertEqual(self.next_up.plan().mark(self.REF), ("Tomorrow 10 AM · waits", True))
        self.card(card).approve_button.click()                                           # the owner's click: the same path
        self.done(card)
        self.assertEqual([call[0] for call in self.writes(self.personal)], ["create"])
        self.assertEqual(self.next_up.plan().mark(self.REF), ("✓ Tomorrow 10 AM", False))

    def test_an_owner_rule_makes_the_block_wait_for_a_click_with_the_rules_line(self) -> None:
        self.go()
        self.c._rules.add(owner_rules.parse("never book my mornings"))
        morning = self.next_up.schedule(self.REF, "Fill the Harbor Lights survey", FORM, self.tomorrow(9), 30, offered=False)
        self.assertTrue(morning.text.startswith("Waiting for your OK"), morning.text)
        card = self.ask()[0]
        self.waits(card)
        self.assertTrue(self.card(card).note().startswith("Your rule: "), self.card(card).note())
        self.assertEqual(self.writes(self.personal), [])
        afternoon = self.next_up.schedule("ti-" + "a" * 20, "Print the poster", "", self.tomorrow(15), 60, offered=False)
        self.assertTrue(afternoon.text.startswith("Adding to Google Calendar"), afternoon.text)
        late = next(card for card in self.ask() if card.title == "Print the poster")
        self.done(late)
        self.assertEqual([call[0] for call in self.writes(self.personal)], ["create"])

    def notion_calls(self) -> list:
        session = getattr(self.app.client, "session", None) or getattr(self.app.client, "_session", None)
        return list(getattr(session, "calls", []))

    def test_a_block_does_not_write_notion_or_make_a_to_do(self) -> None:
        self.go()
        calls_before = self.notion_calls()
        self.next_up.schedule(self.REF, "Fill the Harbor Lights survey", FORM, self.tomorrow(10), 30, offered=False)
        card = self.ask()[0]
        self.done(card)
        self.assertEqual(card.kind, actions.CALENDAR)                                  # (a to-do block would reach Notion's list)
        self.assertFalse(any(item.kind == actions.TODO for item in self.c._actions))
        self.assertEqual(self.notion_calls(), calls_before)                           # (the page's own reads are not mine)

    def test_a_picked_time_outside_the_window_or_in_the_past_makes_no_card(self) -> None:
        self.go()
        for start, minutes in ((self.wall() - timedelta(hours=1), 60), (self.tomorrow(6), 60), (self.tomorrow(23, 30), 30),
                               (self.tomorrow(10, 15), 60), (self.tomorrow(10) + timedelta(days=9), 60)):
            outcome = self.next_up.schedule(self.REF, "Task", "", start, minutes, offered=False)
            self.assertFalse(outcome.ok, start)
            self.assertEqual(outcome.text, "That time has passed")
        self.assertEqual(self.ask(), [])
        self.assertEqual(len(self.next_up.store), 0)

    def test_an_offered_slot_is_checked_again_against_the_calendar_as_it_is_now(self) -> None:
        self.go()
        day = self.now().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        self.c._agenda_events = [gcal.CalendarEvent("Class", start=day + timedelta(hours=10), end=day + timedelta(hours=11))]
        taken = self.next_up.schedule(self.REF, "Task", "", self.tomorrow(10, 30), 60, offered=True)
        self.assertEqual((taken.ok, taken.text), (False, "That time was taken - pick another"))
        free = self.next_up.schedule(self.REF, "Task", "", self.tomorrow(11), 60, offered=True)
        self.assertTrue(free.ok)
        # a picked time is the owner's own choice: a busy time is allowed
        busy_pick = self.next_up.schedule("ti-" + "a" * 20, "Other", "", self.tomorrow(10), 60, offered=False)
        self.assertTrue(busy_pick.ok)

    def test_no_free_time_is_offered_until_the_calendar_was_read(self) -> None:
        self.go()
        self.c._agenda_events = None
        self.assertIsNone(self.next_up.plan().events)
        self.assertFalse(self.next_up.schedule(self.REF, "Task", "", self.tomorrow(10), 60, offered=True).ok)
        self.c._agenda_events, self.c._agenda_status = [], "signedout"
        self.assertIsNone(self.next_up.plan().events)
        self.c._agenda_status = "ok"
        self.c._agenda_range = (self.now() - timedelta(days=1), self.now() + timedelta(hours=30))     # does not reach the third day
        self.assertIsNone(self.next_up.plan().events)

    def test_a_failed_block_loses_its_mark_and_says_so(self) -> None:
        self.go()
        self.next_up.schedule(self.REF, "Task", "", self.tomorrow(10), 60, offered=False)
        card = self.ask()[0]
        self.done(card)
        told = self.next_up.on_card_result(card.id, False)
        self.assertEqual((told.ok, told.text), (False, "Couldn't add it to Google Calendar"))
        self.assertIsNone(self.next_up.store.block_of(self.REF, self.wall()))
        self.assertIsNone(self.next_up.on_card_result("0000000000000000", True))                # not a block of a row

    def test_the_same_block_asked_twice_is_not_a_second_card(self) -> None:
        self.go()
        first = self.next_up.schedule(self.REF, "Task", "", self.tomorrow(10), 60, offered=False)
        self.done(self.ask()[0])
        again = self.next_up.schedule(self.REF, "Task", "", self.tomorrow(10), 60, offered=False)
        self.assertTrue(first.ok)
        self.assertFalse(again.ok)                                                              # already handled
        self.assertEqual(len(self.ask()), 1)


class StaysOnTheBoardTests(ScheduleFlowCase):
    """Fix round after the real screen: a block the owner asked for on the board (NEXT UP's Schedule, a Keep) is carried out with
    the window where it is - the toast says it - and not on LIVE's steps (the Home canvas turned into the run view). Typed or said
    Schedule words and every other action keep their way."""

    def action_opens(self, spy: mock.MagicMock) -> list:
        return [call for call in spy.call_args_list if call.args and call.args[0] == "action"]

    def test_a_board_schedule_never_asks_for_the_live_view_even_though_the_card_is_carried_out(self) -> None:
        self.go()
        with mock.patch.object(self.c, "_live_auto_open", wraps=self.c._live_auto_open) as spy:
            outcome = self.next_up.schedule(self.REF, "Fill the Harbor Lights survey", FORM, self.tomorrow(10), 30, offered=False)
            self.assertTrue(outcome.ok)
            card = self.ask()[0]
            self.done(card)
        self.assertEqual(len(self.created), 1)                                       # the block was made ...
        self.assertEqual(self.action_opens(spy), [])                                 # ... and LIVE was not asked to open

    def test_typed_words_keep_todays_way_so_the_check_above_can_fail(self) -> None:
        self.go()
        rows = [{"ref": self.REF, "text": "Fill the Harbor Lights survey", "summary": "", "link": FORM}]
        with mock.patch.object(self.c, "_live_auto_open", wraps=self.c._live_auto_open) as spy:
            reply = self.next_up.say("I'll do the Harbor Lights survey tomorrow at 10", lambda: rows)
            self.assertIsNotNone(reply)
            self.done(self.ask()[0])
        self.assertEqual(len(self.action_opens(spy)), 1)

    def test_the_set_of_board_cards_is_kept_small(self) -> None:
        self.go()
        self.c._board_cards.update(f"c{n}" for n in range(64))
        self.next_up.schedule(self.REF, "Task", "", self.tomorrow(10), 60, offered=False)
        self.assertLess(len(self.c._board_cards), 64)


class LaterTests(ScheduleFlowCase):
    def test_a_choice_hides_the_row_with_an_undo_and_notion_is_not_written(self) -> None:
        self.go()
        outcome = self.next_up.later(self.REF, word="tomorrow")
        self.assertEqual((outcome.ok, outcome.text), (True, "Later: Tomorrow 9 AM"))
        self.assertTrue(self.next_up.plan().hidden(self.REF))
        self.assertEqual(self.next_up.store.label(self.REF), "Tomorrow 9 AM")
        self.assertEqual(self.writes(self.personal), [])                                     # Google is not touched
        self.assertEqual(self.ask(), [])                                                     # and no card is made
        self.assertTrue(self.next_up.undo(outcome.undo))
        self.assertFalse(self.next_up.plan().hidden(self.REF))
        self.assertFalse(self.next_up.undo(outcome.undo))
        # the file is on this PC only
        self.assertTrue((self.c.config.data_dir / next_up_time.LATER_FILE).exists())

    def test_a_picked_time_and_a_choice_that_is_not_offered(self) -> None:
        self.go()
        pick = self.next_up.later(self.REF, at=self.tomorrow(21, 30))
        self.assertEqual((pick.ok, pick.text), (True, "Later: Tomorrow 9:30 PM"))
        for bad in (self.wall() - timedelta(hours=2), self.tomorrow(6), self.tomorrow(9, 10), None):
            self.assertFalse(self.next_up.later("ti-" + "a" * 20, at=bad).ok, bad)
        self.assertEqual(self.next_up.later(self.REF, word="bogus").text, "That time isn't offered now")
        self.assertEqual(len(self.next_up.store), 1)

    def test_tonight_is_refused_after_6_pm(self) -> None:
        self.go()
        evening = self.wall().replace(hour=18, minute=5)
        with mock.patch.object(type(self.c), "_plan_now_wall", lambda _self: evening):
            self.assertFalse(self.next_up.later(self.REF, word="tonight").ok)
            self.assertTrue(self.next_up.later(self.REF, word="tomorrow").ok)

    def test_the_row_comes_back_marked_when_its_time_comes(self) -> None:
        self.go()
        self.next_up.later(self.REF, word="tomorrow")
        later = self.tomorrow(9, 5)
        with mock.patch.object(type(self.c), "_plan_now_wall", lambda _self: later):
            plan = self.next_up.plan()
        self.assertFalse(plan.hidden(self.REF))
        self.assertTrue(plan.back(self.REF))


if __name__ == "__main__":
    unittest.main()
