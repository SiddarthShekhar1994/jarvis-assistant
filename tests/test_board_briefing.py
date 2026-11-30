"""The board's "briefing" frame kind and "briefing" request (PLAN-briefing part 3): the protocol's checks both ways, the
builders (board.frames.from_briefing / from_briefing_list), the bridge, and the page's own lists matching Python's.
Offscreen; nothing here starts the web engine. Every name is made up."""

from __future__ import annotations

import json
import re
import unittest
from collections import Counter
from pathlib import Path
from typing import Any

from briefing_reader.board import frames as board_frames
from briefing_reader.board import protocol, view

ASSETS = Path(__file__).resolve().parent.parent / "briefing_reader" / "board" / "assets"


def body(**changes: Any) -> dict[str, Any]:
    row = {"chip": "CAREER", "due": "DUE TUE", "title": "Set up your Northwind account", "text": "You start Tuesday.",
           "lines": [], "acts": ["open", "done", "not_important"], "waits": False, "token": "0a1b2c3d",
           "host": "www.example.com"}
    data = {"style": "items", "rows": [row], "foot": []}
    data.update(changes)
    return data


def frame(data: Any, frame_id: str = "f1") -> dict[str, Any]:
    return {"type": "frame", "id": frame_id, "kind": "briefing", "title": "Top 1 · act on them here", "body": data}


class FrameKindTests(unittest.TestCase):
    def refused(self, data: Any) -> str:
        with self.assertRaises(protocol.Refused) as caught:
            protocol.check_message(frame(data))
        return caught.exception.reason

    def test_a_good_body_passes_rebuilt(self) -> None:
        checked = protocol.check_message(frame(body()))
        self.assertEqual(json.loads(checked.text)["body"], body())
        sparse = {"style": "questions", "rows": [{"title": "Contoso Hackathon shows an old date. Still on?"}]}
        rebuilt = json.loads(protocol.check_message(frame(sparse)).text)["body"]
        self.assertEqual(rebuilt["rows"][0], {"chip": "", "due": "", "title": sparse["rows"][0]["title"], "text": "",
                                              "lines": [], "acts": [], "waits": False, "token": "", "host": ""})
        self.assertEqual(rebuilt["foot"], [])

    def test_hostile_bodies_are_refused(self) -> None:
        row = body()["rows"][0]
        self.assertEqual(self.refused(body(style="send")), protocol.R_FIELD)
        self.assertEqual(self.refused(body(rows=[])), protocol.R_SHAPE)
        self.assertEqual(self.refused(body(rows=[row] * 9)), protocol.R_TOO_LONG)
        self.assertEqual(self.refused(body(rows=[{**row, "acts": ["approve"]}])), protocol.R_FIELD)
        self.assertEqual(self.refused(body(rows=[{**row, "acts": ["done", "done"]}])), protocol.R_SHAPE)
        self.assertEqual(self.refused(body(rows=[{**row, "acts": ["open_all"]}])), protocol.R_FIELD)   # a foot word
        self.assertEqual(self.refused(body(rows=[{**row, "acts": ["send", "edit", "open", "done", "review"]}])),
                         protocol.R_TOO_LONG)
        self.assertEqual(self.refused(body(rows=[{**row, "title": "x" * 91}])), protocol.R_TOO_LONG)
        self.assertEqual(self.refused(body(rows=[{**row, "lines": ["x"] * 5}])), protocol.R_TOO_LONG)
        self.assertEqual(self.refused(body(rows=[{**row, "waits": "yes"}])), protocol.R_SHAPE)
        self.assertEqual(self.refused(body(rows=[{**row, "link": "https://www.example.com"}])), protocol.R_FIELD)
        self.assertEqual(self.refused(body(rows=[{**row, "token": "0A1B2C3D"}])), protocol.R_FIELD)
        self.assertEqual(self.refused(body(rows=[{**row, "token": "0a1b2c3"}])), protocol.R_FIELD)
        self.assertEqual(self.refused(body(rows=[{**row, "token": 12345678}])), protocol.R_SHAPE)
        self.assertEqual(self.refused(body(rows=[{**row, "host": "x" * 121}])), protocol.R_TOO_LONG)
        self.assertEqual(self.refused(body(foot=["done"])), protocol.R_FIELD)
        self.assertEqual(self.refused(body(html="<b>x</b>")), protocol.R_FIELD)


