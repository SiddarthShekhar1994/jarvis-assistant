"""The settings card on the canvas (plan "Jarvis changes Windows settings", part 3): the "settings" frame kind and the
"setting" request (board.protocol), the builder (board.frames.from_settings), the controller that holds the card
(settings_ui.SettingsUi: propose -> the card waits -> a click carries it out -> done with Undo / a row that didn't
stick -> Try again -> Undo, and the Undo that asks first), the voice that never approves, the quiet card when Windows
switches animations off again, and the card in Now (canvas_now, the harness's stand-in board).

Offscreen. Every OS call goes through tests.desktop_fakes.FakeSettings over a temporary folder; nothing reaches the real
PC and the real settings are never made. The page itself (board.js, board.css) is checked in tests/test_board_settings.py.
Every name is invented.
"""

from __future__ import annotations

import json
import logging
import tempfile
import unittest
from collections import Counter
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import canvas_now, settings_ui
from briefing_reader.board import frames as board_frames
from briefing_reader.board import protocol, view
from briefing_reader.desktop import guard
from briefing_reader.desktop import settings_guided as sg
from briefing_reader.desktop import settings_pick as sp
from briefing_reader.desktop import settings_recipes as sr
from briefing_reader.desktop import settings_startup, settings_temp
from briefing_reader.desktop import settings_watch as sw
from tests.desktop_fakes import FakeSettings
from tests.test_canvas import CARDS, CanvasApp
from tests.ui_fakes import fonts, settle

_app: QApplication | None = None

HOME = "Home PC.rdp"
RDP_TEXT = "screen mode id:i:2\r\nconnection type:i:7\r\ndisable menu anims:i:1\r\nusername:s:owner\r\n"
START = 1_700_000_000.0


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_settings_ui", "-platform", "offscreen"])
    fonts()


