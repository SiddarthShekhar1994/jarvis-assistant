"""Proof of done in the app, with nothing switched off: whole tasks through the real controller, desktop service, cards
and clicks (over a pretend disk and PC), whose honest "done" must stand, and the same ones with the deed left out, whose
"done" must not. What tests.agent_fakes.take_done_at_its_word leaves out of the other modules is held here."""

from __future__ import annotations

import unittest
from typing import Any

from PySide6.QtWidgets import QApplication

from briefing_reader.agent import drive, proof, tools
from briefing_reader.agent import runner as ar
from briefing_reader.agent.firewall import WebFirewall
from briefing_reader.desktop import tidy as desktop_tidy
from tests.agent_fakes import FakeDriveBrowser, FakeEngine
from tests.owner_fakes import SUBJECT_WORD, THREAD_ID
from tests.test_agent_drive import FORM_URL, NAME, TIMING, pages
from tests.test_agent_run import RunCase
from tests.test_agent_things import PcControlTests, ProposeActionTests, ProposeFilesTests, Script, ThingsApp, ref_in
from tests.ui_fakes import fonts

_app: QApplication | None = None
MOVE_GOAL, MAIL_GOAL, MAIL_LINE = ProposeFilesTests.GOAL, ProposeActionTests.GOAL, ProposeActionTests.LINE
del PcControlTests, ProposeActionTests, ProposeFilesTests      # (their own module runs them)


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_agent_proof_app", "-platform", "offscreen"])
    fonts()


class Reports(Script):
    """A Script whose reports are the test's: each one that is sent back is followed by the next."""

    def __init__(self, *steps: tuple[Any, ...], reports: tuple[str, ...]) -> None:
        super().__init__(*steps)
        self.reports = reports
        self.heard: list[Any] = []

    def __call__(self, engine: FakeEngine) -> None:
        call, engine_finish = engine.call, {"done": False}

        def finishing(name: str, /, **arguments: Any) -> Any:
            if name != "finish":
                return call(name, **arguments)
            for summary in self.reports:
                self.heard.append(call("finish", summary=summary, outcome="done"))
                if not self.heard[-1].get("isError"):
                    break
            engine_finish["done"] = True
            return self.heard[-1]

        engine.call = finishing
        super().__call__(engine)


class InTheAppTests(ThingsApp):
    def stands(self, script: Reports) -> None:
        end = self.ended()
        self.assertEqual((end.outcome, end.code, len(script.heard)), ("done", ar.C_FINISHED, 1), end.summary)

    def falls(self, script: Reports, *words: str) -> None:
        end = self.ended()
        self.assertEqual((end.outcome, end.code, len(script.heard)), ("partial", ar.C_UNPROVEN, 2))
        for word in words:
            self.assertIn(word, end.summary)

    def move(self, *reports: str) -> Reports:
        def steps(got: dict) -> dict:
            return {"steps": [{"skill": "move_files", "why": "as asked", "files": [ref_in(got["down"], "letter.txt")],
                               "to": ref_in(got["roots"], "Documents")}]}

        return Reports(("roots", "files_list", {}), ("down", "files_list", {"place": "Downloads"}),
                       ("propose", "propose_files", steps), ("wait",), reports=reports)

    def test_a_file_the_owner_s_click_moved(self) -> None:
        script = self.move("I moved the letter into Documents.")
        self.go(script, goal=MOVE_GOAL)
        self.tidy_entry()
        self.press_tidy(desktop_tidy.GO_KEY)
        self.stands(script)

    def test_a_file_the_owner_left_where_it_was(self) -> None:
        script = self.move(*["I moved the letter into Documents."] * 2)
        self.go(script, goal=MOVE_GOAL)
        self.tidy_entry()
        self.press_tidy(desktop_tidy.DISMISS_KEY, wait=False)
        self.falls(script, proof.M_FILES)

    def read(self) -> tuple[tuple[Any, ...], ...]:
        return ("search", "mail_search", {"words": SUBJECT_WORD}), ("read", "mail_read", {"thread": THREAD_ID})

    def test_a_reply_on_its_card(self) -> None:
        script = Reports(*self.read(), ("draft", "propose_action", {"lines": [MAIL_LINE]}),
                         reports=("I drafted a reply to Priya. It has not been sent: it waits for your OK.",))
        self.go(script, goal=MAIL_GOAL)
        self.stands(script)

    def test_a_reply_that_was_never_made(self) -> None:
        script = Reports(*self.read(), reports=("I drafted a reply to Priya.",) * 2)
        self.go(script, goal=MAIL_GOAL)
        self.falls(script, proof.M_MAIL)

    def test_a_card_is_not_a_send(self) -> None:
        script = Reports(*self.read(), ("draft", "propose_action", {"lines": [MAIL_LINE]}),
                         reports=("The reply has been sent to Priya.",) * 2)
        self.go(script, goal=MAIL_GOAL)
        self.falls(script, proof.M_SENT)

    def test_the_volume(self) -> None:
        goal = "set the volume to 30 and then summarise my week"
        look = ("calendar", "calendar_find", {"from": "2026-11-05", "to": "2026-11-12"})
        script = Reports(("set", "pc_control", {"kind": "volume", "action": "set", "level": 30}), look,
                         reports=("I set the volume to 30. You have dinner on Friday.",))
        self.go(script, goal=goal)
        self.stands(script)
        script = Reports(look, reports=("I set the volume to 30.",) * 2)
        self.go(script, goal=goal)
        self.falls(script, proof.M_PC)

    def test_a_week_with_its_events(self) -> None:
        script = Reports(("calendar", "calendar_find", {"from": "2026-11-05", "to": "2026-11-12"}),
                         reports=("You have one dinner, on Friday.",))
        self.go(script)
        self.stands(script)


class SendTests(RunCase):
    def sent(self, answer: str) -> ar.AgentEnd:
        self.browser = FakeDriveBrowser(pages())
        self.session = drive.DriveSession(self.browser, caps=drive.DriveCaps())

        def script(engine: FakeEngine) -> None:
            engine.wait_message()
            engine.call("open_page", url=FORM_URL)
            engine.call("list_controls")
            engine.call("type_text", ref="e1", text=NAME)
            engine.call("press", ref="e5")
            engine.end_turn("Waiting for the owner.")
            engine.wait_message()
            for _ in range(2):
                if not engine.call("finish", summary="I sent the application.", outcome="done").get("isError"):
                    break
            engine.end_turn("Done.")

        self.go(script, goal=f"apply for me at {FORM_URL} as {NAME}", extra_tools=tools.DRIVE_TOOLS, timing=TIMING,
                web=self.session, firewall=WebFirewall(self.session.book, link_of=self.session.link_address))
        self.assertTrue(self.run_.answer(self.question().id, answer))
        return self.end()

    def test_the_owner_s_send(self) -> None:
        end = self.sent("Send")
        self.assertEqual((end.outcome, end.code), ("done", ar.C_FINISHED), end.summary)

    def test_the_owner_s_don_t(self) -> None:
        end = self.sent("Don't")
        self.assertEqual((end.outcome, end.code), ("partial", ar.C_UNPROVEN))
        self.assertIn(proof.M_SENT, end.summary)


if __name__ == "__main__":
    unittest.main()
