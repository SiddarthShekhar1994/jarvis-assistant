"""An Ask answer's list and timeline in the real canvas page (the "Next up" plan, part 7): board.js and board.css drawing a table or a
timeline whose items are NEXT UP rows (Go, Later and Schedule on the matched ones, nothing on the others), and a timeline whose
names share a time. One probe, run in a process of its own (tests/board_probe.py's "answer" case, started by
tests.test_board_lockdown._run; the bodies are made by briefing_reader.board.ask_frames, answer_match, canvas_now and
desk_ui through tests/board_answer_probe.py) so QtWebEngine never starts inside the shared unittest process. Every name is invented.
The matching and the protocol are in tests/test_answer_marks.py.

Covered: the guard (a timeline and a list of the same tasks leave the list, with its own title and the answer's topic); the matched rows
(Go for the ones with a link and the host it opens, Later and Schedule for the ones with a ref, only on hover or focus, none on the
unmatched row), a real click or key posting only a token, a ref and a choice or a slot the app sent (a script's click on Later or
Schedule posts nothing), no link anywhere in the DOM, no text of a row crossing another; timelines - names at one time stacked in one
slot, a long name ending in an ellipsis, eight nodes, nothing leaving its slot or crossing another text, a timeline of NEXT UP rows as
rows with their buttons. The static tests read board.js and board.css (no engine).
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
    case, report, failure = _run("answer")
    if report is None:                          # a machine that is busy: once more
        case, report, failure = _run("answer")
    if report is None:
        FAILURE.append(failure)
    else:
        REPORT.update(report)


@unittest.skipUnless(snapshot_engine.webengine_available(), "this PySide6 has no QtWebEngine 6.8+")
class AnswerPageTests(unittest.TestCase):
    def report(self) -> dict:
        if FAILURE:
            self.fail(f"probe answer failed: {FAILURE[0]}")
        self.assertTrue(REPORT)
        return REPORT

    def test_a_timeline_and_a_list_of_the_same_tasks_leave_the_list_with_its_title_and_the_topic(self) -> None:
        report = self.report()
        self.assertEqual(report["checked"], [["timeline", "Coming Up"], ["table", "Pressing Items"]])    # (what the check gave the desk)
        self.assertEqual(report["kept"], ["table:pressing items"])                    # (what the desk put up: the list, not the timeline)
        self.assertEqual(report["topic"], "What is coming up")
        self.assertEqual(report["frame_count"], 1)                                   # (one frame drawn for the answer, not two)

    def test_python_made_the_frames_and_its_own_check_took_them(self) -> None:
        report = self.report()
        self.assertTrue(report["ready"])
        self.assertTrue(report["protocol"])
        self.assertTrue(report["tl_protocol"])
        self.assertEqual(report["plain_protocol"], [True, True])
        self.assertEqual(report["body_keys"], ["change", "changed", "columns", "later", "marks", "pick", "rows", "source", "unit"])
        self.assertEqual(report["mark_refs"].count(None), 0)
        for token in report["mark_tokens"]:
            self.assertTrue(token is None or protocol.GO_TOKEN_RE.fullmatch(token), token)

    def test_the_matched_rows_have_their_buttons_and_the_unmatched_one_has_none(self) -> None:
        report = self.report()
        self.assertEqual(report["row_classes"], ["mk hosted", "mk hosted", "mk", ""])        # (hosted: a Go with its host under it)
        self.assertEqual(report["row_buttons"], [["Later", "Schedule", "Go ↗"], ["Later", "Schedule", "Go ↗"], ["Later", "Schedule"], []])
        self.assertEqual(report["row_hosts"], [["forms.example.com"], ["example.org"], [], []])      # (where each Go opens)
        for labels in report["row_labels"]:
            for label in labels:
                self.assertTrue(label is None or len(label.split()) == 2, label)        # Later: "its own id + the row's words' id"
        self.assertTrue(all(tab == 0 for tabs in report["tab_indexes"] for tab in tabs))

    def test_later_and_schedule_show_only_on_hover_or_focus(self) -> None:
        report = self.report()
        self.assertEqual(report["row_tools_hidden"], [["0", "0"], ["0", "0"], ["0", "0"], []])
        self.assertEqual((report["hover_tools_shown"], report["other_row_tools_shown"]), ("1", "0"))
        self.assertEqual(report["tools_visible_with_focus"], "1")

    def test_no_link_is_anywhere_in_the_lists_or_timelines_html(self) -> None:
        report = self.report()
        self.assertFalse(report["list_html_has_url"])
        self.assertFalse(report["tl_url"])
        self.assertFalse(report["same_url"])

    def test_no_two_texts_of_a_row_cross_and_nothing_leaves_the_window(self) -> None:
        report = self.report()
        self.assertEqual(report["list_crossings"], [[], [], [], []])
        self.assertEqual(report["hover_crossings"], [])
        self.assertTrue(report["list_inside"])
        self.assertEqual(report["viewport"], [1440, 900])

    def test_a_script_s_click_posts_nothing_and_a_real_click_posts_a_token_a_ref_and_a_choice(self) -> None:
        report = self.report()
        self.assertEqual(report["script_click"], {"go": [], "later": [], "schedule": [], "other": []})
        self.assertIsNone(report["pop_after_outside_click"])
        self.assertEqual(report["go_click"], [["ans1", report["mark_tokens"][0]]])
        self.assertEqual(report["later_pop"]["head"], "Come back when?")
        self.assertTrue(report["later_pop"]["focus_in"])
        self.assertEqual(report["later_click"], [["ans1", report["mark_refs"][0], "tomorrow", ""]])
        self.assertIsNone(report["pop_after_later"])
        self.assertEqual(report["schedule_pop"]["head"], "Do this when?")
        self.assertEqual(len(report["schedule_pop"]["items"]), 4)                       # three free times and "Pick a time..."
        self.assertEqual(report["schedule_click"], [["ans1", report["mark_refs"][0], 0, ""]])
        self.assertEqual(report["others"], [])

    def test_the_keyboard_presses_go_and_opens_later_with_focus_inside(self) -> None:
        report = self.report()
        self.assertEqual(report["key_go"], [["ans1", report["mark_tokens"][1]]])
        self.assertEqual(report["key_later_pop"]["head"], "Come back when?")
        self.assertTrue(report["key_later_pop"]["focus_in"])
        self.assertIsNone(report["key_later_closed"])

    def test_names_at_one_time_are_one_slot_stacked_one_under_the_other(self) -> None:
        report = self.report()
        self.assertEqual(report["same_slots"], [["Contoso report", "Northwind survey form"], ["Adatum-coursework-appendix-coversheet-v2"],
                                                  ["Tailspin lab write up"]])
        self.assertEqual(report["same_slot_whens"], [["Fri 9 AM"], ["Sat"], ["Mon"]])       # (the time drawn once)
        top, below = report["same_tops"][0]
        self.assertGreater(below - top, 20)                                                 # (a line apart, never in one place)
        self.assertEqual(report["same_line"]["columns"], 3)

    def test_no_two_texts_of_a_timeline_cross_and_none_leaves_its_slot(self) -> None:
        report = self.report()
        for name in ("same", "eight"):
            self.assertEqual(report[f"{name}_crossings"], [], name)
            self.assertEqual(report[f"{name}_slot_crossings"], [], name)
            self.assertTrue(report[f"{name}_inside_slot"], name)
        self.assertEqual(len(report["eight_slots"]), 8)

    def test_a_long_name_wraps_to_two_lines_and_ends_in_an_ellipsis_never_sideways_out_of_its_slot(self) -> None:
        report = self.report()
        self.assertEqual([[text, clamp, cut, over] for text, clamp, cut, over, _lines in report["same_long"]],
                         [["Adatum-coursework-appendix-coversheet-v2", "2", True, 0]])      # (cut at the bottom, never at the side)
        self.assertTrue(report["eight_long"])
        for _text, clamp, cut, over, lines in report["eight_long"]:
            self.assertEqual((clamp, cut, over), ("2", True, 0))
            self.assertLessEqual(lines, 2)
        self.assertEqual(len({top for tops in report["eight_tops"] for top in tops}), 1)    # (every name starts at one height)

    def test_a_timeline_of_next_up_rows_is_a_list_of_rows_with_their_buttons(self) -> None:
        report = self.report()
        self.assertEqual(report["tl_marks"], [0, 1])
        self.assertEqual(report["tl_line"]["cls"], "tlr")
        self.assertEqual(report["tl_rows"], [["Prepare the Contoso demo"], ["Fill the Fabrikam survey"], ["Adatum coursework hand in appendix"]])
        self.assertEqual(report["tl_row_buttons"], [["Later", "Schedule", "Go ↗"], ["Later", "Schedule", "Go ↗"], []])
        self.assertEqual(report["tl_row_crossings"], [[], [], []])
        self.assertEqual(report["tl_rows_apart"], [])
        self.assertEqual(report["tl_hover_tools"], "1")
        self.assertEqual(report["tl_go_click"], [["ans2", report["mark_tokens"][0]]])
        self.assertEqual(report["tl_later_click"], [["ans2", report["mark_refs"][0], "tonight", ""]])


class StaticTests(unittest.TestCase):
    JS = (ASSETS / "board.js").read_text(encoding="utf-8")
    CSS = (ASSETS / "board.css").read_text(encoding="utf-8")

    def test_the_pages_mark_keys_are_the_protocols(self) -> None:
        found = re.search(r"var MARK_KEYS = \[([^\]]*)\]", self.JS)
        self.assertIsNotNone(found)
        keys = re.findall(r"'([a-z_]+)'", found.group(1))
        self.assertEqual(keys, ["at", "ref", "go", "host", "slots", "sched", "sched_wait"])
        self.assertIn("'marks', 'later', 'pick'", self.JS)

    def test_the_page_posts_only_a_token_or_the_existing_next_up_requests_for_a_mark(self) -> None:
        start = self.JS.index("function markButtons(")
        block = self.JS[start:self.JS.index("// A table: Mono caps headers", start)]
        self.assertIn("goButton(frameId, mark.go)", block)
        self.assertIn("laterTools(frameId, mark, data, title)", block)
        self.assertNotIn("post(", block)                                                    # (it posts through the buttons it makes)
        self.assertNotIn("href", block)
        self.assertNotIn("innerHTML", block)

    def test_a_long_name_in_a_slot_is_clamped_to_two_lines_and_names_at_one_time_stack(self) -> None:
        self.assertRegex(self.CSS, r"\.tl-words \{\s*display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2;")
        self.assertIn(".tl-names", self.CSS)
        self.assertIn("function timelineSlots(nodes)", self.JS)

    def test_the_marked_rows_use_no_scripts_styles_or_urls(self) -> None:
        start = self.CSS.index("/* An answer's table row or timeline node that is a NEXT UP row")
        block = self.CSS[start:self.CSS.index("/* maths: numbered steps", start)]
        self.assertNotIn("url(", block)
        self.assertNotIn("@import", block)


if __name__ == "__main__":
    unittest.main()