def frame_of(body: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {"type": "frame", "id": "s1", "kind": "settings", "title": "Turn animations back on", "meta": "Waits for your OK",
            "body": body, **changes}


def good_body(**changes: Any) -> dict[str, Any]:
    body = {"state": "waits", "lead": "Remote Desktop switched them off. Two changes, each with Undo.",
            "rows": [{"n": 1, "what": "Animation effects", "from": "Off", "to": "On", "state": "ticked", "why": ""},
                     {"n": 0, "what": "Visual effects preset", "from": "Let Windows choose · already fine", "to": "",
                      "state": "already", "why": ""}],
            "note": "Connecting from another PC? On that one: **LAN**.",
            "acts": [{"key": "go", "words": "Make these changes", "style": "go", "disabled": False},
                     {"key": "not_now", "words": "Not now", "style": "quiet", "disabled": False}]}
    body.update(changes)
    return body


# --------------------------------------------------------------------------
# The frame kind, the request and the builder
# --------------------------------------------------------------------------

class FrameKindTests(unittest.TestCase):
    def refused(self, body: Any) -> str:
        with self.assertRaises(protocol.Refused) as caught:
            protocol.check_message(frame_of(body))
        return caught.exception.reason

    def test_a_good_body_passes_rebuilt_and_every_state_is_known(self) -> None:
        checked = json.loads(protocol.check_message(frame_of(good_body())).text)
        self.assertEqual(checked["body"], good_body())
        for state in protocol.SETTING_STATES:
            protocol.check_message(frame_of(good_body(state=state)))
        self.assertEqual(set(protocol.SETTING_STATES) - {"guided", "opened", "info", "off_limits"},
                         {"waits", "running", "done", "partial", "undone", "undo_waits", "flip"})      # (part 6 adds four)

    def test_hostile_bodies_are_refused(self) -> None:
        row = good_body()["rows"][0]
        act = good_body()["acts"][0]
        self.assertEqual(self.refused(good_body(state="approve")), protocol.R_FIELD)
        self.assertEqual(self.refused({k: v for k, v in good_body().items() if k != "note"}), protocol.R_FIELD)
        self.assertEqual(self.refused(good_body(html="<b>x</b>")), protocol.R_FIELD)
        self.assertEqual(self.refused(good_body(rows=[row] * 9)), protocol.R_TOO_LONG)
        self.assertEqual(self.refused(good_body(rows=[dict(row, state="evil")])), protocol.R_FIELD)
        self.assertEqual(self.refused(good_body(rows=[dict(row, what="x" * 61)])), protocol.R_TOO_LONG)
        self.assertEqual(self.refused(good_body(rows=[dict(row, what="")])), protocol.R_SHAPE)
        self.assertEqual(self.refused(good_body(rows=[dict(row, n=100)])), protocol.R_SHAPE)
        self.assertEqual(self.refused(good_body(rows=[dict(row, n=True)])), protocol.R_SHAPE)
        self.assertEqual(self.refused(good_body(rows=[dict(row, n=2, state="done")])), protocol.R_SHAPE)   # only a box presses
        self.assertEqual(self.refused(good_body(rows=[row, dict(row, what="Other")])), protocol.R_SHAPE)   # the same n twice
        self.assertEqual(self.refused(good_body(rows=[dict(row, onclick="x")])), protocol.R_FIELD)
        self.assertEqual(self.refused(good_body(acts=[act] * 2)), protocol.R_SHAPE)
        self.assertEqual(self.refused(good_body(acts=[dict(act, key="approve")])), protocol.R_FIELD)
        self.assertEqual(self.refused(good_body(acts=[dict(act, style="red")])), protocol.R_FIELD)
        self.assertEqual(self.refused(good_body(acts=[dict(act, words="")])), protocol.R_SHAPE)
        self.assertEqual(self.refused(good_body(acts=[dict(act, disabled="no")])), protocol.R_SHAPE)
        self.assertEqual(self.refused(good_body(acts=[dict(act, key=key) for key in ("go", "undo", "retry", "leave")])),
                         protocol.R_TOO_LONG)
        self.assertEqual(self.refused(good_body(note="x" * 401)), protocol.R_TOO_LONG)

    def test_markup_stays_words(self) -> None:
        hostile = "<img src=x onerror=1> Animation"
        rows = [dict(good_body()["rows"][0], what=hostile, **{"from": "<script>1</script>"})]
        checked = json.loads(protocol.check_message(frame_of(good_body(rows=rows))).text)
        self.assertEqual(checked["body"]["rows"][0]["what"], hostile)          # kept as text: the page sets it as text


class RequestTests(unittest.TestCase):
    known = frozenset({"s1", "f2"})

    def refused(self, payload: str) -> str:
        with self.assertRaises(protocol.Refused) as caught:
            protocol.check_request("setting", payload, self.known)
        return caught.exception.reason

    def test_a_tick_is_the_frame_its_row_and_whether_it_is_ticked(self) -> None:
        self.assertEqual(protocol.check_request("setting", '{"id":"s1","key":"tick:3","on":true}', self.known),
                         protocol.Request("setting", "s1", key="tick:3", on=True))
        self.assertEqual(protocol.check_request("setting", '{"id":"f2","key":"tick:12","on":false}', self.known).key,
                         "tick:12")

    def test_a_button_is_one_of_its_words(self) -> None:
        for word in protocol.SETTING_ACTS:
            self.assertEqual(protocol.check_request("setting", json.dumps({"id": "s1", "key": word}), self.known),
                             protocol.Request("setting", "s1", key=word))

    def test_anything_else_is_refused(self) -> None:
        self.assertEqual(self.refused('{"id":"zz","key":"go"}'), protocol.R_ID)
        self.assertEqual(self.refused('{"id":"s1","key":"approve"}'), protocol.R_FIELD)
        self.assertEqual(self.refused('{"id":"s1","key":"go","on":true}'), protocol.R_FIELD)       # a button has no "on"
        self.assertEqual(self.refused('{"id":"s1","key":"tick:1"}'), protocol.R_FIELD)             # a tick needs it
        self.assertEqual(self.refused('{"id":"s1","key":"tick:0","on":true}'), protocol.R_FIELD)
        self.assertEqual(self.refused('{"id":"s1","key":"tick:100","on":true}'), protocol.R_FIELD)
        self.assertEqual(self.refused('{"id":"s1","key":"tick:01","on":true}'), protocol.R_FIELD)
        self.assertEqual(self.refused('{"id":"s1","key":"tick:1","on":1}'), protocol.R_SHAPE)
        self.assertEqual(self.refused('{"id":"s1","key":7}'), protocol.R_SHAPE)
        self.assertEqual(self.refused('{"id":"s1"}'), protocol.R_FIELD)
        self.assertEqual(self.refused('{"id":"s1","key":"go","value":"on"}'), protocol.R_FIELD)

    def test_the_bridge_delivers_it_and_drops_the_rest(self) -> None:
        delivered: list[protocol.Request] = []
        counts: Counter[str] = Counter()
        bridge = view.BoardBridge(known=lambda: self.known, deliver=delivered.append, counts=counts)
        try:
            bridge.post("setting", '{"id":"s1","key":"go"}')
            bridge.post("setting", '{"id":"s1","key":"tick:2","on":false}')
            bridge.post("setting", '{"id":"s1","key":"do_it"}')
        finally:
            bridge.release()
            bridge.deleteLater()
        self.assertEqual(delivered, [protocol.Request("setting", "s1", key="go"),
                                     protocol.Request("setting", "s1", key="tick:2", on=False)])
        self.assertEqual(counts["accepted:setting"], 2)
        self.assertEqual(counts["dropped:setting"], 1)


class BuilderTests(unittest.TestCase):
    def test_a_card_is_a_frame_that_passes_the_checker(self) -> None:
        card = {"state": "waits", "title": "Turn animations back on", "meta": "Waits for your OK", "lead": "Lead.",
                "rows": good_body()["rows"], "note": "A **note**.", "acts": good_body()["acts"]}
        built = board_frames.from_settings(card, frame_id="s1")
        message = built.frame
        self.assertEqual((message["kind"], message["title"], message["meta"]), ("settings", "Turn animations back on",
                                                                                 "Waits for your OK"))
        self.assertEqual(json.loads(protocol.check_message(message).text)["body"]["rows"], good_body()["rows"])

    def test_what_is_not_a_card_is_nothing_and_bad_pieces_are_left_out(self) -> None:
        self.assertEqual(board_frames.from_settings(None, frame_id="s1").messages, ())
        self.assertEqual(board_frames.from_settings({"state": "evil"}, frame_id="s1").messages, ())
        with self.assertRaises(ValueError):
            board_frames.from_settings({"state": "waits"}, frame_id="a b")
        row = good_body()["rows"][0]
        card = {"state": "done", "title": "T" * 90, "meta": "M" * 60, "lead": "", "note": "",
                "rows": [dict(row, what="W" * 90), dict(row, what="Dup", n=1), dict(row, what="", n=2),
                         dict(row, what="Sick", state="evil"), dict(row, what="Done", state="done", n=3), "x"],
                "acts": [dict(good_body()["acts"][0], key="approve"), dict(good_body()["acts"][0]),
                         dict(good_body()["acts"][0], words="Again")]}
        message = board_frames.from_settings(card, frame_id="s1").frame
        protocol.check_message(message)
        body = message["body"]
        self.assertEqual([item["what"][-1] for item in body["rows"]], ["…", "p", "e"])      # cut; "Dup", "Done"
        self.assertEqual([item["n"] for item in body["rows"]], [1, 0, 0])      # a number only on a box; each once
        self.assertEqual([item["key"] for item in body["acts"]], ["go"])       # not "approve", and each key once
        self.assertLessEqual(len(message["title"]), protocol.TITLE_CAP)

    def test_every_outside_word_is_cleaned(self) -> None:
        row = dict(good_body()["rows"][0], what="Animation‮effects")
        message = board_frames.from_settings({"state": "waits", "title": "T", "meta": "", "lead": "", "note": "",
                                              "rows": [row], "acts": []}, frame_id="s1").frame
        self.assertIn("<U+202E>", message["body"]["rows"][0]["what"])

    def test_the_group_puts_it_first(self) -> None:
        self.assertEqual(canvas_now.SOURCES[0], "settings")


# --------------------------------------------------------------------------
# The controller
# --------------------------------------------------------------------------

class StubHost:
    """What SettingsUi asks of the app: the conversation, Jarvis's voice, Activity and his address."""

    def __init__(self) -> None:
        self.said: list[str] = []
        self.shown: list[str] = []
        self.you: list[str] = []
        self.activity: list[tuple[str, str, str]] = []

    def _address(self) -> str:
        return "sir"

    def _you(self, text: str, **_options: Any) -> None:
        self.you.append(text)

    def _jarvis(self, text: str, **_options: Any) -> None:
        self.shown.append(text)

    def _say(self, kind: str, text: str, **_options: Any) -> bool:
        self.said.append(text)
        return True

    def _activity(self, tag: str, message: str, sub: str = "") -> None:
        self.activity.append((tag, message, sub))


class CardCase(unittest.TestCase):
    """A SettingsUi over a FakeSettings (one Remote Desktop file, the preset already fine) in a temporary folder, run on
    the GUI thread."""

    visual_fx = 0
    rdp = True

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.fake = FakeSettings(self.base, visual_fx=self.visual_fx)
        self.rdp_path = self.fake.add_rdp(HOME, b"\xff\xfe" + RDP_TEXT.encode("utf-16-le")) if self.rdp else ""
        self.host = StubHost()
        self.now = START
        self.watch = sw.AnimationWatch(self.base / "flips.json", clock=lambda: self.now)
        self.ui = settings_ui.SettingsUi(self.host, backend_factory=lambda: self.fake,
                                         journal_folder=lambda: self.base / "journal", clock=lambda: self.now,
                                         watch=self.watch, inline=True)
        self.addCleanup(self.ui.shutdown)
        self.changes: list[bool] = []
        self.ui.changed.connect(self.changes.append)

    def ask(self) -> dict[str, Any]:
        self.ui.on_route("animations", "on", "turn animations back on")
        card = self.ui.view()
        assert card is not None
        return card

    def rows(self) -> list[tuple[int, str]]:
        return [(row["n"], row["state"]) for row in (self.ui.view() or {})["rows"]]

    def acts(self) -> list[str]:
        return [act["key"] for act in (self.ui.view() or {})["acts"]]

    def sets(self) -> list[str]:
        return [method for method in self.fake.methods() if method.startswith("set_") or method == "write_file"]

    def valid(self) -> None:
        """The card as a frame passes the checker, as the board gets it."""
        built = board_frames.from_settings(self.ui.view(), frame_id="s1")
        protocol.check_message(built.frame)


class RouteTests(CardCase):
    def test_the_request_shows_the_card_and_changes_nothing(self) -> None:
        card = self.ask()
        self.assertEqual((card["state"], card["title"], card["meta"]), ("waits", "Turn animations back on",
                                                                        "Waits for your OK"))
        self.assertEqual(card["lead"], "Remote Desktop switched them off. Three changes, each with Undo.")
        self.assertEqual(self.rows(), [(1, "ticked"), (2, "ticked"), (0, "already"), (4, "ticked")])
        self.assertEqual([(row["what"], row["from"], row["to"]) for row in card["rows"]],
                         [("Animation effects", "Off", "On"),
                          ("Animate windows when minimizing and maximizing", "Off", "On"),
                          ("Visual effects preset", "Let Windows choose · already fine", ""),
                          ("Remote Desktop (Home PC.rdp)", "Auto-detect, menu animation off", "LAN, menu animation on")])
        self.assertIn("**LAN**", card["note"])
        self.assertEqual([(act["key"], act["words"], act["style"], act["disabled"]) for act in card["acts"]],
                         [("go", "Make these changes", "go", False), ("not_now", "Not now", "quiet", False)])
        self.assertEqual(self.sets(), [])                               # nothing was changed
        self.assertEqual(self.host.you, ["turn animations back on"])
        self.assertEqual(self.host.said, ["Remote Desktop keeps switching them off, sir. Three changes, on the card."])
        self.assertEqual(self.host.shown, self.host.said)
        self.assertEqual(self.changes, [True])                          # a new card: Now brings itself up
        self.valid()

    def test_an_empty_remote_desktop_file_reads_sensibly(self) -> None:
        Path(self.rdp_path).write_bytes(b"")
        card = self.ask()
        row = card["rows"][-1]
        self.assertEqual((row["from"], row["to"]), ("Not set", "LAN, menu animation on"))
        self.valid()

    def test_when_everything_is_already_on_there_is_no_card(self) -> None:
        self.fake.client = self.fake.minmax = True
        Path(self.rdp_path).write_bytes(b"\xff\xfe" + "connection type:i:6\r\ndisable menu anims:i:0\r\n".encode("utf-16-le"))
        self.ui.on_route("animations", "on", "turn animations back on")
        self.assertIsNone(self.ui.view())
        self.assertEqual(self.host.said, ["They're already on, sir."])
        self.assertEqual(self.changes, [])

    def test_when_the_settings_cannot_be_reached_it_says_so(self) -> None:
        ui = settings_ui.SettingsUi(self.host, journal_folder=lambda: self.base / "journal2", clock=lambda: self.now,
                                    inline=True)                       # the real seam: refused while the tests run
        self.addCleanup(ui.shutdown)
        ui.on_route("animations", "on", "turn animations back on")
        self.assertIsNone(ui.view())
        self.assertEqual(self.host.said, ["I can't reach the settings on this PC, sir."])
        self.assertEqual(self.sets(), [])

    def test_a_recipe_that_is_not_one_is_refused(self) -> None:
        self.ui.on_route("format_disk", "now", "x")
        self.assertIsNone(self.ui.view())
        self.assertEqual(self.host.said, ["I can't change that one, sir."])
        self.assertEqual(self.fake.calls, [])

    def test_a_running_change_is_not_started_twice(self) -> None:
        seen: list[Any] = []

        def hook(method: str, _argument: Any) -> None:
            if method == "set_client_area_animation" and not seen:
                seen.append(self.ui.on_click("go"))
                self.ui.on_route("animations", "on", "again")

        self.ask()
        self.fake.before_call = hook
        self.assertTrue(self.ui.on_click("go"))
        self.assertEqual(seen, [False])                                 # a press while it runs does nothing
        self.assertEqual(self.host.said[1], "I'm still changing settings, sir.")


class TickTests(CardCase):
    def test_a_tick_toggles_a_row_and_go_follows_the_ticks(self) -> None:
        self.ask()
        self.assertTrue(self.ui.on_click("tick:1", False))
        self.assertEqual(self.rows()[0], (1, "unticked"))
        self.assertEqual(self.acts(), ["go", "not_now"])
        self.assertFalse(self.ui.view()["acts"][0]["disabled"])
        for number in (2, 4):
            self.ui.on_click(f"tick:{number}", False)
        self.assertTrue(self.ui.view()["acts"][0]["disabled"])          # nothing ticked: Make these changes waits
        self.assertTrue(self.ui.on_click("go"))                         # (a forged press) taken, and says what is missing
        self.assertEqual(self.ui.card_state(), "waits")
        self.assertEqual(self.ui.view()["note"], settings_ui.NEED_TICK)
        self.assertEqual(self.sets(), [])
        self.ui.on_click("tick:1", True)
        self.assertEqual(self.rows()[0], (1, "ticked"))
        self.assertTrue(self.ui.on_click("tick:1", True))               # the same again: the same
        self.assertEqual(self.rows()[0], (1, "ticked"))
        self.valid()

    def test_a_row_that_is_not_a_box_cannot_be_ticked(self) -> None:
        self.ask()
        self.assertFalse(self.ui.on_click("tick:3", True))              # the preset row (already fine) is only said
        self.assertFalse(self.ui.on_click("tick:9", True))
        self.assertEqual(self.ui.view()["note"], settings_ui.STALE)


class ChangeTests(CardCase):
    def test_go_checks_each_row_then_is_done_with_undo(self) -> None:
        views: list[tuple[str, str, list[str]]] = []

        def hook(method: str, _argument: Any) -> None:
            if method.startswith("set_") or method == "write_file":
                shown = self.ui.view()
                views.append((shown["state"], shown["meta"], [row["state"] for row in shown["rows"]]))

        self.ask()
        self.fake.before_call = hook
        self.assertTrue(self.ui.on_click("go"))
        self.assertEqual(views[0], ("running", "Changing · 1 of 3", ["checking", "unticked", "already", "unticked"]))
        self.assertEqual(views[1], ("running", "Changing · 2 of 3", ["done", "checking", "already", "unticked"]))
        self.assertEqual(views[2][2], ["done", "done", "already", "checking"])
        card = self.ui.view()
        self.assertEqual((card["state"], card["title"], card["meta"]), ("done", "Animations are back on",
                                                                        "Done · 3 of 3 checked"))
        self.assertEqual([row["state"] for row in card["rows"]], ["done", "done", "already", "done"])
        self.assertEqual(card["note"], "I'll tell you if Windows switches them off again.")
        self.assertEqual([(act["key"], act["words"]) for act in card["acts"]], [("undo", "Undo")])
        self.assertTrue(self.fake.client and self.fake.minmax)
        self.assertEqual(self.fake.broadcasts, 1)
        self.assertEqual(self.host.said[-1], "Animations are back on, sir. All three checked.")
        self.assertEqual(self.host.activity, [("done", "Changed Windows settings", "3 OF 3 · UNDO 7 DAYS")])
        self.valid()

    def test_an_unticked_row_is_left_alone(self) -> None:
        self.ask()
        self.ui.on_click("tick:2", False)
        self.ui.on_click("go")
        card = self.ui.view()
        self.assertEqual((card["state"], card["title"], card["meta"]), ("done", "Changes made", "Done · 2 of 3 checked"))
        self.assertEqual([row["state"] for row in card["rows"]], ["done", "unticked", "already", "done"])
        self.assertEqual(card["rows"][1]["why"], "Left as it is")
        self.assertFalse(self.fake.minmax)

    def test_a_row_that_did_not_stick_says_so_and_try_again_makes_it(self) -> None:
        self.fake.stuck = {"set_minmax_animation"}
        self.ask()
        self.ui.on_click("go")
        card = self.ui.view()
        self.assertEqual((card["state"], card["meta"]), ("partial", "2 of 3 · 1 didn't stick"))
        self.assertEqual([row["state"] for row in card["rows"]], ["done", "failed", "already", "done"])
        self.assertEqual(card["rows"][1]["why"], "Windows didn't keep the change. Try again.")
        self.assertEqual([(act["key"], act["words"]) for act in card["acts"]],
                         [("undo", "Undo"), ("retry", "Try the last one again")])
        self.assertTrue(self.host.said[-1].startswith("Two of three changed, sir. One didn't stick"))
        self.valid()
        self.fake.stuck.clear()
        self.assertTrue(self.ui.on_click("retry"))
        card = self.ui.view()
        self.assertEqual((card["state"], card["meta"]), ("done", "Done · 3 of 3 checked"))
        self.assertTrue(self.fake.minmax)
        self.assertEqual(self.fake.methods().count("set_client_area_animation"), 1)   # the done rows were not made again

    def test_nothing_that_stuck_is_not_called_done(self) -> None:
        self.fake.stuck = {"set_client_area_animation", "set_minmax_animation", "write_file"}
        self.ask()
        self.ui.on_click("go")
        card = self.ui.view()
        self.assertEqual((card["state"], card["title"], card["meta"]), ("partial", "Couldn't change them",
                                                                        "0 of 3 · 3 didn't stick"))
        self.assertEqual([act["key"] for act in card["acts"]], ["retry"])        # nothing to put back
        self.assertEqual(card["acts"][0]["words"], "Try the failed ones again")
        self.assertEqual(self.host.said[-1], "Nothing changed, sir. They didn't stick; it's on the card.")
        self.assertEqual(card["rows"][3]["why"], "Windows didn't keep the change. Try again.")

    def test_not_now_puts_the_card_away_and_changes_nothing(self) -> None:
        self.ask()
        self.assertTrue(self.ui.on_click("not_now"))
        self.assertIsNone(self.ui.view())
        self.assertEqual(self.sets(), [])
        self.assertFalse(self.ui.on_click("go"))                        # a press on a card that is gone

    def test_a_stale_press_is_refused_and_the_frame_says_so(self) -> None:
        self.ask()
        self.ui.on_click("go")
        before = self.fake.methods().count("set_client_area_animation")
        self.assertFalse(self.ui.on_click("go"))                        # Make these changes on a card that is done
        self.assertFalse(self.ui.on_click("tick:1", True))
        self.assertFalse(self.ui.on_click("undo_force"))
        self.assertFalse(self.ui.on_click("turn_on"))
        self.assertFalse(self.ui.on_click(7))                           # (never a non-word)
        self.assertEqual(self.ui.view()["note"], settings_ui.STALE)
        self.assertEqual(self.fake.methods().count("set_client_area_animation"), before)
        self.assertEqual(self.ui.view()["state"], "done")
        self.valid()

    def test_a_new_request_replaces_the_card_with_what_is_set_now(self) -> None:
        self.ask()
        self.ui.on_click("tick:1", False)
        self.fake.client = True                                         # (set meanwhile)
        card = self.ask()
        self.assertEqual([row["state"] for row in card["rows"]], ["already", "ticked", "already", "ticked"])

    def test_a_done_card_goes_when_the_undo_days_pass(self) -> None:
        self.ask()
        self.ui.on_click("go")
        self.now += 6 * 86_400
        self.assertEqual(self.ui.view()["state"], "done")
        self.now += 2 * 86_400
        self.assertIsNone(self.ui.view())


class UndoTests(CardCase):
    def done(self) -> None:
        self.ask()
        self.ui.on_click("go")
        self.assertEqual(self.ui.card_state(), "done")

    def test_undo_puts_every_row_back(self) -> None:
        self.done()
        self.assertTrue(self.ui.on_click("undo"))
        card = self.ui.view()
        self.assertEqual((card["state"], card["title"], card["meta"]), ("undone", "Put back", "3 of 3"))
        self.assertEqual([(row["state"], row["from"], row["to"]) for row in card["rows"]],
                         [("back", "On", "Off"), ("back", "On", "Off"),
                          ("back", "LAN, menu animation on", "Auto-detect, menu animation off")])
        self.assertEqual(card["acts"], [])
        self.assertFalse(self.fake.client or self.fake.minmax)
        self.assertEqual(Path(self.rdp_path).read_bytes(), b"\xff\xfe" + RDP_TEXT.encode("utf-16-le"))
        self.assertEqual(self.host.said[-1], "They're back as they were, sir.")
        self.assertEqual(self.host.activity[-1], ("done", "Put back Windows settings", "3 OF 3"))
        self.valid()

    def test_a_row_windows_already_put_back_says_so(self) -> None:
        self.done()
        self.fake.client = False                                         # Windows switched it off again itself
        self.ui.on_click("undo")
        card = self.ui.view()
        self.assertEqual(card["state"], "undone")
        first = card["rows"][0]
        self.assertEqual((first["state"], first["from"], first["to"]),
                         ("already", "Already off (Windows did it) · nothing to put back", ""))
        self.assertEqual(card["meta"], "3 of 3")
        self.valid()


class ForcedUndoTests(CardCase):
    visual_fx = 2                                                        # "Best performance" becomes "Custom"
    rdp = False

    def test_a_row_windows_moved_since_asks_first_and_is_put_back_only_when_ticked(self) -> None:
        self.ask()
        self.ui.on_click("go")
        self.assertEqual(self.fake.visual_fx, 3)
        self.fake.visual_fx = 1                                          # Windows moved it to "Best appearance"
        self.assertTrue(self.ui.on_click("undo"))
        card = self.ui.view()
        self.assertEqual((card["state"], card["title"], card["meta"]), ("undo_waits", "Undo: one changed since",
                                                                        "Waits for your OK"))
        self.assertEqual([(row["n"], row["state"]) for row in card["rows"]], [(0, "back"), (0, "back"), (3, "unticked")])
        self.assertEqual(card["rows"][2]["from"], "Now Best appearance, put back to Best performance?")
        self.assertEqual(card["rows"][2]["why"], "Unticked: Windows changed it since")
        self.assertEqual([(act["key"], act["words"], act["disabled"]) for act in card["acts"]],
                         [("undo_force", "Put back", True), ("leave", "Leave it", False)])
        self.assertEqual(self.fake.visual_fx, 1)                         # asked first: nothing forced
        self.assertEqual(self.host.said[-1], "One changed since, sir. It's on the card.")
        self.valid()
        self.assertTrue(self.ui.on_click("undo_force") is True and self.ui.card_state() == "undo_waits")   # (nothing ticked)
        self.assertEqual(self.fake.visual_fx, 1)
        self.assertTrue(self.ui.on_click("tick:3", True))
        self.assertEqual(self.ui.view()["rows"][2]["state"], "ticked")
        self.assertFalse(self.ui.view()["acts"][0]["disabled"])
        self.assertTrue(self.ui.on_click("undo_force"))
        card = self.ui.view()
        self.assertEqual((card["state"], card["meta"]), ("undone", "3 of 3"))
        self.assertEqual(self.fake.visual_fx, 2)
        self.valid()

    def test_leave_it_drops_the_card_and_forces_nothing(self) -> None:
        self.ask()
        self.ui.on_click("go")
        self.fake.visual_fx = 1
        self.ui.on_click("undo")
        self.assertTrue(self.ui.on_click("leave"))
        self.assertIsNone(self.ui.view())
        self.assertEqual(self.fake.visual_fx, 1)


class RdpNeverForcedTests(CardCase):
    def test_a_file_saved_again_since_is_left_as_it_is_and_never_offered(self) -> None:
        self.ask()
        self.ui.on_click("go")
        mine = b"\xff\xfe" + "connection type:i:2\r\nusername:s:owner\r\n".encode("utf-16-le")
        Path(self.rdp_path).write_bytes(mine)                            # the owner saved the file again
        self.assertTrue(self.ui.on_click("undo"))
        card = self.ui.view()
        self.assertEqual((card["state"], card["title"]), ("undone", "Put back"))   # no card that waits: nothing to force
        self.assertEqual(card["meta"], "2 of 3 · 1 left")
        last = card["rows"][-1]
        self.assertEqual((last["n"], last["state"], last["from"], last["to"]),
                         (0, "unticked", "Saved again since, left as it is", ""))
        self.assertEqual(card["acts"], [])
        self.assertEqual(Path(self.rdp_path).read_bytes(), mine)
        self.assertFalse(self.ui.on_click("undo_force"))
        self.valid()


# --------------------------------------------------------------------------
# Voice never approves
# --------------------------------------------------------------------------

class VoiceTests(CardCase):
    def test_a_said_yes_is_answered_and_nothing_is_changed(self) -> None:
        self.ask()
        said = len(self.host.said)
        for words in ("yes", "Yes, please", "do it", "Jarvis, make the changes.", "go ahead", "okay", "approve"):
            with self.subTest(words=words):
                self.assertTrue(self.ui.take_spoken(words))
                self.assertEqual(self.host.said[-1], "It's on the card, sir. Click Make these changes.")
        self.assertEqual(len(self.host.said), said + 7)
        self.assertEqual(self.ui.card_state(), "waits")
        self.assertEqual(self.sets(), [])

    def test_other_words_and_no_card_are_not_taken(self) -> None:
        self.assertFalse(self.ui.take_spoken("yes"))                    # no card: an ordinary word
        self.ask()
        for words in ("what's the weather", "turn animations back on", "yes and email Ana", ""):
            with self.subTest(words=words):
                self.assertFalse(self.ui.take_spoken(words))
        self.assertEqual(self.sets(), [])

    def test_the_other_cards_are_answered_with_their_own_button(self) -> None:
        self.ask()
        self.ui.on_click("go")
        self.assertFalse(self.ui.take_spoken("yes"))                    # a done card asks nothing
        self.assertEqual(self.ui.view()["state"], "done")

    def test_the_quiet_card_is_answered_with_its_own_button(self) -> None:
        self.fake.client = True
        self.ui.poll_now()
        self.fake.client = False
        self.ui.poll_now()
        self.assertEqual(self.ui.card_state(), "flip")
        self.assertTrue(self.ui.take_spoken("yes"))
        self.assertEqual(self.host.said[-1], "It's on the card, sir. Click Turn back on.")
        self.assertEqual(self.ui.card_state(), "flip")
        self.assertEqual(self.sets(), [])


# --------------------------------------------------------------------------
# The watch: Windows switched animations off again
# --------------------------------------------------------------------------

class WatchTests(CardCase):
    def flip(self) -> None:
        self.fake.client = True
        self.ui.poll_now()
        self.fake.client = False
        self.ui.poll_now()

    def test_a_flip_shows_the_quiet_card_with_no_voice(self) -> None:
        self.fake.client = True
        self.ui.poll_now()
        self.assertIsNone(self.ui.view())                               # the first look only records it
        self.fake.client = False
        self.ui.poll_now()
        card = self.ui.view()
        self.assertEqual((card["state"], card["title"], card["meta"]), ("flip", "Animations are off again", "Off again once this week"))
        self.assertEqual(card["lead"], "Windows switched them off, likely after a Remote Desktop session. Nothing changes "
                                       "until you say so.")
        self.assertEqual([(act["key"], act["words"], act["style"]) for act in card["acts"]],
                         [("turn_on", "Turn back on", "go"), ("not_now", "Not now", "quiet")])
        self.assertEqual((self.host.said, self.host.shown), ([], []))   # quiet: no voice, no line
        self.assertEqual(self.changes, [True])
        self.assertEqual(self.sets(), [])
        self.valid()

    def test_the_second_time_is_counted(self) -> None:
        self.flip()
        self.assertEqual(self.ui.on_click("not_now"), True)
        self.flip()
        self.assertEqual(self.ui.view()["meta"], "Off again 2 times this week")
        self.assertEqual(self.watch.flips, 2)

    def test_the_count_on_the_card_is_the_last_seven_days(self) -> None:
        self.now = START - 8 * 24 * 3600                                # a flip 8 days ago: not this week's
        self.flip()
        self.assertEqual(self.ui.on_click("not_now"), True)
        self.now = START - 6 * 24 * 3600                                # and one 6 days ago: this week's
        self.flip()
        self.assertEqual(self.ui.on_click("not_now"), True)
        self.now = START
        self.flip()
        self.assertEqual(self.ui.view()["meta"], "Off again 2 times this week")
        self.assertEqual(self.watch.flips, 2)

    def test_turn_back_on_makes_the_full_card_without_a_word(self) -> None:
        self.flip()
        self.assertTrue(self.ui.on_click("turn_on"))
        card = self.ui.view()
        self.assertEqual((card["state"], card["title"]), ("waits", "Turn animations back on"))
        self.assertEqual(self.host.said, [])                            # (the owner pressed a button: no line)
        self.assertEqual(self.sets(), [])                               # and nothing is changed until Make these changes

    def test_a_card_that_waits_is_not_replaced(self) -> None:
        self.ask()
        self.flip()
        self.assertEqual(self.ui.card_state(), "waits")
        self.assertEqual(self.watch.flips, 1)                           # (still counted)

    def test_jarvis_own_change_and_undo_are_never_a_flip(self) -> None:
        self.fake.client = True
        self.ui.poll_now()
        self.fake.client = False
        self.ui.poll_now()                                               # a flip: the quiet card
        self.ui.on_click("turn_on")
        self.ui.on_click("go")
        self.ui.poll_now()
        self.ui.on_click("undo")                                        # Jarvis turns it off itself
        self.ui.poll_now()
        self.assertEqual(self.watch.flips, 1)
        self.assertEqual(self.ui.card_state(), "undone")

    def test_turn_back_on_when_it_is_on_again_drops_the_card(self) -> None:
        self.flip()
        self.fake.client = self.fake.minmax = True
        Path(self.rdp_path).write_bytes(b"\xff\xfe" + "connection type:i:6\r\ndisable menu anims:i:0\r\n".encode("utf-16-le"))
        self.ui.on_click("turn_on")
        self.assertIsNone(self.ui.view())


class LogTests(CardCase):
    def test_the_logs_carry_no_value_name_or_path(self) -> None:
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.ask()
            self.ui.on_click("go")
            self.ui.on_click("undo")
            self.ui.take_spoken("yes")
            self.ask()
            self.ui.take_spoken("yes")
            self.ui.on_click("go")
            self.ui.on_click("go")
        text = "\n".join(record.getMessage() for record in logs.records)
        for forbidden in ("Home PC", ".rdp", str(self.base), "Animation effects", "Best performance", "LAN", "@"):
            self.assertNotIn(forbidden, text)
        self.assertIn("Settings: a card waits", text)


# --------------------------------------------------------------------------
# Part 4: dark / light mode, file name extensions, hidden files, keep the PC awake
# --------------------------------------------------------------------------

def local_clock(epoch: float) -> str:
    """A time as the owner reads it, worked out here on its own: "3:40 PM"."""
    return datetime.fromtimestamp(epoch).strftime("%I:%M %p").lstrip("0")


class Part4Case(CardCase):
    """The same card over the new recipes (no Remote Desktop file here)."""

    rdp = False

    def request(self, recipe: str, value: str, text: str = "") -> dict[str, Any] | None:
        self.ui.on_route(recipe, value, text or f"{recipe} {value}")
        return self.ui.view()

    def end(self, hours: int) -> int:
        return int(START) + hours * 3600

    def sets(self) -> list[str]:
        return [method for method in self.fake.methods()
                if method.startswith("set_") or method in ("write_file", "hold_awake", "release_awake")]


class PickUiTests(Part4Case):
    """A loosely worded ask (ask.routes sends settings_pick.PICK): the picker names a recipe and that card is shown;
    nothing changes until the click."""

    def picked(self, answer: Any) -> list[str]:
        asked: list[str] = []

        def picker(words: str) -> Any:
            asked.append(words)
            if isinstance(answer, BaseException):
                raise answer
            return answer

        self.ui.set_picker(picker)
        self.ui.on_route(sp.PICK, "", "my screen is way too light")
        return asked

    def test_a_picked_recipe_shows_its_card_and_changes_nothing(self) -> None:
        self.assertEqual(self.picked(("theme", "dark")), ["my screen is way too light"])
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["title"]), ("waits", "Dark mode"))
        self.assertEqual(self.host.you, ["my screen is way too light"])
        self.assertEqual(self.sets(), [])                               # only Make these changes changes anything
        self.assertTrue(self.ui.on_click("go"))
        self.assertEqual((self.fake.apps_light, self.fake.system_light), (0, 0))

    def test_a_kind_with_steps_only_shows_the_not_in_library_card(self) -> None:
        self.picked((sg.NOT_IN_LIBRARY, "display"))
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["title"]), ("info", "Display settings"))
        self.assertEqual(self.sets(), [])

    def test_a_guided_pick_shows_the_guided_card(self) -> None:
        self.picked(("night_light", "on"))
        self.assertEqual(self.ui.card_state(), "guided")

    def test_nothing_that_fits_says_so_and_shows_no_card(self) -> None:
        for answer in ((sp.NONE, ""), ("theme", "purple"), ("registry", "x"), (sg.OFF_LIMITS, "network.vpn"),
                       RuntimeError("boom"), None, ("theme",)):
            with self.subTest(answer=answer):
                self.host.said.clear()
                self.picked(answer)
                self.assertIsNone(self.ui.view())
                self.assertEqual(self.host.said, ["That one isn't in my settings library, sir."])
        self.assertEqual(self.sets(), [])

    def test_with_no_picker_it_says_so(self) -> None:
        self.ui.on_route(sp.PICK, "", "my screen is way too light")
        self.assertIsNone(self.ui.view())
        self.assertEqual(self.host.said, ["That one isn't in my settings library, sir."])

    def test_the_logs_never_hold_the_words_or_the_pick(self) -> None:
        with self.assertLogs("briefing_reader", "INFO") as logs:
            self.picked(("theme", "dark"))
        text = " ".join(logs.output)
        self.assertNotIn("too light", text)
        self.assertNotIn("Dark", text)


