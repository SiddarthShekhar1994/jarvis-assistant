"""The MEETING screen in the real canvas page (live meeting helper part 4; the owner-approved "full flow" mock): board.js and
board.css drawing the "meeting" frame - the live captions, the ring round the canvas's own orb, the running notes, the cards
the call found (amber while they wait, green once kept), the summary after End call and the list of meetings - a real click
or key posting "meeting", a script's click dropped, a new card's buttons off for a fixed 700 ms, hostile words kept as text,
the page refusing what the protocol refuses, motion off leaving every state at rest with nothing hidden. One probe, run in
a process of its own (tests/board_probe.py's "meeting" case, started by tests.test_board_lockdown._run; the bodies are made
by briefing_reader.meeting_frames through tests/board_meeting_probe.py) so QtWebEngine never starts inside the shared unittest
process. Every name is invented. The protocol and the builder are in tests/test_meeting_frames.py.

The static tests at the end read board.js and board.css (no engine): the page's lists are Python's, and the screen's motion
rules keep the house rules (only under motion on, x --k, only transform and opacity, nothing endless on a hidden page).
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
    case, report, failure = _run("meeting")
    if report is None:                          # a machine that is busy: once more
        case, report, failure = _run("meeting")
    if report is None:
        FAILURE.append(failure)
    else:
        REPORT.update(report)


def luminance(colour: list[int]) -> float:
    def channel(value: float) -> float:
        value /= 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(colour[0]) + 0.7152 * channel(colour[1]) + 0.0722 * channel(colour[2])


def contrast(front: list[int], back: list[int]) -> float:
    high, low = sorted((luminance(front), luminance(back)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def visible(look: dict) -> list[dict]:
    return [button for button in look["buttons"] if not button["hidden"]]


@unittest.skipUnless(snapshot_engine.webengine_available(), "this PySide6 has no QtWebEngine 6.8+")
class MeetingPageTests(unittest.TestCase):
    def report(self) -> dict:
        if FAILURE:
            self.fail(f"probe meeting failed: {FAILURE[0]}")
        self.assertTrue(REPORT)
        return REPORT

    def test_the_page_has_no_screen_until_the_app_sends_one_and_a_meeting_button_asks_for_it(self) -> None:
        report = self.report()
        self.assertTrue(report["ready"])
        self.assertEqual(report["no_screen"], "null")
        buttons = report["buttons"]
        self.assertEqual(buttons[buttons.index("Code") + 1], "Meeting")             # next to Code
        self.assertEqual(report["go_meeting"], ["meeting"])                          # Enter on the button: go {to: "meeting"}
        self.assertTrue(all(report["protocol"]))                                     # every body the probe sent passed Python's check

    def test_the_live_call_has_the_strip_the_captions_the_notes_and_the_cards_where_the_mock_has_them(self) -> None:
        report = self.report()
        look = report["live"]
        self.assertEqual((look["phase"], look["root"]), ("live", "cd mt m-live"))
        self.assertEqual(look["where"], "Meeting // WEEKLY SYNC WITH ANA // Listening")
        self.assertTrue(look["clock"].startswith("17:4"), look["clock"])             # 17:40 and the seconds since the frame
        self.assertEqual((look["booked"], look["ticks"]), ("/ 30 min booked", ["5", "10", "15", "20", "25"]))
        self.assertEqual([mark[0] for mark in look["marks"]], ["mt-mk n in", "mt-mk ok in", "mt-mk n in", "mt-mk wait in"])
        self.assertEqual(look["strip"], [28, 62, 1384, 48])
        end = [button for button in visible(look) if button["key"] == "end_call"][0]
        self.assertEqual(end["box"][3], 44)
        self.assertTrue(28 <= end["box"][0] and end["box"][0] + end["box"][2] <= 28 + 1384)    # in the strip
        cap = look["cap"]
        self.assertEqual((cap["open"], cap["device"], cap["foot"], cap["box"]),
                         (True, "GPU", "No audio file. Words stay on this PC.", [28, 116, 430, 598]))
        last = cap["lines"][-1]
        self.assertEqual((last["who"], last["text"]), ("Others", "Tuesday at three works for me.Calendar"))     # (its chip)
        self.assertIn("cur", last["cls"])                                            # the newest line has its cursor
        self.assertIn("flag", last["cls"])                                           # a card came from it
        todo_line = [row for row in cap["lines"] if row["text"].startswith("Sure")][0]
        self.assertIn("flag kept", todo_line["cls"])                                 # its card was kept: green
        self.assertEqual(look["notes"]["box"], [480, 440, 448, 274])                 # under the orb (the mock's 478 / 440)
        self.assertEqual(look["notes"]["reach"], "Up to 08:30")
        self.assertEqual(look["notes"]["chunks"], 3)
        self.assertEqual([row["text"] for row in look["notes"]["groups"]["todos"]], ["You: send Ana the deck by FriIn to-dos"])
        self.assertEqual((look["col"]["title"], look["col"]["count"], look["col"]["box"]),
                         ("Agreed in this call", "1 waiting", [950, 116, 462, 598]))
        self.assertEqual(look["found"], "Found 2")
        self.assertTrue(look["say"])                                                 # the "text only during a call" tag
        self.assertEqual(look["orb"], [720, 430])
        self.assertEqual(report["live_orb"]["centre"], [704, 269.9])                 # up in the middle, between the columns
        self.assertEqual(report["live_orb"]["size"], 0.42)
        self.assertIn("meeting-on", report["live_root"])

    def test_the_kept_card_is_green_with_undo_and_the_waiting_one_is_amber_with_three_buttons(self) -> None:
        report = self.report()
        kept, waiting = report["live"]["cards"]
        self.assertEqual((kept["cls"], kept["head"], kept["at"]), ("cd-fr mt-card open todo kept", "Kept // To-do", "at 08:12"))
        self.assertEqual(kept["mini"], "Send Ana the deckTo-do added · due Fri 4 Dec")
        self.assertEqual([b["text"] for b in kept["buttons"] if not b["hidden"]], ["Undo"])
        self.assertEqual(kept["box"], [950, 144, 462, 92])
        self.assertEqual((waiting["cls"], waiting["head"], waiting["at"]),
                         ("cd-fr mt-card open calendar waiting", "Needs your OK // Calendar", "at 17:40"))
        self.assertEqual(waiting["title"], "Follow-up call · Tue 8 Dec")
        self.assertEqual(waiting["free"], "3:00 to 3:30 PM · you’re free then")
        self.assertEqual(waiting["chk"], {"on": False, "checked": "false", "hidden": False, "text": "Invite Ana too"})
        acts = [b for b in waiting["buttons"] if b["key"] and not b["hidden"]]
        self.assertEqual([(b["key"], b["text"], b["box"][3]) for b in acts],
                         [("keep", "Add to my calendar", 44), ("not_this", "Not this", 44)])
        self.assertEqual(sum(1 for beam in report["live"]["beams"] if beam), 2)      # the amber beam: line to the orb to the card
        self.assertEqual(report["live_card_in"]["cards"][-1]["free"], waiting["free"])

    def test_a_new_card_glitches_in_with_its_buttons_off_for_700_ms_and_a_click_inside_asks_nothing(self) -> None:
        report = self.report()
        card = report["live_card_in"]["cards"][-1]
        self.assertIn("boot", card["cls"])
        self.assertTrue(all(button["disabled"] for button in card["buttons"]))
        self.assertIn("cd-glitch", " ".join(report["live_glitch"]))
        self.assertEqual(report["live_card_in"]["shocks"], 3)                         # the orb's amber ring, twice, and the notes'
        self.assertEqual(report["guard_first_press"], [])
        self.assertFalse(any(button["disabled"] for button in report["live"]["cards"][-1]["buttons"] if button["key"]))
        # (the old cards' buttons are off too while a card has just come: the list moved under the pointer)
        self.assertEqual(report["guard_new"], [["c1", [True] * 3], ["c2", [True] * 4], ["c4", [True] * 3]])
        self.assertEqual(report["guard_new_press"], [])
        self.assertEqual(report["press_second"], [["meeting", "keep", "c4"]])

    def test_the_motion_of_the_mock_plays_with_motion_on(self) -> None:
        report = self.report()
        moving = " ".join(report["live_glitch"] + report["more_moving"] + report["ending_moving"] + report["saved_sliding"]
                          + report["live_moving"])
        for name in ("cd-blink", "mt-draw", "mt-run", "cd-shock", "mt-flag", "cd-rise", "mt-word", "mt-type", "cd-fill",
                     "mt-slidein"):
            self.assertIn(name, moving, name)
        self.assertEqual(report["ending_running"]["stopwatch"], True)                # (the stopwatch counts only with motion on)
        self.assertTrue(report["live"]["running"]["bars"])
        self.assertEqual(report["kept_now"]["stamp"], True)                          # "Added" stamped on the kept card ...
        self.assertEqual(report["kept_now"]["ghosts"], 1)                            # ... a glowing box flies to the notes ...
        self.assertEqual(report["kept_now"]["shocks"], 1)                            # ... a green ring leaves the orb
        self.assertIn("kept", report["kept_now"]["cls"])
        self.assertEqual(report["kept_later"], {"stamp": False, "ghosts": 0})        # (and all of it goes again)

    def test_a_new_line_rises_and_the_notes_grow_with_the_newest_bright_and_a_beam_to_them(self) -> None:
        report = self.report()
        look = report["more_lines"]
        self.assertEqual(look["cap"]["lines"][-1]["text"], "Let me write that down while we talk.")
        self.assertIn("new", look["cap"]["lines"][-1]["cls"])
        self.assertNotIn("cur", look["cap"]["lines"][-2]["cls"])                     # the cursor moved on
        groups = look["notes"]["groups"]
        self.assertEqual([(row["text"], "nw" in row["cls"].split()) for row in groups["decided"]],
                         [("Meet again Tuesday at 3", True)])                        # the latest update is the bright one
        self.assertFalse(any("nw" in row["cls"].split() for row in groups["topics"]))
        self.assertEqual(sum(1 for beam in look["beams"] if beam), 4)                # amber (2) and cyan (2) at once
        self.assertEqual(sum(1 for beam in report["more_later"] if beam), 2)         # the cyan one runs only a few seconds

    def test_listening_trouble_is_said_in_plain_words(self) -> None:
        report = self.report()
        self.assertEqual(report["trouble"]["where"], "Meeting // WEEKLY SYNC WITH ANA // Speech add-on missing")
        self.assertEqual((report["trouble"]["lag"], report["trouble"]["root"]), ("Lag 4.2 s", "cd mt m-live m-trouble"))
        self.assertEqual(report["trouble_failing"], "Meeting // WEEKLY SYNC WITH ANA // Not hearing the call")

    def test_after_end_call_the_summary_streams_in_then_stands_whole_and_the_email_card_waits(self) -> None:
        report = self.report()
        ending = report["ending"]["sum"]
        self.assertEqual((ending["state"], ending["done"]), ("Writing", False))
        self.assertEqual(ending["ov"], "The pilot looks good and sign-ups are up again, mostly from the new")
        self.assertEqual((ending["decided"], ending["open_q"], ending["actions"]), ([], [], []))
        self.assertFalse(any(button["key"] in protocol.MEETING_ACTS for button in visible(report["ending"])))   # (no button yet)
        look = report["done_after"]
        summary = look["sum"]
        self.assertEqual((summary["head"], summary["title"], summary["state"], summary["done"], summary["sw"]),
                         ("Summary // Call ended · 32 min", "Weekly sync with Ana", "Done", True, "8.4"))
        self.assertTrue(summary["ov"].startswith("The pilot looks good and sign-ups are up again"))
        self.assertEqual([row[0] for row in summary["decided"]], ["Meet again on Tuesday at 3, after the review",
                                                                   "Keep the new sign-up page as it is"])
        self.assertEqual([row[0] for row in summary["open_q"]], ["Who presents at the review next Thursday",
                                                                  "Weekly or monthly numbers in the deck"])
        self.assertEqual(len(summary["actions"]), 3)
        self.assertIn("In your to-dos", summary["actions"][0][0])
        self.assertIn("Waiting for your click", summary["actions"][2][0])
        self.assertTrue(all("on" in row[1].split() for key in ("decided", "open_q", "actions") for row in summary[key]))
        self.assertEqual(summary["box"], [28, 116, 900, 598])
        self.assertEqual(look["where"], "Meeting // WEEKLY SYNC WITH ANA // Call ended")
        self.assertEqual((look["clock"], look["fill"]), ("32:00", "scaleX(1)"))
        email = look["cards"][2]
        self.assertEqual((email["head"], email["at"], email["title"]), ("Needs your OK // Follow-up email", "from the summary",
                                                                         "Recap to Ana"))
        self.assertEqual(email["to"], "Ana|Emailed before|false")
        self.assertEqual(email["mail"], ["Subject: Today's sync, next steps", "Thanks for today. I'll send the deck by Friday,",
                                         "and I've put our follow-up in for Tuesday at 3."])
        self.assertEqual([(b["key"], b["text"]) for b in email["buttons"] if b["key"] in ("send", "edit", "not_this")],
                         [("send", "Send to Ana"), ("edit", "Edit"), ("not_this", "Not this")])
        self.assertEqual([c["cls"] for c in look["cards"][:2]], ["cd-fr mt-card open todo kept", "cd-fr mt-card open calendar kept"])
        self.assertEqual([(b["key"], b["text"]) for b in visible(look) if b["key"] in protocol.MEETING_ACTS],
                         [("open_transcript", "Open transcript"), ("delete_transcript", "Delete it now")])
        self.assertEqual(report["done_orb"]["centre"], [1328, 788])                  # the orb back in its corner
        self.assertEqual(report["done_orb"]["size"], 0.339)

    def test_the_saved_list_shows_the_new_meeting_first_and_the_keep_state(self) -> None:
        report = self.report()
        rows = report["saved_after"]["list"]["rows"]
        self.assertEqual([row["text"][:12] for row in rows], ["Weekly sync ", "Design revie", "Planning cal", "Budget check",
                                                               "Project kick"])
        self.assertIn("newr", rows[0]["cls"])
        self.assertNotIn("newr", rows[1]["cls"])
        self.assertEqual(rows[0]["d"], "Wed 2 Dec2:14 PM")
        self.assertEqual(rows[0]["text"], "Weekly sync with Ana32 minSummary2 kept1 waitingOn today's board")
        self.assertEqual(report["saved_after"]["list"]["foot"],
                         "Saved in briefing-reader\\meetings on this PC: transcript, notes, summary and cards. No audio. "
                         "Deletes itself on Fri 1 Jan unless you keep it.")
        self.assertIn("mt-slidein", " ".join(report["saved_sliding"]))
        self.assertEqual(report["saved_row_labels"][1], "Open Design review")
        kept = [button for button in report["saved_kept"] if button["key"] == "keep_transcript"][0]
        self.assertEqual((kept["text"], kept["disabled"]), ("Kept", True))
        idle = report["idle"]
        self.assertEqual((idle["where"], idle["tl_hidden"], idle["col"]["hidden"], idle["cap"]["open"]),
                         ("Meeting // No call", True, True, False))
        self.assertEqual(idle["list"]["foot"], "Nothing is recorded until you start a meeting and everyone knows.")
        self.assertEqual([button["key"] for button in visible(idle) if button["key"] in protocol.MEETING_ACTS],
                         ["open_meetings", "start"])
        self.assertEqual(report["idle_orb"]["centre"], [1328, 788])
        empty = report["idle_empty"]
        self.assertEqual((empty["none"], empty["rows"]), (True, []))

    def test_the_optional_why_field_beside_not_this_goes_with_that_press_only(self) -> None:
        report = self.report()
        field = report["why_field"]
        self.assertEqual((field["tag"], field["type"], field["placeholder"], field["label"]),
                         ("INPUT", "text", "Why? I'll remember", "Why? I'll remember"))    # the HUD card's own words
        self.assertEqual((field["max"], field["tab"], field["shown"], field["inside"], field["before"]),
                         (protocol.WHY_CAP, 0, True, True, True))      # capped as the protocol caps it; Tab reaches it
        self.assertEqual(field["count"], 1)                            # one card waits: one field, none on a kept card
        self.assertEqual(field["sig"], ["off", False])
        self.assertEqual(report["press_not_this_why"], [["not_this", ""]])         # nothing typed: no reason posted
        self.assertEqual(report["why_typed"], "never book my mornings")
        self.assertEqual(report["why_with_keep"], [["keep", ""]])                  # a Keep never carries the words
        self.assertEqual(report["why_with_not_this"],
                         [["meeting", "not_this", "c2"], ["not_this", "never book my mornings"]])
        self.assertTrue(report["why_keys_typed"].endswith("p pin Delete"))         # typing is the field's, not the board's
        self.assertEqual((report["why_after_escape"], report["why_escape_outs"]), ("", []))

    def test_a_real_click_posts_the_right_request_and_the_page_changes_nothing_itself(self) -> None:
        report = self.report()
        self.assertEqual(report["press_keep"], [["meeting", "keep", "c2"]])
        held = report["keep_held"]
        self.assertEqual(held["cls"], "cd-fr mt-card open calendar waiting")           # (the card is still the app's to change)
        self.assertTrue(all(b["disabled"] for b in held["buttons"]))
        self.assertIn("held", [b["cls"] for b in held["buttons"] if b["key"] == "keep"][0].split())
        self.assertEqual(report["press_while_held"], [])                               # a second press waits for the app
        self.assertFalse(any(b["disabled"] for b in report["released"] if b["key"] or b["text"].startswith("Invite")))
        self.assertEqual(report["edit_on_calendar"], 0)                               # no Edit without an editor
        self.assertEqual(report["press_not_this"], [["meeting", "not_this", "c2"]])
        self.assertEqual(report["press_undo"], [["meeting", "undo", "c1"]])
        self.assertEqual(report["press_stop_listening"], [["meeting", "stop_listening", ""]])
        self.assertEqual(report["press_end_call"], [["meeting", "end_call", ""]])
        self.assertEqual(report["press_edit_key"], [["meeting", "not_this", "c2"]])    # Enter on the focused button
        self.assertEqual((report["focus_ring"]["outline"], "keys" in report["focus_ring"]["root"]), ("solid 2px", True))
        self.assertEqual(report["press_done"], [["meeting", "open_transcript", ""], ["meeting", "delete_transcript", ""]])
        self.assertEqual(report["press_send"], [["meeting", "send", "c3"]])
        self.assertEqual(report["press_undo_second"], [["meeting", "undo", "c2"]])
        self.assertEqual(report["done_disabled"], [["open_transcript", False], ["delete_transcript", True]])
        self.assertEqual(report["press_off"], [])                                      # a button that is off asks nothing
        self.assertEqual(report["press_saved"], [["meeting", "keep_transcript", ""], ["meeting", "open_meetings", ""],
                                                 ["meeting", "open:m2", ""]])
        self.assertEqual(report["press_start"], [["meeting", "start", ""]])

    def test_the_invite_tick_shows_at_once_and_is_asked_and_a_script_cannot_press_anything(self) -> None:
        report = self.report()
        self.assertEqual(report["press_invite_on"], [["meeting", "invite:on", "c2"]])
        self.assertEqual((report["invite_on"]["on"], report["invite_on"]["checked"]), (True, "true"))
        self.assertEqual(report["press_invite_off"], [["meeting", "invite:off", "c2"]])
        self.assertEqual((report["invite_off"]["on"], report["invite_off"]["checked"]), (False, "false"))
        self.assertEqual(report["script_click"], [])                                   # a script's click is not the owner's
        self.assertEqual(report["script_invite"]["checked"], "false")

    def test_motion_off_leaves_every_state_at_rest_with_nothing_hidden_and_nothing_running(self) -> None:
        report = self.report()
        self.assertEqual(set(report["off"]), {"idle", "live", "ending", "done", "saved"})
        rafs = set()
        for name, found in report["off"].items():
            self.assertEqual(found["motion"]["moving"], [], name)
            self.assertEqual(found["motion"]["hidden"], [], name)
            self.assertTrue(found["motion"]["off"], name)
            running = found["look"]["running"]
            self.assertFalse(running["bars"] or running["stopwatch"], name)            # nothing timed for the looks
            self.assertEqual(running["clock"], name == "live", name)                   # (only the call's clock, a second a tick)
            rafs.add(running["raf"])
        self.assertEqual(len(rafs), 1)                                                 # no frame request made with motion off
        done = report["off"]["done"]["look"]["sum"]
        self.assertEqual((done["state"], done["sw"], done["done"]), ("Done", "8.4", True))
        self.assertEqual(len(done["actions"]), 3)
        ending = report["off"]["ending"]["look"]["sum"]
        self.assertEqual((ending["state"], ending["sw"]), ("Writing", "8.4"))          # (the stopwatch stands at the app's number)
        self.assertEqual(report["off"]["saved"]["look"]["list"]["rows"][0]["cls"], "mt-row newr")
        self.assertIn("motion-off", report["off_root"])
        checked = 0
        for name, found in report["off"].items():
            for cls, front, back, size, text in found["contrast"]:
                checked += 1
                self.assertGreaterEqual(contrast(front, back), 4.5, (name, cls, size, text))
        self.assertGreater(checked, 300)

    def test_a_new_card_s_buttons_are_off_for_a_fixed_700_ms_with_motion_off_too(self) -> None:
        report = self.report()
        self.assertTrue(all(b["disabled"] for b in report["guard_off_early"]))
        self.assertEqual(report["guard_off_press"], [])
        self.assertFalse(any(b["disabled"] for b in report["guard_off_late"] if b["key"]))

    def test_other_window_sizes_keep_the_ring_between_the_columns_and_everything_in_the_window(self) -> None:
        report = self.report()
        self.assertEqual(len(report["sizes"]), 12)
        for name, found in report["sizes"].items():
            width, height = (int(part) for part in name.split("-")[0].split("x"))
            for cls, left, top, wide, tall in found["panel_boxes"]:
                if "mt-card" in cls:
                    continue                                                           # (the list scrolls: checked below)
                self.assertTrue(left >= 0 and left + wide <= width and top >= 0 and top + tall <= height, (name, cls))
            for card in found["cards"]:
                if "waiting" in card["cls"]:                                           # the card that asks is always in view
                    col = found["col"]["box"]
                    self.assertTrue(col[1] <= card["box"][1] and card["box"][1] + card["box"][3] <= col[1] + col[3], name)
            for key, left, top, wide, tall in found["buttons_boxes"]:
                self.assertGreaterEqual(tall, 44, (name, key))
                if top >= 116 and top + tall > 0:                                       # (a card scrolled out of its list is clipped)
                    self.assertTrue(left >= 0 and left + wide <= width, (name, key))
            if name.endswith("live"):
                ring, cap, col, notes = found["ring"], found["cap"]["box"], found["col"]["box"], found["notes"]["box"]
                self.assertGreater(ring[0], cap[0] + cap[2], name)
                self.assertLess(ring[0] + ring[2], col[0], name)
                self.assertLessEqual(ring[1] + ring[3], notes[1], name)                 # the notes start under the ring
                self.assertGreaterEqual(ring[1], 62 + 48, name)                         # ... which starts under the strip

    def test_hostile_words_stay_text(self) -> None:
        report = self.report()
        dom = report["hostile_dom"]
        self.assertEqual(dom["tags"], [])
        self.assertTrue(dom["pwned"])
        self.assertTrue(dom["text"])                                                     # the markup is on the screen, as words
        self.assertFalse(dom["attrs"])

    def test_the_page_refuses_what_the_protocol_refuses(self) -> None:
        report = self.report()
        self.assertGreaterEqual(len(report["refused"]), 30)
        for name, count in report["refused"].items():
            self.assertEqual(count, 1, name)                                             # one drop each, the screen untouched
        self.assertEqual(report["where_after_refusals"][0], report["where_after_refusals"][1])
        self.assertEqual(report["dropped"]["shape"], len(report["refused"]))

    def test_the_app_takes_the_screen_away_and_the_board_and_the_orb_come_back(self) -> None:
        report = self.report()
        self.assertEqual(report["removed"], "null")
        self.assertNotIn("meeting-on", report["removed_root"])
        self.assertEqual((report["removed_orb"]["size"], report["removed_orb"]["centre"]), (0.998, [720, 430.2]))

    def test_the_probe_left_no_engine_child_behind(self) -> None:
        report = self.report()
        self.assertEqual(report["children_end"], 0)
        self.assertFalse(report["profile_warning"])


class MeetingPageParityTests(unittest.TestCase):
    """No engine: the page's lists and caps are Python's, and the screen keeps the house rules."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.js = (ASSETS / "board.js").read_text(encoding="utf-8")
        cls.css = (ASSETS / "board.css").read_text(encoding="utf-8")
        cls.screen = cls.js[cls.js.index("the MEETING screen (live meeting helper part 4"):cls.js.index("function apply(text)")]
        start = cls.css.rindex("/*", 0, cls.css.index("the MEETING screen (live meeting helper part 4"))
        cls.meeting_css = re.sub(r"/\*.*?\*/", "", cls.css[start:], flags=re.S)

    def mt_list(self, name: str) -> list[str]:
        found = re.search(rf"\b{name}: \[([^\]]*)\]", self.screen)
        self.assertIsNotNone(found, name)
        return re.findall(r"'([^']*)'", found.group(1))

    def test_the_page_s_lists_are_pythons(self) -> None:
        for name, values in (("phases", protocol.MEETING_PHASES), ("listening", protocol.MEETING_LISTENING),
                             ("devices", protocol.MEETING_DEVICES), ("who", protocol.MEETING_WHO),
                             ("flags", protocol.MEETING_FLAGS), ("kinds", protocol.MEETING_CARD_KINDS),
                             ("statuses", protocol.MEETING_STATUSES), ("markKinds", protocol.MEETING_MARK_KINDS),
                             ("markStatuses", protocol.MEETING_MARK_STATUSES), ("mailTags", protocol.MEETING_MAIL_TAGS),
                             ("actionTags", protocol.MEETING_ACTION_TAGS), ("tones", protocol.MEETING_TAG_TONES),
                             ("acts", protocol.MEETING_ACTS)):
            self.assertEqual(self.mt_list(name), list(values), name)

    def test_the_page_s_caps_are_pythons(self) -> None:
        found = re.search(r"var MT_CAPS = \{([^}]*)\}", self.screen).group(1)
        caps = {key: int(value) for key, value in re.findall(r"(\w+): (\d+)", found)}
        self.assertEqual(caps, {
            "lines": protocol.MEETING_LINES_CAP, "line": protocol.MEETING_LINE_CAP, "n": protocol.MEETING_LINE_N_MAX,
            "cards": protocol.MEETING_CARDS_CAP, "detail": protocol.MEETING_DETAIL_CAP, "quote": protocol.MEETING_QUOTE_CAP,
            "note": protocol.MEETING_NOTE_CAP, "busy": protocol.MEETING_BUSY_CAP, "guest": protocol.MEETING_GUEST_CAP,
            "to": protocol.MEETING_MAIL_TO_CAP, "subject": protocol.MEETING_MAIL_SUBJECT_CAP,
            "body": protocol.MEETING_MAIL_BODY_CAP, "markers": protocol.MEETING_MARKERS_CAP,
            "notes": protocol.MEETING_NOTES_CAP, "noteText": protocol.MEETING_NOTE_TEXT_CAP,
            "overview": protocol.MEETING_OVERVIEW_CAP, "item": protocol.MEETING_ITEM_CAP,
            "actions": protocol.MEETING_ACTIONS_CAP, "action": protocol.MEETING_ACTION_CAP,
            "actionMeta": protocol.MEETING_ACTION_META_CAP, "recent": protocol.MEETING_RECENT_CAP,
            "rowTags": protocol.MEETING_ROW_TAGS_CAP, "tag": protocol.MEETING_TAG_CAP, "date": protocol.MEETING_DATE_CAP,
            "lag": protocol.MEETING_LAG_MAX, "ms": protocol.MEETING_MS_MAX, "version": protocol.MEETING_VERSION_MAX,
            "minutes": protocol.MEETING_MINUTES_MAX, "seconds": protocol.TASK_SECONDS_MAX, "level": protocol.LEVEL_MAX,
            "day": protocol.DAY_MINUTES, "when": protocol.WHEN_CAP})

    def test_the_page_reads_every_key_python_does(self) -> None:
        keys = re.search(r"function checkMeeting\(d\) \{[^\[]*\[([^\]]*)\]", self.screen).group(1)
        self.assertEqual(re.findall(r"'(\w+)'", keys),
                         ["phase", "meeting", "title", "seconds", "booked", "listening", "lag_ms", "mic", "call", "device",
                          "audio_kept", "lines", "cards", "markers", "notes", "summary", "kept", "delete_on", "recent", "acts"])
        card = re.search(r"function mtCard\(card\) \{\s*var keys = \[([^\]]*)\]", self.screen).group(1)
        self.assertEqual(re.findall(r"'(\w+)'", card), ["id", "kind", "status", "title", "detail", "quote", "line", "at", "undo",
                                                        "note", "cal", "mail"])

    def test_the_card_keys_the_page_posts_are_pythons(self) -> None:
        posted = set(re.findall(r"cardPress\(rec, '([\w:]+)'", self.screen))
        posted |= set(re.findall(r"var primary = c\.kind === 'email' \? '(\w+)' : '(\w+)'", self.screen)[0])
        posted |= {"invite:on", "invite:off"}
        self.assertEqual(posted, set(protocol.MEETING_CARD_KEYS))
        self.assertEqual(len(re.findall(r"post\('meeting'", self.screen)), 2)           # a press, and the invite tick
        self.assertIn("'open:' + id", self.screen)                                      # the list's rows

    def test_only_a_real_click_or_key_asks_and_voice_has_no_button_and_nothing_takes_the_focus(self) -> None:
        self.assertIn("event.isTrusted === false", self.screen)
        for word in ("speak", "voice.approve", "recogn", "AudioContext", "new Audio", ".play(", ".focus(", "requestAnimationFrame("):
            if word == "requestAnimationFrame(":
                self.assertEqual(self.screen.count(word), 2)                               # a marker's pop only (two frames later)
                self.assertIn("if (K > 0 && ms.marksSeen)", self.screen)
                continue
            self.assertNotIn(word, self.screen, word)

    def test_the_guard_is_a_fixed_700_ms_that_never_follows_motion(self) -> None:
        self.assertIn("var MT_GUARD_MS = 700;", self.screen)
        guard = self.screen[self.screen.index("function mtGuarded"):self.screen.index("function mtRect")]
        self.assertIn("performance.now() < ms.guardUntil", guard)
        self.assertEqual(re.findall(r"\bK\b", guard), [])

    def test_every_animation_of_the_screen_is_under_motion_on_and_times_x_k(self) -> None:
        for selector, body in re.findall(r"([^{}@]+)\{([^{}]*)\}", self.meeting_css):
            if "animation" not in body or "@keyframes" in selector or re.search(r"animation:\s*none", body):
                continue
            for part in selector.split(","):
                self.assertIn(":root.canvas:not(.motion-off)", part, part.strip())
            self.assertIn("var(--k)", body, selector.strip())
            if "infinite" in body:
                for part in selector.split(","):
                    self.assertIn(":not(.page-hidden)", part, part.strip())              # nothing endless on a hidden page

    def test_every_transition_of_the_screen_is_times_x_k(self) -> None:
        for selector, body in re.findall(r"([^{}@]+)\{([^{}]*)\}", self.meeting_css):
            for transition in re.findall(r"transition:([^;]*);", body):
                for part in re.split(r",(?![^()]*\))", transition):
                    if part.strip().startswith("visibility 0s"):
                        continue                                                          # (the fold's hidden half goes after it closes)
                    self.assertIn("var(--k)", part, (selector.strip(), part))

    def test_what_the_screen_keyframes_move_is_transform_and_opacity_only_or_a_path_or_a_clip(self) -> None:
        for name, body in re.findall(r"@keyframes (mt-[\w-]+) \{(.*?)\}\s*(?=\n[@:.]|\Z)", self.meeting_css, re.S):
            properties = set(re.findall(r"([a-z-]+):", body))
            self.assertLessEqual(properties, {"transform", "opacity", "clip-path", "stroke-dashoffset", "offset-distance"}, name)

    def test_motion_off_draws_no_motion_only_marks_and_never_leaves_a_state_hidden(self) -> None:
        self.assertIn(":root.motion-off .mt-shock, :root.motion-off .mt-pulse { display: none; }", self.meeting_css)
        self.assertIn(":root.motion-off .si { opacity: 1; transform: none; }", self.meeting_css)
        self.assertIn(".mt-pulse {\n  display: none; position: absolute;", self.meeting_css)       # (a dot only when it runs)

    def test_the_assets_are_lf_only_and_the_screen_uses_no_markup_or_style_attribute(self) -> None:
        for name in ("board.js", "board.css"):
            self.assertNotIn(b"\r", (ASSETS / name).read_bytes(), name)
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "setAttribute('style'",
                          "new Function", "window.open", "location"):
            self.assertNotIn(forbidden, self.screen, forbidden)

    def test_the_screen_s_rules_are_scoped_to_it(self) -> None:
        for selector, body in re.findall(r"([^{}@]+)\{([^{}]*)\}", self.meeting_css):
            if selector.strip().startswith(("from", "to", "0%", "10%", "35%", "40%", "60%", "100%")):
                continue
            for part in selector.split(","):
                part = part.strip()
                self.assertTrue(re.search(r"\.mt\b|\.mt-|\.cd-btn\.press|\.cd-fr > \.mt-|\.si\b|^:root\.canvas(\.meeting-on)? ",
                                          part), part)


if __name__ == "__main__":
    unittest.main()