class RequestTests(unittest.TestCase):
    known = frozenset({"f1", "f2"})

    def refused(self, payload: str) -> str:
        with self.assertRaises(protocol.Refused) as caught:
            protocol.check_request("briefing", payload, self.known)
        return caught.exception.reason

    def test_a_button_is_its_frame_its_row_its_token_and_a_fixed_word(self) -> None:
        self.assertEqual(protocol.check_request("briefing", '{"id":"f1","row":2,"token":"0a1b2c3d","act":"done"}',
                                                self.known),
                         protocol.Request("briefing", "f1", row=2, act="done", token="0a1b2c3d"))
        for act in protocol.BRIEFING_ACTS:
            self.assertEqual(protocol.check_request("briefing", json.dumps({"id": "f2", "row": 0, "token": "ffffffff",
                                                                            "act": act}), self.known).act, act)

    def test_anything_else_is_refused(self) -> None:
        t = '"token":"0a1b2c3d"'
        self.assertEqual(self.refused('{"id":"f9","row":0,%s,"act":"done"}' % t), protocol.R_ID)
        self.assertEqual(self.refused('{"id":"f1","row":8,%s,"act":"done"}' % t), protocol.R_SHAPE)
        self.assertEqual(self.refused('{"id":"f1","row":-1,%s,"act":"done"}' % t), protocol.R_SHAPE)
        self.assertEqual(self.refused('{"id":"f1","row":true,%s,"act":"done"}' % t), protocol.R_SHAPE)
        self.assertEqual(self.refused('{"id":"f1","row":0,%s,"act":"approve"}' % t), protocol.R_FIELD)
        self.assertEqual(self.refused('{"id":"f1","row":0,%s,"act":"done","text":"Send it"}' % t), protocol.R_FIELD)
        self.assertEqual(self.refused('{"id":"f1","row":0,%s}' % t), protocol.R_FIELD)
        self.assertEqual(self.refused('{"id":"f1","row":0,"act":"done"}'), protocol.R_FIELD)        # no token
        self.assertEqual(self.refused('{"id":"f1","row":0,"token":"","act":"done"}'), protocol.R_FIELD)
        self.assertEqual(self.refused('{"id":"f1","row":0,"token":"0a1b2c3d0","act":"done"}'), protocol.R_FIELD)
        self.assertEqual(self.refused('{"id":"f1","row":0,"token":"zzzzzzzz","act":"done"}'), protocol.R_FIELD)
        self.assertEqual(self.refused('{"id":"f1","row":0,"token":7,"act":"done"}'), protocol.R_SHAPE)

    def test_the_bridge_delivers_it_and_drops_the_rest(self) -> None:
        delivered: list[protocol.Request] = []
        counts: Counter[str] = Counter()
        bridge = view.BoardBridge(known=lambda: self.known, deliver=delivered.append, counts=counts)
        try:
            bridge.post("briefing", '{"id":"f1","row":1,"token":"0a1b2c3d","act":"not_important"}')
            bridge.post("briefing", '{"id":"f1","row":1,"token":"0a1b2c3d","act":"send_now"}')
        finally:
            bridge.release()
            bridge.deleteLater()
        self.assertEqual(delivered, [protocol.Request("briefing", "f1", row=1, act="not_important", token="0a1b2c3d")])
        self.assertEqual(counts["accepted:briefing"], 1)
        self.assertEqual(counts["dropped:briefing"], 1)


