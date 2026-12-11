"""The "Next up" plan, part 5: the CALENDAR screen's data (briefing_reader.week_view) and what board.protocol takes of it.

Covered: the week's window (today and the next 6 days, 7 AM to 11 PM, the now-line only on today); the owner's events laid out in
lanes (overlapping ones share lanes and the width of their group, so no two collide; one name each; more overlaps than lanes are
counted, never drawn over another; the time words are the event's own times); all-day events in the band; the due chips (the open
rows by their due day, an overdue one on today, capped with a count); the suggestion rule (the open rows due within the week with no
mark, the earliest free time before the due day, a row due today or overdue a time today, never over an event, a block or another
suggestion, at most one per row and 5 in all, nothing when the calendar was not read); the blocks already asked for; Go tokens
for public https pages only; a hostile title; a week too big for a message cut down to fit; and the protocol (the "week" frame,
the "week" request and the CALENDAR button's word). Every name is made up."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

from briefing_reader import next_up_time, week_view
from briefing_reader.board import protocol
from briefing_reader.gcal import CalendarEvent
from briefing_reader.go_links import GoLinks
from briefing_reader.next_up_time import LaterStore, Plan
from briefing_reader.week_view import Due

DAY = date(2026, 12, 10)                              # a Thursday
NOW = datetime(2026, 12, 10, 18, 40)                  # 6:40 PM
REFS = ["nt-" + char * 32 for char in "abcdefgh"]
PAGE_URL = "https://www.google.com/calendar/event?eid=abc123"


def at(hour: int, minute: int = 0, day: int = 10) -> datetime:
    return datetime(2026, 12, day, hour, minute)


def event(title: str, start: datetime, end: datetime, **fields) -> CalendarEvent:
    return CalendarEvent(title, start=start, end=end, **fields)


def due(index: int, title: str, when: date | None = DAY, **fields) -> Due:
    return Due(REFS[index], title, day=when, **fields)


def day_of(result: week_view.Result, number: int) -> dict:
    return next(day for day in result.body["days"] if day["num"] == number)


def overlap(first: tuple[int, int], second: tuple[int, int]) -> bool:
    return first[0] < second[1] and second[0] < first[1]


# --------------------------------------------------------------------------
class WindowTests(unittest.TestCase):
    def test_the_week_is_today_and_the_next_six_days_with_7_am_to_11_pm_rows(self) -> None:
        result = week_view.build([], NOW)
        body = result.body
        self.assertEqual([day["date"] for day in body["days"]], [(DAY + timedelta(days=n)).isoformat() for n in range(7)])
        self.assertEqual([day["name"] for day in body["days"]], ["THU", "FRI", "SAT", "SUN", "MON", "TUE", "WED"])
        self.assertEqual([day["today"] for day in body["days"]], [True] + [False] * 6)
        self.assertEqual((body["first"], body["last"]), (7 * 60, 23 * 60))
        self.assertEqual([tick["text"] for tick in body["ticks"]][:3], ["7 AM", "8 AM", "9 AM"])
        self.assertEqual(body["ticks"][-1], {"at": 1380, "text": "11 PM"})
        self.assertEqual(week_view.build([], NOW, hour24=True).body["ticks"][-1]["text"], "23:00")
        self.assertEqual(result.title, "Week of Dec 10")

    def test_the_now_line_is_on_today_and_only_while_now_is_inside_the_rows(self) -> None:
        self.assertEqual(week_view.build([], NOW).body["now_min"], 18 * 60 + 40)
        self.assertEqual(week_view.build([], at(5, 30)).body["now_min"], -1)
        self.assertEqual(week_view.build([], at(23, 30)).body["now_min"], -1)
        self.assertEqual(week_view.days(at(23, 30))[0], DAY)                          # late at night the week still starts today

    def test_the_week_crosses_a_month_and_a_year_end(self) -> None:
        result = week_view.build([], datetime(2026, 12, 29, 9, 0))
        self.assertEqual([day["date"] for day in result.body["days"]][-3:], ["2027-01-02", "2027-01-03", "2027-01-04"])
        self.assertTrue(protocol.check_message(result.frame()).text)


# --------------------------------------------------------------------------
class LaneTests(unittest.TestCase):
    def build(self, events, **kw) -> week_view.Result:
        return week_view.build(events, NOW, **kw)

    def test_an_event_is_a_block_with_its_name_its_own_times_and_a_lane_of_one(self) -> None:
        result = self.build([event("Fabrikam standup", at(19, 0), at(20, 0))])
        self.assertEqual(day_of(result, 10)["events"], [{"start": 1140, "end": 1200, "title": "Fabrikam standup",
                                                         "time": "7:00-8:00 PM", "lane": 0, "lanes": 1, "state": ""}])

    def test_overlapping_events_share_lanes_and_their_groups_width_so_no_two_collide(self) -> None:
        events = [event("Contoso review", at(19, 0), at(20, 30)), event("Northwind sync", at(19, 30), at(20, 0)),
                  event("Adatum call", at(20, 0), at(21, 0)), event("Harbor Lights set-up", at(21, 0), at(21, 30))]
        found = {item["title"]: item for item in day_of(self.build(events), 10)["events"]}
        self.assertEqual((found["Contoso review"]["lane"], found["Northwind sync"]["lane"], found["Adatum call"]["lane"]), (0, 1, 1))
        self.assertEqual({found[name]["lanes"] for name in ("Contoso review", "Northwind sync", "Adatum call")}, {2})   # one group
        self.assertEqual((found["Harbor Lights set-up"]["lane"], found["Harbor Lights set-up"]["lanes"]), (0, 1))     # alone: whole width
        items = list(found.values())
        for index, one in enumerate(items):
            for other in items[index + 1:]:
                if overlap((one["start"], one["end"]), (other["start"], other["end"])):
                    self.assertNotEqual(one["lane"], other["lane"], (one["title"], other["title"]))

    def test_more_overlaps_than_lanes_are_counted_and_the_rest_stay_apart(self) -> None:
        events = [event(f"Meeting {name}", at(19, 0), at(20, 0)) for name in "ABCDE"]
        today = day_of(self.build(events), 10)
        self.assertEqual(len(today["events"]), protocol.WEEK_LANES)
        self.assertEqual(sorted(item["lane"] for item in today["events"]), [0, 1, 2])
        self.assertEqual({item["lanes"] for item in today["events"]}, {3})
        self.assertEqual(today["more"], 2)                                               # "+2" in the day's head

    def test_a_long_event_keeps_its_lane_while_short_ones_come_and_go_beside_it(self) -> None:
        events = [event("All evening", at(17, 0), at(22, 0)), event("First", at(18, 0), at(19, 0)), event("Second", at(19, 0), at(20, 0))]
        found = {item["title"]: item for item in day_of(self.build(events), 10)["events"]}
        self.assertEqual((found["All evening"]["lane"], found["First"]["lane"], found["Second"]["lane"]), (0, 1, 1))
        self.assertEqual({item["lanes"] for item in found.values()}, {2})

    def test_events_on_other_days_are_on_their_own_columns_and_the_ones_outside_the_week_are_left_out(self) -> None:
        events = [event("Friday", at(9, 0, 11), at(10, 0, 11)), event("Next Thursday", at(9, 0, 17), at(10, 0, 17)),
                  event("Last night", at(9, 0, 9), at(10, 0, 9)), event("Wednesday", at(9, 0, 16), at(10, 0, 16))]
        result = self.build(events)
        self.assertEqual([item["title"] for item in day_of(result, 11)["events"]], ["Friday"])
        self.assertEqual([item["title"] for item in day_of(result, 16)["events"]], ["Wednesday"])
        self.assertEqual(sum(len(day["events"]) for day in result.body["days"]), 2)

    def test_the_time_words_are_the_events_own_times_not_the_part_inside_the_rows(self) -> None:
        events = [event("Early start", at(5, 0), at(8, 0)), event("Late show", at(22, 30), at(23, 59))]
        found = {item["title"]: item for item in day_of(self.build(events), 10)["events"]}
        self.assertEqual((found["Early start"]["start"], found["Early start"]["time"]), (7 * 60, "5:00-8:00 AM"))      # drawn from 7, said 5 to 8
        self.assertEqual((found["Late show"]["end"], found["Late show"]["time"]), (23 * 60, "10:30-11:59 PM"))

    def test_an_event_is_past_now_or_ahead_by_the_clock_on_today_only(self) -> None:
        events = [event("Over", at(18, 0), at(18, 30)), event("Under way", at(18, 30), at(19, 0)), event("Ahead", at(19, 0), at(19, 30)),
                  event("Tomorrow", at(9, 0, 11), at(9, 30, 11))]
        result = self.build(events)
        self.assertEqual([item["state"] for item in day_of(result, 10)["events"]], ["past", "now", ""])
        self.assertEqual(day_of(result, 11)["events"][0]["state"], "")

    def test_a_declined_event_a_show_as_free_event_and_an_empty_one_are_not_drawn(self) -> None:
        events = [event("Declined", at(19, 0), at(20, 0), declined=True), event("Free marker", at(19, 0), at(20, 0), free=True),
                  event("Instant", at(19, 0), at(19, 0)), event("Kept", at(21, 0), at(22, 0))]
        self.assertEqual([item["title"] for item in day_of(self.build(events), 10)["events"]], ["Kept"])

    def test_aware_times_in_the_calendars_zone_are_read_as_wall_times(self) -> None:
        winter = timezone(timedelta(hours=-8))
        events = [event("Zoned", datetime(2026, 12, 10, 19, 0, tzinfo=winter), datetime(2026, 12, 10, 20, 0, tzinfo=winter))]
        result = week_view.build(events, NOW, zone="America/Los_Angeles")
        self.assertEqual([(item["start"], item["end"]) for item in day_of(result, 10)["events"]], [(1140, 1200)])

    def test_a_days_events_are_capped_and_the_rest_counted(self) -> None:
        events = [event(f"Slot {n}", at(7 + n, 0), at(7 + n, 30)) for n in range(16)]       # 16 on one day
        today = day_of(self.build(events), 10)
        self.assertLessEqual(len(today["events"]), protocol.WEEK_EVENTS_CAP)
        self.assertEqual(len(today["events"]) + today["more"], 16 - 0)

    def test_an_events_go_is_a_token_for_a_public_https_page_only(self) -> None:
        links = GoLinks()
        events = [event("With page", at(19, 0), at(20, 0), link=PAGE_URL), event("Plain http", at(20, 0), at(21, 0), link="http://calendar.example/x"),
                  event("No page", at(21, 0), at(22, 0))]
        gos = {item["title"]: item.get("go", "") for item in day_of(self.build(events, token=links.token_for), 10)["events"]}
        self.assertRegex(gos["With page"], r"^g[0-9a-f]{20}$")
        self.assertEqual((gos["Plain http"], gos["No page"]), ("", ""))
        self.assertEqual(links.resolve(gos["With page"]), PAGE_URL)
        self.assertNotIn("calendar.google", json.dumps(self.build(events, token=links.token_for).body))

    def test_a_hostile_title_is_cleaned_and_cut_to_the_frames_cap(self) -> None:
        result = self.build([event("Evil ‮<b>x</b> " + "w" * 200, at(19, 0), at(20, 0))])
        title = day_of(result, 10)["events"][0]["title"]
        self.assertLessEqual(protocol.units(title), protocol.TITLE_CAP)
        self.assertNotIn("‮", title)
        self.assertIn("<b>x</b>", title)


class AllDayTests(unittest.TestCase):
    def test_an_all_day_event_is_a_label_in_the_band_on_each_of_its_days_never_a_block(self) -> None:
        events = [CalendarEvent("Founders' day", all_day_start=DAY, all_day_end=DAY),
                  CalendarEvent("Conference", all_day_start=DAY - timedelta(days=1), all_day_end=DAY + timedelta(days=1)),
                  CalendarEvent("Last week's trip", all_day_start=DAY - timedelta(days=5), all_day_end=DAY - timedelta(days=3)),
                  CalendarEvent("Offsite", all_day_start=DAY + timedelta(days=3), all_day_end=DAY + timedelta(days=3))]
        result = week_view.build(events, NOW)
        self.assertEqual(day_of(result, 10)["allday"], ["Founders' day", "Conference"])
        self.assertEqual(day_of(result, 11)["allday"], ["Conference"])
        self.assertEqual(day_of(result, 13)["allday"], ["Offsite"])
        self.assertEqual(sum(len(day["events"]) for day in result.body["days"]), 0)

    def test_a_declined_or_free_all_day_event_and_more_than_three_are_left_out(self) -> None:
        events = [CalendarEvent("Declined", all_day_start=DAY, all_day_end=DAY, declined=True),
                  CalendarEvent("Free", all_day_start=DAY, all_day_end=DAY, free=True),
                  *(CalendarEvent(f"Day {n}", all_day_start=DAY, all_day_end=DAY) for n in range(5))]
        self.assertEqual(day_of(week_view.build(events, NOW), 10)["allday"], ["Day 0", "Day 1", "Day 2"])


# --------------------------------------------------------------------------
class ChipTests(unittest.TestCase):
    def test_a_row_is_a_chip_at_the_top_of_its_due_day_with_its_go(self) -> None:
        rows = [Due(REFS[0], "Fabrikam survey", go="g" + "1" * 20, day=DAY + timedelta(days=2)), due(1, "Contoso form"),
                Due(REFS[2], "Past due thing", day=DAY - timedelta(days=3), late=True), due(3, "Outside the week", DAY + timedelta(days=9)),
                due(4, "No day", None)]
        result = week_view.build([], NOW, rows=rows)
        self.assertEqual(day_of(result, 12)["chips"], [{"title": "Fabrikam survey", "go": "g" + "1" * 20}])
        self.assertEqual([chip["title"] for chip in day_of(result, 10)["chips"]], ["Contoso form", "Past due thing"])   # overdue: today
        self.assertEqual(sum(len(day["chips"]) for day in result.body["days"]), 3)                    # (none for the other two)

    def test_a_day_shows_three_chips_and_counts_the_rest(self) -> None:
        rows = [due(index, f"Task {index}") for index in range(5)]
        today = day_of(week_view.build([], NOW, rows=rows), 10)
        self.assertEqual((len(today["chips"]), today["chips_more"]), (3, 2))

    def test_a_row_with_a_mark_still_has_its_chip_but_no_suggestion(self) -> None:
        result = week_view.build([], NOW, rows=[due(0, "Contoso demo", marked=True)])
        self.assertEqual(len(day_of(result, 10)["chips"]), 1)
        self.assertEqual((result.suggestions, day_of(result, 10)["blocks"]), ([], []))

    def test_a_chip_has_a_go_only_for_a_token(self) -> None:
        chips = day_of(week_view.build([], NOW, rows=[due(0, "A"), Due(REFS[1], "B", go="not a token", day=DAY)]), 10)["chips"]
        self.assertEqual(chips, [{"title": "A"}, {"title": "B"}])


# --------------------------------------------------------------------------
class SuggestTests(unittest.TestCase):
    def suggest(self, rows, events=(), now=NOW, **kw):
        return week_view.suggest(rows, list(events) if events is not None else None, now, **kw)

    def test_a_row_due_later_is_placed_on_the_earliest_free_time_before_its_due_day(self) -> None:
        found = self.suggest([due(0, "Contoso demo prep", DAY + timedelta(days=4))])
        self.assertEqual([(item.ref, item.start, item.minutes) for item in found], [(REFS[0], at(19, 0), 60)])      # tonight, from 7 PM
        self.assertLess(found[0].start.date(), DAY + timedelta(days=4))

    def test_a_row_due_tomorrow_goes_today_and_one_due_today_or_overdue_goes_today_too(self) -> None:
        rows = [due(0, "Due tomorrow", DAY + timedelta(days=1)), due(1, "Due today"), Due(REFS[2], "Overdue", day=DAY - timedelta(days=2), late=True)]
        found = self.suggest(rows)
        self.assertEqual({item.start.date() for item in found}, {DAY})
        self.assertEqual(len(found), 3)

    def test_a_busy_evening_moves_the_block_to_the_next_free_day_before_the_due_day(self) -> None:
        events = [event("Dinner", at(18, 0), at(23, 0))]                                  # tonight is taken
        found = self.suggest([due(0, "Contoso demo prep", DAY + timedelta(days=3))], events)
        self.assertEqual(found[0].start, at(8, 0, 11))                                    # Friday 8 AM, before Sunday
        self.assertIsNone(next(iter(self.suggest([due(0, "Contoso demo prep", DAY + timedelta(days=1))], events)), None))   # no day before

    def test_a_row_due_within_the_week_only(self) -> None:
        rows = [due(0, "Inside", DAY + timedelta(days=6)), due(1, "Outside", DAY + timedelta(days=7)), due(2, "No day", None)]
        self.assertEqual([item.ref for item in self.suggest(rows)], [REFS[0]])

    def test_a_row_with_a_mark_is_skipped_and_the_others_are_not(self) -> None:
        rows = [due(0, "Marked", marked=True), due(1, "Open")]
        self.assertEqual([item.ref for item in self.suggest(rows)], [REFS[1]])

    def test_a_block_is_an_hour_or_half_an_hour_for_a_form_a_survey_or_a_reply(self) -> None:
        found = self.suggest([due(0, "Prepare the Contoso demo"), due(1, "Fill the Fabrikam survey")])
        self.assertEqual([item.minutes for item in found], [60, 30])

    def test_no_suggestion_overlaps_an_event_a_taken_block_or_another_suggestion(self) -> None:
        events = [event("Standup", at(19, 0), at(19, 30)), event("Call", at(20, 30), at(21, 0), calendar_id="primary")]
        taken = [(at(21, 0), at(22, 0))]
        rows = [due(index, f"Task number {index}", DAY + timedelta(days=index % 3 + 1)) for index in range(5)]
        found = self.suggest(rows, events, taken=taken)
        spans = [(item.start, item.end) for item in found] + [(at(19, 0), at(19, 30)), (at(20, 30), at(21, 0)), (at(21, 0), at(22, 0))]
        for index, one in enumerate(spans):
            for other in spans[index + 1:]:
                self.assertFalse(one[0] < other[1] and other[0] < one[1], (one, other))

    def test_at_most_five_in_all_and_one_per_row(self) -> None:
        rows = [due(index, f"Task {index}", DAY + timedelta(days=5)) for index in range(8)]
        found = self.suggest(rows)
        self.assertEqual(len(found), week_view.SUGGEST_MAX)
        self.assertEqual(len({item.ref for item in found}), 5)

    def test_a_suggestion_starts_on_a_half_hour_between_8_am_and_11_pm_and_after_now(self) -> None:
        rows = [due(index, f"Task {index}", DAY + timedelta(days=2)) for index in range(5)]
        for item in self.suggest(rows, now=at(7, 10)):
            self.assertEqual(item.start.minute % 30, 0)
            self.assertGreaterEqual(item.start, at(8, 0))
            self.assertLessEqual(item.end, datetime.combine(item.start.date(), datetime.min.time().replace(hour=23)))
            self.assertGreater(item.start, at(7, 10))
        late = self.suggest([due(0, "Late row")], now=at(22, 40))                         # no hour left today: nothing today
        self.assertEqual(late, [])

    def test_nothing_is_suggested_when_the_calendar_was_not_read(self) -> None:
        self.assertEqual(week_view.suggest([due(0, "Contoso demo")], None, NOW), [])

    def test_all_day_declined_and_free_events_leave_their_time_free(self) -> None:
        events = [CalendarEvent("Offsite", all_day_start=DAY, all_day_end=DAY), event("Declined", at(19, 0), at(23, 0), declined=True),
                  event("Marker", at(19, 0), at(23, 0), free=True)]
        self.assertEqual(self.suggest([due(0, "Contoso demo")], events)[0].start, at(19, 0))

    def test_the_week_builds_dashed_blocks_on_their_days_with_a_lane_to_themselves_and_a_count_in_the_meta(self) -> None:
        rows = [due(0, "Contoso demo prep", DAY + timedelta(days=4)), due(1, "Fill the Fabrikam survey", DAY + timedelta(days=2))]
        events = [event("Dinner", at(18, 0), at(23, 0))]
        result = week_view.build(events, NOW, rows=rows)
        blocks = [block for day in result.body["days"] for block in day["blocks"]]
        self.assertEqual(len(blocks), 2)
        for block in blocks:
            self.assertEqual((block["state"], block["lane"], block["lanes"]), ("suggest", 0, 1))
            self.assertRegex(block["at"], r"^2026-12-1[0-9]T\d\d:[03]0$")
        self.assertEqual((result.count, result.meta), (2, "2 suggested"))
        self.assertEqual({item.ref for item in result.suggestions}, {block["ref"] for block in blocks})
        self.assertTrue(protocol.check_message(result.frame()).text)


# --------------------------------------------------------------------------
class BlockTests(unittest.TestCase):
    def test_blocks_the_owner_asked_for_are_solid_when_added_and_dashed_while_they_wait_and_laid_in_the_lanes(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = LaterStore(tmp)
            store.block(REFS[0], "a1b2c3d4e5f60001", at(20, 0), at(21, 0), "Today 8 PM")
            store.block(REFS[1], "a1b2c3d4e5f60002", at(21, 0), at(21, 30), "Today 9 PM")
            store.block(REFS[2], "a1b2c3d4e5f60003", at(22, 0), at(22, 30), "Today 10 PM")           # its card failed: not drawn
            store.block(REFS[3], "a1b2c3d4e5f60004", at(9, 0, 12), at(10, 0, 12), "Sat 9 AM")         # another day of the week
            states = {"a1b2c3d4e5f60001": next_up_time.STATE_ADDED, "a1b2c3d4e5f60002": next_up_time.STATE_WAITS,
                      "a1b2c3d4e5f60004": next_up_time.STATE_ADDED}
            plan = Plan(store, NOW, events=[], card_state=lambda card: states.get(card, ""))
            events = [event("Contoso review", at(20, 30), at(21, 0))]                                  # overlaps the first block
            result = week_view.build(events, NOW, plan=plan, titles={REFS[0]: "Contoso form", REFS[1]: "Fabrikam survey", REFS[3]: "Tailspin lab"})
        today = day_of(result, 10)
        self.assertEqual([(block["title"], block["state"]) for block in today["blocks"]],
                         [("Contoso form", "kept"), ("Fabrikam survey", "waits")])
        lanes = {block["title"]: (block["lane"], block["lanes"]) for block in today["blocks"]}
        self.assertEqual(lanes["Contoso form"][1], 2)                                                     # shares lanes with the event
        self.assertNotEqual(lanes["Contoso form"][0], today["events"][0]["lane"])
        self.assertEqual([(block["title"], block["state"]) for block in day_of(result, 12)["blocks"]], [("Tailspin lab", "kept")])
        self.assertTrue(protocol.check_message(result.frame()).text)

    def test_a_block_the_calendar_shows_already_is_not_drawn_twice(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = LaterStore(tmp)
            store.block(REFS[0], "a1b2c3d4e5f60001", at(20, 0), at(21, 0), "Today 8 PM")
            plan = Plan(store, NOW, events=[], card_state=lambda card: next_up_time.STATE_ADDED)
            events = [event("Contoso form", at(20, 0), at(21, 0))]
            result = week_view.build(events, NOW, plan=plan, titles={REFS[0]: "Contoso form"})
        today = day_of(result, 10)
        self.assertEqual((len(today["events"]), today["blocks"]), (1, []))

    def test_a_kept_block_counts_as_busy_for_the_suggestions(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = LaterStore(tmp)
            store.block(REFS[0], "a1b2c3d4e5f60001", at(19, 0), at(20, 0), "Today 7 PM")
            plan = Plan(store, NOW, events=[], card_state=lambda card: next_up_time.STATE_WAITS)
            result = week_view.build([], NOW, plan=plan, rows=[due(1, "Contoso demo prep", DAY + timedelta(days=3))])
        self.assertEqual(result.suggestions[0].start, at(20, 0))


# --------------------------------------------------------------------------
class SizeTests(unittest.TestCase):
    def test_a_week_too_big_for_a_message_is_cut_down_until_it_fits(self) -> None:
        events = [event("é" * 60 + str(n), at(7 + n % 15, 0, 10 + day), at(7 + n % 15, 30, 10 + day)) for day in range(7) for n in range(15)]
        rows = [Due(REFS[n % 8], "ü" * 60, go="g" + "1" * 20, day=DAY + timedelta(days=n % 7)) for n in range(40)]
        result = week_view.build(events, NOW, rows=rows, token=lambda link: "")
        checked = protocol.check_message(result.frame())
        self.assertLessEqual(len(checked.text), protocol.MESSAGE_CAP)
        self.assertTrue(any(day["events"] for day in result.body["days"]))


# --------------------------------------------------------------------------
def frame_for(**body_over) -> dict:
    result = week_view.build([event("Contoso review", at(19, 0), at(20, 0))], NOW, rows=[due(0, "Contoso demo prep", DAY + timedelta(days=3))])
    message = result.frame()
    message["body"] = dict(message["body"], **body_over)
    return message


class ProtocolTests(unittest.TestCase):
    def test_a_week_frame_passes_and_comes_back_the_same(self) -> None:
        message = frame_for()
        checked = protocol.check_message(message)
        self.assertEqual(json.loads(checked.text)["body"], message["body"])
        self.assertEqual(checked.frame_id, "week")

    def test_the_body_is_refused_when_it_is_not_seven_days_in_a_row_or_has_a_stray_key(self) -> None:
        days = frame_for()["body"]["days"]
        for bad in (days[:6], days + [days[0]], [days[1], days[0], *days[2:]], [dict(days[0], date="2026-02-31"), *days[1:]],
                    [dict(days[0], extra=1), *days[1:]], [days[0], dict(days[1], today=True), *days[2:]]):
            with self.assertRaises(protocol.Refused, msg=str(bad)[:80]):
                protocol.check_message(frame_for(days=bad))
        with self.assertRaises(protocol.Refused):
            protocol.check_message(frame_for(extra=1))
        with self.assertRaises(protocol.Refused):
            protocol.check_message(frame_for(now_min=5))                                  # outside the rows
        with self.assertRaises(protocol.Refused):
            protocol.check_message(frame_for(days=[dict(days[0], today=False), *days[1:]], now_min=1100))   # a now-line with no today

    def test_an_event_or_block_that_does_not_fit_its_lane_is_refused(self) -> None:
        days = frame_for()["body"]["days"]
        today = days[0]
        one = today["events"][0]
        bad_events = [dict(one, lane=1), dict(one, lanes=4), dict(one, end=one["start"]), dict(one, start=5), dict(one, go="http://x"),
                      dict(one, state="odd")]
        for bad in bad_events:
            with self.assertRaises(protocol.Refused, msg=str(bad)):
                protocol.check_message(frame_for(days=[dict(today, events=[bad]), *days[1:]]))
        with self.assertRaises(protocol.Refused):                                         # two in one lane over each other
            protocol.check_message(frame_for(days=[dict(today, events=[one, dict(one, title="Other")]), *days[1:]]))
        sg = next(block for day in days for block in day["blocks"])
        index = next(i for i, day in enumerate(days) if day["blocks"])
        for bad in (dict(sg, lane=1, lanes=2), dict(sg, at="2026-12-11T20:00"), dict(sg, at="2026-12-10T20:07"), dict(sg, ref="no way"),
                    dict(sg, state="nope")):
            with self.assertRaises(protocol.Refused, msg=str(bad)):
                protocol.check_message(frame_for(days=[*days[:index], dict(days[index], blocks=[bad]), *days[index + 1:]]))

    def test_at_most_five_suggestions_and_each_ref_once(self) -> None:
        days = frame_for()["body"]["days"]
        sg = next(block for day in days for block in day["blocks"])
        six = [dict(sg, ref=REFS[n], start=480 + n * 60, end=540 + n * 60, at=f"{sg['at'][:11]}{8 + n:02d}:00") for n in range(6)]
        index = next(i for i, day in enumerate(days) if day["blocks"])
        with self.assertRaises(protocol.Refused):
            protocol.check_message(frame_for(days=[*days[:index], dict(days[index], blocks=six), *days[index + 1:]]))
        with self.assertRaises(protocol.Refused):
            protocol.check_message(frame_for(days=[*days[:index], dict(days[index], blocks=[sg, sg]), *days[index + 1:]]))

    def test_week_refs_are_the_suggested_blocks_only(self) -> None:
        result = week_view.build([], NOW, rows=[due(0, "Contoso demo prep", DAY + timedelta(days=3)), due(1, "Fabrikam survey")])
        refs = protocol.week_refs(json.loads(protocol.check_message(result.frame()).text))
        self.assertEqual(sorted(refs), sorted(item.ref for item in result.suggestions))
        self.assertEqual(protocol.week_refs({"kind": "calendar", "body": {}}), ())

    def test_the_week_request_names_a_frame_the_app_sent_and_refs_it_suggests(self) -> None:
        known, weeks = {"week", "other"}, {"week": (REFS[0], REFS[1])}
        ok = protocol.check_request("week", json.dumps({"id": "week", "key": "keep", "refs": [REFS[0], REFS[1]]}), known, weeks=weeks)
        self.assertEqual((ok.kind, ok.frame_id, ok.key, ok.refs), ("week", "week", "keep", (REFS[0], REFS[1])))
        close = protocol.check_request("week", json.dumps({"id": "week", "key": "close"}), known, weeks=weeks)
        self.assertEqual((close.key, close.refs), ("close", ()))
        for payload in ({"id": "other", "key": "close"},                                              # not a week frame
                        {"id": "nothing", "key": "close"},                                           # not a frame at all
                        {"id": "week", "key": "keep", "refs": [REFS[2]]},                            # a block it did not suggest
                        {"id": "week", "key": "keep", "refs": [REFS[0], REFS[0]]},                   # twice
                        {"id": "week", "key": "keep", "refs": []}, {"id": "week", "key": "keep"},    # none
                        {"id": "week", "key": "close", "refs": [REFS[0]]}, {"id": "week", "key": "go"},
                        {"id": "week", "key": "keep", "refs": [REFS[0]], "at": "2026-12-11T10:00"},   # a time, a title, a link: never sent
                        {"id": "week", "key": "keep", "refs": ["not a ref"]},
                        {"id": "week", "key": "keep", "refs": [REFS[n] for n in range(6)]}):
            with self.assertRaises(protocol.Refused, msg=str(payload)):
                protocol.check_request("week", json.dumps(payload), known, weeks=weeks)
        with self.assertRaises(protocol.Refused):
            protocol.check_request("week", json.dumps({"id": "week", "key": "close"}), known)      # no week frame is known

    def test_the_week_kind_the_request_and_the_calendar_button_are_in_the_lists(self) -> None:
        self.assertIn("week", protocol.KINDS)
        self.assertIn("week", protocol.REQUEST_KINDS)
        self.assertIn("calendar", protocol.CANVAS_BUTTONS)
        self.assertIn("calendar", protocol.GO_WORDS)
        self.assertEqual(protocol.check_request("go", json.dumps({"to": "calendar"}), ()).to, "calendar")
        corners = protocol.check_message({"type": "canvas", "clock": "", "word": "", "tone": "holo", "approvals": 0, "buttons": ["briefing", "calendar"],
                                          "briefing_new": False, "hold": "", "rec": "", "wake": "", "meter": True})
        self.assertIn("calendar", corners.text)


if __name__ == "__main__":
    unittest.main()