class DarkModeUiTests(Part4Case):
    def test_the_card_for_dark_mode(self) -> None:
        card = self.request("theme", "dark", "dark mode")
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"]), ("waits", "Dark mode", "Waits for your OK"))
        self.assertEqual(card["lead"], "Two changes, each with Undo.")
        self.assertEqual([(row["n"], row["state"], row["what"], row["from"], row["to"]) for row in card["rows"]],
                         [(1, "ticked", "App mode", "Light", "Dark"), (2, "ticked", "Windows mode", "Light", "Dark")])
        self.assertEqual(card["note"], sr.RECIPES["theme"].risk_words)
        self.assertEqual([(act["key"], act["words"]) for act in card["acts"]], [("go", "Make these changes"),
                                                                              ("not_now", "Not now")])
        self.assertEqual(self.host.you, ["dark mode"])
        self.assertEqual(self.host.said, ["Dark mode is two changes, sir. On the card."])
        self.assertEqual(self.changes, [True])
        self.assertEqual(self.sets(), [])
        self.valid()

    def test_go_makes_it_and_the_card_is_done_with_undo(self) -> None:
        self.request("theme", "dark")
        self.assertTrue(self.ui.on_click("go"))
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"]), ("done", "Dark mode is on", "Done · 2 of 2 checked"))
        self.assertEqual(card["note"], "")
        self.assertEqual([(act["key"], act["words"]) for act in card["acts"]], [("undo", "Undo")])
        self.assertEqual((self.fake.apps_light, self.fake.system_light), (0, 0))
        self.assertEqual(self.fake.broadcast_areas, ["ImmersiveColorSet"])
        self.assertEqual(self.host.said[-1], "Dark mode is on, sir. All two checked.")
        self.assertEqual(self.host.activity, [("done", "Changed Windows settings", "2 OF 2 · UNDO 7 DAYS")])
        self.valid()
        self.assertTrue(self.ui.on_click("undo"))
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"]), ("undone", "Put back", "2 of 2"))
        self.assertEqual([(row["state"], row["from"], row["to"]) for row in card["rows"]],
                         [("back", "Dark", "Light"), ("back", "Dark", "Light")])
        self.assertEqual((self.fake.apps_light, self.fake.system_light), (1, 1))
        self.assertEqual(self.host.said[-1], "They're back as they were, sir.")
        self.valid()

    def test_light_mode(self) -> None:
        self.fake.apps_light = self.fake.system_light = 0
        card = self.request("theme", "light")
        assert card is not None
        self.assertEqual(card["title"], "Light mode")
        self.assertEqual(self.host.said, ["Light mode is two changes, sir. On the card."])
        self.ui.on_click("go")
        self.assertEqual(self.ui.view()["title"], "Light mode is on")                # type: ignore[index]

    def test_one_row_already_is_said_not_ticked(self) -> None:
        self.fake.apps_light = 0
        card = self.request("theme", "dark")
        assert card is not None
        self.assertEqual([(row["n"], row["state"]) for row in card["rows"]], [(0, "already"), (2, "ticked")])
        self.assertEqual(card["rows"][0]["from"], "Dark · already fine")
        self.assertEqual(card["lead"], "One change, each with Undo.")
        self.assertEqual(self.host.said, ["Dark mode is one change, sir. On the card."])

    def test_already_dark_or_light_is_a_line_and_no_card(self) -> None:
        self.fake.apps_light = self.fake.system_light = 0
        self.assertIsNone(self.request("theme", "dark"))
        self.assertEqual(self.host.said, ["It's already dark, sir."])
        self.fake.apps_light = self.fake.system_light = None                          # missing reads as light
        self.assertIsNone(self.request("theme", "light"))
        self.assertEqual(self.host.said[-1], "It's already light, sir.")
        self.assertEqual((self.changes, self.sets()), ([], []))

    def test_a_write_that_does_not_stick_is_said_and_can_be_tried_again(self) -> None:
        self.fake.stuck = {"set_system_theme"}
        self.request("theme", "dark")
        self.ui.on_click("go")
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["meta"]), ("partial", "1 of 2 · 1 didn't stick"))
        self.assertEqual([row["state"] for row in card["rows"]], ["done", "failed"])
        self.assertEqual([(act["key"], act["words"]) for act in card["acts"]],
                         [("undo", "Undo"), ("retry", "Try the last one again")])
        self.assertTrue(self.host.said[-1].startswith("One of two changed, sir. One didn't stick"))
        self.fake.stuck.clear()
        self.assertTrue(self.ui.on_click("retry"))
        self.assertEqual(self.ui.view()["state"], "done")                             # type: ignore[index]
        self.assertEqual((self.fake.apps_light, self.fake.system_light), (0, 0))

    def test_the_quiet_flip_card_is_not_taken_down_by_another_recipe_being_fine(self) -> None:
        self.fake.client = True
        self.ui.poll_now()
        self.fake.client = False
        self.ui.poll_now()
        self.assertEqual(self.ui.card_state(), "flip")
        self.fake.apps_light = self.fake.system_light = 0
        self.request("theme", "dark")
        self.assertEqual(self.ui.card_state(), "flip")
        self.assertEqual(self.host.said[-1], "It's already dark, sir.")


class FileExtensionsUiTests(Part4Case):
    def test_show_file_extensions(self) -> None:
        card = self.request("file_extensions", "show")
        assert card is not None
        self.assertEqual((card["state"], card["title"]), ("waits", "Show file extensions"))
        self.assertEqual([(row["what"], row["from"], row["to"]) for row in card["rows"]],
                         [("File name extensions", "Hidden", "Shown")])
        self.assertEqual(self.host.said, ["Showing file extensions is one change, sir. On the card."])
        self.assertEqual(card["lead"], "One change, each with Undo.")
        self.ui.on_click("go")
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"], card["note"]),
                         ("done", "File name extensions are showing", "Done · 1 of 1 checked",
                          "Open folder windows may need F5."))
        self.assertEqual(self.host.said[-1], "File name extensions are showing, sir. Checked. Open folder windows may need F5.")
        self.assertEqual((self.fake.hide_ext, self.fake.notifies, self.fake.broadcast_areas), (0, 1, ["ShellState"]))
        self.valid()
        self.ui.on_click("undo")
        self.assertEqual((self.ui.card_state(), self.fake.hide_ext), ("undone", 1))

    def test_hide_and_already(self) -> None:
        self.assertIsNone(self.request("file_extensions", "hide"))                     # already hidden (the default)
        self.assertEqual(self.host.said, ["File name extensions are already hidden, sir."])
        self.fake.hide_ext = 0
        self.assertIsNone(self.request("file_extensions", "show"))
        self.assertEqual(self.host.said[-1], "File name extensions are already showing, sir.")
        card = self.request("file_extensions", "hide")
        assert card is not None
        self.assertEqual(card["title"], "Hide file extensions")
        self.assertEqual(self.host.said[-1], "Hiding file extensions is one change, sir. On the card.")


class HiddenFilesUiTests(Part4Case):
    def test_show_hidden_files_and_undo(self) -> None:
        card = self.request("hidden_files", "show", "show hidden files")
        assert card is not None
        self.assertEqual((card["title"], card["lead"]), ("Show hidden files", "One change, each with Undo."))
        self.assertEqual([(row["what"], row["from"], row["to"]) for row in card["rows"]], [("Hidden items", "Hidden", "Shown")])
        self.assertEqual(self.host.said, ["Showing hidden files is one change, sir. On the card."])
        self.ui.on_click("go")
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["title"], card["note"]), ("Hidden files are showing", "Open folder windows may need F5."))
        self.assertEqual(self.host.said[-1], "Hidden files are showing, sir. Checked. Open folder windows may need F5.")
        self.assertEqual(self.fake.hidden, 1)
        self.valid()
        self.ui.on_click("undo")
        self.assertEqual(self.fake.hidden, 2)
        self.assertEqual(self.host.said[-1], "They're back as they were, sir.")

    def test_already_hidden(self) -> None:
        self.assertIsNone(self.request("hidden_files", "hide"))
        self.assertEqual(self.host.said, ["Hidden files are already hidden, sir."])