class BuilderTests(unittest.TestCase):
    def test_from_briefing_cleans_cuts_and_keeps_only_known_buttons(self) -> None:
        rows = [board_frames.BriefingRow(title="Review Riley's essay draft" + " x" * 80, chip="SCHOOL", due="DUE TODAY",
                                         text="Due today.", acts=("done", "approve", "done", "not_important"),
                                         token="0a1b2c3d", host="docs.example.com"),
                board_frames.BriefingRow(title="Monday is packed", lines=("11:00 Coaching with Sam",) * 6,
                                         acts=("plan_tomorrow", "done"), token="NOT-HEX!")]
        built = board_frames.from_briefing("items", rows, frame_id="f3", title="Top 2 · act on them here",
                                           meta="Most important first", foot=("open_all", "done"))
        message = built.frame
        checked = protocol.check_message(message)
        data = json.loads(checked.text)["body"]
        self.assertEqual(data["rows"][0]["acts"], ["done", "not_important"])
        self.assertEqual((data["rows"][0]["token"], data["rows"][0]["host"]), ("0a1b2c3d", "docs.example.com"))
        self.assertEqual(data["rows"][1]["token"], "")                    # a bad token is never sent
        self.assertLessEqual(len(data["rows"][0]["title"]), protocol.BRIEFING_TITLE_CAP)
        self.assertTrue(data["rows"][0]["title"].endswith("…"))
        self.assertEqual(len(data["rows"][1]["lines"]), protocol.BRIEFING_LINES_CAP)
        self.assertEqual(data["foot"], ["open_all"])
        self.assertEqual(board_frames.from_briefing("questions", [], frame_id="f4", title="x").messages, ())
        with self.assertRaises(ValueError):
            board_frames.from_briefing("send", rows, frame_id="f5", title="x")

    def test_from_briefing_list_is_a_text_frame(self) -> None:
        built = board_frames.from_briefing_list([("TUE", "Essay final", "11 PM"), ("WED", "", "")], frame_id="f6",
                                                title="Next 7 days", note="Full list in the Day view.")
        data = json.loads(protocol.check_message(built.frame).text)
        self.assertEqual(data["kind"], "text")
        self.assertEqual(data["body"], {"text": "Full list in the Day view.",
                                        "rows": [{"lead": "TUE", "text": "Essay final", "meta": "11 PM"}]})
        self.assertEqual(board_frames.from_briefing_list([], frame_id="f7", title="x").messages, ())

    def test_a_long_list_row_is_cut_not_refused(self) -> None:
        long = "Essay final for the seminar on small teams and plain tools, with the reading list " * 3
        built = board_frames.from_briefing_list([("TUE", long, "11 PM")], frame_id="f8", title="Next 7 days")
        data = json.loads(protocol.check_message(built.frame).text)         # refused before: over TITLE_CAP
        self.assertLessEqual(len(data["body"]["rows"][0]["text"]), protocol.TITLE_CAP)
        self.assertTrue(data["body"]["rows"][0]["text"].endswith("…"))

    def test_a_newsletter_summary_fits_a_briefing_row(self) -> None:
        line = "Small teams ship faster with plain tools; three case studies and a short checklist to try this week."
        built = board_frames.from_briefing("opportunities", [board_frames.BriefingRow(title="Tech Weekly", text=line)],
                                           frame_id="f9", title="Newsletters in one line")
        data = json.loads(protocol.check_message(built.frame).text)
        self.assertEqual(data["body"]["rows"][0]["text"], line)
        self.assertEqual(data["body"]["rows"][0]["acts"], [])


class PageTests(unittest.TestCase):
    js = (ASSETS / "board.js").read_text(encoding="utf-8")

    def words(self, name: str) -> list[str]:
        found = re.search(rf"var {name} = \[([^\]]*)\]", self.js).group(1)
        return re.findall(r"'(\w+)'", found)

    def test_the_page_s_lists_and_caps_are_python_s(self) -> None:
        self.assertEqual(self.words("BRIEFING_STYLES"), list(protocol.BRIEFING_STYLES))
        self.assertEqual(self.words("BRIEFING_ROW_ACTS"), list(protocol.BRIEFING_ROW_ACTS))
        self.assertEqual(self.words("BRIEFING_FOOT_ACTS"), list(protocol.BRIEFING_FOOT_ACTS))
        caps = dict(re.findall(r"(\w+): (\d+)", re.search(r"var BRIEFING = \{([^}]*)\}", self.js).group(1)))
        self.assertEqual({key: int(value) for key, value in caps.items()},
                         {"title": protocol.BRIEFING_TITLE_CAP, "text": protocol.BRIEFING_TEXT_CAP,
                          "line": protocol.BRIEFING_LINE_CAP, "lines": protocol.BRIEFING_LINES_CAP,
                          "acts": protocol.BRIEFING_ROW_ACTS_CAP, "foot": 2, "host": protocol.BRIEFING_HOST_CAP})
        token = re.search(r"var BRIEFING_TOKEN = /\^\[0-9a-f\]\{(\d+)\}\$/;", self.js)
        self.assertEqual(int(token.group(1)), protocol.BRIEFING_TOKEN_LEN)
        labels = re.search(r"var BRIEFING_WORDS = \{([^}]*)\}", self.js).group(1)
        self.assertEqual(set(re.findall(r"(\w+):", labels)), set(protocol.BRIEFING_ACTS))   # each word's label

    def test_a_press_asks_the_app_with_the_frame_row_token_and_word_only(self) -> None:
        self.assertIn("post('briefing', {id: id, row: row, token: token, act: act})", self.js)
        self.assertIn("briefingButton(id, index, row.token, act)", self.js)
        self.assertIn("briefingButton(id, 0, data.rows[0].token, act)", self.js)   # Open all: row 0's token
        renderer = self.js[self.js.index("KINDS.briefing = function"):self.js.index("function briefingButton")]
        self.assertNotIn("post(", renderer)                            # only through briefingButton
        self.assertNotIn("innerHTML", renderer)


if __name__ == "__main__":
    unittest.main()
