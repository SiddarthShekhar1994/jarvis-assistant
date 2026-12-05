"""The MEETING screen's frames (live meeting helper part 4): board.protocol's "meeting" kind and its "meeting" request (every
key present, the summary only while the call is ending or done, a calendar part only on a calendar card and an email part only
on an email card, caption lines in order, ids once, at most one new row, buttons from a fixed list; a press names the frame and
a word of the screen, a card's word also names a card the frame holds, a row's word a meeting the frame lists), and
briefing_reader/meeting_frames.py - a MeetingScreen (the call as part 5's pipeline will hand it over) turned into that frame.
Pure and Qt-free apart from the stand-in board of the view test: no web engine here (the page is tests/test_board_meeting.py).
Every name is invented (Ana Lima, Ben Okafor, Cleo Park, Dev Rao, example.com).
"""

from __future__ import annotations

import dataclasses
import json
import unittest

from PySide6.QtWidgets import QApplication

from briefing_reader import meeting_frames as mf
from briefing_reader.board import protocol, view
from tests import board_fakes
from tests.board_meeting_probe import (calendar_card, email_card, ended, frame, idle, lines, live, recent, saved, summary,
                                       todo_card)
from tests.ui_fakes import fonts, settle

KNOWN = ("meeting", "f1")
BODY_REASONS = (protocol.R_FIELD, protocol.R_SHAPE)       # (a part of the wrong kind or shape)
MEETINGS = {"meeting": (frozenset({"c1", "c2", "c3"}), frozenset({"m1", "m2"}))}
_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_meeting_frames", "-platform", "offscreen"])
    fonts()


def checked(screen: mf.MeetingScreen) -> dict:
    return json.loads(protocol.check_message(frame(screen)).text)["body"]


def refused(message: dict) -> str:
    try:
        protocol.check_message(message)
    except protocol.Refused as caught:
        return caught.reason
    raise AssertionError("the message was not refused")


def sent(screen: mf.MeetingScreen) -> dict:
    return frame(screen)


def with_body(screen: mf.MeetingScreen, **changes) -> dict:
    message = frame(screen)
    message["body"] = dict(message["body"], **changes)
    return message


def screens() -> list[mf.MeetingScreen]:
    return [idle(), live(), ended("ending"), ended("done"), saved()]