class KeepAwakeUiTests(Part4Case):
    def go(self, hours: str = "2") -> dict[str, Any]:
        self.request("keep_awake", hours)
        self.assertTrue(self.ui.on_click("go"))
        card = self.ui.view()
        assert card is not None
        return card

    def test_the_card_shows_the_end_time_and_changes_nothing(self) -> None:
        card = self.request("keep_awake", "2", "keep the pc awake")
        assert card is not None
        at = local_clock(self.end(2))
        self.assertEqual((card["state"], card["title"], card["meta"]), ("waits", "Keep the PC awake for 2 hours",
                                                                       "Waits for your OK"))
        self.assertEqual([(row["n"], row["what"], row["from"], row["state"]) for row in card["rows"]],
                         [(1, "Sleep", "Normal", "ticked")])
        self.assertTrue(card["rows"][0]["to"].startswith("Stays awake until " + at))
        self.assertEqual(card["lead"], "Jarvis holds the PC awake itself. No Windows setting changes.")
        self.assertIn("Ends early if Jarvis closes.", card["note"])
        self.assertEqual(self.host.said, [f"I can keep it awake until {at}, sir. It's on the card."])
        self.assertEqual((self.sets(), self.fake.awake), ([], None))
        self.assertFalse(self.ui._awake_timer.isActive())                             # noqa: SLF001
        self.valid()

    def test_go_holds_it_and_the_done_card_says_until_when(self) -> None:
        card = self.go("2")
        at = local_clock(self.end(2))
        self.assertEqual((card["state"], card["title"]), ("done", "The PC will stay awake"))
        self.assertTrue(card["meta"].startswith("Done · Awake until " + at))
        self.assertEqual(card["note"], "Ends early if Jarvis closes.")
        self.assertEqual([(act["key"], act["words"], act["style"]) for act in card["acts"]],
                         [("undo", "Let it sleep", "plain")])
        self.assertEqual(self.fake.awake, self.end(2))
        self.assertEqual(self.sets(), ["hold_awake"])                                 # nothing in Windows is written
        self.assertEqual((self.fake.broadcasts, self.fake.notifies), (0, 0))
        self.assertEqual(self.host.said[-1], f"The PC stays awake until {at}, sir.")
        self.assertEqual(self.host.activity, [("done", "Kept the PC awake", f"UNTIL {at.upper()}")])
        timer = self.ui._awake_timer                                                  # noqa: SLF001
        self.assertTrue(timer.isActive() and timer.isSingleShot())
        self.assertEqual((timer.interval(), self.ui._awake_end), (2 * 3600 * 1000, self.end(2)))   # noqa: SLF001
        self.valid()

    def test_the_end_lets_go_and_the_card_goes_quiet(self) -> None:
        self.go("2")
        self.now += 2 * 3600
        self.ui.awake_due()
        self.assertIsNone(self.fake.awake)
        self.assertIn("release_awake", self.fake.methods())
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"], card["acts"]),
                         ("undone", "The PC can sleep again", "Awake time is over", []))
        self.assertEqual([(row["state"], row["what"], row["to"]) for row in card["rows"]], [("back", "Sleep", "Normal")])
        self.assertEqual(self.host.activity[-1], ("done", "The PC can sleep again", "AWAKE TIME OVER"))
        self.assertFalse(self.ui._awake_timer.isActive())                             # noqa: SLF001
        self.assertEqual(self.ui.counts["awake_end"], 1)
        self.assertEqual(self.changes[-1:], [False])
        self.valid()
        self.assertFalse(self.ui.on_click("undo"))                                     # nothing left to put back
        self.now += 3601                                                              # the quiet card goes after an hour
        self.assertIsNone(self.ui.view())

    def test_a_timer_that_fires_early_waits_the_rest(self) -> None:
        self.go("2")
        self.now += 3600
        self.ui.awake_due()
        self.assertEqual(self.fake.awake, self.end(2))                                # not let go
        self.assertEqual(self.ui.card_state(), "done")
        self.assertTrue(self.ui._awake_timer.isActive())                              # noqa: SLF001
        self.assertEqual(self.ui._awake_timer.interval(), 3600 * 1000)                # noqa: SLF001

    def test_the_30_second_look_lets_go_of_a_hold_the_timer_slept_through(self) -> None:
        self.go("1")
        self.now += 3 * 3600
        self.ui.poll_now()
        self.assertIsNone(self.fake.awake)
        self.assertEqual(self.ui.card_state(), "undone")

    def test_a_longer_hold_that_took_over_keeps_the_card_and_the_timer(self) -> None:
        self.go("1")
        self.fake.awake = self.end(4)
        self.now += 3600
        self.ui.awake_due()
        self.assertEqual(self.fake.awake, self.end(4))
        self.assertEqual(self.ui.card_state(), "done")
        self.assertEqual(self.ui._awake_end, self.end(4))                             # noqa: SLF001
        self.assertTrue(self.ui._awake_timer.isActive())                              # noqa: SLF001

    def test_undo_lets_it_sleep_early_and_stops_the_timer(self) -> None:
        self.go("2")
        self.assertTrue(self.ui.on_click("undo"))
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"]), ("undone", "Put back", "1 of 1"))
        self.assertEqual([(row["state"], row["from"], row["to"]) for row in card["rows"]],
                         [("back", card["rows"][0]["from"], "Normal")])
        self.assertTrue(card["rows"][0]["from"].startswith("Stays awake until "))
        self.assertIsNone(self.fake.awake)
        self.assertFalse(self.ui._awake_timer.isActive())                             # noqa: SLF001
        self.assertEqual(self.ui._awake_end, 0)                                       # noqa: SLF001
        self.assertEqual(self.host.said[-1], "It can sleep again, sir.")
        self.assertEqual(self.host.activity[-1], ("done", "Let the PC sleep again", "1 OF 1"))
        self.valid()
        before = self.fake.methods().count("release_awake")
        self.now += 3 * 3600
        self.ui.awake_due()                                                           # no timer: nothing to do
        self.assertEqual(self.fake.methods().count("release_awake"), before)

    def test_a_hold_that_is_gone_already_says_so_on_undo(self) -> None:
        self.go("2")
        self.fake.awake = None                                                        # (let go some other way)
        self.ui.on_click("undo")
        card = self.ui.view()
        assert card is not None
        self.assertEqual(card["rows"][0]["from"], "Already as it was · nothing to put back")
        self.assertEqual(card["rows"][0]["state"], "already")

    def test_a_longer_hold_in_between_asks_before_undo(self) -> None:
        self.go("2")
        self.fake.awake = self.end(6)
        self.ui.on_click("undo")
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["title"]), ("undo_waits", "Undo: one changed since"))
        self.assertEqual(card["rows"][0]["from"], f"Now Awake until {local_clock(self.end(6))}, put back to Normal?")
        self.assertEqual(self.fake.awake, self.end(6))
        self.ui.on_click("tick:1", True)
        self.ui.on_click("undo_force")
        self.assertIsNone(self.fake.awake)
        self.assertFalse(self.ui._awake_timer.isActive())                             # noqa: SLF001

    def test_a_hold_that_does_not_stick_is_a_failed_card_with_no_timer(self) -> None:
        self.fake.stuck = {"hold_awake"}
        self.request("keep_awake", "2")
        self.ui.on_click("go")
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"]), ("partial", "Couldn't change them",
                                                                       "0 of 1 · 1 didn't stick"))
        self.assertEqual([act["key"] for act in card["acts"]], ["retry"])
        self.assertFalse(self.ui._awake_timer.isActive())                             # noqa: SLF001
        self.assertEqual(self.host.activity[-1][0], "stop")

    def test_off_when_nothing_is_held_and_when_it_is_already_as_long(self) -> None:
        self.assertIsNone(self.request("keep_awake", "off"))
        self.assertEqual(self.host.said, ["Nothing is keeping the PC awake, sir."])
        self.fake.awake = self.end(3)
        self.assertIsNone(self.request("keep_awake", "2"))
        self.assertEqual(self.host.said[-1], "It's already staying awake that long, sir.")
        self.assertEqual((self.sets(), self.changes), ([], []))

    def test_off_lets_go_with_its_own_words(self) -> None:
        self.fake.awake = self.end(3)
        card = self.request("keep_awake", "off")
        assert card is not None
        self.assertEqual((card["title"], card["rows"][0]["to"]), ("Let the PC sleep again", "Normal"))
        self.assertEqual(self.host.said, ["I can let it sleep again, sir. It's on the card."])
        self.ui.on_click("go")
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"], card["note"]),
                         ("done", "The PC can sleep again", "Done · 1 of 1 checked", ""))
        self.assertEqual([(act["key"], act["words"]) for act in card["acts"]], [("undo", "Undo")])
        self.assertIsNone(self.fake.awake)
        self.assertEqual(self.host.said[-1], "The PC can sleep again, sir.")
        self.assertEqual(self.host.activity, [("done", "Let the PC sleep again", "1 OF 1")])
        self.assertFalse(self.ui._awake_timer.isActive())                             # noqa: SLF001
        self.valid()

    def test_a_new_request_replaces_the_hold_end_and_the_timer(self) -> None:
        self.go("1")
        self.assertEqual(self.ui._awake_end, self.end(1))                             # noqa: SLF001
        self.request("keep_awake", "3")
        self.ui.on_click("go")
        self.assertEqual((self.fake.awake, self.ui._awake_end), (self.end(3), self.end(3)))   # noqa: SLF001
        self.assertEqual(self.ui._awake_timer.interval(), 3 * 3600 * 1000)            # noqa: SLF001

    def test_after_a_restart_nothing_is_held_and_no_card_shows(self) -> None:
        self.go("2")
        self.fake.awake = None                                                        # the old process's hold is gone
        again = settings_ui.SettingsUi(StubHost(), backend_factory=lambda: self.fake,
                                       journal_folder=lambda: self.base / "journal", clock=lambda: self.now, inline=True)
        self.addCleanup(again.shutdown)
        self.assertIsNone(again.view())
        self.assertFalse(again._awake_timer.isActive())                               # noqa: SLF001
        again.awake_due()
        self.assertEqual(self.fake.methods().count("release_awake"), 0)

    def test_the_logs_carry_no_time_and_no_words(self) -> None:
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.go("2")
            self.now += 2 * 3600
            self.ui.awake_due()
        text = "\n".join(record.getMessage() for record in logs.records)
        for forbidden in (str(self.end(2)), local_clock(self.end(2)), "Sleep", "Normal", "Awake", "until"):
            self.assertNotIn(forbidden, text)
        self.assertIn("the hold ended", text)

    def test_closing_stops_the_timer(self) -> None:
        self.go("2")
        self.ui.shutdown()
        self.assertFalse(self.ui._awake_timer.isActive())                             # noqa: SLF001
        self.ui.awake_due()                                                           # after closing: nothing happens
        self.assertEqual(self.fake.methods().count("release_awake"), 0)


class EveryRecipeVoiceTests(Part4Case):
    """Voice never approves: a said yes gets "It's on the card" for every recipe, and nothing is changed."""

    ASKS = (("animations", "on"), ("theme", "dark"), ("theme", "light"), ("file_extensions", "show"),
            ("hidden_files", "show"), ("keep_awake", "2"), ("keep_awake", "12"))

    def test_a_said_yes_never_carries_out_any_recipe(self) -> None:
        self.fake.apps_light = self.fake.system_light = 1
        for recipe, value in self.ASKS:
            with self.subTest(recipe=recipe, value=value):
                self.fake.apps_light = 0 if value == "light" else 1
                self.fake.system_light = self.fake.apps_light
                self.assertIsNotNone(self.request(recipe, value))
                said = len(self.host.said)
                for words in ("yes", "Yes, please", "do it", "Jarvis, make the changes.", "go ahead", "approve"):
                    self.assertTrue(self.ui.take_spoken(words))
                    self.assertEqual(self.host.said[-1], "It's on the card, sir. Click Make these changes.")
                self.assertEqual(len(self.host.said), said + 6)
                self.assertEqual(self.ui.card_state(), "waits")
                self.assertEqual(self.sets(), [])
                self.assertIsNone(self.fake.awake)
        self.assertEqual((self.fake.broadcasts, self.fake.notifies), (0, 0))

    def test_other_words_are_not_taken_and_a_done_card_asks_nothing(self) -> None:
        self.request("keep_awake", "2")
        for words in ("what's the weather", "keep the pc awake", "yes and email Ana", ""):
            self.assertFalse(self.ui.take_spoken(words))
        self.ui.on_click("go")
        self.assertFalse(self.ui.take_spoken("yes"))
        self.assertEqual(self.fake.awake, self.end(2))                                # (only the click made it)

    def test_every_recipes_card_and_result_pass_the_frame_checker(self) -> None:
        for recipe, value in self.ASKS:
            with self.subTest(recipe=recipe, value=value):
                self.fake.apps_light = self.fake.system_light = 0 if value == "light" else 1
                self.fake.awake = None
                self.assertIsNotNone(self.request(recipe, value))
                self.valid()
                self.ui.on_click("go")
                self.valid()
                self.ui.on_click("undo")
                self.valid()
                self.ui._drop("test")                                                 # noqa: SLF001


# --------------------------------------------------------------------------
# The worker thread
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# Part 6: guided pages, the "not in the library" answer and what is off limits
# --------------------------------------------------------------------------

def step_row(text: str) -> dict[str, Any]:
    return {"n": 0, "what": text, "from": "", "to": "", "state": "step", "why": ""}


def guided_body(**changes: Any) -> dict[str, Any]:
    body = {"state": "guided", "lead": "Windows doesn't let apps switch the output. I'll open the Sound page; you pick.",
            "rows": [step_row("I open Settings at Sound."), step_row("Under Output, pick your headphones.")],
            "note": "", "acts": [{"key": "open_page", "words": "Open that page", "style": "go", "disabled": False},
                                 {"key": "not_now", "words": "Not now", "style": "quiet", "disabled": False}]}
    body.update(changes)
    return body


class Part6FrameTests(unittest.TestCase):
    def check(self, body: Any) -> Any:
        return protocol.check_message(frame_of(body))

    def refused(self, body: Any) -> str:
        with self.assertRaises(protocol.Refused) as caught:
            protocol.check_message(frame_of(body))
        return caught.exception.reason

    def test_the_new_states_acts_and_rows_are_known(self) -> None:
        self.assertEqual(set(protocol.SETTING_STATES) - {"waits", "running", "done", "partial", "undone", "undo_waits", "flip"},
                         {"guided", "opened", "info", "off_limits"})
        self.assertEqual(set(protocol.SETTING_ACTS) - {"go", "not_now", "undo", "undo_force", "leave", "retry", "turn_on"},
                         {"open_page", "check", "close"})
        self.assertIn("step", protocol.SETTING_ROW_STATES)

    def test_each_new_state_passes_rebuilt(self) -> None:
        close = {"key": "close", "words": "Close", "style": "plain", "disabled": False}
        for state, acts in (("guided", guided_body()["acts"]), ("opened", [close]), ("info", [close]), ("off_limits", [close]),
                            ("off_limits", [])):
            body = guided_body(state=state, acts=acts)
            checked = json.loads(self.check(body).text)
            self.assertEqual(checked["body"], body)

    def test_a_step_is_a_sentence_and_nothing_else_is(self) -> None:
        long_step = "S" * protocol.WORDS_CAP
        self.check(guided_body(rows=[step_row(long_step)]))
        self.assertEqual(self.refused(guided_body(rows=[step_row(long_step + "x")])), protocol.R_TOO_LONG)
        self.assertEqual(self.refused(guided_body(rows=[dict(step_row("x"), n=1)])), protocol.R_SHAPE)       # no box on a step
        self.assertEqual(self.refused(guided_body(rows=[dict(step_row("x"), what="")])), protocol.R_SHAPE)
        row = dict(step_row("x"), state="ticked", what="W" * 61, n=1)                                         # not a step: 60
        self.assertEqual(self.refused(guided_body(rows=[row])), protocol.R_TOO_LONG)
        self.assertEqual(self.refused(guided_body(rows=[dict(step_row("x"), state="steps")])), protocol.R_FIELD)

    def test_a_press_the_page_may_send_on_a_guided_card(self) -> None:
        known = frozenset({"s1"})
        for word in ("open_page", "check", "close", "not_now"):
            self.assertEqual(protocol.check_request("setting", json.dumps({"id": "s1", "key": word}), known),
                             protocol.Request("setting", "s1", key=word))
        for payload in ('{"id":"s1","key":"open_page","on":true}', '{"id":"s1","key":"open_page","page":"privacy"}',
                        '{"id":"s1","key":"open:privacy"}', '{"id":"s1","key":"ms-settings:privacy"}',
                        '{"id":"s1","key":"OPEN_PAGE"}', '{"id":"zz","key":"open_page"}'):
            with self.assertRaises(protocol.Refused):
                protocol.check_request("setting", payload, known)

    def test_the_builder_keeps_a_step_long_and_still_has_no_box_on_it(self) -> None:
        card = {"state": "info", "title": "Display settings", "meta": "Not in the library", "lead": "Lead.", "note": "Note.",
                "rows": [dict(step_row("S" * 150), n=3), step_row("T" * 400)],
                "acts": [{"key": "open_page", "words": "Open that page", "style": "go", "disabled": False}]}
        message = board_frames.from_settings(card, frame_id="s1").frame
        protocol.check_message(message)
        self.assertEqual([(row["n"], len(row["what"])) for row in message["body"]["rows"]], [(0, 150), (0, protocol.WORDS_CAP)])
        self.assertEqual(board_frames.from_settings({"state": "guided", "rows": [dict(step_row("x"), state="evil")]},
                                                    frame_id="s1").frame["body"]["rows"], [])


class GuidedCase(CardCase):
    """The same controller over a FakeSettings, asked the new things (no Remote Desktop file here)."""

    rdp = False

    def setUp(self) -> None:
        super().setUp()
        self.ui.shutdown()
        self.tally_file = self.base / "desktop" / "settings_asks.json"
        self.tally = sg.AskTally(self.tally_file)
        self.ui = settings_ui.SettingsUi(self.host, backend_factory=lambda: self.fake,
                                         journal_folder=lambda: self.base / "journal", clock=lambda: self.now,
                                         watch=self.watch, inline=True, tally=self.tally)
        self.addCleanup(self.ui.shutdown)
        self.changes = []
        self.ui.changed.connect(self.changes.append)

    def request(self, route: str, value: str, words: str = "x") -> dict[str, Any]:
        self.ui.on_route(route, value, words)
        card = self.ui.view()
        assert card is not None
        return card

    def untouched(self) -> None:
        """Nothing was opened and nothing was changed: the seam was not reached at all."""
        self.assertEqual(self.fake.opened, [])
        self.assertEqual(self.fake.calls, [])

    def valid(self) -> None:
        protocol.check_message(board_frames.from_settings(self.ui.view(), frame_id="s1").frame)


