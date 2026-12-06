"""The "waits for your OK" frame's own "Send these N" in the real canvas page (the loose ends of the less-friction and chief
builds): board.js and board.css drawing the button only when the app sends its number, inside the frame beside Open
Approvals, a script's click dropped, the owner's real click (or Enter) posting "send_these" with the frame's id and nothing
else, hostile numbers refused. One probe, run in a process of its own (tests/board_probe.py's "send_these" case, started by
tests.test_board_lockdown._run) so QtWebEngine never starts inside the shared unittest process. Every name is invented. The
protocol, the builder and the app's side are in tests/test_canvas.py (SendTheseProtocolTests, BoardSendTheseTests).
"""

from __future__ import annotations

import unittest
from pathlib import Path

from briefing_reader import snapshot_engine
from tests.test_board_lockdown import _run

ASSETS = Path(__file__).resolve().parent.parent / "briefing_reader" / "board" / "assets"
REPORT: dict = {}
FAILURE: list[str] = []


def setUpModule() -> None:
    if not snapshot_engine.webengine_available():
        return
    case, report, failure = _run("send_these")
    if report is None:                          # a machine that is busy: once more
        case, report, failure = _run("send_these")
    if report is None:
        FAILURE.append(failure)
    else:
        REPORT.update(report)


@unittest.skipUnless(snapshot_engine.webengine_available(), "this PySide6 has no QtWebEngine 6.8+")
class SendThesePageTests(unittest.TestCase):
    def report(self) -> dict:
        if FAILURE:
            self.fail(FAILURE[0])
        self.assertTrue(REPORT["ready"])
        return REPORT

    def test_the_button_is_in_the_frame_that_offers_it_and_only_there(self) -> None:
        look = self.report()["look"]
        send = look["r1"]["send"]
        self.assertEqual((send["text"], send["tag"], send["type"], send["name"]),
                         ("Send these 3", "BUTTON", "button", "Send these 3"))     # a verb and an object, a real button
        self.assertTrue(send["shown"] and send["inside"] and send["beside"])
        self.assertEqual(look["r1"]["buttons"], ["Send these 3", "Open Approvals"])
        self.assertIsNone(look["r2"]["send"])                                       # a frame without the number: no button
        self.assertEqual(look["r2"]["buttons"], ["Open Approvals"])
        self.assertEqual(send["border"], look["r1"]["go"]["border"])                # amber like its neighbour: no new look
        self.assertEqual(send["cls"], ["f-act", "need", "rs-send"])

    def test_only_the_owners_real_click_or_key_asks_and_it_names_the_frame_only(self) -> None:
        report = self.report()
        self.assertEqual(report["script_click"], [])                                # a page script's click is dropped
        self.assertEqual(report["real_click"], ["r1"])
        self.assertEqual(report["go_after"], report["go_before"] + ["approvals"])   # Open Approvals keeps its own word
        self.assertEqual(report["asked_after_go"], ["r1"])
        self.assertEqual(report["enter"], ["r1", "r1"])                             # Enter on the focused button

    def test_a_new_number_follows_and_no_number_takes_the_button_away(self) -> None:
        report = self.report()
        self.assertEqual(report["two"], "Send these 2")
        self.assertIsNone(report["none_again"]["send"])
        self.assertEqual(report["none_again"]["buttons"], ["Open Approvals"])

    def test_the_page_refuses_hostile_numbers_and_nothing_loads(self) -> None:
        report = self.report()
        self.assertEqual(report["page_refused"], {"one": False, "over": False, "text": False, "flag": False, "half": False,
                                                  "extra": False, "ok": True})
        self.assertEqual(report["blocked"], {})
        self.assertEqual(report["messages_refused"], {})
        refused = sum(1 for taken in report["page_refused"].values() if not taken)
        self.assertEqual(report["console"], {"console:warning": refused})            # one warning per refusal, no error


class StaticTests(unittest.TestCase):
    def test_the_page_names_the_request_in_one_place_and_ignores_a_script(self) -> None:
        js = (ASSETS / "board.js").read_text(encoding="utf-8")
        self.assertEqual(js.count("post('send_these'"), 1)
        at = js.index("post('send_these'")
        self.assertIn("event.isTrusted === false", js[at - 200:at])                  # a page script never presses it


if __name__ == "__main__":
    unittest.main()
