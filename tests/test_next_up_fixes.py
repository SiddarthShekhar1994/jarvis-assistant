"""The fix round after the real screen (the "Next up" features clicked through on the owner's maximised window): the pointer
reaching the page's lower part, and NEXT UP's big view and rows. One probe, run in a process of its own (tests/board_probe.py's
"next_fixes" case, started by tests.test_board_lockdown._run; tests/board_nextfix_probe.py) so QtWebEngine never starts inside the
shared unittest process. The probe presses with a REAL pointer through the window's own stack (the page under the canvas's
bottom column), as the owner does; the Qt-only checks of that column are in tests/test_canvas.py (ColumnPointerTests).
"""

from __future__ import annotations

import unittest

from briefing_reader import snapshot_engine
from tests.test_board_lockdown import _run

REPORT: dict = {}
FAILURE: list[str] = []


def setUpModule() -> None:
    if not snapshot_engine.webengine_available():
        return
    case, report, failure = _run("next_fixes")
    if report is None:                          # a machine that is busy: once more
        case, report, failure = _run("next_fixes")
    if report is None:
        FAILURE.append(failure)
    else:
        REPORT.update(report)


@unittest.skipUnless(snapshot_engine.webengine_available(), "this PySide6 has no QtWebEngine 6.8+")
class NextFixesPageTests(unittest.TestCase):
    def report(self) -> dict:
        if FAILURE:
            self.fail(f"probe next_fixes failed: {FAILURE[0]}")
        self.assertTrue(REPORT)
        return REPORT

    def test_the_frame_carries_the_rest_of_the_list_and_the_page_took_it(self) -> None:
        report = self.report()
        self.assertTrue(report["ready"])
        self.assertEqual(report["rest_rows"], 33)
        self.assertEqual(report["blocked"], {})
        self.assertEqual(report["requests_refused"], {})

    def test_the_board_frame_keeps_its_cap_and_its_more_row_and_shows_no_bare_course_code(self) -> None:
        shown = self.report()["board_rows"]
        self.assertEqual(shown["rows"], 7)
        self.assertEqual(shown["more"], "+33 MORE")
        self.assertFalse([meta for meta in shown["metas"] if "12345" in meta], shown["metas"])

    def test_open_big_draws_the_whole_list_scrolls_to_its_last_row_and_has_no_more_row(self) -> None:
        report = self.report()
        big = report["big_rows"]
        self.assertEqual(big["rows"], 40)
        self.assertIsNone(big["more"])
        self.assertTrue(big["scrolls"])
        self.assertFalse([meta for meta in big["metas"] if "12345" in meta], big["metas"][:5])
        self.assertTrue(report["big_last_visible"])

    def test_the_toast_s_undo_is_the_top_element_at_its_centre_in_the_board_and_in_the_big_frame(self) -> None:
        report = self.report()
        for name in ("board", "big"):
            seen = report[f"toast_{name}"]
            self.assertTrue(seen["hit_button"], (name, seen))
            self.assertTrue(seen["inside"], (name, seen))
            self.assertTrue(report[f"toast_{name}_in_the_column_box"], name)       # (the very spot the column used to take)
            self.assertTrue(report[f"toast_{name}_widget_is_the_page"], name)       # the native widget there is the page's

    def test_a_real_click_on_the_undo_posts_its_token_in_the_board_and_in_the_big_frame_and_the_toast_goes(self) -> None:
        report = self.report()
        self.assertEqual(report["undo_board"], ["u0123456789ab"])
        self.assertEqual(report["undo_big"], ["u0123456789ab"])
        self.assertEqual(report["toast_board_after"], 0)
        self.assertEqual(report["toast_big_after"], 0)

    def test_a_real_click_on_the_lowest_edge_of_a_frame_reaches_the_page_at_the_first_try(self) -> None:
        report = self.report()
        self.assertTrue(report["low_in_the_column_box"])                  # (where the column's box lay over the frames' bottom)
        self.assertEqual(report["low_presses_at_the_page"], 1)

    def test_a_real_click_on_a_schedule_menu_choice_is_taken_the_first_time(self) -> None:
        report = self.report()
        self.assertTrue(report["schedule_menu"], "the Schedule menu did not open")
        self.assertEqual(len(report["schedule_asked"]), 1, report["schedule_asked"])
        self.assertEqual(report["schedule_asked"][0][0], "nl1")

    # ---- the rows past the board's own eight (the frame's "rest"), in the big view, pressed with a real pointer ---------------------

    def _menu(self, tag: str) -> dict:
        report = self.report()
        self.assertIsNotNone(report[f"{tag}_row"], f"{tag}: the row is not in the big view")
        self.assertEqual(report[f"{tag}_row"]["tools"], 2, report[f"{tag}_row"])           # (Later and Schedule are there)
        self.assertTrue(report[f"{tag}_tool_hit"]["tool"], report[f"{tag}_tool_hit"])      # (the pointer's element is the button)
        menu = report[f"{tag}_pop"]
        self.assertIsNotNone(menu, f"{tag}: the menu did not open")
        self.assertTrue(menu["inside"], menu)                                              # (the whole menu is in the view)
        self.assertTrue(menu["items"], menu)
        self.assertTrue(report[f"{tag}_choice_hit"]["choice"], report[f"{tag}_choice_hit"])   # (a choice's centre is that choice)
        return menu

    def test_later_on_a_row_past_the_first_eight_opens_its_menu_on_screen_in_the_big_view(self) -> None:
        report = self.report()
        self.assertEqual(report["big_rows"]["rows"], 40)
        self.assertEqual(report["rest_title"], "Practice set 3")                            # (row 21 of the list: past the board's 7)
        menu = self._menu("rest_later")
        self.assertEqual([item["text"] for item in menu["items"]][:3], ["Tonight 7 PM", "Tomorrow 9 AM", "This weekend Sat 10 AM"])

    def test_a_later_choice_on_a_row_past_the_first_eight_posts_the_request_with_that_rows_ref(self) -> None:
        report = self.report()
        self._menu("rest_later")
        self.assertEqual(report["rest_later_later_asked"], [["nl1", "nt-00000000000000000000000000000003", "tonight", ""]])
        self.assertEqual(report["rest_later_schedule_asked"], [])
        self.assertEqual(report["rest_later_pop_after"], 0)

    def test_schedule_on_a_row_past_the_first_eight_opens_its_menu_and_a_free_time_posts_with_that_rows_ref(self) -> None:
        report = self.report()
        menu = self._menu("rest_schedule")
        self.assertIn("Free", menu["items"][0]["text"])
        self.assertEqual(report["rest_schedule_schedule_asked"], [["nl1", "nt-00000000000000000000000000000003", 0, ""]])
        self.assertEqual(report["rest_schedule_later_asked"], [])

    def _deep(self, tag: str, kind: str) -> None:
        report = self.report()
        name = f"{tag}_{kind}"
        self.assertGreater(report[f"{name}_row"]["scroll"], 300, report[f"{name}_row"])   # (scrolled deep)
        self.assertTrue(report[f"{name}_row"]["visible"], report[f"{name}_row"])          # (the row is whole, at the top of the view)
        self._menu(name)                                                                   # (opens, on screen, a choice is the top element)
        self.assertLessEqual(report[f"{name}_near"], 40, report[f"{name}_near"])           # (next to its button, not a scroll's worth away)
        ref = "nt-%032x" % int(report[f"{name}_row"]["title"].split()[-1])                 # ("Practice set 7" is the row of key 7)
        if kind == "later":
            self.assertEqual(report[f"{name}_later_asked"], [["nl1", ref, "tonight", ""]])
        else:
            self.assertEqual(report[f"{name}_schedule_asked"], [["nl1", ref, 0, ""]])

    def test_later_and_schedule_work_with_the_big_list_scrolled_a_third_of_the_way_down(self) -> None:
        self._deep("deep_mid", "later")
        self._deep("deep_mid", "schedule")

    def test_later_and_schedule_work_with_the_big_list_scrolled_to_its_very_end(self) -> None:
        self._deep("deep_end", "later")
        self._deep("deep_end", "schedule")

    def test_the_frame_sent_again_keeps_the_big_list_scrolled_where_the_owner_had_it(self) -> None:
        report = self.report()
        before, after = report["redraw_scroll_before"], report["redraw_row"]["scroll"]
        self.assertGreater(before, 200, before)                                          # (it was scrolled well down)
        self.assertLess(abs(after - before), 2, (before, after))
        self.assertTrue(report["redraw_row"]["visible"], report["redraw_row"])             # (the row is still in view where it was)

    def test_later_on_a_row_past_the_first_eight_still_works_after_the_frame_was_sent_again(self) -> None:
        report = self.report()
        self._menu("redraw_later")
        self.assertEqual(report["redraw_later_later_asked"], [["nl1", "nt-00000000000000000000000000000003", "tonight", ""]])


if __name__ == "__main__":
    unittest.main()