class GuidedCardTests(GuidedCase):
    def test_the_card_asks_and_opens_nothing_until_the_click(self) -> None:
        card = self.request(sg.SOUND_OUTPUT, "headphones", "switch to my headphones")
        self.assertEqual((card["state"], card["title"], card["meta"]), ("guided", "Headphones: you pick this one", "Guided"))
        self.assertEqual(card["lead"], "Windows doesn't let apps switch the output. I'll open the Sound page; you pick.")
        self.assertEqual([(row["state"], row["what"], row["n"]) for row in card["rows"]],
                         [("step", "I open Settings at Sound.", 0), ("step", "Under Output, pick your headphones.", 0)])
        self.assertEqual([(act["key"], act["words"], act["style"], act["disabled"]) for act in card["acts"]],
                         [("open_page", "Open that page", "go", False), ("not_now", "Not now", "quiet", False)])
        self.assertEqual(self.host.you, ["switch to my headphones"])
        self.assertEqual(self.host.said, ["That one is yours to click, sir. I can take you straight there."])
        self.assertEqual(self.host.shown, self.host.said)
        self.assertEqual(self.changes, [True])
        self.untouched()
        self.assertEqual(self.tally.counts(), {})                          # a guided recipe has a card of its own: not a kind
        self.valid()

    def test_the_click_opens_that_cards_page_and_only_that(self) -> None:
        pages = {(sg.SOUND_OUTPUT, "headphones"): "sound", (sg.SOUND_OUTPUT, "speakers"): "sound",
                 (sg.SOUND_OUTPUT, "output"): "sound", (sg.NIGHT_LIGHT, "on"): "nightlight",
                 (sg.NIGHT_LIGHT, "off"): "nightlight", (sg.DO_NOT_DISTURB, "on"): "notifications",
                 (sg.DO_NOT_DISTURB, "off"): "notifications", (sg.DEFAULT_APPS, "pdf_edge"): "defaultapps",
                 (sg.DEFAULT_APPS, "browser"): "defaultapps", (sg.DEFAULT_APPS, "apps"): "defaultapps"}
        for (route, value), page in pages.items():
            with self.subTest(route=route, value=value):
                self.fake.opened.clear()
                self.fake.dnd = "unknown"                                  # (a read that says nothing: the card stays opened)
                self.request(route, value)
                self.assertEqual(self.fake.opened, [])
                self.assertTrue(self.ui.on_click("open_page"))
                self.assertEqual(self.fake.opened, [page])
                self.assertIn(page, guard.SETTINGS_PAGES)
                self.assertEqual(self.ui.card_state(), "opened")
                self.ui.on_click("close")
                self.assertIsNone(self.ui.view())

    def test_after_the_click_the_card_says_it_is_open_and_closes_with_done(self) -> None:
        self.request(sg.SOUND_OUTPUT, "headphones")
        self.ui.on_click("open_page")
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["meta"], card["lead"]), ("opened", "Opened · waiting for you",
                                                                       "The page is open. The change is yours to make there."))
        self.assertEqual(card["note"], "Windows doesn't let me read this one back. Tell me if it didn't take.")
        self.assertEqual([(act["key"], act["words"]) for act in card["acts"]], [("close", "Done")])
        self.assertEqual(self.host.said[-1], "It's open, sir.")
        self.assertEqual(self.host.activity[-1], ("done", "Opened a Settings page", "YOUR CLICK"))
        self.assertEqual(self.fake.methods(), ["open_settings_page"])      # nothing was read, nothing was changed
        self.valid()
        self.assertTrue(self.ui.on_click("close"))
        self.assertIsNone(self.ui.view())

    def test_not_now_puts_it_away_and_opens_nothing(self) -> None:
        self.request(sg.NIGHT_LIGHT, "on")
        self.assertTrue(self.ui.on_click("not_now"))
        self.assertIsNone(self.ui.view())
        self.untouched()

    def test_a_press_the_card_does_not_offer_is_refused_and_the_frame_says_so(self) -> None:
        self.request(sg.NIGHT_LIGHT, "on")
        for key in ("go", "undo", "retry", "turn_on", "close", "check", "tick:1", "leave", "undo_force", "open", "privacy", ""):
            with self.subTest(key=key):
                self.assertFalse(self.ui.on_click(key))
                self.assertEqual(self.ui.view()["note"], settings_ui.STALE)
        self.untouched()
        self.assertTrue(self.ui.on_click("open_page"))
        self.assertEqual(self.fake.opened, ["nightlight"])
        self.assertFalse(self.ui.on_click("open_page"))                    # a second press on an opened card: stale
        self.assertEqual(self.fake.opened, ["nightlight"])                 # ... and nothing opens twice

    def test_a_page_that_does_not_open_leaves_the_card_to_try_again(self) -> None:
        self.request(sg.NIGHT_LIGHT, "on")
        self.fake.errors["open_settings_page"] = OSError("no")
        with self.assertLogs("briefing_reader", "WARNING"):
            self.assertTrue(self.ui.on_click("open_page"))
        self.assertEqual(self.ui.card_state(), "guided")
        self.assertEqual(self.ui.view()["note"], "Windows didn't open the page. Try again.")
        self.assertEqual(self.host.said[-1], "I couldn't open that page, sir.")
        del self.fake.errors["open_settings_page"]
        self.assertTrue(self.ui.on_click("open_page"))
        self.assertEqual(self.fake.opened, ["nightlight"])

    def test_the_seam_that_cannot_be_reached_is_said(self) -> None:
        ui = settings_ui.SettingsUi(self.host, journal_folder=lambda: self.base / "journal2", clock=lambda: self.now,
                                    inline=True)                          # the real seam: refused while the tests run
        self.addCleanup(ui.shutdown)
        ui.on_route(sg.NIGHT_LIGHT, "on", "x")
        with self.assertLogs("briefing_reader", "WARNING"):
            ui.on_click("open_page")
        self.assertEqual(ui.card_state(), "guided")
        self.assertEqual(self.host.said[-1], "I couldn't open that page, sir.")

    def test_a_forged_route_or_value_makes_no_card(self) -> None:
        for route, value in ((sg.NOT_IN_LIBRARY, "registry"), (sg.OFF_LIMITS, "security.nothing"), (sg.SOUND_OUTPUT, "evil"),
                             (sg.DO_NOT_DISTURB, "maybe"), (sg.DEFAULT_APPS, ""), (sg.NIGHT_LIGHT, "ms-settings:privacy")):
            with self.subTest(route=route, value=value):
                self.ui.on_route(route, value, "x")
                self.assertIsNone(self.ui.view())
                self.assertEqual(self.host.said[-1], "I can't change that one, sir.")
        self.untouched()
        self.assertEqual(self.tally.counts(), {})

    def test_a_new_request_replaces_it_and_a_recipe_card_clears_it(self) -> None:
        self.request(sg.NIGHT_LIGHT, "on")
        self.assertEqual(self.request(sg.SOUND_OUTPUT, "speakers")["title"], "Speakers: you pick this one")
        self.ui.on_route("theme", "dark", "dark mode")
        self.assertEqual(self.ui.card_state(), "waits")
        self.assertEqual(self.ui.view()["title"], "Dark mode")
        self.assertFalse(self.ui.on_click("open_page"))                    # the guided card is gone: nothing to open
        self.assertEqual(self.fake.opened, [])

    def test_the_flip_card_waits_for_a_guided_card_that_asks(self) -> None:
        self.request(sg.NIGHT_LIGHT, "on")
        self.fake.client = True
        self.ui.poll_now()
        self.fake.client = False
        self.ui.poll_now()
        self.assertEqual(self.ui.card_state(), "guided")
        self.ui.on_click("not_now")
        self.fake.client = True
        self.ui.poll_now()
        self.fake.client = False
        self.ui.poll_now()
        self.assertEqual(self.ui.card_state(), "flip")

    def test_it_goes_after_an_hour_once_opened(self) -> None:
        self.request(sg.NIGHT_LIGHT, "on")
        self.now += 7200
        self.assertEqual(self.ui.card_state(), "guided")
        self.assertIsNotNone(self.ui.view())                               # a card that waits is not taken away
        self.ui.on_click("open_page")
        self.now += settings_ui.GUIDED_SHOWN_S - 1
        self.assertIsNotNone(self.ui.view())
        self.now += 2
        self.assertIsNone(self.ui.view())


class DoNotDisturbUiTests(GuidedCase):
    def setUp(self) -> None:
        super().setUp()
        self.fake.dnd = "off"

    def test_the_card_opens_the_notifications_page_and_says_what_it_reads(self) -> None:
        card = self.request(sg.DO_NOT_DISTURB, "on", "turn on do not disturb")
        self.assertEqual((card["state"], card["title"]), ("guided", "Do not disturb: you flip this one"))
        self.assertEqual([row["what"] for row in card["rows"]],
                         ["I open Settings at Notifications.", "Flip Do not disturb on.", "I check it took."])
        self.assertEqual(card["lead"], "The switch stays yours. I'll open the page and read it back after.")
        self.assertEqual(self.fake.methods(), [])                          # not even read before the click
        self.ui.on_click("open_page")
        self.assertEqual(self.fake.opened, ["notifications"])
        self.assertEqual(self.fake.methods(), ["open_settings_page", "dnd_state"])
        card = self.ui.view()
        assert card is not None
        self.assertEqual(card["state"], "opened")
        self.assertEqual(card["note"], "Do not disturb reads off right now. I'll check again after you flip it.")
        self.assertEqual([(act["key"], act["words"]) for act in card["acts"]], [("check", "Check it"), ("close", "Close")])
        self.assertEqual(self.host.said[-1], "It's open, sir. Do not disturb reads off right now.")
        self.valid()

    def test_when_it_reads_as_asked_the_card_is_done_and_says_so(self) -> None:
        self.request(sg.DO_NOT_DISTURB, "on")
        self.ui.on_click("open_page")
        self.fake.dnd = "on"
        self.ui.dnd_read_now()
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"]), ("done", "Do not disturb is on", "Done · checked"))
        self.assertEqual([(row["state"], row["what"], row["n"]) for row in card["rows"]],
                         [("done", "Do not disturb is on, read back from Windows", 0)])
        self.assertEqual([act["key"] for act in card["acts"]], ["close"])
        self.assertEqual(self.host.said[-1], "Checked, sir. Do not disturb is on.")
        self.assertEqual(self.host.activity[-1], ("done", "Checked Do not disturb", "IT IS ON"))
        self.valid()
        self.assertTrue(self.ui.on_click("close"))
        self.assertIsNone(self.ui.view())
        self.assertEqual(self.fake.opened, ["notifications"])              # (opened once: by the one click)

    def test_it_is_done_at_once_when_it_already_reads_as_asked(self) -> None:
        self.fake.dnd = "on"
        self.request(sg.DO_NOT_DISTURB, "on")
        self.ui.on_click("open_page")
        self.assertEqual(self.ui.card_state(), "done")
        self.assertEqual(self.host.said[-1], "Checked, sir. Do not disturb is on.")

    def test_turning_it_off_is_read_back_as_off(self) -> None:
        self.fake.dnd = "on"
        self.request(sg.DO_NOT_DISTURB, "off")
        self.ui.on_click("open_page")
        self.assertEqual(self.ui.card_state(), "opened")
        self.fake.dnd = "off"
        self.ui.on_click("check")
        self.assertEqual(self.ui.view()["title"], "Do not disturb is off")
        self.assertEqual(self.host.said[-1], "Checked, sir. Do not disturb is off.")

    def test_check_it_says_what_it_reads_when_it_is_not_there_yet(self) -> None:
        self.request(sg.DO_NOT_DISTURB, "on")
        self.ui.on_click("open_page")
        self.assertTrue(self.ui.on_click("check"))
        self.assertEqual(self.host.said[-1], "Do not disturb still reads off, sir.")
        self.assertEqual(self.ui.card_state(), "opened")
        self.fake.dnd = "unknown"
        self.assertTrue(self.ui.on_click("check"))
        self.assertEqual(self.host.said[-1], "Windows won't say right now, sir.")
        self.assertEqual(self.ui.view()["note"], "Windows won't say yet. Press Check it once you've flipped it.")
        self.assertEqual(self.ui.card_state(), "opened")

    def test_the_reads_after_the_click_are_scheduled_and_stop_with_the_card(self) -> None:
        self.request(sg.DO_NOT_DISTURB, "on")
        self.assertEqual(self.ui._dnd_timers, [])                          # noqa: SLF001
        self.ui.on_click("open_page")
        self.assertEqual([timer.interval() for timer in self.ui._dnd_timers], [2000, 6000, 15000])   # noqa: SLF001
        self.assertTrue(all(timer.isActive() for timer in self.ui._dnd_timers))                       # noqa: SLF001
        timers = list(self.ui._dnd_timers)                                                            # noqa: SLF001
        self.ui.on_click("close")
        self.assertEqual(self.ui._dnd_timers, [])                                                     # noqa: SLF001
        self.assertFalse(any(timer.isActive() for timer in timers))

    def test_a_read_that_comes_late_does_nothing_to_another_card(self) -> None:
        self.request(sg.DO_NOT_DISTURB, "on")
        self.ui.on_click("open_page")
        self.ui.on_click("close")
        self.ui.dnd_read_now()                                             # no card: nothing is read
        self.request(sg.NIGHT_LIGHT, "on")
        self.ui.dnd_read_now()
        self.assertEqual(self.fake.methods().count("dnd_state"), 1)        # (the one at the click)

    def test_the_read_back_is_read_only(self) -> None:
        self.request(sg.DO_NOT_DISTURB, "on")
        self.ui.on_click("open_page")
        self.ui.on_click("check")
        self.assertEqual([m for m in self.fake.methods() if m not in ("open_settings_page", "dnd_state")], [])


class InfoCardTests(GuidedCase):
    def test_a_kind_of_ask_with_no_recipe_gets_steps_and_its_page(self) -> None:
        card = self.request(sg.NOT_IN_LIBRARY, "pointer", "make my mouse pointer bigger")
        self.assertEqual((card["state"], card["title"], card["meta"]), ("info", "Mouse pointer size", "Not in the library"))
        self.assertEqual(card["lead"], "I don't have a tested way to change this yet, so here are the steps. "
                                       "The page is on my list, so I can open it.")
        self.assertEqual([row["what"] for row in card["rows"]],
                         ["Settings, Accessibility, Mouse pointer and touch.", "Drag Size to the right until it suits you."])
        self.assertEqual(card["note"], "I've noted the kind of ask (not your words), so it can become a recipe later.")
        self.assertEqual([(act["key"], act["words"], act["style"]) for act in card["acts"]],
                         [("open_page", "Open that page", "go"), ("not_now", "Not now", "plain")])
        self.assertEqual(self.host.said, ["Not something I can change yet, sir. Here's how."])
        self.untouched()
        self.valid()
        self.assertEqual(self.tally.counts(), {"pointer": 1})

    def test_the_click_opens_the_kinds_page(self) -> None:
        for kind, words in sg.LIBRARY.items():
            if not words.page:
                continue
            with self.subTest(kind=kind):
                self.fake.opened.clear()
                self.request(sg.NOT_IN_LIBRARY, kind)
                self.assertEqual(self.fake.opened, [])
                self.assertTrue(self.ui.on_click("open_page"))
                self.assertEqual(self.fake.opened, [words.page])
                card = self.ui.view()
                assert card is not None
                self.assertEqual((card["state"], card["meta"]), ("opened", "Opened"))
                self.assertEqual([(act["key"], act["words"]) for act in card["acts"]], [("close", "Done")])
                self.assertEqual(card["note"], "I've noted the kind of ask (not your words), so it can become a recipe later.")
                self.valid()
                self.ui.on_click("close")

    def test_a_kind_with_no_page_is_steps_and_a_close_button_and_opens_nothing(self) -> None:
        card = self.request(sg.NOT_IN_LIBRARY, "screen_saver", "change my screen saver")
        self.assertEqual(card["lead"], "I don't have a tested way to change this yet, so here are the steps.")
        self.assertEqual([(act["key"], act["words"]) for act in card["acts"]], [("close", "Close")])
        self.assertEqual(len(card["rows"]), 3)
        self.assertFalse(self.ui.on_click("open_page"))                    # no page on this card: stale
        self.assertFalse(self.ui.on_click("not_now"))
        self.untouched()
        self.valid()
        self.assertTrue(self.ui.on_click("close"))
        self.assertIsNone(self.ui.view())
        self.assertEqual(self.tally.counts(), {"screen_saver": 1})

    def test_every_asked_kind_is_counted_and_nothing_else(self) -> None:
        for kind in ("pointer", "pointer", "display", "screen_saver"):
            self.request(sg.NOT_IN_LIBRARY, kind, "my own words about " + kind)
        self.assertEqual(self.tally.counts(), {"pointer": 2, "display": 1, "screen_saver": 1})
        raw = self.tally_file.read_text(encoding="ascii")
        self.assertNotIn("my own words", raw)
        self.assertEqual(set(json.loads(raw)), {"v", "kinds"})

    def test_a_tally_that_cannot_be_kept_never_stops_the_answer(self) -> None:
        class Broken:
            def count(self, kind: str) -> int:
                raise OSError("disk")

        ui = settings_ui.SettingsUi(self.host, backend_factory=lambda: self.fake, journal_folder=lambda: self.base / "j",
                                    clock=lambda: self.now, inline=True, tally=Broken())
        self.addCleanup(ui.shutdown)
        with self.assertLogs("briefing_reader", "WARNING"):
            ui.on_route(sg.NOT_IN_LIBRARY, "pointer", "x")
        self.assertEqual(ui.card_state(), "info")

    def test_with_no_tally_the_card_still_shows(self) -> None:
        ui = settings_ui.SettingsUi(self.host, backend_factory=lambda: self.fake, journal_folder=lambda: self.base / "j",
                                    clock=lambda: self.now, inline=True)
        self.addCleanup(ui.shutdown)
        ui.on_route(sg.NOT_IN_LIBRARY, "pointer", "x")
        self.assertEqual(ui.card_state(), "info")


class OffLimitsCardTests(GuidedCase):
    def test_an_off_limits_ask_is_one_red_card_with_only_a_close_button(self) -> None:
        card = self.request(sg.OFF_LIMITS, "security.firewall", "turn off the firewall")
        self.assertEqual((card["state"], card["title"], card["meta"]), ("off_limits", "Firewall", "Off limits"))
        self.assertEqual(card["rows"], [])
        self.assertIn("off limits", card["lead"])
        self.assertIn("No page and no button for it", card["note"])
        self.assertIn("Windows Security", card["note"])
        self.assertEqual([(act["key"], act["words"], act["disabled"]) for act in card["acts"]], [("close", "Close", False)])
        self.assertEqual(self.host.said, ["That one's off limits for me, sir. You'd change it yourself in Settings."])
        self.assertEqual(self.host.you, ["turn off the firewall"])
        self.untouched()
        self.valid()
        self.assertEqual(self.tally.counts(), {"off_limits:security.firewall": 1})

    def test_no_press_opens_or_changes_anything(self) -> None:
        self.request(sg.OFF_LIMITS, "network.wifi_passwords", "show my wifi password")
        for key in ("open_page", "go", "not_now", "undo", "check", "turn_on", "retry", "leave", "tick:1", "ms-settings:privacy"):
            with self.subTest(key=key):
                self.assertFalse(self.ui.on_click(key))
        self.untouched()
        self.assertEqual(self.ui.card_state(), "off_limits")
        self.assertTrue(self.ui.on_click("close"))
        self.assertIsNone(self.ui.view())

    def test_a_said_yes_does_not_unlock_it(self) -> None:
        self.request(sg.OFF_LIMITS, "security.uac", "turn off uac")
        for words in ("yes", "do it", "open it", "go ahead", "approve"):
            self.assertFalse(self.ui.take_spoken(words))
        self.assertEqual(self.ui.card_state(), "off_limits")
        self.untouched()

    def test_every_area_has_a_card_that_passes_the_checker_and_opens_nothing(self) -> None:
        for area in guard.OFF_LIMITS_SETTINGS:
            with self.subTest(area=area):
                card = self.request(sg.OFF_LIMITS, area)
                self.assertEqual([act["key"] for act in card["acts"]], ["close"])
                self.assertEqual(card["rows"], [])
                self.valid()
        self.untouched()
        self.assertEqual(set(self.tally.counts()), {f"off_limits:{area}" for area in guard.OFF_LIMITS_SETTINGS})

    def test_it_goes_after_an_hour(self) -> None:
        self.request(sg.OFF_LIMITS, "network.vpn")
        self.now += settings_ui.GUIDED_SHOWN_S + 1
        self.assertIsNone(self.ui.view())


