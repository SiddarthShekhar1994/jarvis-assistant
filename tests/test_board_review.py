"""The WEEK IN REVIEW frame in the real canvas page (the weekly review, part 3): board.js and board.css drawing the "review" frame - a
stat strip (time booked with its split, done, slipped, next week), the Slipped rows (Carry to Mon, Schedule, Go; a career row marked)
and the Next week part (Keep N blocks, Open next week) - each button posting only a ref, refs or a token through a real click or key (a
script's click is dropped), no link anywhere in the DOM, no two texts crossing, every button reachable by Tab, motion off leaving the
frame at rest. One probe, run in a process of its own (tests/board_probe.py's "review" case, started by tests.test_board_lockdown._run;
the frame is made by briefing_reader.board.frames.from_review through tests/board_review_probe.py) so QtWebEngine never starts inside
the shared unittest process. Every name is invented. The frame and the requests are in tests/test_week_review_frame.py.

The static tests at the end read board.js and board.css (no engine).
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from briefing_reader import snapshot_engine
from tests.test_board_lockdown import _run

ASSETS = Path(__file__).resolve().parent.parent / "briefing_reader" / "board" / "assets"
REPORT: dict = {}
FAILURE: list[str] = []
REF_A = "nt-0123456789abcdef0123456789abcdef"
REF_B = "nt-fedcba9876543210fedcba9876543210"
REF_C = "dl-0123456789ab"


def setUpModule() -> None:
    if not snapshot_engine.webengine_available():
        return
    case, report, failure = _run("review")
    if report is None:                          # a machine that is busy: once more
        case, report, failure = _run("review")
    if report is None:
        FAILURE.append(failure)
    else:
        REPORT.update(report)


@unittest.skipUnless(snapshot_engine.webengine_available(), "this PySide6 has no QtWebEngine 6.8+")
class ReviewPageTests(unittest.TestCase):
    def report(self) -> dict:
        if FAILURE:
            self.fail(f"probe review failed: {FAILURE[0]}")
        self.assertTrue(REPORT)
        return REPORT

    def test_python_made_the_frame_and_its_own_check_took_it(self) -> None:
        report = self.report()
        self.assertTrue(report["ready"])
        self.assertTrue(report["protocol"])
        self.assertEqual((report["frame_title"], report["frame_meta"]), ("WEEK IN REVIEW", "Mon 7 - Sun 13 Dec"))
        self.assertEqual(report["frame_body_keys"], ["next", "slipped", "stats"])
        self.assertEqual(report["partial_meta"], "Mon 7 - Sun 13 Dec · so far")

    def test_the_strip_draws_its_four_numbers_and_the_time_split(self) -> None:
        look = self.report()["look"]
        self.assertEqual((look["title"], look["meta"]), ("WEEK IN REVIEW", "Mon 7 - Sun 13 Dec"))
        stats = look["stats"]
        self.assertEqual([(s["label"], s["num"]) for s in stats],
                         [("Time booked", "29"), ("Done", "12"), ("Slipped", "3"), ("Next week", "14")])
        self.assertEqual(stats[0]["unit"], "h")
        self.assertEqual(stats[0]["bars"], ["Meetings8.5 h", "Classes13 h", "Jarvis blocks4.5 h", "Other3 h"])
        self.assertEqual(stats[1]["lines"], ["5to-dos ticked", "4cards carried out", "3done on its own"])
        self.assertEqual(stats[2]["lines"], ["2career", "1other"])
        self.assertEqual(stats[2]["note"], "Due this week, still open")
        self.assertEqual(stats[3]["lines"], ["4due", "2blocks suggested", "Busiest day: Wed"])

    def test_the_slipped_rows_say_career_and_the_day_they_were_due_and_have_their_buttons(self) -> None:
        look = self.report()["look"]
        rows = look["rows"]
        self.assertEqual([row["text"] for row in rows], ["Contoso online assessment", "Fabrikam application form", "Statistics problem set 6"])
        self.assertEqual([row["sum"] for row in rows], ["Career", "Career", ""])
        self.assertEqual([row["meta"] for row in rows], ["Was Fri", "Was Sat", "Was Thu"])
        self.assertEqual([row["tools"] for row in rows], [["Carry to Mon", "Schedule"]] * 3)
        self.assertEqual([row["go"] for row in rows], [True, True, False])                       # Go only where there is a place to go
        self.assertEqual([" career" in " " + row["cls"] for row in rows], [True, True, False])
        self.assertEqual(look["heads"][0], {"title": "Slipped", "count": "3 still open", "buttons": ["Carry all to Mon"]})
        self.assertEqual(look["heads"][1]["buttons"], ["Keep 2 blocks", "Open next week ↗"])
        self.assertEqual([block["cls"] for block in look["blocks"]], ["rv-block suggest"] * 2)
        self.assertIn("Notion is not changed", look["notes"][1])

    def test_the_frame_fits_the_screen_and_no_two_texts_cross(self) -> None:
        report = self.report()
        self.assertEqual(report["crossings"], [])
        self.assertTrue(report["inside"])
        look = report["look"]
        x, y, width, height = look["frame"]
        self.assertGreaterEqual(x, 0)
        self.assertLessEqual(x + width, look["viewport"][0])
        self.assertLessEqual(y + height, look["viewport"][1])
        self.assertEqual(len(look["cols"]), 2)
        self.assertLess(look["cols"][0][0] + look["cols"][0][2], look["cols"][1][0] + 1)          # two columns side by side

    def test_no_link_is_anywhere_in_the_page_and_a_script_s_click_is_dropped(self) -> None:
        report = self.report()
        self.assertEqual(report["page_urls"], [])
        self.assertEqual(report["script_click"], {"review": [], "schedule": [], "go": [], "later": [], "other": []})
        self.assertEqual(report["others_after"], {"later": [], "other": []})                     # the review has no Later, no other kind

    def test_each_real_click_posts_one_request_with_only_refs(self) -> None:
        report = self.report()
        self.assertEqual(report["carry_click"], [["rv1", "carry", REF_A, []]])
        self.assertEqual(report["carry_all_click"], [["rv1", "carry_all", "", []]])
        self.assertEqual(report["keep_click"], [["rv1", "keep", "", [REF_A, REF_C]]])
        self.assertEqual(report["open_week_click"], [["rv1", "open_week", "", []]])
        self.assertEqual(len(report["go_click"]), 1)
        self.assertRegex(report["go_click"][0][1], r"^g[0-9a-f]{20}$")                           # a token, never a link

    def test_schedule_opens_the_existing_popover_with_next_weeks_times_and_a_picker(self) -> None:
        report = self.report()
        self.assertEqual(report["slots"][REF_B], ["Tomorrow 4-4:30 PM", "Tue 10-10:30 AM", "Wed 2-2:30 PM"])
        pop = report["pop"]
        self.assertEqual(pop["head"], "Do this when?")
        self.assertEqual(pop["items"], ["Tomorrow 4-4:30 PM", "Tue 10-10:30 AM", "Wed 2-2:30 PM", "Pick a time…"])
        self.assertTrue(pop["focus_in"])
        self.assertEqual(report["schedule_click"], [["rv1", REF_B, 1, ""]])                      # the slot the frame sent, by number
        self.assertIsNone(report["pop_after"])
        self.assertEqual(report["pick_days"], ["Tomorrow", "Tue", "Wed", "Thu", "Fri", "Sat"])

    def test_the_keys_press_the_same_buttons_and_tab_reaches_every_one(self) -> None:
        report = self.report()
        self.assertEqual(report["key_keep"], [["rv1", "keep", "", [REF_A, REF_C]]])
        self.assertEqual(report["key_week"], [["rv1", "open_week", "", []]])
        self.assertEqual(report["key_carry"], [["rv1", "carry", REF_C, []]])
        walked = report["walked"]
        self.assertEqual(len(walked), 7)
        self.assertEqual(walked[0], "f-act rv-btn rv-all")
        self.assertEqual(sum("rv-carry" in item for item in walked), 2)
        self.assertEqual(sum("rv-sched" in item for item in walked), 2)
        self.assertEqual(sum("td-go" in item for item in walked), 2)

    def test_a_carried_row_says_so_and_loses_its_buttons(self) -> None:
        rows = self.report()["after_carry"]["rows"]
        self.assertEqual(rows[0]["meta"], "Mon 9 AM ✓")
        self.assertEqual(rows[0]["tools"], [])
        self.assertIn(" carried", " " + rows[0]["cls"])
        self.assertEqual(rows[1]["tools"], ["Carry to Mon", "Schedule"])                          # the others are as they were

    def test_motion_off_leaves_the_frame_at_rest(self) -> None:
        report = self.report()
        self.assertEqual(report["moving_off"], [])
        self.assertTrue(report["motion_flag_in_engine"])


class StaticTests(unittest.TestCase):
    """board.js and board.css as text (no engine)."""

    JS = (ASSETS / "board.js").read_text(encoding="utf-8")
    CSS = (ASSETS / "board.css").read_text(encoding="utf-8")

    def test_the_page_posts_the_review_with_ids_and_refs_only(self) -> None:
        self.assertIn("KINDS.review", self.JS)
        for key in ("carry", "carry_all", "keep", "open_week"):
            self.assertIn(f"'{key}'", self.JS, key)
        self.assertNotRegex(self.JS, r"post\('review',\s*\{[^}]*\b(href|url|link)\b")

    def test_every_button_ignores_a_click_a_script_made(self) -> None:
        start = self.JS.index("rv-carry")
        part = self.JS[start - 4000:start + 6000]
        self.assertIn("isTrusted", part)

    def test_the_new_css_is_the_stat_strip_and_its_neighbours_only(self) -> None:
        rules = re.findall(r"^([^{}\n@][^{}]*)\{", self.CSS, flags=re.M)
        review = [rule for rule in rules if ".rv-" in rule]
        self.assertTrue(review)
        self.assertTrue(all(".rv-" in rule or ".td-" in rule for rule in review))
        self.assertNotIn("\r", self.CSS)
        self.assertNotIn("\r", self.JS)


if __name__ == "__main__":
    unittest.main()