class MeetingBodyTests(unittest.TestCase):
    def test_every_phase_is_accepted_and_comes_back_as_it_was_sent(self) -> None:
        for screen in screens():
            body = frame(screen)["body"]
            self.assertEqual(checked(screen), body, screen.phase)

    def test_every_key_must_be_there_and_no_other(self) -> None:
        good = frame(live())["body"]
        for key in good:
            self.assertIn(refused(dict(frame(live()), body={k: v for k, v in good.items() if k != key})), BODY_REASONS, key)
        self.assertIn(refused(with_body(live(), extra=1)), BODY_REASONS)
        for part, item in (("lines", good["lines"][0]), ("markers", good["markers"][0]), ("acts", good["acts"][0]),
                           ("cards", good["cards"][1])):
            for key in item:
                broken = {k: v for k, v in item.items() if k != key}
                self.assertIn(refused(with_body(live(), **{part: [broken]})), BODY_REASONS, (part, key))
            self.assertIn(refused(with_body(live(), **{part: [dict(item, extra=1)]})), BODY_REASONS, part)
        for key in good["notes"]:
            broken = {k: v for k, v in good["notes"].items() if k != key}
            self.assertIn(refused(with_body(live(), notes=broken)), BODY_REASONS, key)

    def test_the_summary_comes_only_with_ending_and_done(self) -> None:
        for screen in (idle(), live(), saved()):
            self.assertIsNone(frame(screen)["body"]["summary"], screen.phase)
            self.assertIn(refused(with_body(screen, summary=frame(ended("done"))["body"]["summary"])), BODY_REASONS)
        for phase in ("ending", "done"):
            self.assertIsNotNone(frame(ended(phase))["body"]["summary"])
            self.assertIn(refused(with_body(ended(phase), summary=None)), BODY_REASONS, phase)
        self.assertIn(refused(with_body(ended("done"), summary=dict(frame(ended("done"))["body"]["summary"], extra=1))),
                         BODY_REASONS)

    def test_a_calendar_part_only_on_a_calendar_card_and_an_email_part_only_on_an_email_card(self) -> None:
        good = frame(ended("done"))["body"]
        todo, calendar, email = good["cards"]
        self.assertEqual((todo["cal"], todo["mail"], calendar["mail"], email["cal"]), (None, None, None, None))
        for cards in ([dict(todo, cal=calendar["cal"])], [dict(calendar, cal=None)], [dict(calendar, mail=email["mail"])],
                      [dict(email, mail=None)], [dict(email, cal=calendar["cal"])], [dict(todo, mail=email["mail"])]):
            self.assertIn(refused(with_body(ended("done"), cards=cards)), BODY_REASONS, str(cards)[:60])
        no_guest = dict(calendar["cal"], guest="", invite=True)
        self.assertIn(refused(with_body(ended("done"), cards=[dict(calendar, cal=no_guest)])), BODY_REASONS)
        self.assertEqual(checked(ended("done", cards=[calendar_card("waiting", invite=True)]))["cards"][0]["cal"]["invite"], True)

    def test_caption_lines_are_in_order_once_and_twelve_at_most(self) -> None:
        good = frame(live())["body"]["lines"]
        self.assertIn(refused(with_body(live(), lines=[good[1], good[0]])), BODY_REASONS)
        self.assertIn(refused(with_body(live(), lines=[good[0], dict(good[1], n=good[0]["n"])])), BODY_REASONS)
        twelve = [dict(good[0], n=n) for n in range(12)]
        self.assertEqual(checked(live(lines=[]))["lines"], [])
        self.assertEqual(json.loads(protocol.check_message(with_body(live(), lines=twelve)).text)["body"]["lines"], twelve)
        self.assertEqual(refused(with_body(live(), lines=twelve + [dict(good[0], n=12)])), protocol.R_TOO_LONG)
        for bad in (dict(good[0], who="robot"), dict(good[0], flag="photo"), dict(good[0], partial=1), dict(good[0], at=-1),
                    dict(good[0], n=-1), dict(good[0], n=1.5)):
            self.assertNotEqual(refused(with_body(live(), lines=[bad])), "", str(bad))

    def test_counts_levels_and_lists_have_their_ranges(self) -> None:
        for change in ({"seconds": -1}, {"seconds": 86_401}, {"booked": -1}, {"mic": 101}, {"call": -1}, {"mic": 1.5},
                       {"lag_ms": 60_001}, {"lag_ms": True}, {"phase": "paused"}, {"listening": "asleep"}, {"device": "tpu"},
                       {"audio_kept": 1}, {"kept": "yes"}, {"meeting": "a b"}, {"cards": "x"}, {"markers": {}}):
            self.assertNotEqual(refused(with_body(live(), **change)), "", str(change))
        notes = frame(live())["body"]["notes"]
        for change in ({"upto": -1}, {"version": 100_000}, {"topics": ["x"] * 7}, {"todos": [{"text": "x", "kept": 1}]},
                       {"todos": [{"text": "x"}]}, {"open": [3]}):
            self.assertNotEqual(refused(with_body(live(), notes=dict(notes, **change))), "", str(change))
        self.assertIn(refused(with_body(live(), cards=[dict(frame(live())["body"]["cards"][0], line=-2)])), BODY_REASONS)

    def test_a_word_over_its_cap_is_refused_here_and_cut_by_the_builder(self) -> None:
        body = frame(live())["body"]
        for change in ({"title": "x" * 61}, {"delete_on": "d" * 17}):
            self.assertEqual(refused(with_body(live(), **change)), protocol.R_TOO_LONG, str(change)[:30])
        self.assertEqual(refused(with_body(live(), lines=[dict(body["lines"][0], text="x" * 241)])), protocol.R_TOO_LONG)
        self.assertEqual(refused(with_body(live(), cards=[dict(body["cards"][0], quote="q" * 161)])), protocol.R_TOO_LONG)
        self.assertEqual(refused(with_body(ended("done"), summary=dict(frame(ended("done"))["body"]["summary"],
                                                                       overview="o" * 901))), protocol.R_TOO_LONG)
        big = ended("done", title="t" * 90, summary=summary(overview="o" * 2000, decisions=("d" * 300,) * 9),
                    cards=[email_card(body="b" * 900, subject="s" * 300, to="n" * 200), todo_card(quote="q" * 400)])
        made = checked(big)
        self.assertLessEqual(len(made["title"]), protocol.TITLE_CAP)
        self.assertLessEqual(len(made["summary"]["overview"]), protocol.MEETING_OVERVIEW_CAP)
        self.assertLessEqual(len(made["summary"]["decided"]), protocol.MEETING_NOTES_CAP)
        self.assertLessEqual(max(len(item) for item in made["summary"]["decided"]), protocol.MEETING_ITEM_CAP)
        self.assertLessEqual(len(made["cards"][0]["mail"]["body"]), protocol.MEETING_MAIL_BODY_CAP)
        self.assertLessEqual(len(made["cards"][1]["quote"]), protocol.MEETING_QUOTE_CAP)

    def test_ids_are_unique_one_row_is_new_at_most_and_buttons_come_from_a_fixed_list_once(self) -> None:
        card = frame(live())["body"]["cards"][0]
        self.assertIn(refused(with_body(live(), cards=[card, dict(card)])), BODY_REASONS)
        self.assertEqual(refused(with_body(live(), cards=[dict(card, id="a b")])), protocol.R_ID)
        rows = frame(saved())["body"]["recent"]
        self.assertIn(refused(with_body(saved(), recent=[dict(rows[1], new=True), dict(rows[2], new=True)])), BODY_REASONS)
        self.assertIn(refused(with_body(saved(), recent=[rows[0], dict(rows[1], id=rows[0]["id"])])), BODY_REASONS)
        self.assertIn(refused(with_body(saved(), recent=[dict(rows[0], tags=[{"words": "x", "tone": "red"}])])),
                         BODY_REASONS)
        for acts in ([{"key": "launch", "disabled": False}], [{"key": "end_call", "disabled": False}] * 2,
                     [{"key": "end_call", "disabled": 0}], [{"key": "end_call"}]):
            self.assertNotEqual(refused(with_body(live(), acts=acts)), "", str(acts))
        self.assertEqual(protocol.MEETING_ACTS, ("end_call", "stop_listening", "open_transcript", "keep_transcript",
                                                 "delete_transcript", "open_meetings", "start"))

    def test_the_markers_and_the_cards_use_fixed_words(self) -> None:
        marks = frame(live())["body"]["markers"]
        self.assertEqual({mark["kind"] for mark in marks}, {"notes", "todo", "calendar"})
        for bad in ({"at": 1, "kind": "photo", "status": ""}, {"at": 1, "kind": "todo", "status": "done"},
                    {"at": -1, "kind": "todo", "status": ""}, {"at": 1, "kind": "todo"}):
            self.assertNotEqual(refused(with_body(live(), markers=[bad])), "", str(bad))
        card = frame(live())["body"]["cards"][0]
        for bad in (dict(card, status="done"), dict(card, kind="note"), dict(card, undo=1), dict(card, title="")):
            self.assertNotEqual(refused(with_body(live(), cards=[bad])), "", str(bad))
        self.assertEqual(protocol.MEETING_STATUSES, ("waiting", "kept", "not this", "undone", "failed"))
        for status in protocol.MEETING_STATUSES:
            self.assertEqual(checked(live(cards=[todo_card(status)]))["cards"][0]["status"], status)

    @staticmethod
    def worst(unit: str) -> mf.MeetingScreen:
        """A call that fills every cap, in the letter ``unit`` (an ASCII one is a byte, any other six)."""
        busy = tuple((13 * 60 + 10 * n, 13 * 60 + 10 * n + 5) for n in range(8))
        cards = [mf.ScreenCard(f"c{n}", kind, "waiting", title=unit * 70, detail=unit * 100, quote=unit * 200, line=n,
                               call_at=n, note=unit * 200, day="Tue 8 Dec", start_min=900, end_min=930, strip=(780, 1080),
                               busy=busy, clash=unit * 70, guest=unit * 30, invite=True, to=unit * 100, tag="new_recipient",
                               subject=unit * 150, body=(unit * 70 + " ↵ ") * 8, send_name=unit * 30)
                 for n, kind in enumerate(("todo", "calendar", "email", "todo", "calendar", "email"))]
        return mf.MeetingScreen(
            phase="done", meeting_id="m" * 40, title=unit * 70, seconds=86_399, booked=86_399, mic=1, call=1,
            lines=[mf.ScreenLine(n, "others", unit * 300, 99) for n in range(30)], cards=cards,
            markers=[mf.ScreenMarker(n, "calendar", "waiting") for n in range(30)],
            notes=mf.ScreenNotes(topics=(unit * 140,) * 9, decisions=(unit * 140,) * 9, todos=((unit * 140, True),) * 9,
                                 questions=(unit * 140,) * 9, upto=99, version=99_999),
            summary=mf.ScreenSummary(overview=unit * 1200, overview_done=True, decisions=(unit * 200,) * 9,
                                     decisions_done=True, actions=((unit * 100, unit * 80, "waiting"),) * 9,
                                     actions_done=True, questions=(unit * 200,) * 9, questions_done=True, since_ms=1,
                                     first_ms=1, full_ms=1),
            kept=True, delete_on=unit * 30,
            recent=[mf.ScreenMeeting(f"m{n}", unit * 20, unit * 20, unit * 70, 99, ((unit * 30, "ok"),) * 7, n == 0)
                    for n in range(9)])

    def test_the_worst_case_frame_in_plain_letters_fills_every_cap_and_fits_in_a_message(self) -> None:
        text = protocol.check_message(mf.from_live(self.worst("w"))).text
        self.assertLess(len(text), protocol.MESSAGE_CAP)
        body = json.loads(text)["body"]
        self.assertEqual((len(body["lines"]), len(body["cards"]), len(body["markers"]), len(body["recent"])),
                         (protocol.MEETING_LINES_CAP, protocol.MEETING_CARDS_CAP, protocol.MEETING_MARKERS_CAP,
                          protocol.MEETING_RECENT_CAP))
        self.assertEqual(len(body["lines"][0]["text"]), protocol.MEETING_LINE_CAP)

    def test_the_worst_case_in_a_script_outside_ascii_is_cut_to_fit_and_still_has_its_waiting_cards(self) -> None:
        for unit in ("é", "あ", "😀"):                  # six bytes a letter (an emoji: two letters)
            for phase in ("live", "done"):
                screen = dataclasses.replace(self.worst(unit), phase=phase,
                                             summary=self.worst(unit).summary if phase == "done" else None)
                message = mf.from_live(screen)
                text = protocol.check_message(message).text               # (it is not refused for its size)
                self.assertLessEqual(len(text), protocol.MESSAGE_CAP)
                body = json.loads(text)["body"]
                self.assertTrue(body["cards"])
                self.assertTrue(all(card["status"] == "waiting" for card in body["cards"]))
                self.assertTrue(body["lines"])
                self.assertEqual(body["lines"][-1]["n"], 29)               # the newest words stay

    def test_a_small_call_in_any_script_is_not_cut(self) -> None:
        screen = live(title="あいう", lines=[mf.ScreenLine(1, "you", "こんにちは" * 6)])
        body = frame(screen)["body"]
        self.assertEqual(body["lines"][0]["text"], "こんにちは" * 6)
        self.assertEqual(len(body["cards"]), 2)