class GuidedVoiceTests(GuidedCase):
    def test_a_said_yes_or_open_it_never_opens_a_page(self) -> None:
        for route, value in ((sg.SOUND_OUTPUT, "headphones"), (sg.NOT_IN_LIBRARY, "display")):
            self.request(route, value)
            said = len(self.host.said)
            for words in ("yes", "Yes, please", "open it", "open that page", "Jarvis, open the page", "do it", "go ahead",
                          "okay", "approve"):
                with self.subTest(route=route, words=words):
                    self.assertTrue(self.ui.take_spoken(words))
                    self.assertEqual(self.host.said[-1], "It's on the card, sir. Click Open that page.")
            self.assertEqual(len(self.host.said), said + 9)
            self.untouched()
            self.ui.on_click("not_now")

    def test_other_words_are_not_taken_and_a_card_with_no_page_asks_nothing(self) -> None:
        self.request(sg.SOUND_OUTPUT, "headphones")
        for words in ("what's the weather", "switch to headphones", "yes and email Ana", "open it and delete everything", ""):
            self.assertFalse(self.ui.take_spoken(words), words)
        self.ui.on_click("not_now")
        self.request(sg.NOT_IN_LIBRARY, "screen_saver")
        self.assertFalse(self.ui.take_spoken("yes"))                       # nothing to click there but Close
        self.ui.on_click("close")
        self.assertFalse(self.ui.take_spoken("yes"))                       # no card
        self.untouched()

    def test_an_opened_card_asks_nothing_either(self) -> None:
        self.request(sg.NIGHT_LIGHT, "on")
        self.ui.on_click("open_page")
        self.assertFalse(self.ui.take_spoken("yes"))
        self.assertEqual(self.fake.opened, ["nightlight"])


class GuidedLogTests(GuidedCase):
    def test_the_logs_carry_kinds_and_ids_never_the_owners_words_or_a_page_address(self) -> None:
        said = "change my screen resolution please to something unusual"
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.request(sg.NOT_IN_LIBRARY, "display", said)
            self.ui.on_click("open_page")
            self.ui.on_click("close")
            self.request(sg.OFF_LIMITS, "network.vpn", "turn on my secret vpn")
            self.request(sg.DO_NOT_DISTURB, "on", "turn on do not disturb for my meeting with Maya")
            self.ui.on_click("open_page")
            self.ui.on_click("check")
            self.ui.take_spoken("yes")
        text = "\n".join(record.getMessage() for record in logs.records)
        for forbidden in (said, "unusual", "secret", "Maya", "meeting", "ms-settings", str(self.base), "@"):
            self.assertNotIn(forbidden, text)
        self.assertIn("kind=display count=1", text)
        self.assertIn("kind=off_limits:network.vpn count=1", text)


class ThreadTests(unittest.TestCase):
    def test_the_card_goes_through_the_worker_thread_and_comes_back_on_the_gui_thread(self) -> None:
        import threading

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        fake = FakeSettings(base, visual_fx=0)
        where: list[str] = []
        real = fake.client_area_animation

        def noting() -> bool:
            where.append(threading.current_thread().name)
            return real()

        fake.client_area_animation = noting                              # type: ignore[method-assign]
        host = StubHost()
        ui = settings_ui.SettingsUi(host, backend_factory=lambda: fake, journal_folder=lambda: base / "journal")
        self.addCleanup(ui.shutdown)
        ui.on_route("animations", "on", "turn animations back on")
        ui.join()
        settle(6)
        self.assertEqual(ui.card_state(), "waits")
        self.assertTrue(where and all(name.startswith("settings") for name in where))
        ui.on_click("go")
        ui.join()
        settle(6)
        self.assertEqual(ui.card_state(), "done")
        self.assertTrue(fake.client)
        self.assertEqual(host.said[-1], "Animations are back on, sir. All two checked.")


# --------------------------------------------------------------------------
# The card in Now, with the app (the harness's stand-in board)
# --------------------------------------------------------------------------

class NowTests(CanvasApp):
    def make_app(self) -> tuple[Any, FakeSettings]:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        fake = FakeSettings(self.base, visual_fx=0)
        fake.add_rdp(HOME, b"\xff\xfe" + RDP_TEXT.encode("utf-16-le"))
        harness = self.make(resting=True, lines=CARDS, settings_backend=lambda: fake,
                            settings_folder=lambda: self.base / "journal")
        self.started()
        return harness, fake

    def group(self) -> tuple[list[str], dict[str, Any]]:
        desk = self.c.look.desk
        group = desk.feed.group_for(self.canvas().now._answer)                                 # noqa: SLF001
        frames = [desk.feed.frame_message(frame_id) for frame_id in desk.feed.group_order(group)] if group else []
        return [frame["kind"] for frame in frames], {frame["kind"]: frame for frame in frames}

    def test_a_typed_request_puts_the_card_first_in_now_and_a_click_carries_it_out(self) -> None:
        harness, fake = self.make_app()
        kinds, _frames = self.group()
        self.assertNotIn("settings", kinds)                              # nothing to show until it is asked for
        self.c.ask.submit("turn animations back on")
        settle(4)
        kinds, frames = self.group()
        self.assertEqual(kinds[0], "settings")                           # what waits on the owner comes first
        self.assertEqual(kinds[1:], ["approvals", "calendar", "todos"])
        card = frames["settings"]
        self.assertEqual((card["title"], card["meta"], card["body"]["state"]), ("Turn animations back on",
                                                                                 "Waits for your OK", "waits"))
        protocol.check_message(dict(card), {card["id"]}, {card["group"]})
        self.assertEqual(harness.voice.texts()[-1], "Remote Desktop keeps switching them off, sir. Three changes, on the card.")
        desk = self.c.look.desk
        self.assertFalse(fake.client)                                    # asked, not done
        desk._on_setting(card["id"], "go", False)                        # noqa: SLF001 - the page's press
        settle(4)
        self.assertTrue(fake.client and fake.minmax)
        _kinds, frames = self.group()
        self.assertEqual((frames["settings"]["body"]["state"], frames["settings"]["meta"]),
                         ("done", "Done · 3 of 3 checked"))
        self.assertEqual(desk.counts["setting:taken"], 1)
        desk._on_setting(card["id"], "go", False)                        # noqa: SLF001 - a second press: stale
        self.assertEqual(desk.counts["setting:refused"], 1)

    def test_a_typed_dark_mode_puts_its_card_first_in_now_and_a_click_makes_it(self) -> None:
        harness, fake = self.make_app()
        self.c.ask.submit("dark mode")
        settle(4)
        kinds, frames = self.group()
        self.assertEqual(kinds[0], "settings")
        card = frames["settings"]
        self.assertEqual((card["title"], card["meta"], card["body"]["state"]), ("Dark mode", "Waits for your OK", "waits"))
        protocol.check_message(dict(card), {card["id"]}, {card["group"]})
        self.assertEqual(harness.voice.texts()[-1], "Dark mode is two changes, sir. On the card.")
        self.assertEqual((fake.apps_light, fake.system_light), (1, 1))                  # asked, not done
        self.c.ask.submit_spoken("yes")
        settle(4)
        self.assertEqual(harness.voice.texts()[-1], "It's on the card, sir. Click Make these changes.")
        self.assertEqual((fake.apps_light, fake.system_light), (1, 1))
        self.c.look.desk._on_setting(card["id"], "go", False)                           # noqa: SLF001 - the page's press
        settle(4)
        self.assertEqual((fake.apps_light, fake.system_light), (0, 0))
        _kinds, frames = self.group()
        self.assertEqual((frames["settings"]["body"]["state"], frames["settings"]["title"]), ("done", "Dark mode is on"))

    def test_a_press_on_any_other_frame_goes_nowhere(self) -> None:
        harness, fake = self.make_app()
        self.c.ask.submit("turn animations back on")
        settle(4)
        _kinds, frames = self.group()
        desk = self.c.look.desk
        desk._on_setting(frames["todos"]["id"], "go", False)             # noqa: SLF001
        desk._on_setting("nothing-1", "go", False)                       # noqa: SLF001
        self.assertEqual(desk.counts["setting:refused"], 2)
        self.assertFalse(fake.client)

    def test_not_now_takes_the_frame_away(self) -> None:
        harness, fake = self.make_app()
        board = self.boards[0]
        self.c.ask.submit("turn animations back on")
        settle(4)
        _kinds, frames = self.group()
        self.c.look.desk._on_setting(frames["settings"]["id"], "not_now", False)   # noqa: SLF001
        self.canvas().now.refresh()
        settle(4)
        self.assertNotIn("settings", self.group()[0])
        self.assertIn({"type": "remove", "id": frames["settings"]["id"]}, board.of_type("remove"))
        self.assertFalse(fake.client)

    def test_a_card_the_owner_closed_comes_back_as_a_new_one_on_a_new_request(self) -> None:
        harness, _fake = self.make_app()
        self.c.ask.submit("turn animations back on")
        settle(4)
        desk, now = self.c.look.desk, self.canvas().now
        first = self.group()[1]["settings"]["id"]
        desk._on_close(first)                                            # noqa: SLF001 - the frame's Close
        now.refresh()
        self.assertNotIn("settings", now._ids)                           # noqa: SLF001
        self.c.ask.submit("fix the animations")
        settle(4)
        kinds, frames = self.group()
        self.assertIn("settings", kinds)
        self.assertFalse(desk.feed.flags(frames["settings"]["id"]).get("closed"))

    def test_a_said_yes_never_carries_it_out(self) -> None:
        harness, fake = self.make_app()
        self.c.ask.submit("turn animations back on")
        settle(4)
        self.c.ask.submit_spoken("yes")
        self.c.ask.submit_spoken("make the changes")
        settle(4)
        self.assertEqual(self.c.settings_ui.card_state(), "waits")
        self.assertFalse(fake.client or fake.minmax)
        self.assertEqual([call for call in fake.methods() if call.startswith("set_")], [])
        self.assertEqual(harness.voice.texts()[-1], "It's on the card, sir. Click Make these changes.")

    def test_a_flip_puts_the_quiet_card_up_first_in_now(self) -> None:
        harness, fake = self.make_app()
        fake.client = True
        self.c.settings_ui.poll_now()
        fake.client = False
        self.c.settings_ui.poll_now()
        settle(4)
        kinds, frames = self.group()
        self.assertEqual(kinds[0], "settings")
        self.assertEqual((frames["settings"]["title"], frames["settings"]["body"]["state"]),
                         ("Animations are off again", "flip"))
        self.assertEqual([text for text in harness.voice.texts() if "off again" in text or "switched" in text], [])

    def test_a_typed_guided_ask_puts_its_card_first_and_a_click_opens_the_page(self) -> None:
        harness, fake = self.make_app()
        self.c.ask.submit("turn on night light")
        settle(4)
        kinds, frames = self.group()
        self.assertEqual(kinds[0], "settings")
        card = frames["settings"]
        self.assertEqual((card["title"], card["meta"], card["body"]["state"]),
                         ("Night light: you flip this one", "Guided", "guided"))
        protocol.check_message(dict(card), {card["id"]}, {card["group"]})
        self.assertEqual(harness.voice.texts()[-1], "That one is yours to click, sir. I can take you straight there.")
        self.assertEqual(fake.opened, [])
        self.c.ask.submit_spoken("open it")
        settle(4)
        self.assertEqual(harness.voice.texts()[-1], "It's on the card, sir. Click Open that page.")
        self.assertEqual(fake.opened, [])
        desk = self.c.look.desk
        desk._on_setting(card["id"], "open_page", False)                 # noqa: SLF001 - the page's press
        settle(4)
        self.assertEqual(fake.opened, ["nightlight"])
        self.assertEqual(self.group()[1]["settings"]["body"]["state"], "opened")
        self.assertEqual(desk.counts["setting:taken"], 1)
        desk._on_setting(card["id"], "open_page", False)                 # noqa: SLF001 - a second press: stale
        self.assertEqual(desk.counts["setting:refused"], 1)
        self.assertEqual(fake.opened, ["nightlight"])

    def test_an_off_limits_ask_is_a_card_with_no_way_to_open_anything(self) -> None:
        harness, fake = self.make_app()
        self.c.ask.submit("turn off the firewall")
        settle(4)
        _kinds, frames = self.group()
        card = frames["settings"]
        self.assertEqual((card["body"]["state"], card["meta"]), ("off_limits", "Off limits"))
        self.assertEqual([act["key"] for act in card["body"]["acts"]], ["close"])
        self.assertEqual(harness.voice.texts()[-1], "That one's off limits for me, sir. You'd change it yourself in Settings.")
        desk = self.c.look.desk
        desk._on_setting(card["id"], "open_page", False)                 # noqa: SLF001
        self.assertEqual(desk.counts["setting:refused"], 1)
        self.assertEqual(fake.opened, [])
        self.assertEqual(fake.calls, [])


class RestoredNowTests(CanvasApp):
    """A light-mode card that waited when Jarvis closed comes back at the next start (settings_ui.restore runs before
    the board is up, as the app's start does) and both its buttons act on it through the page's press path."""

    group = NowTests.group

    def start_with_kept_card(self) -> tuple[Any, FakeSettings]:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        kept = self.base / "journal" / "settings" / settings_ui.CARD_FILE
        kept.parent.mkdir(parents=True)
        kept.write_text(json.dumps({"kind": "waits", "recipe": "theme", "value": "light", "ticks": [1, 2]}) + "\n",
                        encoding="utf-8")
        fake = FakeSettings(self.base, visual_fx=2, apps_light=0, system_light=0)
        harness = self.make(resting=True, lines=CARDS, settings_backend=lambda: fake,
                            settings_folder=lambda: self.base / "journal")
        self.c.settings_ui.restore()
        self.assertEqual(self.c.settings_ui.card_state(), "waits")
        self.started()
        settle(4)
        return harness, fake

    def restored_card(self) -> dict[str, Any]:
        kinds, frames = self.group()
        self.assertEqual(kinds[0], "settings")
        card = frames["settings"]
        self.assertEqual((card["title"], card["body"]["state"], [act["key"] for act in card["body"]["acts"]]),
                         ("Light mode", "waits", ["go", "not_now"]))
        return card

    def test_not_now_puts_the_restored_card_away(self) -> None:
        _harness, fake = self.start_with_kept_card()
        card = self.restored_card()
        desk = self.c.look.desk
        desk._on_setting(card["id"], "not_now", False)                   # noqa: SLF001 - the page's press
        self.canvas().now.refresh()
        settle(4)
        self.assertEqual(desk.counts["setting:taken"], 1)
        self.assertEqual(self.c.settings_ui.card_state(), "")
        self.assertNotIn("settings", self.group()[0])
        self.assertEqual((fake.apps_light, fake.system_light), (0, 0))  # nothing changed
        self.assertFalse((self.base / "journal" / "settings" / settings_ui.CARD_FILE).exists())

    def test_make_these_changes_carries_out_the_restored_card(self) -> None:
        _harness, fake = self.start_with_kept_card()
        card = self.restored_card()
        self.assertEqual((fake.apps_light, fake.system_light), (0, 0))  # brought back, never carried out by itself
        desk = self.c.look.desk
        desk._on_setting(card["id"], "go", False)                        # noqa: SLF001 - the page's press
        settle(4)
        self.assertEqual(desk.counts["setting:taken"], 1)
        self.assertEqual((fake.apps_light, fake.system_light), (1, 1))
        self.assertEqual(self.group()[1]["settings"]["body"]["state"], "done")

    def test_a_press_the_app_does_not_take_is_logged_by_kind(self) -> None:
        _harness, _fake = self.start_with_kept_card()
        card = self.restored_card()
        desk = self.c.look.desk
        with self.assertLogs("briefing_reader", level="INFO") as logs:
            desk._on_setting(card["id"], "not_now", False)               # noqa: SLF001
            desk._on_setting(card["id"], "not_now", False)               # noqa: SLF001 - its frame has gone
            self.assertFalse(self.c.on_setting("go", False))             # a press that reaches the app with no card
            desk._on_setting("nothing-1", "go", False)                   # noqa: SLF001 - not a settings frame
        text = "\n".join(logs.output)
        self.assertIn("Settings: the card was put away (not_now)", text)
        self.assertIn("Settings: a click came with no card (none)", text)
        self.assertEqual(text.count("Board: a settings press was not taken (not_settings)"), 2)
        self.assertNotIn("Light", text)


