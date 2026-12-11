"""The "Next up" plan, part 4: the Today strip on the Now group's day frame.

Covered: the hours it shows (a morning, an evening, after 10 PM: tomorrow, labelled); the owner's events laid out (solid, one
name each, overlapping ones stacked in lanes, all-day ones only as labels, a declined or "show as free" one left out, an event
that crosses the strip's edge clipped, Go tokens only for public https pages); the suggested blocks (the due rule, the top rows
only, at most two, the earliest free time of the right length, never over an event, a block or each other, none for a row that has
a block or is put off to Later); the frame canvas_now makes and what board.protocol takes of it; the "keep_block" request and the
bridge; and the app (AppHarness, fake calendars that only record): Keep and Keep both go through NextUp.schedule exactly as a pick of an
offered slot does - the same cards, [autonomy] calendar, the 10-minute Undo, the row's mark - and the block turns solid. Every name
is made up."""

from __future__ import annotations

import json
import tempfile
import unittest
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from briefing_reader import actions, canvas_now, day_strip, desk_ui, gcal, go_links, next_up_time
from briefing_reader.agenda import Deadline
from briefing_reader.board import frames, protocol
from briefing_reader.board.view import BoardBridge
from briefing_reader.day_strip import Candidate
from briefing_reader.gcal import CalendarEvent
from briefing_reader.go_links import GoLinks
from briefing_reader.next_up_time import LaterStore, Plan
from tests import test_next_up_later as later
from tests.ui_fakes import PDT, fonts, settle, wait_for

_app: QApplication | None = None

DAY = date(2026, 12, 10)                              # a Thursday
NOW = datetime(2026, 12, 10, 18, 40)                  # 6:40 PM
REF_A, REF_B, REF_C, REF_D = ("nt-" + char * 32 for char in "abcd")
PAGE_URL = "https://www.google.com/calendar/event?eid=abc123"


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_day_strip", "-platform", "offscreen"])
    fonts()


def at(hour: int, minute: int = 0, day: int = 10) -> datetime:
    return datetime(2026, 12, day, hour, minute)


def event(title: str, start: datetime, end: datetime, **fields) -> CalendarEvent:
    return CalendarEvent(title, start=start, end=end, **fields)


def row(ref: str, title: str, due: date | None = DAY, **fields) -> Candidate:
    return Candidate(ref, title, day=due, **fields)


def minutes(moment: datetime) -> int:
    return moment.hour * 60 + moment.minute


def overlap(first: tuple[int, int], second: tuple[int, int]) -> bool:
    return first[0] < second[1] and second[0] < first[1]


# --------------------------------------------------------------------------
class WindowTests(unittest.TestCase):
    def test_a_morning_an_afternoon_and_an_evening_run_from_the_hour_to_11_pm(self) -> None:
        for now, first in ((at(8, 15), 8 * 60), (at(5, 30), 5 * 60), (at(13, 59), 13 * 60), (NOW, 18 * 60), (at(21, 5), 21 * 60)):
            win = day_strip.window(now)
            self.assertEqual((win.day, win.first, win.last, win.tomorrow), (DAY, first, 23 * 60, False), now)

    def test_after_10_pm_it_is_tomorrow_8_am_to_11_pm(self) -> None:
        self.assertEqual(day_strip.window(at(22, 0)).first, 22 * 60)                 # 10:00 sharp is not after 10 PM
        for now in (at(22, 0).replace(second=1), at(22, 30), at(23, 45)):
            win = day_strip.window(now)
            self.assertEqual((win.day, win.first, win.last, win.tomorrow), (DAY + timedelta(days=1), 8 * 60, 23 * 60, True))

    def test_the_strip_says_tomorrow_and_has_no_now_mark_then(self) -> None:
        strip = day_strip.build([event("Standup", at(9, 0, 11), at(9, 30, 11))], at(22, 30), plan_events=[]).strip
        self.assertEqual((strip["label"], strip["day"], strip["now_min"], strip["first"]), ("TOMORROW", "2026-12-11", -1, 480))
        self.assertEqual([item["title"] for item in strip["events"]], ["Standup"])
        today = day_strip.build([], NOW, plan_events=[]).strip
        self.assertEqual((today["label"], today["day"], today["now_min"], today["first"], today["last"]),
                         ("", "2026-12-10", 18 * 60 + 40, 18 * 60, 23 * 60))

    def test_the_hour_marks_are_every_hour_for_a_short_strip_and_every_two_for_a_long_one_and_end_at_11_pm(self) -> None:
        short = day_strip.build([], NOW).strip["ticks"]
        self.assertEqual([(tick["at"], tick["text"]) for tick in short],
                         [(1080, "6 PM"), (1140, "7 PM"), (1200, "8 PM"), (1260, "9 PM"), (1320, "10 PM"), (1380, "11 PM")])
        long_day = day_strip.build([], at(8, 15)).strip["ticks"]
        self.assertEqual([tick["text"] for tick in long_day], ["9 AM", "11 AM", "1 PM", "3 PM", "5 PM", "7 PM", "9 PM", "11 PM"])
        self.assertEqual(day_strip.build([], NOW, hour24=True).strip["ticks"][-1]["text"], "23:00")
        for tick in long_day:
            self.assertLessEqual(len(tick["text"]), protocol.TICK_CAP)