class MeetingRequestTests(unittest.TestCase):
    def request(self, payload: dict, meetings: dict | None = None) -> protocol.Request:
        return protocol.check_request("meeting", json.dumps(payload), KNOWN, (), MEETINGS if meetings is None else meetings)

    def test_the_screen_is_a_button_and_a_word_of_go(self) -> None:
        self.assertIn("meeting", protocol.CANVAS_BUTTONS)
        self.assertEqual(protocol.CANVAS_BUTTONS[protocol.CANVAS_BUTTONS.index("code") + 1], "meeting")
        self.assertEqual(protocol.check_request("go", '{"to":"meeting"}', KNOWN), protocol.Request("go", to="meeting"))

    def test_a_press_names_the_frame_and_a_word_of_the_screen(self) -> None:
        for key in protocol.MEETING_ACTS:
            self.assertEqual(self.request({"id": "meeting", "key": key}), protocol.Request("meeting", "meeting", key=key), key)
        self.assertEqual(self.request({"id": "meeting", "key": "open:m2"}), protocol.Request("meeting", "meeting", key="open:m2"))

    def test_a_card_s_word_names_a_card_the_frame_holds(self) -> None:
        for key in protocol.MEETING_CARD_KEYS:
            made = self.request({"id": "meeting", "key": key, "card": "c2"})
            self.assertEqual((made.kind, made.frame_id, made.key, made.card), ("meeting", "meeting", key, "c2"))
            for payload in ({"id": "meeting", "key": key}, {"id": "meeting", "key": key, "card": ""},
                            {"id": "meeting", "key": key, "card": "a b"}, {"id": "meeting", "key": key, "card": 3},
                            {"id": "meeting", "key": key, "card": "c9"}):         # c9: not a card of the frame the app sent
                with self.assertRaises(protocol.Refused, msg=str(payload)):
                    self.request(payload)

    def test_a_row_s_word_names_a_meeting_the_frame_lists(self) -> None:
        self.assertEqual(self.request({"id": "meeting", "key": "open:m1"}).key, "open:m1")
        for key in ("open:m9", "open:", "open:a b", "OPEN:m1", "open:m1 "):
            with self.assertRaises(protocol.Refused, msg=key):
                self.request({"id": "meeting", "key": key})

    def test_nothing_else_is_taken(self) -> None:
        for payload in ({"id": "meeting", "key": "launch"}, {"id": "meeting", "key": "end_call", "card": "c1"},
                        {"id": "meeting", "key": "open:m1", "card": "c1"}, {"id": "nope", "key": "end_call"},
                        {"id": "meeting", "key": 3}, {"id": "meeting"}, {"key": "end_call"},
                        {"id": "meeting", "key": "end_call", "x": 1}, {"id": "meeting", "key": "end_call "},
                        {"id": "meeting", "key": "Keep", "card": "c1"}, {"id": "meeting", "key": ["end_call"]}):
            with self.assertRaises(protocol.Refused, msg=str(payload)):
                self.request(payload)
        with self.assertRaises(protocol.Refused):                                    # (a frame that listed nothing)
            self.request({"id": "meeting", "key": "keep", "card": "c1"}, {})
        with self.assertRaises(protocol.Refused):
            protocol.check_request("meeting", json.dumps({"id": "meeting", "key": "keep", "card": "c1"}), KNOWN)

    def test_the_voice_has_no_word_for_a_card_and_every_card_word_is_a_click(self) -> None:
        self.assertEqual(protocol.MEETING_CARD_KEYS, ("keep", "undo", "not_this", "edit", "invite:on", "invite:off", "send"))
        for word in protocol.MEETING_ACTS + protocol.MEETING_CARD_KEYS:
            self.assertNotIn("voice", word)
            self.assertNotIn("speak", word)

    def test_the_ids_a_frame_names_are_its_cards_and_its_listed_meetings(self) -> None:
        cards, rows = protocol.meeting_ids(frame(saved())["body"])
        self.assertEqual((cards, rows), (frozenset({"c1", "c2", "c3"}), frozenset({"m1", "m2", "m3", "m4", "m5"})))
        self.assertEqual(protocol.meeting_ids(None), (frozenset(), frozenset()))
        self.assertEqual(protocol.meeting_ids({"cards": [3, {"x": 1}], "recent": "x"}), (frozenset(), frozenset()))


