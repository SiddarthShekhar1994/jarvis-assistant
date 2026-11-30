"""The briefing blocks on the BRIEFING screen (PLAN-blocks part A; blocks_ui, briefing_view, rundown_ui.block_parts): the
player's signals (a fake player) open the right part and fill the right row, Stop / Skip / the end put every block at rest,
a button reaches rundown_ui's on_request with its act and token, and the screen keeps its lens where the page can't start.
Offscreen; the page is a BlocksView with no web engine (its runner keeps every message it would have run); fake rundown
makers only - no model, no Claude Code, no sound. Every name is made up."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import blocks, blocks_ui, rundown_ui, ui
from briefing_reader.board.blocks_view import BlocksView
from briefing_reader.models import ITEM_INTRO, ITEM_TEXT, AudioSegment
from tests.test_rundown_app import RUNDOWN, RUNDOWN_ON, Maker
from tests.ui_fakes import AppHarness, fonts, settle, wait_for

_app: QApplication | None = None
ITEM_IDS = ["items", "week", "opps", "ask", "news"]


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_blocks_app", "-platform", "offscreen"])
    fonts()


class BlocksApp(unittest.TestCase):
    def make(self, *, factory: bool = True) -> AppHarness:
        self.sent: list[str] = []
        self.views: list[BlocksView] = []
        harness = AppHarness(self, config_extra=RUNDOWN_ON)
        self.c = harness.c
        self.c.rundown.maker = Maker(self.c)
        if factory:
            def make_view(stage: Any) -> BlocksView:
                view = BlocksView(stage, runner=self.sent.append)
                self.views.append(view)
                return view

            self.c.blocks._factory = make_view          # noqa: SLF001 - the stand-in page (no web engine in this process)
        harness.reading(autoplay=False)
        self.assertTrue(wait_for(lambda: self.c._script is not None, 10))
        self.stage = self.c.window.reading.briefing_stage
        return harness

    def messages(self, since: int = 0) -> list[dict[str, Any]]:
        return [json.loads(text) for text in self.sent[since:]]

    def kinds(self, since: int = 0) -> list[str]:
        return [message["type"] for message in self.messages(since)]

    def play(self) -> int:
        """Play, and the player's section 0 starts (the fake player says "playing"; the signal is sent by hand)."""
        self.c.toggle_play()
        player = self.c.player
        player.current_section = 0
        mark = len(self.sent)
        player.sectionStarted.emit(0)
        return mark

    def item_indices(self) -> list[int]:
        items = self.c._script.sections[0].items
        return [i for i, item in enumerate(items) if item.kind in (ITEM_INTRO, ITEM_TEXT)]

    def say(self, item: int) -> None:
        self.c.player.itemChanged.emit(0, item)

    # ---- what the screen was given ------------------------------------------------------------------------------

    def test_the_rundown_s_parts_go_to_the_page_at_rest_before_anything_plays(self) -> None:
        with self.assertLogs("briefing_reader.blocks_ui", "INFO") as logged:
            self.make()
        self.assertEqual(len(self.views), 1)
        first = self.messages()
        self.assertEqual([m["type"] for m in first][:2], ["load", "rest"])
        self.assertEqual([part["id"] for part in first[0]["parts"]], ITEM_IDS)
        self.assertIn("Blocks: 5 part(s) up", " ".join(logged.output))
        self.assertEqual(first[0]["parts"][0]["title"], "Four things today")
        self.assertFalse(self.stage.blocks_shown())               # before Play: the ready view, as it was
        self.assertEqual(self.c.blocks.counts["mapped"], 6)           # the intro and five sentences

    def test_without_a_factory_the_screen_keeps_its_lens(self) -> None:
        self.make(factory=False)                                  # a test platform: the app makes no page of its own
        self.assertIsNone(self.c.blocks.view)
        self.c.toggle_play()
        self.c.player.current_section = 0
        self.c.player.sectionStarted.emit(0)
        self.assertFalse(self.stage.blocks_shown())

    def test_play_shows_the_blocks_over_the_lens_and_a_later_section_gives_the_lens_back(self) -> None:
        self.make()
        self.play()
        settle()
        self.assertTrue(self.stage.blocks_shown())
        view = self.views[0]
        self.assertTrue(view.isVisible())
        self.assertTrue(self.stage.rect().contains(view.geometry()))
        self.assertLess(view.geometry().bottom(), self.stage.track.geometry().top())      # over the section track
        self.assertTrue(self.stage.orb.isHidden())                # the page has its own orb
        self.assertTrue(self.stage.speech.isHidden())
        self.assertTrue(self.stage.skip_button.isVisible())       # the transport stays
        self.c.player.current_section = 1
        self.c.player.sectionStarted.emit(1)
        self.assertFalse(self.stage.blocks_shown())               # "Read everything" reads the page: the lens
        self.assertFalse(view.isVisible())

    # ---- the player's signals -------------------------------------------------------------------------------------

    def test_the_first_sentence_of_a_part_opens_it_and_each_row_fills_as_it_is_said(self) -> None:
        self.make()
        mark = self.play()
        self.assertEqual(self.kinds(mark), ["load"])              # a fresh page: nothing drawn yet
        mark = len(self.sent)
        self.c.player.current_item_ms = lambda: 3333              # the audio's length of the sentence being said
        indices = self.item_indices()
        for index in indices:
            self.say(index)
        messages = self.messages(mark)
        opens = [m["part"] for m in messages if m["type"] == "open"]
        self.assertEqual(opens, ["items", "ask"])                 # the intro opens the first, "question" opens the last
        fills = [(m["part"], m["row"], m["ms"]) for m in messages if m["type"] == "fill"]
        self.assertEqual([(p, r) for p, r, _ms in fills][:4], [("items", 0), ("items", 1), ("items", 2), ("items", 3)])
        self.assertTrue(all(ms == 3333 for _p, _r, ms in fills[:4]))
        self.assertIn(("items", 0), [(m["part"], m["row"]) for m in messages if m["type"] == "fill"])
        order = [m["type"] + ":" + m.get("part", "") for m in messages]
        self.assertLess(order.index("open:items"), order.index("fill:items"))
        self.assertLess(order.index("acts:items"), order.index("open:ask"))   # the part ends: its buttons come in ...
        self.assertLess(order.index("open:ask"), len(order))
        self.assertIn("acts:ask", order)                          # ... and the question's the moment it is asked

    def test_a_sentence_is_never_filled_twice_and_the_words_pace_it_with_no_timing(self) -> None:
        self.make()
        self.play()
        mark = len(self.sent)
        index = self.item_indices()[1]
        self.say(index)
        self.say(index + 0)
        fills = [m for m in self.messages(mark) if m["type"] == "fill"]
        self.assertEqual(len(fills), 1)
        self.assertGreaterEqual(fills[0]["ms"], blocks.MIN_FILL_MS)

    def test_what_was_not_said_of_a_part_fills_quickly_when_the_next_part_opens(self) -> None:
        self.make()
        self.play()
        mark = len(self.sent)
        indices = self.item_indices()
        self.say(indices[0])                                      # the intro: the first block opens
        self.say(indices[1])                                      # row 0 only
        self.say(indices[5])                                      # "One quick question ...": the question opens
        fills = [(m["part"], m["row"], m["ms"]) for m in self.messages(mark) if m["type"] == "fill"]
        self.assertEqual([(p, r) for p, r, _ in fills], [("items", 0), ("items", 1), ("items", 2), ("items", 3)])
        self.assertTrue(all(ms == blocks_ui.QUICK_MS for _p, _r, ms in fills[1:]))

    def test_stop_skip_and_the_end_put_every_block_at_rest(self) -> None:
        for how in ("finished", "idle", "skip"):
            with self.subTest(how):
                harness = self.make()
                self.play()
                self.say(self.item_indices()[0])
                mark = len(self.sent)
                if how == "skip":
                    self.c.player.current_section = 1
                    self.c.player.sectionStarted.emit(1)
                else:
                    self.c.player.current_section = None
                    self.c.player._set(how)                       # noqa: SLF001 - the fake player's state change
                self.assertIn("rest", self.kinds(mark))
                self.assertFalse(self.c.blocks._reading)          # noqa: SLF001
                if how == "skip":
                    self.assertFalse(self.stage.blocks_shown())   # a later section reads: the lens
                harness.close()

    def test_pause_keeps_the_blocks_and_stops_only_the_voice_level(self) -> None:
        self.make()
        self.play()
        self.c.player._set("paused")                          # noqa: SLF001
        self.assertFalse(self.c.blocks._amp_timer.isActive())  # noqa: SLF001
        self.assertTrue(self.stage.blocks_shown())

    def test_without_sentence_timing_the_parts_open_in_order_on_a_timer(self) -> None:
        self.make()
        with mock.patch.object(blocks_ui, "NO_TIMING_AFTER_MS", 5), mock.patch.object(blocks_ui, "STEP_MIN_MS", 5), \
                mock.patch.object(blocks_ui, "STEP_PER_ROW_MS", 1):
            mark = self.play()
            self.assertTrue(wait_for(lambda: [m["part"] for m in self.messages(mark) if m["type"] == "open"] == ITEM_IDS, 5))
        self.assertEqual(self.kinds(mark)[0], "load")
        self.c.player.current_section = None
        self.c.player._set("finished")                        # noqa: SLF001
        self.assertEqual(self.kinds()[-1], "rest")

    def test_a_timed_sentence_stops_the_timer_sequence(self) -> None:
        self.make()
        with mock.patch.object(blocks_ui, "NO_TIMING_AFTER_MS", 50):
            mark = self.play()
            self.say(self.item_indices()[0])
            settle()
            wait_for(lambda: False, 0.2)
        self.assertEqual([m["part"] for m in self.messages(mark) if m["type"] == "open"], ["items"])

    def test_the_voice_level_goes_to_the_page_while_the_voice_plays(self) -> None:
        self.make()
        self.play()
        segment = AudioSegment(path=Path("none.mp3"), duration_ms=1000, marks=(), envelope=tuple([0.5] * 40))
        self.c.player.current_segment = lambda: segment
        self.c.player.position_ms = lambda: 100
        mark = len(self.sent)
        self.c.blocks._send_amp()                              # noqa: SLF001
        amps = [m for m in self.messages(mark) if m["type"] == "amp"]
        self.assertEqual(len(amps), 1)
        self.assertAlmostEqual(amps[0]["level"], 0.5, places=1)
        self.c.blocks._send_amp()                              # noqa: SLF001
        self.assertEqual(len([m for m in self.messages(mark) if m["type"] == "amp"]), 1)    # unchanged: not sent again
        self.c.player.current_segment = lambda: None
        self.c.blocks._send_amp()                              # noqa: SLF001
        self.assertEqual(self.messages()[-1], {"type": "amp", "level": -1.0})                # not timed: its own pulse

    # ---- the buttons ----------------------------------------------------------------------------------------------

    def load(self) -> dict[str, Any]:
        return [m for m in self.messages() if m["type"] == "load"][-1]

    def test_a_button_reaches_on_request_with_its_frame_row_act_and_token(self) -> None:
        self.make()
        token = self.load()["parts"][0]["rows"][1]["token"]
        with mock.patch.object(self.c.rundown, "on_request") as handler:
            self.views[0].actRequested.emit("items", 1, "done", token)
        handler.assert_called_once_with("blocks:items", 1, "done", token)
        self.assertEqual(token, rundown_ui.row_token("item", "riley essay draft"))

    def test_a_done_press_keeps_the_answer_and_the_blocks_are_made_again_without_it(self) -> None:
        self.make()
        token = self.load()["parts"][0]["rows"][1]["token"]
        before = len(self.sent)
        self.views[0].actRequested.emit("items", 1, "done", token)
        self.assertEqual([entry.key for entry in self.c.rundown.prefs.entries()], ["riley essay draft"])
        loads = [m for m in self.messages(before) if m["type"] == "load"]
        self.assertTrue(loads)
        self.assertEqual(loads[-1]["parts"][0]["title"], "Three things today")
        self.assertNotIn("Review Riley's essay draft", [row["line"] for row in loads[-1]["parts"][0]["rows"]])

    def test_a_token_that_is_not_the_rows_does_nothing(self) -> None:
        self.make()
        self.views[0].actRequested.emit("items", 1, "done", "00000000")
        self.assertEqual(self.c.rundown.prefs.entries(), ())
        self.assertEqual(self.c.rundown.counts.get("stale"), 1)

    def test_the_questions_buttons_keep_the_owners_word(self) -> None:
        self.make()
        ask = [part for part in self.load()["parts"] if part["id"] == "ask"][0]
        self.assertEqual(ask["rows"][0]["acts"], ["yes", "already_done", "not_important"])
        self.views[0].actRequested.emit("ask", 0, "yes", ask["rows"][0]["token"])
        self.assertEqual([(e.key, e.verdict) for e in self.c.rundown.prefs.entries()], [("contoso hackathon", "important")])

    def test_open_all_and_the_week_s_button(self) -> None:
        self.make()
        opps = [part for part in self.load()["parts"] if part["id"] == "opps"][0]
        self.assertEqual(opps["foot"], ["open_all"])
        with mock.patch.object(self.c.rundown, "open_link", return_value=True) as opened:
            self.views[0].actRequested.emit("opps", 0, "open_all", opps["rows"][0]["token"])
        self.assertEqual(opened.call_count, 2)
        with mock.patch.object(self.c.window.reading, "open_day_view") as day:
            self.views[0].actRequested.emit("week", 0, "open_week", "deadbeef")
        day.assert_called_once_with()

    # ---- full text, and a page that can't start --------------------------------------------------------------------

    def test_full_text_swaps_the_blocks_for_the_lens_and_a_button_brings_them_back(self) -> None:
        self.make()
        self.play()
        self.assertTrue(self.stage.blocks_shown())
        self.views[0].fullTextRequested.emit()
        self.assertFalse(self.stage.blocks_shown())
        self.assertFalse(self.views[0].isVisible())
        self.assertTrue(self.stage.blocks_button.isVisible())
        self.assertFalse(self.stage.speech.isHidden())
        self.stage.blocks_button.click()
        self.assertTrue(self.stage.blocks_shown())
        self.assertFalse(self.stage.blocks_button.isVisible())

    def test_a_page_that_can_not_start_leaves_the_lens(self) -> None:
        self.make()
        self.play()
        self.views[0].unavailable.emit("no_engine")
        self.assertFalse(self.stage.blocks_shown())
        self.assertFalse(self.stage.blocks_button.isVisible())

    def test_a_rundown_with_no_blocks_is_the_lens_again(self) -> None:
        self.make()
        self.c.blocks.clear()
        self.assertFalse(self.stage.blocks_shown())
        self.assertEqual(self.messages()[-1], blocks.msg_load([]))

    def test_logs_hold_counts_and_numbers_only(self) -> None:
        with self.assertLogs("briefing_reader.blocks_ui", "INFO") as logged:
            self.make()
            self.play()
            for index in self.item_indices():
                self.say(index)
            self.c.player.current_section = None
            self.c.player._set("finished")                    # noqa: SLF001
        text = "\n".join(logged.output)
        self.assertIn("Blocks: 5 part(s) up", text)
        self.assertIn("Blocks: part 1 opened", text)
        self.assertIn("Blocks: at rest", text)
        for private in ("Northwind", "Riley", "Fabrikam", "Contoso", "Tech Weekly"):
            self.assertNotIn(private, text)
        self.assertTrue(RUNDOWN.items)


if __name__ == "__main__":
    unittest.main()
