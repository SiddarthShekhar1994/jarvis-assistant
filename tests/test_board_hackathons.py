"""The HACKATHONS frame in the real canvas page (the "Next up" plan, part 6): board.js and board.css drawing the "hackathons" frame -
a card for each hackathon (name, organizer, "Apply by <date>", the summary when there is one, where Apply goes), the buttons Apply,
Details (only when the Link differs from Apply), Later and Not for me, each posting only a token or a ref through a real click or key
(a script's click is dropped), no link anywhere in the DOM, no two texts of a card crossing, every button reachable by Tab, motion off
leaving the cards at rest. One probe, run in a process of its own (tests/board_probe.py's "hackathons" case, started by
tests.test_board_lockdown._run; the bodies are made by briefing_reader.board.frames through tests/board_hackathons_probe.py) so
QtWebEngine never starts inside the shared unittest process. Every name is invented. The data is in tests/test_hackathons.py, the
frame and the requests in tests/test_hackathons_frame.py.

The static tests at the end read board.js and board.css (no engine): the page's caps and keys are Python's, the page posts only refs
and tokens, and the cards keep the house rules.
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
    case, report, failure = _run("hackathons")
    if report is None:                          # a machine that is busy: once more
        case, report, failure = _run("hackathons")
    if report is None:
        FAILURE.append(failure)
    else:
        REPORT.update(report)


@unittest.skipUnless(snapshot_engine.webengine_available(), "this PySide6 has no QtWebEngine 6.8+")
class HackathonsPageTests(unittest.TestCase):
    def report(self) -> dict:
        if FAILURE:
            self.fail(f"probe hackathons failed: {FAILURE[0]}")
        self.assertTrue(REPORT)
        return REPORT

    def test_python_made_the_frame_and_its_own_check_took_it(self) -> None:
        report = self.report()
        self.assertTrue(report["ready"])
        self.assertTrue(report["protocol"])
        self.assertEqual(report["frame_title"], "HACKATHONS")
        self.assertEqual(report["frame_meta"], "3 new · 1 later")
        self.assertEqual(report["frame_body_keys"], ["later", "pick", "rows"])

    def test_every_card_draws_its_name_its_apply_by_day_and_its_summary_only_when_there_is_one(self) -> None:
        report = self.report()
        self.assertEqual(report["names"], ["Harbor Lights Hack Night", "Northwind Climate Jam", "Tailspin Open Data Weekend"])
        self.assertEqual(report["bys"], ["Apply by Sat Dec 12", "Apply by Sun Dec 20", None])      # (no date, no words)
        self.assertEqual([bool(summary) for summary in report["summaries"]], [True, False, True])
        self.assertIsNone(report["summaries"][1])                                                  # nothing drawn for an empty one
        self.assertEqual(report["hosts"], [["hack.example.org"]] * 3)                              # where Apply goes

    def test_details_is_there_only_when_the_link_is_not_apply_too(self) -> None:
        report = self.report()
        self.assertEqual(report["button_words"], [["Apply ↗", "Details ↗", "Later", "Not for me"],
                                                   ["Apply ↗", "Later", "Not for me"],
                                                   ["Apply ↗", "Later", "Not for me"]])
        for tokens in report["tokens"].values():
            self.assertTrue(all(protocol.GO_TOKEN_RE.fullmatch(token) for token in tokens if token))
        self.assertEqual(report["tokens"]["Harbor Lights Hack Night"][0] != report["tokens"]["Harbor Lights Hack Night"][1], True)

    def test_no_link_is_anywhere_in_the_cards_text_or_attributes(self) -> None:
        report = self.report()
        self.assertEqual(report["no_url"], [])
        self.assertEqual(report["page_urls"], [])

    def test_no_two_texts_or_buttons_of_a_card_cross_and_nothing_leaves_the_window(self) -> None:
        report = self.report()
        self.assertEqual(report["crossings"], [[], [], []])
        self.assertEqual(report["card_crossings"], [])
        self.assertEqual(report["inside"], [True, True, True])
        self.assertEqual(report["look"]["viewport"], [1440, 900])

    def test_each_button_is_named_by_its_word_and_its_cards_name(self) -> None:
        report = self.report()
        for labels in report["labels"]:
            for label in labels:
                self.assertEqual(len(label.split()), 2, label)                                     # "its own id + the name's id"

    def test_a_real_click_posts_a_token_a_ref_or_a_choice_and_a_scripts_click_asks_nothing(self) -> None:
        report = self.report()
        self.assertEqual(report["script_click"], {"go": [], "later": [], "hack": [], "other": []})
        tokens = report["tokens"]["Harbor Lights Hack Night"]
        self.assertEqual(report["apply_click"], [["hk1", tokens[0]]])
        self.assertEqual(report["details_click"], [["hk1", tokens[1]]])
        self.assertEqual(report["apply_only_click"], [["hk1", report["tokens"]["Northwind Climate Jam"][0]]])
        self.assertEqual(report["skip_click"], [["hk1", report["refs"][2], "skip"]])
        self.assertEqual(report["others_after_clicks"], [])

    def test_later_opens_the_same_choices_as_next_up_and_a_click_posts_the_ref_and_the_word(self) -> None:
        report = self.report()
        pop = report["later_pop"]
        self.assertEqual(pop["head"], "Come back when?")
        self.assertEqual(len(pop["items"]), 4)
        self.assertTrue(pop["focus_in"])
        self.assertEqual(report["later_click"], [["hk1", report["refs"][1], "tomorrow", ""]])
        self.assertIsNone(report["pop_after"])

    def test_the_keyboard_presses_every_button_and_reaches_them_all_in_order(self) -> None:
        report = self.report()
        self.assertEqual(report["key_details"], [["hk1", report["tokens"]["Harbor Lights Hack Night"][1]]])
        self.assertEqual(report["key_skip"], [["hk1", report["refs"][0], "skip"]])
        self.assertTrue(report["key_later_pop"]["focus_in"])
        self.assertIsNone(report["key_later_closed"])
        self.assertEqual(report["walked"], report["button_ids"])                                  # Tab: every button, card by card
        self.assertEqual(len(report["button_ids"]), 10)
        self.assertTrue(all(tab == 0 for tabs in report["tab_indexes"] for tab in tabs))
        self.assertEqual(report["focus_visible_box"], [True, True])

    def test_nothing_moves_at_rest_and_motion_off_keeps_it_so(self) -> None:
        report = self.report()
        self.assertEqual(report["moving_lively"]["moving"], [])
        self.assertEqual(report["moving_off"], {"moving": [], "off": True})


class StaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.js = (ASSETS / "board.js").read_text(encoding="utf-8")
        cls.css = (ASSETS / "board.css").read_text(encoding="utf-8")
        cls.block = cls.js[cls.js.index("var HACK = {"):cls.js.index("// ---- part 6, Ask's typed frames")]
        cls.hk_css = "\n".join(line for line in cls.css.splitlines() if ".hk-" in line)

    def test_the_page_s_caps_and_keys_are_pythons(self) -> None:
        self.assertIn("var HACK = {cap: %d, summary: %d};" % (protocol.HACK_CAP, protocol.HACK_SUMMARY_CAP), self.block)
        found = re.search(r"var HACK_KEYS = \[([^\]]*)\]", self.block).group(1)
        self.assertEqual(re.findall(r"'(\w+)'", found), ["ref", "name", "org", "by", "summary", "apply", "details", "host"])
        self.assertEqual(protocol.HACK_ACTS, ("skip",))

    def test_the_page_posts_only_tokens_refs_and_the_one_key(self) -> None:
        self.assertEqual(sorted(set(re.findall(r"post\('(\w+)'", self.block))), ["go_item", "hackathon"])
        self.assertIn("post('hackathon', {id: frame.id, ref: row.ref, key: 'skip'})", self.block)
        self.assertEqual(sorted(set(re.findall(r"post\('go_item', \{([^}]*)\}", self.block))),
                         ["id: frame.id, token: row.apply", "id: frame.id, token: row.details"])
        self.assertIn("event.isTrusted === false", self.block)

    def test_the_cards_use_no_markup_or_style_attribute_or_tooltip(self) -> None:
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "setAttribute('style'",
                          "new Function", "window.open", "location", "setAttribute('title'", "href"):
            self.assertNotIn(forbidden, self.block, forbidden)

    def test_the_cards_style_has_no_animation_and_stays_lf_only(self) -> None:
        self.assertTrue(self.hk_css)
        self.assertNotIn("animation", self.hk_css)
        self.assertNotIn("transition", self.hk_css)
        for name in ("board.js", "board.css"):
            self.assertNotIn(b"\r", (ASSETS / name).read_bytes(), name)


if __name__ == "__main__":
    unittest.main()