# --------------------------------------------------------------------------
class LayoutTests(unittest.TestCase):
    def build(self, events, now=NOW, **kw) -> dict:
        return day_strip.build(events, now, plan_events=events, **kw).strip

    def test_an_event_is_a_solid_block_with_its_name_its_times_and_a_lane(self) -> None:
        strip = self.build([event("Fabrikam standup", at(19, 0), at(20, 0))])
        self.assertEqual(strip["events"], [{"start": 1140, "end": 1200, "title": "Fabrikam standup", "time": "7:00-8:00 PM",
                                            "lane": 0, "state": ""}])
        self.assertEqual(strip["blocks"] + strip["allday"], [])

    def test_overlapping_events_stack_in_lanes_so_no_two_in_a_lane_overlap(self) -> None:
        events = [event("Contoso review", at(19, 0), at(20, 30)), event("Northwind sync", at(19, 30), at(20, 0)),
                  event("Adatum call", at(20, 0), at(21, 0)), event("Harbor Lights set-up", at(21, 0), at(21, 30))]
        strip = self.build(events)
        found = {item["title"]: item for item in strip["events"]}
        self.assertEqual(sorted(found), ["Adatum call", "Contoso review", "Harbor Lights set-up", "Northwind sync"])
        self.assertEqual((found["Contoso review"]["lane"], found["Northwind sync"]["lane"]), (0, 1))
        self.assertEqual(found["Adatum call"]["lane"], 1)                              # (Northwind is over at 8; Contoso runs on)
        self.assertEqual(found["Harbor Lights set-up"]["lane"], 0)                     # (back to the first lane)
        for lane in range(protocol.STRIP_LANES):
            spans = [(item["start"], item["end"]) for item in strip["events"] if item["lane"] == lane]
            for number, span in enumerate(spans):
                for other in spans[number + 1:]:
                    self.assertFalse(overlap(span, other), (lane, span, other))
        # one name per block: every block carries its own title once, and the page clips each inside its box
        self.assertEqual(len({item["title"] for item in strip["events"]}), len(strip["events"]))

    def test_more_overlaps_than_lanes_leave_the_extra_out_and_the_rest_stay_apart(self) -> None:
        events = [event(f"Meeting {name}", at(19, 0), at(20, 0)) for name in "ABCDE"]
        strip = self.build(events)
        self.assertEqual(len(strip["events"]), protocol.STRIP_LANES)
        self.assertEqual(sorted(item["lane"] for item in strip["events"]), [0, 1, 2])

    def test_an_all_day_event_is_a_thin_label_never_a_block(self) -> None:
        events = [CalendarEvent("Founders' day", all_day_start=DAY, all_day_end=DAY),
                  CalendarEvent("Conference", all_day_start=DAY - timedelta(days=1), all_day_end=DAY + timedelta(days=1)),
                  CalendarEvent("Last week's trip", all_day_start=DAY - timedelta(days=5), all_day_end=DAY - timedelta(days=3))]
        strip = self.build(events)
        self.assertEqual(strip["allday"], ["Founders' day", "Conference"])
        self.assertEqual(strip["events"], [])

    def test_a_declined_event_a_show_as_free_event_and_an_empty_one_are_not_drawn(self) -> None:
        events = [event("Declined", at(19, 0), at(20, 0), declined=True), event("Free marker", at(19, 0), at(20, 0), free=True),
                  event("Instant", at(19, 0), at(19, 0)), event("Kept", at(21, 0), at(22, 0))]
        self.assertEqual([item["title"] for item in self.build(events)["events"]], ["Kept"])

    def test_events_outside_the_hours_are_left_out_and_one_across_an_edge_is_clipped(self) -> None:
        events = [event("Morning", at(9, 0), at(10, 0)), event("Ended", at(17, 0), at(18, 0)), event("Running", at(17, 30), at(19, 30)),
                  event("Late show", at(22, 30), at(23, 59)), event("Overnight", at(22, 0), at(1, 0, 11)),
                  event("Tomorrow", at(9, 0, 11), at(10, 0, 11))]
        found = {item["title"]: item for item in self.build(events)["events"]}
        self.assertEqual(sorted(found), ["Late show", "Overnight", "Running"])
        self.assertEqual((found["Running"]["start"], found["Running"]["end"]), (18 * 60, 19 * 60 + 30))      # clipped to 6 PM
        self.assertEqual(found["Late show"]["end"], 23 * 60)                                                  # clipped to 11 PM
        self.assertEqual(found["Overnight"]["end"], 23 * 60)

    def test_an_event_is_past_now_or_ahead_by_the_clock(self) -> None:
        events = [event("Over", at(18, 0), at(18, 30)), event("Under way", at(18, 30), at(19, 0)), event("Ahead", at(19, 0), at(19, 30))]
        self.assertEqual([item["state"] for item in self.build(events)["events"]], ["past", "now", ""])

    def test_aware_times_in_the_calendars_zone_are_read_as_wall_times(self) -> None:
        winter = timezone(timedelta(hours=-8))                                     # (December: Pacific standard time)
        events = [event("Zoned", datetime(2026, 12, 10, 19, 0, tzinfo=winter), datetime(2026, 12, 10, 20, 0, tzinfo=winter))]
        strip = day_strip.build(events, NOW, zone="America/Los_Angeles", plan_events=events).strip
        self.assertEqual([(item["start"], item["end"]) for item in strip["events"]], [(1140, 1200)])

    def test_an_events_go_is_a_token_for_a_public_https_page_only(self) -> None:
        links = GoLinks()
        events = [event("With page", at(19, 0), at(20, 0), link=PAGE_URL), event("Plain http", at(20, 0), at(21, 0), link="http://calendar.example/x"),
                  event("No page", at(21, 0), at(22, 0))]
        strip = self.build(events, token=links.token_for)
        gos = {item["title"]: item.get("go", "") for item in strip["events"]}
        self.assertRegex(gos["With page"], r"^g[0-9a-f]{20}$")
        self.assertEqual((gos["Plain http"], gos["No page"]), ("", ""))
        self.assertEqual(links.resolve(gos["With page"]), PAGE_URL)                       # the app holds the link; the strip has the token
        self.assertNotIn("calendar.google", json.dumps(strip))

    def test_a_hostile_title_is_cleaned_and_cut_to_the_frames_cap(self) -> None:
        strip = self.build([event("Evil ‮<b>x</b> " + "w" * 200, at(19, 0), at(20, 0))])
        title = strip["events"][0]["title"]
        self.assertLessEqual(protocol.units(title), protocol.TITLE_CAP)
        self.assertNotIn("‮", title)
        self.assertIn("<b>x</b>", title)                                                  # shown as the words they are (the page sets text)

    def test_blocks_the_owner_asked_for_are_solid_when_added_and_dashed_while_they_wait(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = LaterStore(tmp)
            store.block(REF_A, "a1b2c3d4e5f60001", at(20, 0), at(21, 0), "Today 8 PM")
            store.block(REF_B, "a1b2c3d4e5f60002", at(21, 0), at(21, 30), "Today 9 PM")
            store.block(REF_C, "a1b2c3d4e5f60003", at(22, 0), at(22, 30), "Today 10 PM")           # its card failed: not drawn
            store.block(REF_D, "a1b2c3d4e5f60004", at(9, 0, 11), at(10, 0, 11), "Tomorrow 9 AM")    # another day
            states = {"a1b2c3d4e5f60001": next_up_time.STATE_ADDED, "a1b2c3d4e5f60002": next_up_time.STATE_WAITS}
            plan = Plan(store, NOW, events=[], card_state=lambda card: states.get(card, ""))
            strip = day_strip.build([], NOW, plan=plan, titles={REF_A: "Contoso form", REF_B: "Fabrikam survey"},
                                    plan_events=[]).strip
        self.assertEqual([(block["title"], block["state"], block["lane"]) for block in strip["blocks"]],
                         [("Contoso form", "kept", 0), ("Fabrikam survey", "waits", 0)])

    def test_a_block_the_calendar_shows_already_is_not_drawn_twice(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = LaterStore(tmp)
            store.block(REF_A, "a1b2c3d4e5f60001", at(20, 0), at(21, 0), "Today 8 PM")
            plan = Plan(store, NOW, events=[], card_state=lambda _card: next_up_time.STATE_ADDED)
            made = event("Contoso form", at(20, 0), at(21, 0))
            strip = day_strip.build([made], NOW, plan=plan, titles={REF_A: "Contoso form"}, plan_events=[made]).strip
        self.assertEqual(strip["blocks"], [])
        self.assertEqual([item["title"] for item in strip["events"]], ["Contoso form"])

    def test_the_strip_passes_the_pages_checker_with_every_part_in_it(self) -> None:
        events = [event("Contoso review", at(19, 0), at(20, 30), link=PAGE_URL), event("Northwind sync", at(19, 30), at(20, 0))]
        made = day_strip.build(events, NOW, plan_events=events, candidates=[row(REF_A, "Prepare the Adatum demo")],
                               token=GoLinks().token_for)
        body = {"first": 0, "last": 0, "now_min": -1, "ticks": [], "spans": [], "now": "", "rows": [], "strip": made.strip}
        message = {"type": "frame", "id": "now-day", "kind": "calendar", "title": "Today", "meta": "", "body": body,
                   "status": "ok", "status_text": "", "status_meta": "", "waits": "", "changed": False, "pinned": False,
                   "closed": False}
        checked = protocol.check_message(message, set(), set())
        self.assertEqual(json.loads(checked.text)["body"]["strip"], made.strip)
        self.assertLess(len(checked.text), protocol.MESSAGE_CAP // 4)


# --------------------------------------------------------------------------
class SuggestTests(unittest.TestCase):
    def suggest(self, candidates, events=(), now=NOW, taken=()) -> list[day_strip.Suggestion]:
        return day_strip.suggest(candidates, list(events), day_strip.window(now), now, taken=taken)

    def test_a_row_due_today_tomorrow_or_the_day_after_is_suggested_and_a_later_or_undated_one_is_not(self) -> None:
        for due in (DAY, DAY + timedelta(days=1), DAY + timedelta(days=2), DAY - timedelta(days=3)):          # (the last: overdue)
            self.assertEqual([s.ref for s in self.suggest([row(REF_A, "Task", due)])], [REF_A], due)
        for due in (DAY + timedelta(days=3), DAY + timedelta(days=30), None):
            self.assertEqual(self.suggest([row(REF_A, "Task", due)]), [], due)
        self.assertEqual([s.ref for s in self.suggest([row(REF_A, "Task", None, late=True)])], [REF_A])       # a briefing item overdue

    def test_at_most_two_and_the_top_rows_first_skipping_those_that_do_not_qualify(self) -> None:
        found = self.suggest([row(REF_A, "Far off", DAY + timedelta(days=9)), row(REF_B, "First", DAY), row(REF_C, "Second", DAY),
                              row(REF_D, "Third", DAY)])
        self.assertEqual([s.ref for s in found], [REF_B, REF_C])
        self.assertEqual(day_strip.SUGGEST_MAX, 2)

    def test_a_form_a_survey_or_a_reply_is_half_an_hour_and_anything_else_an_hour(self) -> None:
        found = self.suggest([row(REF_A, "Fill the Fabrikam survey"), row(REF_B, "Prepare the Contoso demo")])
        self.assertEqual([s.minutes for s in found], [30, 60])
        self.assertEqual([(s.end - s.start) for s in found], [timedelta(minutes=30), timedelta(hours=1)])

    def test_each_is_in_the_earliest_free_time_on_a_half_hour_after_now_and_they_follow_one_another(self) -> None:
        found = self.suggest([row(REF_A, "Prepare the Contoso demo"), row(REF_B, "Write the Adatum report")])
        self.assertEqual([(s.start, s.end) for s in found], [(at(19, 0), at(20, 0)), (at(20, 0), at(21, 0))])   # 6:40 now: 7 PM first
        for s in found:
            self.assertEqual(s.start.minute % 30, 0)
            self.assertGreater(s.start, NOW + timedelta(minutes=2))

    def test_never_over_an_event_a_block_the_owner_asked_for_or_each_other(self) -> None:
        events = [event("Standup", at(19, 0), at(19, 30)), event("Review", at(20, 0), at(20, 45))]
        found = self.suggest([row(REF_A, "Prepare the Contoso demo"), row(REF_B, "Write the Adatum report"),
                              row(REF_C, "Fill the Fabrikam survey")], events)
        self.assertEqual([(s.start, s.end) for s in found], [(at(21, 0), at(22, 0)), (at(22, 0), at(23, 0))])   # the gaps are too short
        spans = [(minutes(s.start), minutes(s.end)) for s in found]
        busy = [(minutes(e.start), minutes(e.end)) for e in events]
        for number, span in enumerate(spans):
            self.assertFalse(any(overlap(span, other) for other in busy), span)
            self.assertFalse(any(overlap(span, other) for other in spans[number + 1:]), span)
        taken = [(at(19, 0), at(20, 0))]                                                                   # a block already asked for
        again = self.suggest([row(REF_A, "Prepare the Contoso demo")], taken=taken)
        self.assertEqual(again[0].start, at(20, 0))

    def test_no_suggestion_when_the_calendar_was_not_read_far_enough_and_none_when_the_day_is_full(self) -> None:
        self.assertEqual(day_strip.suggest([row(REF_A, "Task")], None, day_strip.window(NOW), NOW), [])
        full = [event("Gala", at(18, 45), at(23, 0))]
        self.assertEqual(self.suggest([row(REF_A, "Task"), row(REF_B, "Fill the Fabrikam survey")], full), [])   # not tomorrow's time

    def test_a_short_one_fits_where_an_hour_does_not(self) -> None:
        events = [event("Early", at(19, 0), at(21, 30)), event("Late", at(22, 0), at(23, 0))]                 # a half hour free, 9:30-10
        found = self.suggest([row(REF_A, "Prepare the Contoso demo"), row(REF_B, "Fill the Fabrikam survey")], events)
        self.assertEqual([(s.ref, s.start) for s in found], [(REF_B, at(21, 30))])

    def test_after_10_pm_it_suggests_into_tomorrow_morning(self) -> None:
        now = at(22, 30)
        found = self.suggest([row(REF_A, "Prepare the Contoso demo")], [event("Standup", at(8, 0, 11), at(8, 30, 11))], now=now)
        self.assertEqual([(s.start, s.end) for s in found], [(at(8, 30, 11), at(9, 30, 11))])

    def test_the_strip_carries_them_dashed_on_the_first_lane_with_their_ref_and_start(self) -> None:
        made = day_strip.build([], NOW, plan_events=[], candidates=[row(REF_A, "Prepare the Contoso demo")])
        self.assertEqual(made.count, 1)
        self.assertEqual(made.strip["blocks"], [{"ref": REF_A, "at": "2026-12-10T19:00", "start": 1140, "end": 1200,
                                                 "title": "Prepare the Contoso demo", "time": "7:00-8:00 PM", "lane": 0,
                                                 "state": "suggest"}])
        self.assertEqual(made.suggestions[0].start, at(19, 0))
        self.assertTrue(day_strip.build([], NOW, plan_events=[]).empty)


# --------------------------------------------------------------------------
class ProtocolTests(unittest.TestCase):
    FRAME = "now-day"

    def strip(self, **changes) -> dict:
        base = day_strip.build([event("Standup", at(19, 0), at(20, 0))], NOW, plan_events=[],
                               candidates=[row(REF_A, "Prepare the Contoso demo"), row(REF_B, "Fill the Fabrikam survey")]).strip
        return {**base, **changes}

    def body(self, strip: dict) -> dict:
        return {"first": 0, "last": 0, "now_min": -1, "ticks": [], "spans": [], "now": "", "rows": [], "strip": strip}

    def refused(self, strip) -> str:
        with self.assertRaises(protocol.Refused) as caught:
            protocol._calendar_body(self.body(strip))  # noqa: SLF001 - the body checker the frame check calls
        return caught.exception.reason

    def test_a_good_strip_is_taken_whole_and_a_calendar_without_one_is_as_before(self) -> None:
        strip = self.strip()
        self.assertEqual(protocol._calendar_body(self.body(strip))["strip"], strip)  # noqa: SLF001
        plain = protocol._calendar_body({"first": 0, "last": 0, "now_min": -1, "ticks": [], "spans": [], "now": "", "rows": []})  # noqa: SLF001
        self.assertNotIn("strip", plain)

    def test_a_strip_that_is_not_one_the_app_would_send_is_refused(self) -> None:
        good = self.strip()
        block = dict(good["blocks"][0])
        bad = [dict(good, extra=1), {k: v for k, v in good.items() if k != "blocks"}, dict(good, day="tomorrow"),
               dict(good, first=-1), dict(good, last=good["first"]), dict(good, last=2000), dict(good, label="LATER"),
               dict(good, now_min=5), dict(good, now_min=True), dict(good, ticks="x"), dict(good, events=[{"start": 0}]),
               dict(good, events=[dict(good["events"][0], lane=3)]), dict(good, events=[dict(good["events"][0], go="https://x.example/")]),
               dict(good, events=[dict(good["events"][0], state="soon")]), dict(good, events=[dict(good["events"][0], url="x")]),
               dict(good, events=[good["events"][0]] * 17), dict(good, allday=["a", "b", "c", "d"]),
               dict(good, blocks=[dict(block, lane=1)]),                           # a suggestion is on the first lane
               dict(good, blocks=[dict(block, state="maybe")]), dict(good, blocks=[dict(block, ref="bad ref")]),
               dict(good, blocks=[dict(block, at="2026-12-10T19:15")]), dict(good, blocks=[dict(block, link="x")]),
               dict(good, blocks=[block, block]),                                  # one ref twice
               dict(good, blocks=[dict(good["blocks"][0], ref=REF_A), dict(good["blocks"][1], ref=REF_B),
                                  dict(block, ref=REF_C, state="suggest")]),       # three suggested
               dict(good, blocks=[dict(block, title="x" * 61)]), None, [], "strip"]
        for number, strip in enumerate(bad):
            with self.assertRaises(protocol.Refused, msg=number):
                protocol._calendar_body(self.body(strip))  # noqa: SLF001

    def test_the_refs_a_calendar_frame_suggests_are_the_ones_a_press_may_name(self) -> None:
        message = {"kind": "calendar", "body": self.body(self.strip())}
        self.assertEqual(protocol.strip_refs(message), (REF_A, REF_B))
        self.assertEqual(protocol.strip_refs({"kind": "todos", "body": self.body(self.strip())}), ())
        self.assertEqual(protocol.strip_refs({"kind": "calendar", "body": {"rows": []}}), ())
        self.assertEqual(protocol.strip_refs(None), ())
        kept = self.strip()
        kept["blocks"] = [dict(kept["blocks"][0], state="kept"), kept["blocks"][1]]
        self.assertEqual(protocol.strip_refs({"kind": "calendar", "body": self.body(kept)}), (REF_B,))

    def check(self, payload: dict, strips=None, known=(FRAME, "other")) -> protocol.Request:
        offered = {self.FRAME: (REF_A, REF_B)} if strips is None else strips
        return protocol.check_request("keep_block", json.dumps(payload), set(known), strips=offered)

    def refused_press(self, payload: dict, **kw) -> str:
        with self.assertRaises(protocol.Refused) as caught:
            self.check(payload, **kw)
        return caught.exception.reason

    def test_a_keep_names_the_frame_and_the_refs_it_suggested_and_nothing_else(self) -> None:
        one = self.check({"id": self.FRAME, "refs": [REF_A]})
        self.assertEqual((one.kind, one.frame_id, one.refs), ("keep_block", self.FRAME, (REF_A,)))
        both = self.check({"id": self.FRAME, "refs": [REF_B, REF_A]})
        self.assertEqual(both.refs, (REF_B, REF_A))
        good = {"id": self.FRAME, "refs": [REF_A]}
        self.assertEqual(self.refused_press(dict(good, refs=[REF_C])), protocol.R_ID)               # not one it suggested
        self.assertEqual(self.refused_press(dict(good, refs=[REF_A, REF_C])), protocol.R_ID)
        self.assertEqual(self.refused_press(dict(good, refs=[])), protocol.R_ID)
        self.assertEqual(self.refused_press(dict(good, refs=[REF_A, REF_A])), protocol.R_ID)
        self.assertEqual(self.refused_press(dict(good, refs=[REF_A, REF_B, REF_C])), protocol.R_TOO_LONG)
        self.assertEqual(self.refused_press(dict(good, id="other")), protocol.R_ID)                  # a frame with no strip
        self.assertEqual(self.refused_press(dict(good, id="nowhere")), protocol.R_ID)
        self.assertEqual(self.refused_press(good, strips={}), protocol.R_ID)
        self.assertIn(self.refused_press(dict(good, refs=REF_A)), (protocol.R_SHAPE,))
        self.assertIn(self.refused_press(dict(good, refs=["bad ref"])), (protocol.R_ID,))
        self.assertEqual(self.refused_press({"id": self.FRAME}), protocol.R_FIELD)
        for extra in ("at", "start", "title", "url", "link", "slot", "ref"):
            self.assertEqual(self.refused_press(dict(good, **{extra: "2026-12-10T19:00"})), protocol.R_FIELD, extra)

    def test_the_kind_is_on_the_list_and_the_bridge_hands_it_the_frames_suggested_refs(self) -> None:
        self.assertIn("keep_block", protocol.REQUEST_KINDS)
        self.assertEqual(protocol.kind_word("keep_block"), "keep_block")
        delivered: list[protocol.Request] = []
        bridge = BoardBridge(None, known=lambda: {self.FRAME}, deliver=delivered.append, strips=lambda: {self.FRAME: (REF_A,)})
        bridge.post("keep_block", json.dumps({"id": self.FRAME, "refs": [REF_A]}))
        bridge.post("keep_block", json.dumps({"id": self.FRAME, "refs": [REF_B]}))
        bridge.post("keep_block", json.dumps({"id": self.FRAME, "refs": [REF_A, REF_B]}))
        self.assertEqual([(item.kind, item.refs) for item in delivered], [("keep_block", (REF_A,))])
        self.assertEqual(bridge.counts().get("accepted:keep_block"), 1)
        none = BoardBridge(None, known=lambda: {self.FRAME}, deliver=delivered.append)             # no table: nothing may be kept
        none.post("keep_block", json.dumps({"id": self.FRAME, "refs": [REF_A]}))
        self.assertEqual(len(delivered), 1)


# --------------------------------------------------------------------------
def deadline(title: str, due: date | datetime) -> Deadline:
    return Deadline(title, due, origin="page")


class Ctl(SimpleNamespace):
    """canvas_now.NowController's own methods on plain data (no Qt): its day frame, its candidates, its strip."""

    _day = canvas_now.NowController._day
    _with_strip = canvas_now.NowController._with_strip
    _wall_zone = canvas_now.NowController._wall_zone
    _candidates = canvas_now.NowController._candidates
    _todos = canvas_now.NowController._todos
    suggestion = canvas_now.NowController.suggestion

    def _now(self):
        return self.clock

    def _hour24(self):
        return False

    def _answer_shows_day(self, _built):
        return False


class NowFrameTests(unittest.TestCase):
    """The day frame canvas_now builds: the strip over the rows, the suggestions only for the rows that may have them."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.store = LaterStore(Path(tmp.name))
        self.states: dict[str, str] = {}
        self.events = [event("Contoso standup", datetime(2026, 12, 10, 19, 0, tzinfo=PDT), datetime(2026, 12, 10, 19, 30, tzinfo=PDT),
                             link=PAGE_URL)]
        self.deadlines = [deadline("Prepare the Contoso demo", DAY), deadline("Fill the Fabrikam survey", DAY + timedelta(days=1)),
                          deadline("Write the Northwind essay", DAY + timedelta(days=9))]

    def ctl(self, now: datetime = NOW, events=None, deadlines=None) -> Ctl:
        events = self.events if events is None else events
        plan = Plan(self.store, now, events=events, card_state=lambda card: self.states.get(card, ""))
        host = SimpleNamespace(_actions=[], _merged_deadlines=self.deadlines if deadlines is None else deadlines,
                               _store=SimpleNamespace(get=lambda _id: {}), rundown=None, _briefing=None, _next_up_keys=None,
                               _agenda_events=events, next_up=SimpleNamespace(plan=lambda _h24: plan),
                               _plan_now_wall=lambda: now)
        desk = SimpleNamespace(go_links=GoLinks(), _now=lambda: now, _hour24=lambda: False)
        return Ctl(host=host, desk=desk, clock=now.replace(tzinfo=PDT), _listed=frozenset(), _plan_seen=None, _suggested={})

    def frame(self, ctl: Ctl) -> dict:
        built = ctl._day()("now-day")  # noqa: SLF001
        self.assertEqual(built.frame["status"], "ok")
        protocol.check_message(dict(built.frame, changed=False, pinned=False, closed=False), set(), set())     # the page takes it
        return built.frame

    def test_the_day_frame_keeps_its_title_and_rows_and_the_strip_takes_the_day_bars_place(self) -> None:
        frame = self.frame(self.ctl())
        body = frame["body"]
        self.assertEqual((frame["title"], frame["kind"]), ("Today", "calendar"))
        self.assertEqual([row_["title"] for row_ in body["rows"]], ["Contoso standup"])        # the rows are still listed
        self.assertEqual((body["first"], body["last"], body["spans"], body["ticks"]), (0, 0, [], []))
        self.assertEqual([item["title"] for item in body["strip"]["events"]], ["Contoso standup"])
        self.assertRegex(body["strip"]["events"][0]["go"], r"^g[0-9a-f]{20}$")

    def test_the_two_top_rows_due_soon_are_suggested_and_the_meta_says_so(self) -> None:
        ctl = self.ctl()
        frame = self.frame(ctl)
        blocks = frame["body"]["strip"]["blocks"]
        self.assertEqual([(block["title"], block["state"], block["time"]) for block in blocks],
                         [("Prepare the Contoso demo", "suggest", "7:30-8:30 PM"), ("Fill the Fabrikam survey", "suggest", "8:30-9:00 PM")])
        self.assertTrue(frame["meta"].endswith("2 suggested"), frame["meta"])
        self.assertLessEqual(protocol.units(frame["meta"]), protocol.META_CAP)
        self.assertEqual(sorted(ctl._suggested), sorted(block["ref"] for block in blocks))     # noqa: SLF001 - what a Keep books
        again = ctl.suggestion(blocks[0]["ref"])
        self.assertEqual((again.start, again.minutes, again.title), (at(19, 30), 60, "Prepare the Contoso demo"))
        self.assertNotIn("Write the Northwind essay", [block["title"] for block in blocks])    # not due within 2 days

    def test_a_row_with_a_block_a_row_put_off_and_a_row_done_get_no_suggestion(self) -> None:
        ctl = self.ctl()
        rows = {row_["text"]: row_["ref"] for row_ in ctl._todos(probe=True).frame["body"]["rows"]}   # noqa: SLF001
        self.store.block(rows["Prepare the Contoso demo"], "a1b2c3d4e5f60001", at(21, 0), at(22, 0), "Today 9 PM")
        self.states["a1b2c3d4e5f60001"] = next_up_time.STATE_ADDED
        frame = self.frame(self.ctl())
        blocks = {block["title"]: block["state"] for block in frame["body"]["strip"]["blocks"]}
        self.assertEqual(blocks, {"Prepare the Contoso demo": "kept", "Fill the Fabrikam survey": "suggest"})   # solid, not suggested
        self.assertTrue(frame["meta"].endswith("1 suggested"), frame["meta"])
        self.store.hide(rows["Fill the Fabrikam survey"], at(23, 0, 11), "Tomorrow", NOW)                 # put off to Later
        frame = self.frame(self.ctl())
        self.assertEqual([block["state"] for block in frame["body"]["strip"]["blocks"]], ["kept"])
        self.assertNotIn("suggested", frame["meta"])

    def test_a_marked_row_whose_card_failed_is_suggested_again(self) -> None:
        ctl = self.ctl()
        rows = {row_["text"]: row_["ref"] for row_ in ctl._todos(probe=True).frame["body"]["rows"]}   # noqa: SLF001
        self.store.block(rows["Prepare the Contoso demo"], "a1b2c3d4e5f60001", at(21, 0), at(22, 0), "Today 9 PM")
        # (no card state: the block never happened)
        titles = [block["title"] for block in self.frame(self.ctl())["body"]["strip"]["blocks"]]
        self.assertEqual(titles, ["Prepare the Contoso demo", "Fill the Fabrikam survey"])

    def test_no_events_and_no_suggestion_is_the_short_nothing_booked_frame_as_before(self) -> None:
        frame = self.ctl(events=[], deadlines=[])._day()("now-day").frame  # noqa: SLF001
        self.assertEqual((frame["status"], frame["status_text"]), ("empty", canvas_now.NOTHING_BOOKED))
        self.assertNotIn("strip", frame["body"])

    def test_no_events_but_a_suggestion_still_shows_the_strip_with_the_date_and_no_event_count(self) -> None:
        frame = self.frame(self.ctl(events=[]))
        self.assertEqual(frame["body"]["rows"], [])
        self.assertEqual(len(frame["body"]["strip"]["blocks"]), 2)
        self.assertNotIn("event", frame["meta"])
        self.assertTrue(frame["meta"].endswith("2 suggested"))

    def test_the_calendar_not_read_far_enough_shows_the_events_but_suggests_nothing(self) -> None:
        ctl = self.ctl()
        ctl.host.next_up = SimpleNamespace(plan=lambda _h24: Plan(self.store, NOW, events=None))
        frame = self.frame(ctl)
        self.assertEqual(frame["body"]["strip"]["blocks"], [])
        self.assertEqual([item["title"] for item in frame["body"]["strip"]["events"]], ["Contoso standup"])
        self.assertNotIn("suggested", frame["meta"])

    def test_no_plan_at_all_still_draws_the_events(self) -> None:
        ctl = self.ctl()
        ctl.host.next_up = None
        frame = self.frame(ctl)
        self.assertEqual(frame["body"]["strip"]["blocks"], [])
        self.assertEqual(len(frame["body"]["strip"]["events"]), 1)

    def test_a_strip_that_cannot_be_made_leaves_the_day_as_it_was(self) -> None:
        ctl = self.ctl()
        ctl._candidates = lambda: 1 / 0  # noqa: SLF001
        frame = ctl._day()("now-day").frame  # noqa: SLF001
        self.assertNotIn("strip", frame["body"])
        self.assertEqual([row_["title"] for row_ in frame["body"]["rows"]], ["Contoso standup"])
        self.assertEqual(ctl._suggested, {})  # noqa: SLF001

    def test_after_10_pm_the_frame_shows_tomorrow_with_its_events_and_morning_suggestions(self) -> None:
        late = at(22, 30)
        events = [event("Early call", datetime(2026, 12, 11, 8, 0, tzinfo=PDT), datetime(2026, 12, 11, 8, 30, tzinfo=PDT))]
        frame = self.frame(self.ctl(now=late, events=events))
        strip = frame["body"]["strip"]
        self.assertEqual((strip["label"], strip["day"], strip["now_min"]), ("TOMORROW", "2026-12-11", -1))
        self.assertEqual([item["title"] for item in strip["events"]], ["Early call"])
        self.assertEqual([(block["title"], block["time"]) for block in strip["blocks"]],
                         [("Prepare the Contoso demo", "8:30-9:30 AM"), ("Fill the Fabrikam survey", "9:30-10:00 AM")])


# --------------------------------------------------------------------------
class KeepTests(later.ScheduleFlowCase):
    """Keep and Keep both on the app: the NextUp.schedule route, its cards, rules and Undo."""

    FRAME = "now-day"

    def strip_app(self, **kw) -> None:
        self.go(**kw)
        today = self.wall().date()
        self.deadlines = [deadline("Prepare the Contoso demo", today), deadline("Fill the Fabrikam survey", today)]
        self.events = [CalendarEvent("Contoso standup", start=self.wall().replace(hour=14, minute=30).replace(tzinfo=PDT),
                                     end=self.wall().replace(hour=15, minute=0).replace(tzinfo=PDT))]
        self.hold()
        self.shown: list[dict] = []
        self.toasts: list[tuple[str, str]] = []
        self.now_ctl = Ctl(host=self.c, desk=SimpleNamespace(go_links=GoLinks(), _now=self.c._now, _hour24=lambda: False),
                           clock=self.c._now(), _listed=frozenset(), _plan_seen=None, _suggested={})
        self.desk = SimpleNamespace(host=self.c, feed=SimpleNamespace(frame_message=lambda frame_id: self.current.get(frame_id)),
                                    canvas=SimpleNamespace(now=self.now_ctl), counts=Counter(),
                                    toast=lambda text, undo="": self.toasts.append((text, undo)), _refresh_now=lambda: None)
        self.current: dict[str, dict] = {}
        self.redraw()

    def hold(self) -> None:
        """What the window holds: the calendar read and the deadlines as the test set them (the app re-reads both after a card)."""
        self.c._merged_deadlines = list(self.deadlines)
        self.c._agenda_events = list(self.events)

    def redraw(self) -> dict:
        self.hold()
        frame = self.now_ctl._day()(self.FRAME).frame  # noqa: SLF001
        self.current[self.FRAME] = frame
        return frame

    def press(self, *refs: str) -> None:
        self.hold()
        desk_ui.DeskController._on_keep_block(self.desk, self.FRAME, list(refs))  # noqa: SLF001

    def blocks(self) -> dict[str, dict]:
        return {block["title"]: block for block in self.redraw()["body"]["strip"]["blocks"]}

    def test_the_strip_suggests_two_blocks_into_free_time_after_now(self) -> None:
        self.strip_app()
        blocks = self.blocks()
        self.assertEqual({title: block["state"] for title, block in blocks.items()},
                         {"Prepare the Contoso demo": "suggest", "Fill the Fabrikam survey": "suggest"})
        first, second = sorted(blocks.values(), key=lambda block: block["start"])
        self.assertLessEqual(first["end"], second["start"])
        self.assertGreater(first["start"], 13 * 60 + 52)                                    # after 1:52 PM

    def test_keep_makes_the_calendar_block_at_once_with_the_rows_title_and_the_undo_and_the_block_turns_solid(self) -> None:
        self.strip_app()
        suggested = self.blocks()["Prepare the Contoso demo"]
        self.press(suggested["ref"])
        card = self.ask()[0]
        self.assertEqual((card.kind, card.source, card.title), ("calendar", "ask", "Prepare the Contoso demo"))
        self.assertEqual(card.start, datetime.fromisoformat(suggested["at"]))
        self.assertEqual(card.end - card.start, timedelta(hours=1))
        self.assertEqual(card.recipients(), ())                                              # no guests, ever
        self.done(card)
        self.assertEqual([call[0] for call in self.writes(self.personal)], ["create"])
        self.assertIn(card.id, self.c._undos)                                                # the 10-minute Undo
        self.assertEqual(self.next_up.plan().mark(suggested["ref"]),
                         (f"✓ {self.toasts[0][0].split(': Today ')[1]}", False))              # today: the time alone, no "Today"
        self.assertTrue(self.toasts[0][0].startswith("Adding to Google Calendar: Today "), self.toasts)
        self.assertEqual(self.desk.counts["keep_block:taken"], 1)
        blocks = self.blocks()                                                               # drawn again: solid, and not suggested twice
        self.assertEqual(blocks["Prepare the Contoso demo"]["state"], "kept")
        self.assertEqual(blocks["Fill the Fabrikam survey"]["state"], "suggest")
        spans = [(block["start"], block["end"]) for block in blocks.values()]
        self.assertFalse(overlap(spans[0], spans[1]), spans)                                 # (the kept block counts as busy)

    def test_keep_both_asks_for_both_blocks_and_both_turn_solid(self) -> None:
        self.strip_app()
        suggested = self.blocks()
        self.press(*(block["ref"] for block in suggested.values()))
        cards = self.ask()
        self.assertEqual(sorted(card.title for card in cards), ["Fill the Fabrikam survey", "Prepare the Contoso demo"])
        self.done(*cards)
        self.assertEqual([call[0] for call in self.writes(self.personal)], ["create", "create"])
        self.assertEqual(self.toasts, [("Adding 2 blocks to Google Calendar", "")])           # one line for the two
        self.assertEqual({block["state"] for block in self.blocks().values()}, {"kept"})
        survey = next(card for card in cards if card.title == "Fill the Fabrikam survey")
        self.assertEqual(survey.end - survey.start, timedelta(minutes=30))                  # a survey: half an hour
        self.assertEqual(self.desk.counts["keep_block:taken"], 2)

    def test_the_same_blocks_as_a_board_schedule_pick_of_the_same_free_time(self) -> None:
        self.strip_app()
        block = self.blocks()["Prepare the Contoso demo"]
        start = datetime.fromisoformat(block["at"])
        picked = self.next_up.schedule(block["ref"], "Prepare the Contoso demo", "", start, 60, offered=True)   # the popover's own call
        self.assertTrue(picked.ok)
        card = self.ask()[0]
        self.done(card)
        self.assertEqual((card.title, card.start, card.end - card.start), ("Prepare the Contoso demo", start, timedelta(hours=1)))

    def test_calendar_off_in_autonomy_leaves_both_cards_for_a_click_and_the_blocks_say_they_wait(self) -> None:
        self.extra = "\n[autonomy]\ncalendar = false\nrsvp = true\n"
        self.strip_app()
        self.press(*(block["ref"] for block in self.blocks().values()))
        cards = self.ask()
        self.assertEqual(len(cards), 2)
        for card in cards:
            self.waits(card)
        self.assertEqual(self.writes(self.personal), [])                                    # nothing reached Google
        self.assertEqual(self.toasts, [("2 waiting for your OK in Approvals", "")])
        self.assertEqual({block["state"] for block in self.blocks().values()}, {"waits"})   # dashed, "waits", not solid
        self.card(cards[0]).approve_button.click()                                          # the owner's click: the same path
        self.done(cards[0])
        self.assertEqual(len(self.writes(self.personal)), 1)

    def test_the_undo_of_a_kept_block_is_the_cards_own_and_the_row_is_suggested_again(self) -> None:
        self.strip_app()
        ref = self.blocks()["Prepare the Contoso demo"]["ref"]
        self.press(ref)
        card = self.ask()[0]
        self.done(card)
        token = self.next_up.on_card_result(card.id, True).undo
        self.c._undos[card.id].shown -= 5
        self.assertTrue(self.next_up.undo(token))
        self.assertTrue(wait_for(lambda: card.id not in self.c._jobs, 10))
        settle()
        self.assertEqual(self.blocks()["Prepare the Contoso demo"]["state"], "suggest")

    def test_ignoring_the_suggestions_does_nothing(self) -> None:
        self.strip_app()
        self.blocks()
        self.redraw()
        self.assertEqual(self.ask(), [])
        self.assertEqual(self.next_up.store._blocks, {})                                       # noqa: SLF001
        self.assertEqual(self.writes(self.personal), [])
        self.assertEqual(self.toasts, [])

    def test_a_press_for_a_block_the_frame_did_not_suggest_or_for_a_time_that_has_gone_stale_makes_nothing(self) -> None:
        self.strip_app()
        blocks = self.blocks()
        self.press("nt-" + "e" * 32)                                                           # not in the frame
        self.assertEqual((self.ask(), self.desk.counts["keep_block:refused"]), ([], 1))
        ref = blocks["Prepare the Contoso demo"]["ref"]
        stale = dict(self.current[self.FRAME])
        stale["body"] = dict(stale["body"], strip=dict(stale["body"]["strip"], blocks=[dict(block, at="2026-10-04T23:00") if block["ref"] == ref else block
                                                                                 for block in stale["body"]["strip"]["blocks"]]))
        self.current[self.FRAME] = stale                                                       # (the frame says another time than the app's table)
        self.press(ref)
        self.assertEqual(self.ask(), [])
        self.assertEqual(self.desk.counts["keep_block:refused"], 2)
        self.current["other"] = {"kind": "todos", "body": {"rows": []}}
        desk_ui.DeskController._on_keep_block(self.desk, "other", [ref])  # noqa: SLF001
        self.assertEqual(self.ask(), [])

    def test_a_free_time_taken_since_is_refused_with_the_schedule_words_and_makes_nothing(self) -> None:
        self.strip_app()
        block = self.blocks()["Prepare the Contoso demo"]
        start = datetime.fromisoformat(block["at"])
        self.events = [*self.events, CalendarEvent("Pop-up", start=(start + timedelta(minutes=15)).replace(tzinfo=PDT),
                                                   end=(start + timedelta(minutes=45)).replace(tzinfo=PDT))]
        self.press(block["ref"])
        self.assertEqual(self.ask(), [])
        self.assertEqual(self.toasts, [("That time was taken - pick another", "")])

    def test_keep_never_writes_notion_or_makes_a_to_do(self) -> None:
        self.strip_app()
        calls = list(getattr(getattr(self.app.client, "session", None), "calls", []))
        self.press(*(block["ref"] for block in self.blocks().values()))
        self.done(*self.ask())
        self.assertFalse(any(item.kind == actions.TODO for item in self.c._actions))
        self.assertEqual(list(getattr(getattr(self.app.client, "session", None), "calls", [])), calls)


# --------------------------------------------------------------------------
class GoItemTests(unittest.TestCase):
    """The Go of an event block: the frame is a calendar frame the app sent with that token in its strip."""

    def setUp(self) -> None:
        self.opened: list[str] = []
        self.links = GoLinks()
        events = [event("Contoso review", at(19, 0), at(20, 0), link=PAGE_URL)]
        strip = day_strip.build(events, NOW, plan_events=events, token=self.links.token_for).strip
        self.token = strip["events"][0]["go"]
        message = {"kind": "calendar", "body": {"rows": [], "strip": strip}}
        messages = {"now-day": message, "txt": {"kind": "text", "body": {"text": "x"}}}
        self.desk = SimpleNamespace(feed=SimpleNamespace(frame_message=messages.get), counts=Counter(), go_links=self.links,
                                    host=SimpleNamespace(rundown=SimpleNamespace(open_link=lambda link: self.opened.append(link) or True)))

    def press(self, frame_id: str, token: str) -> None:
        desk_ui.DeskController._on_go_item(self.desk, frame_id, token)  # noqa: SLF001

    def test_an_event_block_opens_its_page_in_google_calendar_through_the_go_path(self) -> None:
        self.press("now-day", self.token)
        self.assertEqual(self.opened, [PAGE_URL])
        self.assertEqual(self.desk.counts["go_item:opened"], 1)

    def test_a_token_the_strip_did_not_send_or_a_frame_that_is_not_a_calendar_opens_nothing(self) -> None:
        other = self.links.token_for("https://www.google.com/calendar/event?eid=zzz")
        self.press("now-day", other)                                                 # a real token, but not on this frame
        self.press("txt", self.token)
        self.press("gone", self.token)
        self.press("now-day", "g" + "0" * 20)
        self.assertEqual(self.opened, [])
        self.assertEqual(self.desk.counts["go_item:opened"], 0)


if __name__ == "__main__":
    unittest.main()
