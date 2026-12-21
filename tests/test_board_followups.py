"""The board's FOLLOW-UPS rows (2026-12-21): a row carries its follow-up's opaque ref, a press on it posts "followup" with
the frame and the ref only, and the page takes it from the owner's own click or key alone. The builder and the protocol
here; the real page in one probe run in a process of its own (tests/board_probe.py's "followup_rows" case, started by
tests.test_board_lockdown._run) so QtWebEngine never starts inside the shared unittest process. Every name is invented.
The app's side is in tests/test_followups_app.py (BoardFollowupTests).
"""

from __future__ import annotations

import json
import unittest

from briefing_reader import snapshot_engine
from briefing_reader.board import frames, protocol
from briefing_reader.followups import WAITING, FollowupItem, row_id_of
from tests.test_board_lockdown import _run

REF = "0123456789abcdef"
REPORT: dict = {}
FAILURE: list[str] = []


def setUpModule() -> None:
    if not snapshot_engine.webengine_available():
        return
    case, report, failure = _run("followup_rows")
    if report is None:                          # a machine that is busy: once more
        case, report, failure = _run("followup_rows")
    if report is None:
        FAILURE.append(failure)
    else:
        REPORT.update(report)


class BuilderAndProtocolTests(unittest.TestCase):
    def test_a_row_carries_its_follow_up_s_ref_and_nothing_else_does(self) -> None:
        ref = row_id_of("work", "thread-1")
        items = [FollowupItem(ref, "k", WAITING, "work", thread_id="t", last_gmail_id="g", who="Ana Example", subject="Lab budget"),
                 FollowupItem("not a ref", "k", WAITING, "work", thread_id="t", last_gmail_id="g", who="Ben Example", subject="Room")]
        rows = frames.from_followups(items, frame_id="f1").messages[0]["body"]["rows"]
        self.assertEqual([row.get("ref") for row in rows], [ref, None])
        checked = protocol.check_message(frames.from_followups(items, frame_id="f1").messages[0])
        self.assertEqual(json.loads(checked.text)["body"]["rows"][0]["ref"], ref)

    def test_a_mail_row_s_ref_is_sixteen_lowercase_hex_or_the_frame_is_refused(self) -> None:
        message = frames.from_followups([FollowupItem(REF, "k", WAITING, "work", thread_id="t", last_gmail_id="g", who="Ana")], frame_id="f1").messages[0]
        for ref, reason in (("0123", protocol.R_ID), (REF.upper(), protocol.R_ID), (REF + "0", protocol.R_ID),
                            (REF + "\n", protocol.R_ID), ("", protocol.R_ID), (7, protocol.R_SHAPE)):
            with self.subTest(ref=ref):
                row = dict(message["body"]["rows"][0], ref=ref)
                with self.assertRaises(protocol.Refused) as caught:
                    protocol.check_message(dict(message, body={"rows": [row]}))
                self.assertEqual(caught.exception.reason, reason)

    def test_the_request_names_a_sent_frame_and_a_ref_only(self) -> None:
        good = json.dumps({"id": "f1", "ref": REF})
        self.assertEqual(protocol.check_request("followup", good, {"f1"}), protocol.Request("followup", "f1", ref=REF))
        for payload, reason in (({"id": "f2", "ref": REF}, protocol.R_ID), ({"id": "f1", "ref": "abc"}, protocol.R_ID),
                                ({"id": "f1", "ref": REF.upper()}, protocol.R_ID),
                                ({"id": "f1", "ref": 5}, protocol.R_SHAPE), ({"id": "f1"}, protocol.R_FIELD),
                                ({"ref": REF}, protocol.R_FIELD),
                                ({"id": "f1", "ref": REF, "subject": "x"}, protocol.R_FIELD)):
            with self.subTest(payload=payload):
                with self.assertRaises(protocol.Refused) as caught:
                    protocol.check_request("followup", json.dumps(payload), {"f1"})
                self.assertEqual(caught.exception.reason, reason)


@unittest.skipUnless(snapshot_engine.webengine_available(), "this PySide6 has no QtWebEngine 6.8+")
class FollowupRowsPageTests(unittest.TestCase):
    def report(self) -> dict:
        if FAILURE:
            self.fail(FAILURE[0])
        self.assertTrue(REPORT["ready"])
        return REPORT

    def test_only_a_row_with_a_ref_is_a_button(self) -> None:
        look = self.report()["look"]
        self.assertEqual([(row["frame"], row["role"], row["tab"], row["cursor"]) for row in look[:2]],
                         [("m1", "button", "0", "pointer")] * 2)
        self.assertEqual(look[2], {"frame": "m2", "role": None, "tab": None, "cursor": look[2]["cursor"],
                                   "outline": "none", "attrs": ["class"]})
        self.assertNotEqual(look[2]["cursor"], "pointer")
        self.assertEqual(look[0]["attrs"], ["class", "role", "tabindex"])       # the ref is in no attribute
        self.assertEqual(self.report()["focus_outline"], "solid")

    def test_the_owner_s_click_and_keys_ask_with_the_frame_and_ref_only(self) -> None:
        report = self.report()
        first, second = ["m1", "0123456789abcdef"], ["m1", "fedcba9876543210"]
        self.assertEqual(report["script_click"], [])                           # a page script's click is dropped
        self.assertEqual((report["click"], report["click_second"]), ([first], [second]))
        for name in ("right_click", "enter", "space", "menu_key", "shift_f10"):
            with self.subTest(by=name):
                self.assertEqual(report[name], [first])                        # once each, never twice
        self.assertEqual((report["plain_click"], report["letter"], report["opened_big"]), ([], [], []))

    def test_the_keyboard_stays_on_its_row_across_a_redraw(self) -> None:
        report = self.report()
        self.assertEqual(report["kept"], ["Ben", "Ben", "Ben"])                # the same row, wherever it is now
        self.assertEqual((report["next"], report["before"]), ("Cleo", "Cleo"))
        self.assertEqual(report["none_left"], "ARTICLE")                       # no row left: the frame, never the body

    def test_the_page_refuses_hostile_refs(self) -> None:
        report = self.report()
        self.assertEqual(report["page_refused"], {"short": False, "upper": False, "number": False, "empty": False,
                                                  "ok": True})
        self.assertEqual(report["blocked"], {})
        self.assertEqual(report["messages_refused"], {})


if __name__ == "__main__":
    unittest.main()
