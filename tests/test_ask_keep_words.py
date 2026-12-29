"""A question typed or said while Jarvis is busy is never lost: the bar keeps its words and Ask asks it next.

Found on 2026-12-28: the bar's field was read only while a request ran, so keys went nowhere, and said words were
refused with a line the next second wiped. Real key presses here; claude.exe never starts (tests.ask_fakes' runner).
"""

from __future__ import annotations

import threading
import unittest
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from briefing_reader import ask_ui, hud, ui
from briefing_reader.ask import planner as ask_planner
from tests import test_ask_controller as base
from tests.ask_fakes import FakeProcess, GatedProcess
from tests.ui_fakes import AppHarness, plan, settle, wait_for

setUpModule = base.setUpModule

NEXT = "Tell me about the garden plan"
OTHER = "Who planted the oak tree"


def answer(**changes) -> list[str]:
    return plan(**{"say": "It's at two.", "question": "", "lines": [], **changes})


class KeepWordsTests(unittest.TestCase):

    def start(self, first: list[str] | None = None, *later: list[str], **kwargs) -> AppHarness:
        """An app with one Ask running (held open until ``self.gate`` is set)."""
        self.gate = threading.Event()
        app = AppHarness(self, runs=[GatedProcess(first or answer(), self.gate),
                                     *(FakeProcess(lines) for lines in later or (answer(),))], **kwargs)
        app.reading()
        app.c.ask.start()
        self.assertTrue(wait_for(lambda: app.c.ask.ready is not None))
        self.c, self.ask, self.bar = app.c, app.c.ask, app.c.window.reading.command_bar
        self.asked: list[str] = []
        self.ask.askStarted.connect(lambda _seq, text: self.asked.append(text))
        base.submit(app.c, "when is the sync?")
        self.assertTrue(wait_for(lambda: self.ask.stage() == ask_planner.STAGE_PLANNING))
        return app

    def type_next(self, text: str = NEXT, enter: bool = True) -> None:
        QTest.keyClicks(self.bar.input, text)
        if enter:
            QTest.keyClick(self.bar.input, Qt.Key.Key_Return)

    def finish(self) -> None:
        self.gate.set()
        self.assertTrue(wait_for(lambda: self.asked and (len(self.asked) > 1 or not self.ask.busy)))

    def stays(self, text: str = NEXT) -> None:
        """Nothing is asked by itself, and the words are in the bar."""
        self.finish()
        QTest.qWait(int(ask_ui.NEXT_PAUSE_S * 1000) + 700)
        self.assertEqual(self.asked, ["when is the sync?"])
        self.assertEqual((self.bar.text(), self.bar.held()), (text, ""))

    def test_a_typed_question_waits_in_the_bar_and_is_asked_next(self) -> None:
        self.start()
        self.type_next()
        self.assertEqual((self.bar.text(), self.bar.held()), (NEXT, NEXT))
        self.assertEqual((self.bar.status(), self.bar.tone()), (ask_ui.NEXT_TEXT, hud.TONE_DONE))
        self.ask._show_stage()                                     # the 1 s tick leaves the note for NOTICE_S
        self.assertEqual(self.bar.status(), ask_ui.NEXT_TEXT)
        self.assertEqual(self.asked, ["when is the sync?"])        # one at a time
        self.gate.set()
        self.assertTrue(wait_for(lambda: len(self.asked) == 2, timeout=6))
        self.assertEqual((self.asked[1], self.bar.text(), self.bar.held()), (NEXT, "", ""))
        self.assertTrue(wait_for(lambda: not self.ask.busy))
        QTest.qWait(700)
        self.assertEqual(len(self.asked), 2)                       # once

    def test_a_said_question_goes_into_the_bar_and_is_asked_next(self) -> None:
        self.start()
        self.ask.submit_spoken(NEXT)
        self.assertEqual((self.bar.text(), self.bar.held(), self.bar.status()), (NEXT, NEXT, ask_ui.NEXT_TEXT))
        spoken: list[str] = []
        real = self.ask.submit_spoken
        self.ask.submit_spoken = lambda text: (spoken.append(text), real(text))
        self.gate.set()
        self.assertTrue(wait_for(lambda: len(self.asked) == 2, timeout=6))
        self.assertEqual((self.asked[1], spoken), (NEXT, [NEXT]))   # still as said: voice approves nothing

    def test_words_without_enter_stay_and_are_never_sent(self) -> None:
        self.start()
        self.type_next(enter=False)
        self.stays()

    def test_an_edit_after_enter_lets_go(self) -> None:
        self.start()
        self.type_next()
        QTest.keyClicks(self.bar.input, " and")
        self.assertEqual(self.bar.held(), "")
        self.stays(NEXT + " and")

    def test_a_second_typed_question_never_joins_the_first(self) -> None:
        self.start(answer(), answer(), answer())
        self.type_next()
        QTest.keyClicks(self.bar.input, OTHER)                     # no click, no clearing: straight on
        self.assertEqual((self.bar.text(), self.bar.held()), (OTHER, ""))
        QTest.keyClick(self.bar.input, Qt.Key.Key_Return)
        self.assertEqual((self.bar.held(), self.bar.status()), (NEXT, ask_ui.LATER_TEXT))
        self.gate.set()
        self.assertTrue(wait_for(lambda: len(self.asked) == 3, timeout=10))
        self.assertEqual((self.asked[1:], self.bar.text()), ([NEXT, OTHER], ""))

    def test_esc_while_he_still_says_the_answer_keeps_the_words(self) -> None:
        self.start()
        self.type_next()
        self.ask.set_next_wait(lambda: True)
        self.finish()
        QTest.keyClick(self.bar.input, Qt.Key.Key_Escape)
        self.assertEqual((self.bar.text(), self.bar.held()), (NEXT, ""))
        self.ask.set_next_wait(lambda: False)
        self.stays()

    def test_it_waits_while_a_desktop_request_is_looked_up(self) -> None:
        self.start()
        self.c.desktop = SimpleNamespace(busy=lambda: True)
        self.addCleanup(setattr, self.c, "desktop", None)
        self.assertTrue(self.c._ask_next_waits())

    def test_a_refused_task_s_words_wait_behind_a_draft(self) -> None:
        self.start()
        self.finish()
        self.assertTrue(wait_for(lambda: not self.ask.busy))
        self.bar.set_text("my own dra")
        self.c.agent = SimpleNamespace(start=lambda _words: False, running=False)
        self.addCleanup(setattr, self.c, "agent", None)
        self.c._task_update_due = lambda: False
        self.c._start_agent(NEXT)
        self.assertEqual(self.bar.text(), "my own dra")
        self.bar.clear_input()
        self.assertTrue(wait_for(lambda: self.bar.text() == NEXT, timeout=3))

    def test_two_said_questions_are_asked_one_after_the_other(self) -> None:
        self.start(answer(), answer(), answer())
        self.ask.submit_spoken(NEXT)
        self.ask.submit_spoken(OTHER)
        self.assertEqual(self.bar.held(), NEXT)
        self.gate.set()
        self.assertTrue(wait_for(lambda: len(self.asked) == 3, timeout=10))
        self.assertEqual(self.asked[1:], [NEXT, OTHER])            # never made one
        self.assertEqual(self.bar.text(), "")

    def test_a_said_question_never_sends_a_half_typed_draft(self) -> None:
        self.start()
        self.type_next("my own dra", enter=False)
        self.ask.submit_spoken(NEXT)
        self.assertEqual(self.bar.status(), ask_ui.NEXT_TEXT)
        self.gate.set()
        self.assertTrue(wait_for(lambda: len(self.asked) == 2, timeout=6))
        self.assertEqual((self.asked[1], self.bar.text()), (NEXT, "my own dra"))

    def test_after_a_cancel_everything_that_waited_comes_to_the_bar(self) -> None:
        self.start()
        self.type_next()
        self.ask.submit_spoken(OTHER)
        self.ask.cancel()
        self.stays()
        self.bar.clear_input()
        self.assertTrue(wait_for(lambda: self.bar.text() == OTHER, timeout=3))      # one after the other, never one
        self.assertEqual((self.bar.held(), len(self.asked)), ("", 1))

    def test_new_rule_and_find_never_lose_the_waiting_question(self) -> None:
        self.start(answer(), answer(), answer())
        self.type_next()
        self.bar.set_text("rule: ")                                # standing_ui's New rule
        self.assertEqual((self.bar.text(), self.bar.held()), ("rule: ".strip(), ""))
        self.gate.set()
        self.assertTrue(wait_for(lambda: len(self.asked) == 2, timeout=6))
        self.assertEqual((self.asked[1], self.bar.raw_text()), (NEXT, "rule: "))

    def test_which_meeting_is_a_question_back(self) -> None:
        self.start()
        may = lambda running=SimpleNamespace(typed=True, cancel_requested=False), **kw: self.ask._next_may_follow(  # noqa: E731
            running, ask_planner.AskOutcome(True, "ok", "Which meeting?", **kw))
        self.assertFalse(may(note_kind="choices"))
        self.assertTrue(may())
        self.assertTrue(may(SimpleNamespace(typed=False, cancel_requested=False), note_kind="choices"))

    def test_a_run_of_jarvis_s_own_that_fails_does_not_stop_it(self) -> None:
        self.start(["not a plan"])
        self.ask._running.typed = False
        self.type_next()
        self.gate.set()
        self.assertTrue(wait_for(lambda: len(self.asked) == 2, timeout=6))

    def test_never_mind_is_not_a_question(self) -> None:
        for words in ("never mind", "Cancel that.", "stop", "Yes, please", "nope", "No, thank you", "stop talking"):
            self.assertTrue(ask_ui._never_next(words), words)
        for words in ("stop my 2 pm sync", "cancel my sync on Friday", "no meetings on Friday", NEXT):
            self.assertFalse(ask_ui._never_next(words), words)

    def test_after_a_question_back_it_waits_for_enter(self) -> None:
        self.start(answer(say="", question="Which sync do you mean?"))
        self.type_next()
        self.stays()                                               # it would have been read as the answer

    def test_after_a_failure_it_waits_for_enter(self) -> None:
        self.start(["not a plan"])
        self.type_next()
        self.stays()

    def test_a_cancel_keeps_the_words_unsent(self) -> None:
        self.start()
        self.type_next()
        QTest.keyClick(self.bar.input, Qt.Key.Key_Escape)
        self.assertEqual((self.bar.text(), self.bar.held()), (NEXT, ""))
        self.stays()

    def test_enter_after_a_cancel_asks_it_next(self) -> None:
        self.start()
        self.type_next(enter=False)
        QTest.keyClick(self.bar.input, Qt.Key.Key_Escape)
        QTest.keyClick(self.bar.input, Qt.Key.Key_Return)
        self.gate.set()
        self.assertTrue(wait_for(lambda: len(self.asked) == 2, timeout=6))
        self.assertEqual(self.asked[1], NEXT)

    def test_a_yes_is_never_sent_by_itself(self) -> None:
        self.start()
        self.type_next("yes")
        self.assertEqual((self.bar.held(), self.bar.status()), ("", ask_ui.KEPT_TEXT))
        self.stays("yes")

    def test_a_said_yes_is_told_and_never_put_in_the_bar(self) -> None:
        self.start()
        self.ask.set_settings_gate(None)                           # (what waits for a yes answers it first)
        self.ask.set_next_up_gate(None)
        self.ask.set_instant(None)
        self.ask.submit_spoken("yes")
        self.assertEqual((self.bar.text(), self.bar.status()), ("", ask_ui.PLANNING_TEXT))

    def test_it_waits_while_jarvis_says_the_last_answer(self) -> None:
        self.start()
        self.type_next()
        speaking = [True]
        self.ask.set_next_wait(lambda: speaking[0])
        self.finish()
        QTest.qWait(int(ask_ui.NEXT_PAUSE_S * 1000) + 700)
        self.assertEqual((len(self.asked), self.bar.held()), (1, NEXT))
        speaking[0] = False
        self.assertTrue(wait_for(lambda: len(self.asked) == 2, timeout=3))

    def test_a_task_that_started_meanwhile_never_gets_it(self) -> None:
        self.start()
        self.type_next()
        self.finish()
        taken: list[str] = []
        self.ask.set_agent_gate(lambda text: bool(taken.append(text)) or True)
        self.ask._blocked = lambda: ui.TASK_RUNNING_TEXT
        QTest.qWait(int(ask_ui.NEXT_PAUSE_S * 1000) + 700)
        self.assertEqual((taken, self.bar.text(), self.bar.status()), ([], NEXT, ui.TASK_RUNNING_TEXT))

    def test_said_words_that_are_blocked_go_into_the_bar(self) -> None:
        self.start()
        self.finish()
        self.assertTrue(wait_for(lambda: not self.ask.busy))
        self.ask._blocked = lambda: ui.ASK_SIGN_IN_FIRST
        self.ask.submit_spoken(NEXT)
        self.assertEqual((self.bar.text(), self.bar.status()), (NEXT, ui.ASK_SIGN_IN_FIRST))
        self.ask.submit_spoken(OTHER)                              # the bar holds other words: it comes after them
        self.assertEqual(self.bar.text(), NEXT)
        self.bar.clear_input()
        self.assertTrue(wait_for(lambda: self.bar.text() == OTHER, timeout=3))
        self.assertEqual((self.bar.held(), len(self.asked)), ("", 1))

    def test_the_question_goes_along_to_the_other_bar(self) -> None:
        self.start()
        self.type_next()
        other = hud.CommandBar()
        self.addCleanup(other.deleteLater)
        self.ask.set_bar(other)
        self.assertEqual((other.held(), other.text(), self.bar.text(), self.bar.held()), (NEXT, NEXT, "", ""))
        self.gate.set()
        self.assertTrue(wait_for(lambda: len(self.asked) == 2, timeout=6))
        self.assertEqual(other.text(), "")

    def test_the_app_waits_for_his_voice_and_for_a_talk(self) -> None:
        self.start()
        self.assertFalse(self.c._ask_next_waits())
        self.c._utterance = "It's at two."
        self.assertTrue(self.c._ask_next_waits())
        self.c._utterance = ""
        self.c.talk = SimpleNamespace(state="listening")
        self.addCleanup(setattr, self.c, "talk", None)
        self.assertTrue(self.c._ask_next_waits())

    def test_a_late_instant_answer_s_words_are_kept_too(self) -> None:
        self.start()
        self.c._on_instant_fallback(NEXT, False)
        self.assertEqual(self.bar.held(), NEXT)

    def test_the_canvas_line_says_next(self) -> None:
        bar = hud.CommandBar()
        self.addCleanup(bar.deleteLater)
        bar.set_holo(True)
        bar.set_canvas(True)
        self.assertEqual(bar.field.canvas_label(), "ASK")
        left = bar.field.layout().contentsMargins().left()
        bar.set_running(True)
        bar.set_text(NEXT)
        bar.submit()
        self.assertEqual(bar.field.canvas_label(), "NEXT")
        self.assertGreater(bar.field.layout().contentsMargins().left(), left)      # room for the longer word
        bar.release()
        self.assertEqual((bar.field.canvas_label(), bar.text()), ("ASK", NEXT))
        self.assertEqual(bar.field.layout().contentsMargins().left(), left)


if __name__ == "__main__":
    unittest.main()