class BridgeAndViewTests(unittest.TestCase):
    def test_the_bridge_delivers_it_and_drops_the_rest(self) -> None:
        delivered: list[protocol.Request] = []
        from collections import Counter

        counts: Counter[str] = Counter()
        bridge = view.BoardBridge(known=lambda: KNOWN, deliver=delivered.append, counts=counts, meetings=lambda: MEETINGS)
        try:
            bridge.post("meeting", '{"id":"meeting","key":"keep","card":"c2"}')
            bridge.post("meeting", '{"id":"meeting","key":"keep","card":"c9"}')
            bridge.post("meeting", '{"id":"meeting","key":"end_call"}')
        finally:
            bridge.release()
            bridge.deleteLater()
        self.assertEqual(delivered, [protocol.Request("meeting", "meeting", key="keep", card="c2"),
                                     protocol.Request("meeting", "meeting", key="end_call")])
        self.assertEqual((counts["accepted:meeting"], counts["dropped:meeting"]), (2, 1))

    def test_the_view_remembers_what_each_meeting_frame_holds_and_hands_a_press_to_the_app(self) -> None:
        board = board_fakes.StandInBoard()
        self.addCleanup(board.shutdown)
        board.resize(640, 480)
        board.start()
        settle()
        pressed: list[list[str]] = []
        board.meetingRequested.connect(lambda frame_id, key, card: pressed.append([frame_id, key, card]))
        self.assertFalse(board.request("meeting", id="meeting", key="keep", card="c2"))      # no frame yet: no id known
        self.assertTrue(board.apply(frame(live())))
        self.assertTrue(board.request("meeting", id="meeting", key="keep", card="c2"))
        self.assertTrue(board.request("meeting", id="meeting", key="end_call"))
        self.assertFalse(board.request("meeting", id="meeting", key="keep", card="c3"))       # (c3 is not in a live frame)
        self.assertTrue(board.apply(frame(ended("done"))))
        self.assertTrue(board.request("meeting", id="meeting", key="send", card="c3"))
        self.assertTrue(board.apply(frame(saved())))
        self.assertTrue(board.request("meeting", id="meeting", key="open:m2"))
        self.assertFalse(board.request("meeting", id="meeting", key="open:m9"))
        board.apply({"type": "remove", "id": "meeting"})
        self.assertFalse(board.request("meeting", id="meeting", key="end_call"))
        self.assertEqual(pressed, [["meeting", "keep", "c2"], ["meeting", "end_call", ""], ["meeting", "send", "c3"],
                                   ["meeting", "open:m2", ""]])


