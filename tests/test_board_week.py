"""The CALENDAR screen in the real canvas page (the "Next up" plan, part 5; the owner-approved week mock): board.js and board.css
drawing the "week" frame - today and the next 6 days, the hours 7 AM to 11 PM (scrolling), events in lanes with one clipped name
each, the all-day band, the due chips with their Go, dashed suggestions with Keep and "Keep all suggested" - a real click or key
posting "week" (Keep, Keep all, Close) or "go_item" (an event or a chip), a script's click dropped, no two names crossing, the
CALENDAR button lit while the screen is up and the way back working like MEETING and CODE, motion off leaving everything at rest.
One probe, run in a process of its own (tests/board_probe.py's "week" case, started by tests.test_board_lockdown._run; the bodies
are made by briefing_reader.week_view through tests/board_week_probe.py) so QtWebEngine never starts inside the shared unittest
process. Every name is invented. The data and the protocol are in tests/test_week_view.py, the controller in tests/test_week_ui.py.

The static tests at the end read board.js and board.css (no engine): the page's lists and caps are Python's, the page posts only
refs and tokens, and the screen's motion rules keep the house rules (only under motion on, x --k, nothing endless).
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from briefing_reader import snapshot_engine
from briefing_reader.board import protocol
from tests.test_board_lockdown import _run

ASSETS = Path(__file__).resolve().parent.parent / "briefing_reader" / "board" / "assets"
REPORT: dict = {}
FAILURE: list[str] = []


def setUpModule() -> None:
    if not snapshot_engine.webengine_available():
        return
    case, report, failure = _run("week")
    if report is None:                          # a machine that is busy: once more
        case, report, failure = _run("week")
    if report is None:
        FAILURE.append(failure)
    else:
        REPORT.update(report)


def overlap(first: list[float], second: list[float]) -> bool:
    return (min(first[0] + first[2], second[0] + second[2]) - max(first[0], second[0]) > 1
            and min(first[1] + first[3], second[1] + second[3]) - max(first[1], second[1]) > 1)


@unittest.skipUnless(snapshot_engine.webengine_available(), "this PySide6 has no QtWebEngine 6.8+")
class WeekPageTests(unittest.TestCase):
    def report(self) -> dict:
        if FAILURE:
            self.fail(f"probe week failed: {FAILURE[0]}")
        self.assertTrue(REPORT)
        return REPORT

    def test_the_page_has_no_screen_until_the_app_sends_one_and_a_calendar_button_asks_for_it(self) -> None:
        report = self.report()
        self.assertTrue(report["ready"])
        self.assertEqual(report["no_screen"], "null")
        buttons = report["buttons"]
        self.assertEqual(buttons[buttons.index("Briefing") + 1], "Calendar")              # with BRIEFING and APPROVALS
        self.assertLess(buttons.index("Calendar"), buttons.index("Approvals"))
        self.assertEqual(report["go_calendar"], ["calendar"])                              # Enter on the button: go {to: "calendar"}
        reach = {name: (tab, hidden) for name, tab, hidden in report["reach"]}
        self.assertEqual(reach["Calendar"], (0, False))                                     # a button of the tab order, shown
        self.assertTrue(all(report["protocol"]))                                           # every body the probe sent passed Python's check

    def test_the_week_is_seven_columns_from_today_with_the_hours_scrolling_and_the_now_line_on_today(self) -> None:
        look = self.report()["week"]
        self.assertEqual(look["title"], "Week of Dec 10")
        self.assertEqual([(day["name"], day["num"]) for day in look["days"]],
                         [("THU", "10"), ("FRI", "11"), ("SAT", "12"), ("SUN", "13"), ("MON", "14"), ("TUE", "15"), ("WED", "16")])
        self.assertEqual([day["today"] for day in look["days"]], [True] + [False] * 6)
        self.assertEqual((look["ticks"][0], look["ticks"][-1], len(look["ticks"])), ("7 AM", "11 PM", 17))
        self.assertGreater(look["scroll_height"], look["client_height"])                   # 16 hours do not fit: the grid scrolls
        self.assertGreater(look["scrolled"], 0)                                            # (and opens near now)
        self.assertIsNotNone(look["days"][0]["now"])
        self.assertTrue(all(day["now"] is None for day in look["days"][1:]))               # the line is on today only
        columns = [day["col"] for day in look["days"]]
        self.assertTrue(all(abs(column[2] - columns[0][2]) < 1.5 for column in columns))   # seven equal columns
        self.assertIn("week-on", self.report()["week_root"])
        self.assertEqual(look["buttons"], {"on": True, "pressed": "true"})                  # CALENDAR lit while it is up
        self.assertEqual(self.report()["orb"]["state"], "idle")

    def test_events_sit_in_lanes_one_clipped_name_each_and_no_two_names_or_blocks_cross(self) -> None:
        report = self.report()
        look = report["week"]
        thursday = look["days"][0]
        events = {block["text"]: block for block in thursday["blocks"] if " ev" in block["cls"]}
        self.assertEqual(sorted(events), ["Adatum call", "Contoso review", "Harbor Lights set-up", "Northwind sync"])
        self.assertEqual(sorted({block["box"][0] for name, block in events.items() if name != "Harbor Lights set-up"}),
                         sorted({events["Contoso review"]["box"][0], events["Northwind sync"]["box"][0]}))   # two lanes side by side
        self.assertGreater(events["Harbor Lights set-up"]["box"][2], 1.7 * events["Contoso review"]["box"][2])  # alone: the whole column
        friday = look["days"][1]
        self.assertEqual(friday["allday"], ["Tailspin team day"])                           # the all-day band
        self.assertEqual([block["text"] for block in friday["blocks"] if " ev" in block["cls"]][:2],
                         ["Design review with a very long name that cannot fit", "Fabrikam standup"])
        monday = look["days"][4]
        lanes = sorted({round(block["box"][0]) for block in monday["blocks"][:3]})
        self.assertEqual(len(lanes), 3)                                                    # three overlapping events: three lanes
        self.assertEqual(report["crossings"], [])                                          # no two names cross
        self.assertEqual(report["block_crossings"], [])                                    # no two blocks of a day cross
        clipped = [text for text in look["texts"] if text["clipped"]]
        self.assertTrue(clipped)                                                           # a long name is cut with an ellipsis ...
        self.assertTrue(all(text["box"][2] > 0 for text in look["texts"]))                 # ... never drawn out of its block
        for day in look["days"]:                                                           # the blocks stay inside their column
            for block in day["blocks"]:
                self.assertGreaterEqual(block["box"][0] + 0.5, day["col"][0], block["text"])
                self.assertLessEqual(block["box"][0] + block["box"][2], day["col"][0] + day["col"][2] + 0.5, block["text"])

    def test_the_due_chips_are_at_the_top_of_their_day_with_a_go_and_the_suggestions_are_dashed_with_keep(self) -> None:
        report = self.report()
        look = report["week"]
        self.assertEqual([chip["text"] for chip in look["days"][0]["chips"]], ["Send the Contoso invoice", "Reply to Tailspin"])
        self.assertTrue(all(chip["go"] for day in look["days"] for chip in day["chips"]))   # each has its Go (a button)
        for day in look["days"]:
            for chip in day["chips"]:
                self.assertLessEqual(chip["box"][1] + chip["box"][3], day["band"][1] + day["band"][3] + 0.5)   # in the day's band at the top
        suggested = [block for day in look["days"] for block in day["blocks"] if " suggest" in block["cls"]]
        self.assertEqual(len(suggested), 3)
        self.assertTrue(all(block["keep_tag"] and block["tag"] == "BUTTON" for block in suggested))
        self.assertEqual(report["suggested"], ["Send the Contoso invoice", "Prepare the Fabrikam slides for the Friday review",
                                               "Submit the Northwind survey"])
        self.assertEqual(look["keep_all"]["text"], "Keep all suggested · 3")
        self.assertFalse(look["keep_all"]["hidden"])
        self.assertEqual(report["meta"], "3 suggested")
        for index, block in enumerate(suggested):                                          # none lies over an event of its day
            for other in look["days"][0]["blocks"]:
                if other is not block and " ev" in other["cls"]:
                    self.assertFalse(overlap(block["box"], other["box"]), (block["text"], other["text"]))

    def test_a_real_click_on_an_event_opens_it_through_its_token_and_a_scripts_click_asks_nothing(self) -> None:
        report = self.report()
        self.assertEqual(len(report["event_click"]), 1)
        self.assertEqual(report["event_click"][0], ["week", report["event_tokens"][0]])    # a go_item with the app's token, never a URL
        self.assertNotIn("http", str(report["event_click"]))
        self.assertEqual(report["script_click"], [])                                       # a script's click on Keep / Keep all: dropped
        self.assertEqual(report["other"], [])                                              # no keep_block, no schedule: only "week" and "go_item"

    def test_keep_and_keep_all_post_refs_and_nothing_else_by_click_and_by_key(self) -> None:
        report = self.report()
        refs = report["keep_all_expected"]
        self.assertEqual(report["keep_one"], [["week", "keep", [refs[1]]]])                # the second dashed block: its own ref
        self.assertEqual(report["keep_one_disabled"], "true")                               # held while the app answers
        self.assertEqual(report["keep_all"], [["week", "keep", refs]])                      # all of them, in the week's order
        self.assertEqual(report["key_keep_one"], [["week", "keep", [refs[0]]]])             # Enter on a dashed block
        self.assertEqual(report["key_keep_all"], [["week", "keep", refs]])                  # Space on Keep all
        for sent in report["keep_one"] + report["keep_all"]:
            protocol.check_request("week", '{"id":"week","key":"keep","refs":%s}' % str(sent[2]).replace("'", '"'), ["week"],
                                   weeks={"week": frozenset(refs)})

    def test_the_keyboard_reaches_keep_all_close_the_grid_the_chips_the_events_and_every_dashed_block(self) -> None:
        reach = self.report()["focusables"]
        self.assertEqual(reach[:3], ["keepall", "close", "scroll"])
        self.assertTrue(any(name.startswith("chip:") for name in reach))
        self.assertTrue(any(name.startswith("ev:") for name in reach))
        self.assertEqual([name for name in reach if name.startswith("sg:")], ["sg:" + ref for ref in self.report()["keep_all_expected"]])

    def test_after_keep_all_the_week_shows_the_blocks_asked_for_solid_or_waiting_and_offers_no_more_keep(self) -> None:
        report = self.report()
        self.assertEqual(report["after_suggested"], 0)
        states = report["after_states"]
        self.assertEqual(sum(" kept" in state for state in states), 1)                      # added to Google Calendar: solid
        self.assertEqual(sum(" waits" in state for state in states), 2)                     # waiting for the owner's OK
        self.assertEqual(sum(" suggest" in state for state in states), 0)
        self.assertTrue(report["after_keep_all_hidden"])
        self.assertEqual(report["after_crossings"], [])

    def test_motion_off_leaves_the_screen_at_rest_and_the_screen_moves_nothing_endless(self) -> None:
        report = self.report()
        self.assertEqual(report["moving"]["moving"], [])                                    # at rest a while after it came
        self.assertEqual(report["off"], {"moving": [], "off": True})

    def test_a_note_says_in_words_that_the_week_could_not_be_read_whole(self) -> None:
        self.assertEqual(self.report()["note"], "Could not read your calendar. Showing what is on the board.")

    def test_close_asks_the_app_the_app_takes_the_screen_away_and_the_button_goes_out(self) -> None:
        report = self.report()
        self.assertEqual(report["close"], [["week", "close", []]])
        self.assertEqual(report["gone"], "null")
        self.assertNotIn("week-on", report["gone_root"])
        self.assertEqual(report["gone_buttons"], [False, "false"])

    def test_another_screen_taking_the_page_makes_the_week_give_way_and_tell_the_app(self) -> None:
        self.assertEqual(self.report()["gives_way"], [["week", "close", []]])


class StaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.js = (ASSETS / "board.js").read_text(encoding="utf-8")
        cls.css = (ASSETS / "board.css").read_text(encoding="utf-8")
        cls.screen = cls.js[cls.js.index("the CALENDAR screen (the \"Next up\" plan, part 5"):cls.js.index("function connect()")]
        start = cls.css.rindex("/*", 0, cls.css.index("the CALENDAR screen (the \"Next up\" plan, part 5"))
        end = cls.css.rindex("/*", 0, cls.css.index("the MEETING screen (live meeting helper part 4"))     # (the next screen's rules come after)
        assert start < end
        cls.week_css = re.sub(r"/\*.*?\*/", "", cls.css[start:end], flags=re.S)

    def test_the_page_s_caps_and_lists_are_pythons(self) -> None:
        found = re.search(r"var WEEK = \{([^}]*)\}", self.screen).group(1)
        caps = {key: int(value) for key, value in re.findall(r"(\w+): (\d+)", found)}
        self.assertEqual(caps, {"days": protocol.WEEK_DAYS, "ticks": protocol.WEEK_TICKS_CAP, "events": protocol.WEEK_EVENTS_CAP,
                                "blocks": protocol.WEEK_BLOCKS_CAP, "chips": protocol.WEEK_CHIPS_CAP,
                                "allday": protocol.WEEK_ALLDAY_CAP, "lanes": protocol.WEEK_LANES, "more": protocol.WEEK_MORE_MAX,
                                "keep": protocol.WEEK_KEEP_CAP, "name": protocol.WEEK_NAME_CAP, "note": 160, "hour": 60})
        self.assertEqual(protocol.CANVAS_BUTTONS.index("calendar"), protocol.CANVAS_BUTTONS.index("briefing") + 1)

    def test_the_page_reads_every_key_python_does(self) -> None:
        for name, keys in (("WEEK_KEYS", ["first", "last", "now_min", "ticks", "note", "days"]),
                           ("WEEK_DAY_KEYS", ["date", "name", "num", "today", "allday", "more", "chips", "chips_more", "events", "blocks"]),
                           ("WEEK_EVENT_KEYS", ["start", "end", "title", "time", "lane", "lanes", "state", "go"]),
                           ("WEEK_BLOCK_KEYS", ["ref", "at", "start", "end", "title", "time", "lane", "lanes", "state"])):
            found = re.search(rf"var {name} = \[([^\]]*)\]", self.screen).group(1)
            self.assertEqual(re.findall(r"'(\w+)'", found), keys, name)

    def test_the_page_posts_refs_a_token_and_a_close_never_a_time_a_title_or_a_link(self) -> None:
        self.assertEqual(sorted(set(re.findall(r"post\('(\w+)'", self.screen))), ["go_item", "week"])
        self.assertEqual(sorted(set(re.findall(r"post\('week', \{([^}]*)\}", self.screen))),
                         ["id: gone, key: 'close'", "id: message.id, key: 'close'", "id: ws.id, key: 'close'",
                          "id: ws.id, key: 'keep', refs: refs"])
        self.assertIn("post('go_item', {id: ws.id, token: item.go})", self.screen)
        self.assertIn("event.isTrusted !== false", self.screen)

    def test_every_animation_of_the_screen_is_under_motion_on_and_times_x_k(self) -> None:
        for selector, body in re.findall(r"([^{}@]+)\{([^{}]*)\}", self.week_css):
            if "animation" not in body or "@keyframes" in selector or re.search(r"animation:\s*none", body):
                continue
            for part in selector.split(","):
                self.assertIn(":root.canvas:not(.motion-off)", part, part.strip())
            self.assertIn("var(--k)", body, selector.strip())
            self.assertNotIn("infinite", body, selector.strip())                              # nothing endless

    def test_every_transition_of_the_screen_is_times_x_k(self) -> None:
        for selector, body in re.findall(r"([^{}@]+)\{([^{}]*)\}", self.week_css):
            for transition in re.findall(r"transition:([^;]*);", body):
                for part in re.split(r",(?![^()]*\))", transition):
                    self.assertIn("var(--k)", part, (selector.strip(), part))

    def test_the_assets_are_lf_only_and_the_screen_uses_no_markup_or_style_attribute_or_tooltip(self) -> None:
        for name in ("board.js", "board.css"):
            self.assertNotIn(b"\r", (ASSETS / name).read_bytes(), name)
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "setAttribute('style'",
                          "new Function", "window.open", "location", "setAttribute('title'"):
            self.assertNotIn(forbidden, self.screen, forbidden)


if __name__ == "__main__":
    unittest.main()