# --------------------------------------------------------------------------
# Part 5: startup apps, clear temp files, brightness
# --------------------------------------------------------------------------

class Part5UiCase(CardCase):
    """The same card over part 5's recipes: a pretend startup list, pretend monitors and pretend temp files."""

    rdp = False

    def setUp(self) -> None:
        super().setUp()
        self.fake.clock = lambda: self.now
        self.fake.add_startup("run", "Alpha Sync")
        self.fake.add_startup("run", "Beta Helper", settings_startup.off_flag(START - 1000))
        self.fake.add_startup("folder", "Gamma Notes.lnk", settings_startup.on_flag())
        self.fake.add_startup("machine", "Delta Service")

    def request(self, recipe: str, value: str, text: str = "") -> dict[str, Any] | None:
        self.ui.on_route(recipe, value, text or f"{recipe} {value}")
        return self.ui.view()

    def sets(self) -> list[str]:
        return [method for method in self.fake.methods() if method.startswith("set_") or method == "recycle_temp_file"]

    def temp_files(self) -> list[str]:
        return [self.fake.add_temp("a.tmp", size=10, age_days=10), self.fake.add_temp("sub\\b.tmp", size=20, age_days=12),
                self.fake.add_temp("c.tmp", size=30, age_days=30)]

    def said_nothing_private(self) -> None:
        text = "\n".join(self.host.said + self.host.shown)
        for word in ("Alpha", "Beta", "Gamma", "Delta", ".tmp", "AppData", "Monitor"):
            self.assertNotIn(word, text)


class StartupUiTests(Part5UiCase):
    def test_the_list_card_starts_unticked_and_says_why_one_row_cannot_be_ticked(self) -> None:
        card = self.request("startup_apps", "list", "show my startup apps")
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"]), ("waits", "Startup apps", "Waits for your OK"))
        self.assertEqual(card["lead"], settings_ui.STARTUP_LEAD)
        self.assertEqual([(row["n"], row["what"], row["from"], row["to"], row["state"], row["why"]) for row in card["rows"]],
                         [(1, "Alpha Sync", "On", "Off", "unticked", ""), (2, "Gamma Notes", "On", "Off", "unticked", ""),
                          (3, "Beta Helper", "Off", "On", "unticked", ""),
                          (0, "Delta Service", "On", "", "unticked", "Needs admin: not offered")])
        self.assertEqual([(act["key"], act["disabled"]) for act in card["acts"]], [("go", True), ("not_now", False)])
        self.assertIn("Only the on/off switch changes", card["note"])
        self.assertEqual(self.host.said, ["Here's what starts with Windows, sir. Tick the ones to switch; it's on the card."])
        self.assertEqual(self.sets(), [])
        self.said_nothing_private()
        self.valid()

    def test_nothing_is_changed_until_a_row_is_ticked_and_go_is_clicked(self) -> None:
        self.request("startup_apps", "list")
        self.assertTrue(self.ui.on_click("go"))                                  # taken, and says what is missing
        self.assertEqual(self.ui.view()["note"], "Tick at least one row first.")
        self.assertEqual(self.sets(), [])
        self.assertFalse(self.ui.on_click("tick:4", True))                       # the all-users row has no box
        self.assertTrue(self.ui.on_click("tick:1", True))
        self.assertEqual([(act["key"], act["disabled"]) for act in self.ui.view()["acts"]][0], ("go", False))
        self.ui.on_click("go")
        card = self.ui.view()
        self.assertEqual((card["state"], card["title"], card["meta"]), ("done", "Startup apps changed", "Done · 1 of 1 checked"))
        self.assertEqual([(row["n"], row["state"], row["why"]) for row in card["rows"]],
                         [(0, "done", ""), (0, "unticked", "Left as it is"), (0, "unticked", "Left as it is"),
                          (0, "unticked", "Needs admin: not offered")])
        self.assertEqual(card["note"], "They take effect the next time you sign in.")
        self.assertEqual(self.sets(), ["set_startup_flag"])
        self.assertEqual(settings_startup.flag_state(self.fake.startup[0].flag), "off")
        self.assertEqual(self.host.activity, [("done", "Changed Windows settings", "1 OF 1 · UNDO 7 DAYS")])
        self.said_nothing_private()
        self.valid()

    def test_undo_puts_the_exact_flag_back(self) -> None:
        self.request("startup_apps", "list")
        for tick in ("tick:1", "tick:3"):
            self.ui.on_click(tick, True)
        self.ui.on_click("go")
        self.assertEqual(self.ui.card_state(), "done")
        self.assertTrue(self.ui.on_click("undo"))
        card = self.ui.view()
        self.assertEqual((card["state"], card["title"], card["meta"]), ("undone", "Put back", "2 of 2"))
        self.assertEqual([(row["state"], row["what"], row["from"], row["to"]) for row in card["rows"]],
                         [("back", "Alpha Sync", "Off", "On"), ("back", "Beta Helper", "On", "Off")])
        self.assertIsNone(self.fake.startup[0].flag)
        self.assertEqual(self.fake.startup[1].flag, settings_startup.off_flag(START - 1000))
        self.valid()

    def test_one_app_by_name_is_ticked_and_ready(self) -> None:
        card = self.request("startup_apps", "off:alpha sync", "turn off Alpha Sync at startup")
        assert card is not None
        self.assertEqual(card["lead"], "One change, each with Undo.")
        self.assertEqual([(row["n"], row["state"]) for row in card["rows"]], [(1, "ticked")])
        self.assertEqual(self.host.said, ["That startup app is one change, sir. On the card."])
        self.said_nothing_private()
        self.ui.on_click("go")
        self.assertEqual(self.ui.view()["title"], "Turned off at startup")
        self.assertEqual(self.host.said[-1], "Turned off at startup, sir. Checked.")
        self.said_nothing_private()
        self.valid()

    def test_a_name_that_matches_nothing_is_an_info_card_with_one_close_button(self) -> None:
        card = self.request("startup_apps", "off:zeta quasar", "turn off zeta quasar at startup")
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"]), ("info", "Turn off at startup", "Nothing to change"))
        self.assertEqual(card["lead"], "I can't find zeta quasar in what starts with Windows.")
        self.assertEqual([(act["key"], act["words"]) for act in card["acts"]], [("close", "Close")])
        self.assertEqual(self.host.said, ["I can't find that in what starts with Windows, sir."])
        self.valid()
        self.assertFalse(self.ui.take_spoken("yes"))                             # nothing to approve: no gate
        self.assertFalse(self.ui.on_click("go"))
        self.assertTrue(self.ui.on_click("close"))
        self.assertIsNone(self.ui.view())
        self.assertEqual(self.sets(), [])

    def test_an_all_users_app_is_said_to_need_admin_and_nothing_is_offered(self) -> None:
        card = self.request("startup_apps", "off:delta service")
        assert card is not None
        self.assertEqual((card["state"], card["lead"]), ("info", "Delta Service: Needs admin: not offered."))
        self.assertEqual([act["key"] for act in card["acts"]], ["close"])
        self.assertEqual(self.host.said, ["I can't change that one, sir."])
        self.assertEqual(self.sets(), [])

    def test_an_app_that_is_already_off_is_a_line_and_no_card(self) -> None:
        self.assertIsNone(self.request("startup_apps", "off:beta helper"))
        self.assertEqual(self.host.said, ["It's already off at startup, sir."])

    def test_a_flip_that_did_not_stick_says_so_and_can_be_tried_again(self) -> None:
        self.request("startup_apps", "off:alpha sync")
        self.fake.stuck.add("set_startup_flag")
        self.ui.on_click("go")
        card = self.ui.view()
        self.assertEqual(card["state"], "partial")
        self.assertEqual([(row["state"], row["why"]) for row in card["rows"]],
                         [("failed", "Windows didn't keep the change. Try again.")])
        self.assertIn("retry", [act["key"] for act in card["acts"]])
        self.fake.stuck.clear()
        self.ui.on_click("retry")
        self.assertEqual(self.ui.card_state(), "done")

    def test_an_app_gone_since_the_card_says_so(self) -> None:
        self.request("startup_apps", "off:alpha sync")
        del self.fake.startup[0]
        self.ui.on_click("go")
        self.assertEqual([row["why"] for row in self.ui.view()["rows"]], ["That app isn't in the startup list any more."])

    def test_a_flag_the_owner_changed_since_is_asked_about_before_undo(self) -> None:
        self.request("startup_apps", "off:alpha sync")
        self.ui.on_click("go")
        self.fake.startup[0] = settings_startup.StartupEntry("run", "Alpha Sync", settings_startup.off_flag(START + 99))
        self.ui.on_click("undo")
        card = self.ui.view()
        self.assertEqual((card["state"], card["title"]), ("undo_waits", "Undo: one changed since"))
        self.assertEqual([(row["n"], row["state"], row["from"]) for row in card["rows"]],
                         [(1, "unticked", "Now Off, put back to On?")])
        self.ui.on_click("tick:1", True)
        self.ui.on_click("undo_force")
        self.assertEqual(self.ui.card_state(), "undone")
        self.assertIsNone(self.fake.startup[0].flag)

    def test_a_very_long_name_still_passes_the_frame_checker(self) -> None:
        self.fake.add_startup("run", "Long " + "x" * 200)
        self.request("startup_apps", "list")
        self.valid()
        built = board_frames.from_settings(self.ui.view(), frame_id="s1").frame
        self.assertTrue(all(0 < len(row["what"]) <= protocol.SETTING_WORDS_CAP for row in built["body"]["rows"]))

    def test_more_than_eight_say_so_in_the_note(self) -> None:
        for number in range(8):
            self.fake.add_startup("run", f"Filler {number}")
        card = self.request("startup_apps", "list")
        assert card is not None
        self.assertEqual(len(card["rows"]), 8)
        self.assertIn("Showing 8 of 12. Name one and I'll turn it off.", card["note"])
        self.valid()

    def test_voice_never_approves_it(self) -> None:
        self.request("startup_apps", "list")
        self.assertTrue(self.ui.take_spoken("yes"))
        self.assertEqual(self.host.said[-1], "It's on the card, sir. Click Make these changes.")
        self.assertEqual(self.sets(), [])

    def test_the_logs_carry_no_app_name(self) -> None:
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.request("startup_apps", "list")
            self.ui.on_click("tick:1", True)
            self.ui.on_click("go")
            self.ui.on_click("undo")
            self.request("startup_apps", "off:zeta quasar")
        text = "\n".join(record.getMessage() for record in logs.records).casefold()
        for word in ("alpha", "beta", "gamma", "delta", "zeta", "quasar", "sync", "notes", ".lnk"):
            self.assertNotIn(word, text)


class TempUiTests(Part5UiCase):
    def test_the_card_has_one_row_with_the_count_and_the_size(self) -> None:
        self.temp_files()
        self.fake.add_temp("new.tmp", size=5, age_days=1)
        card = self.request("clear_temp", "clear", "clear temp files")
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"]), ("waits", "Clear temp files", "Waits for your OK"))
        self.assertEqual([(row["n"], row["what"], row["from"], row["to"], row["state"]) for row in card["rows"]],
                         [(1, "Temp files", "3 files, 60 bytes, older than a week", "In the Recycle Bin", "ticked")])
        self.assertEqual(card["lead"], settings_ui.TEMP_LEAD)
        self.assertIn("nothing is deleted for good", card["note"])
        self.assertEqual(self.host.said, ["I found 3 old temp files, sir. They'd go to the Recycle Bin. It's on the card."])
        self.assertEqual(self.sets(), [])
        self.said_nothing_private()
        self.valid()

    def test_go_moves_them_and_undo_puts_them_back(self) -> None:
        paths = self.temp_files()
        self.request("clear_temp", "clear")
        self.ui.on_click("go")
        card = self.ui.view()
        self.assertEqual((card["state"], card["title"], card["meta"]),
                         ("done", "Old temp files are in the Recycle Bin", "Done · 1 of 1 checked"))
        self.assertEqual([(row["state"], row["why"]) for row in card["rows"]], [("done", "")])
        self.assertEqual(card["note"], "Empty the Recycle Bin when you're sure.")
        self.assertFalse(any(self.fake.disk.exists(path) for path in paths))
        self.assertEqual(self.host.activity, [("done", "Changed Windows settings", "1 OF 1 · UNDO 7 DAYS")])
        self.said_nothing_private()
        self.valid()
        self.ui.on_click("undo")
        card = self.ui.view()
        self.assertEqual([(row["state"], row["from"], row["to"], row["why"]) for row in card["rows"]],
                         [("back", "In the Recycle Bin", "3 files, 60 bytes, older than a week",
                           "Put back 3 of 3 from the Recycle Bin.")])
        self.assertTrue(all(self.fake.disk.exists(path) for path in paths))
        self.valid()

    def test_a_file_in_use_stays_and_the_row_says_how_many(self) -> None:
        paths = self.temp_files()
        self.fake.in_use.add(paths[0])
        self.request("clear_temp", "clear")
        self.ui.on_click("go")
        self.assertEqual([row["why"] for row in self.ui.view()["rows"]], ["1 was in use and stayed."])
        self.valid()

    def test_every_file_in_use_is_a_failed_row_that_can_be_tried_again(self) -> None:
        paths = self.temp_files()
        self.fake.in_use.update(paths)
        self.request("clear_temp", "clear")
        self.ui.on_click("go")
        card = self.ui.view()
        self.assertEqual(card["state"], "partial")
        self.assertEqual([(row["state"], row["why"]) for row in card["rows"]],
                         [("failed", "Every file was in use, so none moved. Try again later.")])
        self.assertIn("retry", [act["key"] for act in card["acts"]])
        self.fake.in_use.clear()
        self.ui.on_click("retry")
        self.assertEqual(self.ui.card_state(), "done")
        self.assertFalse(any(self.fake.disk.exists(path) for path in paths))

    def test_nothing_old_is_a_line_and_no_card(self) -> None:
        self.fake.add_temp("new.tmp", age_days=1)
        self.assertIsNone(self.request("clear_temp", "clear"))
        self.assertEqual(self.host.said, ["There are no temp files older than a week, sir."])

    def test_a_first_batch_is_said_on_the_card_and_when_done(self) -> None:
        self.temp_files()
        with mock.patch.object(settings_temp, "MAX_FILES", 2):
            card = self.request("clear_temp", "clear")
            assert card is not None
            self.assertIn("That's the first 2 files. Ask again for more.", card["note"])
            self.ui.on_click("go")
        self.assertEqual(self.ui.view()["rows"][0]["why"], "That was the first batch; ask again for more.")

    def test_voice_never_approves_it(self) -> None:
        paths = self.temp_files()
        self.request("clear_temp", "clear")
        self.assertTrue(self.ui.take_spoken("yes"))
        self.assertFalse(self.ui.take_spoken("clear temp files"))
        self.assertTrue(self.ui.take_spoken("go ahead"))
        self.assertEqual(self.sets(), [])
        self.assertTrue(all(self.fake.disk.exists(path) for path in paths))

    def test_the_logs_carry_no_name_or_path(self) -> None:
        paths = self.temp_files()
        self.fake.in_use.add(paths[1])
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.request("clear_temp", "clear")
            self.ui.on_click("go")
            self.ui.on_click("undo")
        text = "\n".join(record.getMessage() for record in logs.records).casefold()
        for word in ("a.tmp", "b.tmp", "c.tmp", "appdata", "owner", "temp\\", "users"):
            self.assertNotIn(word, text)