class FromLiveTests(unittest.TestCase):
    def test_a_live_call_with_its_clock_levels_lines_cards_markers_and_buttons(self) -> None:
        made = checked(live())
        self.assertEqual((made["phase"], made["title"], made["seconds"], made["booked"], made["listening"], made["device"]),
                         ("live", "Weekly sync with Ana", 1060, 1800, "listening", "gpu"))
        self.assertEqual((made["mic"], made["call"], made["lag_ms"]), (35, 60, 0))              # levels as whole percents
        self.assertEqual([row["n"] for row in made["lines"]], list(range(1, 10)))
        self.assertEqual({row["n"]: row["flag"] for row in made["lines"] if row["flag"]}, {6: "todo", 9: "calendar"})
        self.assertEqual([(card["id"], card["kind"], card["status"]) for card in made["cards"]],
                         [("c1", "todo", "kept"), ("c2", "calendar", "waiting")])
        self.assertEqual(made["cards"][1]["cal"], {"day": "Tue 8 Dec", "start": 900, "end": 930, "from": 780, "to": 1080,
                                                   "busy": [{"start": 810, "end": 870}, {"start": 990, "end": 1050}],
                                                   "clash": "", "guest": "Ana", "invite": False})
        self.assertEqual(made["notes"]["todos"], [{"text": "You: send Ana the deck by Fri", "kept": True}])
        self.assertEqual([(mark["at"], mark["kind"], mark["status"]) for mark in made["markers"]],
                         [(312, "notes", ""), (492, "todo", "kept"), (727, "notes", ""), (1060, "calendar", "waiting")])
        self.assertEqual(made["acts"], [{"key": "end_call", "disabled": False}, {"key": "stop_listening", "disabled": False}])
        self.assertIsNone(made["summary"])
        self.assertEqual(mf.frame_meta(live()), "Listening")
        self.assertEqual(frame(live())["meta"], "Listening")

    def test_the_clock_comes_from_the_seconds_or_from_the_start_and_now(self) -> None:
        self.assertEqual(mf.from_live(live(seconds=None, started_at=100.0), now=1295.4)["body"]["seconds"], 1195)
        self.assertEqual(mf.from_live(live(seconds=None, started_at=None), now=5.0)["body"]["seconds"], 0)
        self.assertEqual(mf.from_live(live(seconds=7.9))["body"]["seconds"], 7)
        self.assertEqual(mf.from_live(live(seconds=-4))["body"]["seconds"], 0)

    def test_the_levels_show_only_while_the_call_is_live(self) -> None:
        for screen in (idle(mic=0.9, call=0.9), ended("done", mic=0.9, call=0.9), saved(mic=0.9)):
            self.assertEqual((frame(screen)["body"]["mic"], frame(screen)["body"]["call"]), (0, 0))
        self.assertEqual(frame(live(mic=2, call=-1))["body"]["mic"], 100)
        self.assertEqual(frame(live(mic=2, call=-1))["body"]["call"], 0)

    def test_the_newest_twelve_lines_stay_in_order_and_empty_ones_go(self) -> None:
        many = [mf.ScreenLine(n, "you" if n % 2 else "Others", f"line {n}", n * 3.5) for n in range(1, 31)]
        made = frame(live(lines=many + [mf.ScreenLine(31, "room", "   "), mf.ScreenLine(5, "you", "five again")]))["body"]["lines"]
        self.assertEqual([row["n"] for row in made], list(range(19, 31)))           # the newest twelve with words
        self.assertEqual(len(made), protocol.MEETING_LINES_CAP)
        self.assertTrue(all(row["text"].strip() for row in made))
        again = frame(live(lines=[mf.ScreenLine(2, "you", "two"), mf.ScreenLine(1, "you", "one"),
                                  mf.ScreenLine(2, "you", "two again")]))["body"]["lines"]
        self.assertEqual([(row["n"], row["text"]) for row in again], [(1, "one"), (2, "two again")])   # in order, the last word wins
        one = frame(live(lines=[mf.ScreenLine(1, "Others", "Hello", 2.9, flag="photo", partial=True),
                                mf.ScreenLine(2, "somebody", "Hi")]))["body"]["lines"]
        self.assertEqual(one, [{"n": 1, "who": "others", "text": "Hello", "at": 2, "flag": "", "partial": True},
                               {"n": 2, "who": "others", "text": "Hi", "at": 0, "flag": "", "partial": False}])

    def test_the_cards_cut_to_six_never_cut_one_that_waits_for_the_owner(self) -> None:
        cards = [todo_card("kept", id=f"k{n}", title=f"Kept {n}") for n in range(5)]
        cards += [calendar_card("waiting", id="w1"), todo_card("waiting", id="w2", title="Second"),
                  todo_card("waiting", id="w3", title="Third"), todo_card("kept", id="k5", title="Kept 5")]
        made = frame(live(cards=cards))["body"]["cards"]
        self.assertEqual(len(made), protocol.MEETING_CARDS_CAP)
        self.assertTrue({"w1", "w2", "w3"} <= {card["id"] for card in made})
        self.assertEqual([card["id"] for card in made], ["k3", "k4", "w1", "w2", "w3", "k5"])     # (found order kept)
        same = frame(live(cards=[todo_card("waiting", id="x", title="One"), todo_card("kept", id="x", title="Two")]))
        self.assertEqual([(card["id"], card["title"], card["status"]) for card in same["body"]["cards"]],
                         [("x", "Two", "kept")])                                              # the last word on a card wins
        junk = frame(live(cards=["x", None, mf.ScreenCard("", "todo", title="No id"), mf.ScreenCard("c1", "note", title="Kind"),
                                 mf.ScreenCard("c2", "todo", title="")]))["body"]["cards"]
        self.assertEqual(junk, [])

    def test_a_calendar_card_gets_a_strip_when_it_has_none_and_busy_times_stay_inside_it(self) -> None:
        card = calendar_card(strip=(0, 0), busy=((0, 2000), (500, 500), ("x", 1)))
        made = frame(live(cards=[card]))["body"]["cards"][0]["cal"]
        self.assertEqual((made["from"], made["to"]), (840, 1140))                              # an hour before, four after
        self.assertEqual(made["busy"], [{"start": 840, "end": 1140}])
        late = frame(live(cards=[calendar_card(strip=(0, 0), start_min=1400, end_min=1430)]))["body"]["cards"][0]["cal"]
        self.assertEqual((late["from"], late["to"]), (1320, 1440))
        clash = frame(live(cards=[calendar_card(clash="Team lunch", guest="", invite=True)]))["body"]["cards"][0]["cal"]
        self.assertEqual((clash["clash"], clash["guest"], clash["invite"]), ("Team lunch", "", False))   # no guest, no tick

    def test_the_buttons_of_each_phase_and_the_ones_that_cannot_work_now(self) -> None:
        keys = {screen.phase: [act["key"] for act in frame(screen)["body"]["acts"]] for screen in screens()}
        self.assertEqual(keys, {"idle": ["start", "open_meetings"], "live": ["end_call", "stop_listening"], "ending": [],
                                "done": ["open_transcript", "delete_transcript"],
                                "saved": ["keep_transcript", "open_meetings"]})
        off = frame(ended("done", disabled=frozenset({"delete_transcript"})))["body"]["acts"]
        self.assertEqual([(act["key"], act["disabled"]) for act in off],
                         [("open_transcript", False), ("delete_transcript", True)])

    def test_the_summary_streams_in_part_by_part_with_the_stopwatch(self) -> None:
        part = ended("ending", summary=mf.ScreenSummary(overview="The pilot looks", since_ms=2500, first_ms=0, full_ms=0))
        body = frame(part)["body"]["summary"]
        self.assertEqual((body["overview"], body["overview_done"], body["decided_done"], body["since_ms"], body["first_ms"],
                          body["full_ms"]), ("The pilot looks", False, False, 2500, 0, 0))
        whole = frame(ended("done"))["body"]["summary"]
        self.assertEqual((whole["overview_done"], whole["decided_done"], whole["actions_done"], whole["open_done"]),
                         (True, True, True, True))
        self.assertEqual(whole["actions"][2], {"text": "Recap email to Ana", "meta": "Written from this summary",
                                               "tag": "waiting"})
        self.assertEqual(frame(ended("done", summary=None))["body"]["summary"]["overview"], "")      # (a done call always has one)
        odd = frame(ended("done", summary=mf.ScreenSummary(actions=(("x", "y"), ("", "m", "todo"), ("Real", "m", "oops")))))
        self.assertEqual(odd["body"]["summary"]["actions"], [{"text": "Real", "meta": "m", "tag": ""}])

    def test_the_list_of_meetings_has_one_new_row_at_most_and_untitled_ones_are_named(self) -> None:
        rows = [mf.ScreenMeeting("a", "Wed", "2 PM", "", 3, (("Summary", "ok"), ("", "ok"), ("X", "red")), True),
                mf.ScreenMeeting("b", "Tue", "1 PM", "Second", 9999, (), True), mf.ScreenMeeting("a", "dup", "", "Again"),
                mf.ScreenMeeting("a b", "bad id", "", ""), "junk"]
        made = frame(saved(recent=rows))["body"]["recent"]
        self.assertEqual([(row["id"], row["title"], row["new"], row["minutes"]) for row in made],
                         [("a", "Meeting", True, 3), ("b", "Second", False, protocol.MEETING_MINUTES_MAX),
                          ("ab", "Meeting", False, 0)])
        self.assertEqual(made[0]["tags"], [{"words": "Summary", "tone": "ok"}, {"words": "X", "tone": ""}])
        nine = [mf.ScreenMeeting(f"x{n}", "Mon", "1 PM", f"Meeting {n}", 5) for n in range(9)]
        self.assertEqual(len(frame(saved(recent=nine))["body"]["recent"]), protocol.MEETING_RECENT_CAP)

    def test_the_orb_says_needs_while_a_card_waits_in_a_live_call(self) -> None:
        self.assertEqual(mf.orb_state(live()), "needs")
        self.assertEqual(mf.orb_state(live(cards=[todo_card("kept")])), "listening")
        self.assertEqual(mf.orb_state(ended("ending")), "thinking")
        self.assertEqual(mf.orb_state(ended("done")), "idle")                 # (the corner orb: the page shows the waiting card)
        self.assertEqual(mf.orb_state(idle()), "idle")
        self.assertEqual({mf.frame_meta(screen) for screen in screens()}, {"No call", "Listening", "Call ended", "Saved"})
        for state in {mf.orb_state(screen) for screen in screens()}:
            self.assertIn(state, protocol.ORB_STATES)

    def test_nothing_secret_and_nothing_odd_reaches_the_frame(self) -> None:
        secret = "sk-ant-0123456789abcdef0123"
        screen = live(title=f"Key {secret}", lines=[mf.ScreenLine(1, "you", f"my key is {secret}")],
                      cards=[todo_card("waiting", title=f"Send {secret}", quote=f"say {secret}", note=f"oops {secret}")],
                      notes=mf.ScreenNotes(topics=(f"topic {secret}",)))
        self.assertNotIn(secret, json.dumps(mf.from_live(screen)))
        odd = checked(live(title="Sync‮weekly", lines=[mf.ScreenLine(1, "you", "a\nb")]))
        self.assertNotIn("‮", odd["title"])
        self.assertNotIn("\n", odd["lines"][0]["text"])

    def test_odd_data_still_builds_a_frame_and_a_bad_frame_id_is_the_caller_s_mistake(self) -> None:
        odd = mf.MeetingScreen(phase="sleeping", seconds="x", booked="y", listening="z", mic="loud", call=float("nan"),
                               device="tpu", lines=None, cards=None, markers=None, recent=None, disabled=None)
        made = checked(odd)
        self.assertEqual((made["phase"], made["title"], made["seconds"], made["booked"], made["listening"], made["device"],
                          made["lines"], made["cards"], made["recent"]),
                         ("idle", "Meeting", 0, 0, "listening", "gpu", [], [], []))
        with self.assertRaises(ValueError):
            mf.from_live(live(), frame_id="bad id")

    def test_a_screen_never_shows_its_words_in_its_repr(self) -> None:
        text = repr(live()) + repr(todo_card()) + repr(lines(2)[0]) + repr(recent()[0])
        for word in ("Weekly sync", "deck", "Tuesday", "Ana"):
            self.assertNotIn(word, text)

    def test_the_frame_is_a_plain_tile_when_the_board_fell_back(self) -> None:
        from briefing_reader.board import glance

        layout = glance.tile_layout(frame(live()), 448)
        words = layout.words()
        self.assertIn("Listening", words)
        self.assertIn("Follow-up call", words)                                # a card that waits
        self.assertNotIn("Tuesday at three", words)                           # never the call's own words
        private = glance.tile_layout(frame(live()), 448, private=True).words()
        self.assertNotIn("Follow-up call", private)
        self.assertEqual(glance.GLYPHS["meeting"], "read_all")


class FrameShapeTests(unittest.TestCase):
    def test_the_frame_is_the_boards_own_shape_with_its_id_and_a_kind(self) -> None:
        message = json.loads(protocol.check_message(frame(live())).text)
        self.assertEqual((message["type"], message["id"], message["kind"], message["status"], message["pinned"],
                          message["closed"]), ("frame", "meeting", "meeting", "ok", False, False))
        self.assertEqual(frame(live(), "m2")["id"], "m2")
        self.assertIn("meeting", protocol.KINDS)


if __name__ == "__main__":
    unittest.main()