class BrightnessUiTests(Part5UiCase):
    def test_the_card_has_a_row_per_monitor_and_says_the_silent_one_cannot_be_set(self) -> None:
        card = self.request("brightness", "up", "turn the brightness up")
        assert card is not None
        self.assertEqual((card["state"], card["title"]), ("waits", "Brightness up"))
        self.assertEqual([(row["n"], row["what"], row["from"], row["to"], row["state"], row["why"]) for row in card["rows"]],
                         [(1, "Monitor 1", "60%", "80%", "ticked", ""),
                          (0, "Monitor 2", "No answer", "", "unticked", "Your monitor doesn't take brightness commands")])
        self.assertEqual(self.host.said, ["Brightness up is one change, sir. On the card."])
        self.assertEqual(self.sets(), [])
        self.valid()

    def test_go_sets_it_and_undo_sets_it_back(self) -> None:
        self.request("brightness", "70")
        self.ui.on_click("go")
        card = self.ui.view()
        self.assertEqual((card["state"], card["title"]), ("done", "Brightness is 70%"))
        self.assertEqual(self.fake.monitors, [70, None])
        self.assertEqual([row["state"] for row in card["rows"]], ["done", "unticked"])
        self.valid()
        self.ui.on_click("undo")
        self.assertEqual(self.fake.monitors, [60, None])
        self.assertEqual([(row["state"], row["from"], row["to"]) for row in self.ui.view()["rows"]],
                         [("back", "70%", "60%")])
        self.valid()

    def test_a_monitor_that_does_not_stick_says_so(self) -> None:
        self.fake.stuck.add("set_monitor_level")
        self.request("brightness", "down")
        self.ui.on_click("go")
        card = self.ui.view()
        self.assertEqual(card["state"], "partial")
        self.assertEqual(card["rows"][0]["why"], "Windows didn't keep the change. Try again.")

    def test_no_monitor_that_answers_is_an_info_card_with_the_display_page_one_click_away(self) -> None:
        self.fake.monitors = [None]
        card = self.request("brightness", "up", "turn the brightness up")
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"]),
                         ("info", "Brightness up", "Can't change it from here"))
        self.assertEqual(card["lead"], settings_ui.INFO_DISPLAY_LEAD)
        self.assertEqual([(row["state"], row["what"]) for row in card["rows"]],
                         [("step", "Your monitor doesn't take brightness commands")])
        self.assertEqual([(act["key"], act["words"]) for act in card["acts"]],
                         [("open_page", "Open that page"), ("not_now", "Not now")])
        self.assertEqual(self.host.said, ["I can't change that from here, sir."])
        self.assertEqual(self.fake.opened, [])                                    # nothing opens until the click
        self.assertTrue(self.ui.take_spoken("yes"))
        self.assertEqual(self.host.said[-1], "It's on the card, sir. Click Open that page.")
        self.assertEqual(self.fake.opened, [])
        self.valid()
        self.assertTrue(self.ui.on_click("open_page"))
        self.assertEqual((self.fake.opened, self.ui.card_state()), (["display"], "opened"))
        self.assertEqual(self.sets(), [])

    def test_a_percent_the_library_does_not_have_makes_no_card(self) -> None:
        self.ui.on_route("brightness", "75", "set brightness to 75")
        self.assertIsNone(self.ui.view())
        self.assertEqual(self.host.said, ["I can't change that one, sir."])
        self.assertEqual(self.fake.methods(), [])

    def test_all_three_recipes_pass_the_frame_checker_at_every_step(self) -> None:
        self.temp_files()
        for recipe, value in (("startup_apps", "list"), ("startup_apps", "off:alpha sync"), ("clear_temp", "clear"),
                              ("brightness", "up")):
            with self.subTest(recipe=recipe, value=value):
                self.assertIsNotNone(self.request(recipe, value))
                self.valid()
                if self.ui.view()["rows"][0]["state"] == "unticked":
                    self.ui.on_click("tick:1", True)
                self.ui.on_click("go")
                self.valid()
                self.ui.on_click("undo")
                self.valid()
                self.ui._drop("test")                                                 # noqa: SLF001
                self.fake.monitors = [60, None]


# --------------------------------------------------------------------------
# Part 5, stage B: the card that was on screen comes back after a restart
# --------------------------------------------------------------------------

class RestartCase(Part5UiCase):
    """Two SettingsUi over the same folders and the same pretend PC: the one that closes and the one that starts."""

    def make_ui(self, **options: Any) -> settings_ui.SettingsUi:
        ui = settings_ui.SettingsUi(self.host, backend_factory=lambda: self.fake,
                                    journal_folder=lambda: self.base / "journal", clock=lambda: self.now,
                                    watch=self.watch, inline=True, persist=True, **options)
        self.addCleanup(ui.shutdown)
        return ui

    def setUp(self) -> None:
        super().setUp()
        self.ui.shutdown()
        self.ui = self.make_ui()
        self.file = self.base / "journal" / "settings" / settings_ui.CARD_FILE

    def restart(self) -> settings_ui.SettingsUi:
        """The app closes and starts again: a new controller, nothing in memory but the files."""
        self.ui.shutdown()
        self.host = StubHost()
        self.ui = self.make_ui()
        self.changes = []
        self.ui.changed.connect(self.changes.append)
        self.ui.restore()
        return self.ui

    def kept(self) -> dict[str, Any]:
        return json.loads(self.file.read_text(encoding="utf-8"))


class RestartWaitsTests(RestartCase):
    def test_a_waiting_card_is_proposed_again_with_the_owners_ticks_and_nothing_is_changed(self) -> None:
        self.request("animations", "on")
        self.ui.on_click("tick:2", False)
        self.assertEqual(self.kept(), {"kind": "waits", "recipe": "animations", "value": "on", "ticks": [1]})
        old_run = self.ui._card.run_id                                             # noqa: SLF001
        self.restart()
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"]), ("waits", "Turn animations back on", "Waits for your OK"))
        self.assertEqual([(row["n"], row["state"]) for row in card["rows"]], [(1, "ticked"), (2, "unticked"), (0, "already")])
        self.assertNotEqual(self.ui._card.run_id, old_run)                           # noqa: SLF001 - made fresh
        self.assertEqual((self.host.said, self.host.shown, self.changes), ([], [], [True]))   # quiet, and Now brings it up
        self.assertEqual(self.sets(), [])                                          # never carried out by itself
        self.assertTrue(self.ui.take_spoken("yes"))                                # voice still never approves
        self.assertEqual(self.sets(), [])
        self.valid()

    def test_the_pc_is_read_again_so_a_row_that_is_now_fine_drops_out_of_the_ticks(self) -> None:
        self.request("animations", "on")
        self.fake.client = True                                                    # fixed by hand while Jarvis was closed
        self.restart()
        self.assertEqual([(row["n"], row["state"]) for row in self.ui.view()["rows"]], [(0, "already"), (2, "ticked"), (0, "already")])

    def test_when_everything_is_fine_by_then_nothing_comes_back_and_the_file_goes(self) -> None:
        self.request("animations", "on")
        self.fake.client = self.fake.minmax = True
        self.restart()
        self.assertIsNone(self.ui.view())
        self.assertFalse(self.file.exists())
        self.assertEqual(self.host.said, [])

    def test_the_list_card_comes_back_unticked_or_as_ticked(self) -> None:
        self.request("startup_apps", "list")
        self.ui.on_click("tick:2", True)
        self.restart()
        self.assertEqual([(row["n"], row["state"]) for row in self.ui.view()["rows"]],
                         [(1, "unticked"), (2, "ticked"), (3, "unticked"), (0, "unticked")])
        self.assertEqual(self.ui.view()["acts"][0], {"key": "go", "words": "Make these changes", "style": "go", "disabled": False})

    def test_what_is_kept_has_no_app_name_and_no_value_of_the_pc(self) -> None:
        self.request("startup_apps", "off:alpha sync")
        text = self.file.read_text(encoding="utf-8")
        self.assertEqual(self.kept(), {"kind": "waits", "recipe": "startup_apps", "value": "off:alpha sync", "ticks": [1]})
        self.assertNotIn("Alpha", text)                                            # (the owner's own words, in lower case)

    def test_a_card_put_away_is_not_kept(self) -> None:
        self.request("animations", "on")
        self.assertTrue(self.file.exists())
        self.ui.on_click("not_now")
        self.assertFalse(self.file.exists())
        self.restart()
        self.assertIsNone(self.ui.view())

    def test_a_keep_awake_card_that_waits_is_made_again_from_now(self) -> None:
        self.request("keep_awake", "2")
        self.now += 600
        self.restart()
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["rows"][0]["to"]), ("waits", "Stays awake until " + local_clock(START + 600 + 7200)))
        self.assertIsNone(self.fake.awake)


class RestartDoneTests(RestartCase):
    def test_a_done_card_comes_back_with_undo_and_undo_works(self) -> None:
        self.request("animations", "on")
        self.ui.on_click("go")
        self.assertEqual(self.kept()["kind"], "done")
        self.restart()
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"]), ("done", "Animations are back on", "Done · 2 of 2 checked"))
        self.assertEqual([row["state"] for row in card["rows"]], ["done", "done", "already"])
        self.assertEqual([act["key"] for act in card["acts"]], ["undo"])
        self.assertEqual((self.host.said, self.changes), ([], [True]))
        self.valid()
        self.assertTrue(self.ui.on_click("undo"))
        self.assertEqual(self.ui.card_state(), "undone")
        self.assertFalse(self.fake.client or self.fake.minmax)
        self.assertFalse(self.file.exists())                                       # an undone card is not kept
        self.restart()
        self.assertIsNone(self.ui.view())

    def test_a_done_startup_card_comes_back_with_its_rows(self) -> None:
        self.request("startup_apps", "list")
        for tick in ("tick:1", "tick:3"):
            self.ui.on_click(tick, True)
        self.ui.on_click("go")
        self.restart()
        card = self.ui.view()
        assert card is not None
        self.assertEqual((card["state"], card["title"], card["meta"]), ("done", "Startup apps changed", "Done · 2 of 2 checked"))
        self.assertEqual([(row["what"], row["state"]) for row in card["rows"]],
                         [("Alpha Sync", "done"), ("Gamma Notes", "unticked"), ("Beta Helper", "done"),
                          ("Delta Service", "unticked")])
        self.ui.on_click("undo")
        self.assertEqual(self.ui.card_state(), "undone")
        self.assertIsNone(self.fake.startup[0].flag)
        self.valid()

    def test_a_done_temp_card_comes_back_and_undo_restores_the_files(self) -> None:
        paths = self.temp_files()
        self.request("clear_temp", "clear")
        self.ui.on_click("go")
        self.restart()
        self.assertEqual(self.ui.card_state(), "done")
        self.ui.on_click("undo")
        self.assertTrue(all(self.fake.disk.exists(path) for path in paths))

    def test_a_card_whose_undo_days_have_passed_is_not_brought_back(self) -> None:
        self.request("animations", "on")
        self.ui.on_click("go")
        self.now += 8 * 86_400
        self.restart()
        self.assertIsNone(self.ui.view())
        self.assertFalse(self.file.exists())

    def test_a_done_card_whose_rows_the_journal_no_longer_has_as_done_is_not_brought_back(self) -> None:
        self.request("animations", "on")
        self.ui.on_click("go")
        control = self.ui._control()                                               # noqa: SLF001
        control.undo(self.ui._card.run_id)                                         # noqa: SLF001 - undone from somewhere else
        self.restart()
        self.assertIsNone(self.ui.view())
        self.assertFalse(self.file.exists())

    def test_a_keep_awake_hold_does_not_come_back(self) -> None:
        self.request("keep_awake", "2")
        self.ui.on_click("go")
        self.assertEqual(self.ui.card_state(), "done")
        self.assertFalse(self.file.exists())
        self.restart()
        self.assertIsNone(self.ui.view())

    def test_a_partial_card_comes_back_with_what_was_done(self) -> None:
        self.fake.stuck.add("set_minmax_animation")
        self.request("animations", "on")
        self.ui.on_click("go")
        self.assertEqual(self.ui.card_state(), "partial")
        self.restart()
        card = self.ui.view()
        assert card is not None
        self.assertEqual(card["state"], "done")
        self.assertEqual([act["key"] for act in card["acts"]], ["undo"])


class RestartGuidedTests(RestartCase):
    def test_a_guided_card_comes_back_as_it_was_and_opens_nothing(self) -> None:
        found = sr.settings_request("turn on night light")
        assert found is not None
        self.ui.on_route(found[0], found[1], "turn on night light")
        before = self.ui.view()
        assert before is not None
        self.restart()
        self.assertEqual(self.ui.view(), before)
        self.assertEqual((self.fake.opened, self.host.said), ([], []))
        self.assertTrue(self.ui.on_click("open_page"))
        self.assertEqual((self.fake.opened, self.ui.card_state()), (["nightlight"], "opened"))
        self.restart()
        self.assertEqual(self.ui.card_state(), "opened")                           # (opened once; not opened again)
        self.assertEqual(self.fake.opened, ["nightlight"])

    def test_an_off_limits_and_a_not_in_the_library_card_come_back(self) -> None:
        for words, state in (("turn off the firewall", "off_limits"), ("change my screen resolution", "info")):
            with self.subTest(words=words):
                found = sr.settings_request(words)
                assert found is not None
                self.ui.on_route(found[0], found[1], words)
                before = self.ui.view()
                self.restart()
                self.assertEqual((self.ui.card_state(), self.ui.view()), (state, before))
                self.ui.on_click("close" if "close" in self.acts() else "not_now")
                self.assertFalse(self.file.exists())

    def test_a_part_five_info_card_is_made_again(self) -> None:
        self.request("startup_apps", "off:zeta quasar")
        self.assertEqual(self.kept(), {"kind": "again", "recipe": "startup_apps", "value": "off:zeta quasar"})
        self.restart()
        self.assertEqual((self.ui.card_state(), self.ui.view()["lead"]), ("info", "I can't find zeta quasar in what starts with Windows."))
        self.assertEqual(self.host.said, [])

    def test_the_quiet_flip_card_and_a_do_not_disturb_answer_are_not_kept(self) -> None:
        self.fake.client = True
        self.ui.poll_now()
        self.fake.client = False
        self.ui.poll_now()
        self.assertEqual(self.ui.card_state(), "flip")
        self.assertFalse(self.file.exists())
        found = sr.settings_request("turn on do not disturb")
        assert found is not None
        self.fake.dnd = "on"
        self.ui.on_route(found[0], found[1], "turn on do not disturb")
        self.assertTrue(self.file.exists())
        self.ui.on_click("open_page")
        self.assertEqual(self.ui.card_state(), "done")                              # it already reads as asked
        self.assertFalse(self.file.exists())


class RestartSafetyTests(RestartCase):
    def test_a_damaged_file_is_ignored_removed_and_logged_as_a_kind_only(self) -> None:
        secret = "Pretend Private Words"
        for text in ("", "not json", "[]", "7", '{"kind":"waits"}', '{"kind":"bogus"}',
                     json.dumps({"kind": "waits", "recipe": "theme", "value": secret, "ticks": []}),
                     json.dumps({"kind": "waits", "recipe": "not_a_recipe", "value": "x", "ticks": []}),
                     json.dumps({"kind": "waits", "recipe": "theme", "value": "dark", "ticks": [True]}),
                     json.dumps({"kind": "waits", "recipe": "theme", "value": "dark", "ticks": [0]}),
                     json.dumps({"kind": "waits", "recipe": "theme", "value": "dark", "ticks": list(range(1, 200))}),
                     json.dumps({"kind": "again", "recipe": "startup_apps", "value": "off:" + secret * 20}),
                     json.dumps({"kind": "guided", "state": "opened", "route": "made_up", "value": "x", "at": 1}),
                     json.dumps({"kind": "guided", "state": "waits", "route": "sound", "value": "x", "at": 1}),
                     json.dumps({"kind": "done", "run": "../x", "recipe": "theme", "value": "dark", "made": 1, "at": 1,
                                 "ticks": [1], "rows": [{"n": 1, "key": "apps_theme", "before": "light", "after": "dark",
                                                         "path": "", "problem": ""}]}),
                     json.dumps({"kind": "done", "run": "set-abc", "recipe": "theme", "value": "dark", "made": 1, "at": 1,
                                 "ticks": [1], "rows": [{"n": 1, "key": "evil_key", "before": "a", "after": "b",
                                                         "path": "", "problem": ""}]}),
                     "x" * (settings_ui.MAX_CARD_BYTES + 5)):
            with self.subTest(text=text[:40]):
                self.file.parent.mkdir(parents=True, exist_ok=True)
                self.file.write_text(text, encoding="utf-8")
                with self.assertLogs("briefing_reader", level="DEBUG") as logs:
                    self.restart()
                    logger_line = "x"
                    logging.getLogger("briefing_reader").debug(logger_line)       # (keeps assertLogs happy when nothing logs)
                self.assertIsNone(self.ui.view())
                self.assertFalse(self.file.exists())
                self.assertNotIn(secret, "\n".join(record.getMessage() for record in logs.records))
                self.assertEqual(self.sets(), [])

    def test_a_card_already_on_screen_is_not_replaced_by_the_kept_one(self) -> None:
        self.request("animations", "on")
        kept = self.file.read_text(encoding="utf-8")
        self.ui.on_click("not_now")
        self.file.write_text(kept, encoding="utf-8")
        self.request("theme", "dark")
        self.ui.restore()
        self.assertEqual(self.ui.view()["title"], "Dark mode")

    def test_nothing_is_kept_unless_the_app_asks_for_it(self) -> None:
        plain = settings_ui.SettingsUi(self.host, backend_factory=lambda: self.fake,
                                       journal_folder=lambda: self.base / "journal", clock=lambda: self.now, inline=True)
        self.addCleanup(plain.shutdown)
        self.ui.shutdown()
        plain.on_route("animations", "on", "turn animations back on")
        self.assertIsNotNone(plain.view())
        self.assertFalse(self.file.exists())
        plain.start()                                                                # (and nothing is read either)
        self.assertEqual(plain.card_state(), "waits")

    def test_no_file_is_made_without_a_journal_folder_while_the_tests_run(self) -> None:
        bare = settings_ui.SettingsUi(self.host, backend_factory=lambda: self.fake, clock=lambda: self.now, inline=True,
                                      persist=True)
        self.addCleanup(bare.shutdown)
        bare.on_route("animations", "on", "x")
        self.assertIsNone(bare._card_file())                                         # noqa: SLF001 - the default folder refuses
        bare.restore()

    def test_the_file_is_written_atomically_and_changes_only_when_the_card_does(self) -> None:
        self.request("animations", "on")
        first = self.file.stat().st_mtime_ns
        self.ui.on_click("tick:1", True)                                            # no change in what is kept
        self.assertEqual(self.file.stat().st_mtime_ns, first)
        self.assertEqual([path.name for path in self.file.parent.iterdir() if path.suffix == ".tmp"], [])
        self.assertEqual(self.file.read_bytes().count(b"\n"), 1)
        self.assertNotIn(b"\r", self.file.read_bytes())


if __name__ == "__main__":
    unittest.main()
