"""The live meeting helper, part 5: the wiring (offscreen; fake audio devices, a fake live speech client, a fake Claude Code
(FakeRunner over recorded-shape fixtures), a fake Notion, a fake calendar, a stand-in board - nothing real is recorded,
heard, asked, written or sent). The start card's ticks, the refused start, a scripted call in fast time (captions, cards,
keep and undo and not this and the invite tick), End call (the transcript at once, the summary streamed overview first, the
follow-up email card in NEEDS YOUR OK and on the screen, Send with a NEW recipient), the summary off, the careful pass on a
worker, a silent Jarvis and a held wake word, Keep and Delete now, a call with the live helper off, and logs without words.
Every name is invented (Ana Lima, Ben Okafor, example.com)."""

from __future__ import annotations

import json
import logging
import tempfile
import threading
import unittest
import wave
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import meeting_audio as ma
from briefing_reader import meeting_cards as mcd
from briefing_reader import meeting_live_ui as mlu
from briefing_reader import meetings as mt
from briefing_reader import meetings_view as mv
from briefing_reader import ui, wake_ui
from briefing_reader.board import protocol
from briefing_reader.config import load_config
from briefing_reader.gcal import CalendarEvent
from briefing_reader.meeting_speech import Segment
from briefing_reader.talk_speech import Heard
from tests.ask_fakes import FakeRunner, fake_exe, stream, words_stream
from tests.meeting_fakes import Clock, FakeBackend, FakeTranscriber, tone
from tests.test_meeting_cards import DB, FakeCalendar, FakeNotion, notion_for
from tests.test_meeting_final import SUMMARY
from tests.test_meetings_app import FakeJob
from tests.ui_fakes import COMMAND, AppHarness, fonts, plan, settle, wait_for

_app: QApplication | None = None
LIVE_ON = "\n[meetings]\nenabled = true\nlive = true\n"
MEETINGS_ON = "\n[meetings]\nenabled = true\n"
MEMORY_ON = "\n[productivity]\nenabled = true\n"      # the memory store (a reason that is no rule is kept there)
START = datetime(2026, 12, 2, 14, 0)            # a Wednesday (local, naive: the fake clock's wall time)
MARKER = "zanzibarquokka"
TITLE = "Zanzibarquokka Budget Review"
GUESTS = ("Ana Lima", "Ben Okafor")
INVITE = (("Ana Lima", "ana@example.com"), ("Ben Okafor", "ben@example.com"))
PROMISE = "I'll send you the deck by Friday"
TUESDAY = "let's talk Tuesday at three"
CHAT = f"good morning everyone {MARKER}"
LEVELS = {PROMISE: 3001, TUESDAY: 3002, CHAT: 3003}


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_meeting_live_ui", "-platform", "offscreen"])
    fonts()


class Speech:
    """The warm live speech process, scripted: a piece whose loudest sample is a known level is heard as its words."""

    device = "gpu"

    def __init__(self) -> None:
        self.words = {level: text for text, level in LEVELS.items()}

    def understand(self, pcm: bytes) -> Heard:
        return Heard(True, self.words.get(ma.peak(pcm), ""), ms=120)

    def peek(self, pcm: bytes) -> str:
        return "one moment"

    def close(self) -> None:
        pass


class Board:
    """The board as the app sees it: every message must pass the page's own check."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.known: set[str] = set()

    def apply(self, message: dict[str, Any]) -> bool:
        protocol.check_message(message, tuple(self.known))     # a refused message raises: the test fails loudly
        self.sent.append(json.loads(json.dumps(message)))
        if message.get("type") == "frame":
            self.known.add(message["id"])
        elif message.get("type") == "remove":
            self.known.discard(message["id"])
        return True

    def frames(self) -> list[dict[str, Any]]:
        return [m for m in self.sent if m.get("type") == "frame"]

    def body(self) -> dict[str, Any]:
        return self.frames()[-1]["body"]


class Calendar(FakeCalendar):
    """The test_meeting_cards calendar, and the busy times the live checks read."""

    def __init__(self, *events: CalendarEvent) -> None:
        super().__init__()
        self.events = list(events)
        self.asked: list[tuple[datetime, datetime]] = []

    def list_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        self.asked.append((start, end))
        return list(self.events)


class Careful(FakeTranscriber):
    """The careful pass's transcriber: remembers the thread it ran on."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.threads: list[str] = []

    def transcribe(self, path: Path):
        self.threads.append(threading.current_thread().name)
        return super().transcribe(path)


class LiveBase(unittest.TestCase):
    def make(self, *runs: Any, live: bool = True, extra: str = "", ask_runs: Any = (), busy: Any = (),
             ask: bool = True) -> AppHarness:
        app = AppHarness(self, ask=ask, runs=ask_runs, config_extra=(LIVE_ON if live else MEETINGS_ON) + extra)
        app.reading(autoplay=False)
        self.app, self.c, self.reading = app, app.c, app.c.window.reading
        self.clock = Clock(START)
        self.backend = FakeBackend()
        self.board = Board()
        self.speech = Speech()
        self.notion = FakeNotion()
        self.calendar = Calendar(*busy)
        self.runner = FakeRunner(*runs)
        self.careful = Careful({"mic.wav": [Segment(0.5, 1.5, "Careful words")]})
        m = self.m = app.c.meetings
        m.threaded = False
        m._mono, m._now = self.clock.mono, self.clock.wall
        m.store._now = self.clock.wall
        m.stage.card.set_clock(self.clock.wall)
        m.backend_factory = lambda: (self.backend, "")
        m.audio_missing = lambda: ""
        m.speech_missing = lambda: ""
        m.process_factory = FakeJob
        m.ready_to_write = lambda: True
        FakeJob.jobs = []
        self.ui = u = app.c.meeting_live
        if u is not None:
            u.inline = True
            u._clock, u._now = self.clock.mono, self.clock.wall
            u.client_factory = lambda models, model, device: self.speech
            u.missing = lambda: ""
            u.runner, u.environ = self.runner, {}
            u.locate = lambda env: fake_exe(app.root)
            u.notion = notion_for(self.notion)
            u.calendar_for = lambda alias: self.calendar
            u._todo_database = lambda: DB
            u.board_getter = lambda: self.board
            u.transcriber_factory = lambda: self.careful
        m.start()
        return app

    def info(self, minutes: int = 30) -> mt.MeetingInfo:
        return mt.MeetingInfo(TITLE, START, START + timedelta(minutes=minutes), "e1", GUESTS, alias="personal",
                              invite=INVITE)

    def open_card(self, info: mt.MeetingInfo | None = None) -> mv.StartCard:
        if info is None:
            self.m.stage.record_button.click()
        else:
            self.m.open_start_card(info)
        settle()
        return self.m.stage.card

    def start(self, *, helper: bool = True, summarise: bool = False, keep: bool = False,
              info: mt.MeetingInfo | None = None) -> mt.MeetingRecord:
        card = self.open_card(info)
        card.tick.click()
        for tick, wanted in ((card.helper_tick, helper), (card.summary_tick, summarise), (card.keep_tick, keep)):
            if wanted:
                tick.click()
        card.start_button.click()
        settle()
        self.assertTrue(self.m.is_recording())
        return self.m.recorder.record

    def beat(self, mic: int = 0, call: int = 0) -> None:
        """One second of the call: what each side said (a level), the recorder's step, the worker's step, the screen."""
        self.clock.advance(1.0)
        self.backend.live(mt.MIC).feed(tone(1.0, mic))
        if self.m.recorder.record.kind == mt.KIND_CALL:
            self.backend.live(mt.LOOPBACK).feed(tone(1.0, call))
        self.m.recorder.tick()
        self.ui.step()
        self.ui.push()

    def say(self, words: str, *, others: bool = False, quiet: int = 1) -> None:
        for _ in range(1):
            self.beat(call=LEVELS[words]) if others else self.beat(mic=LEVELS[words])
        for _ in range(quiet):
            self.beat()

    def quiet(self, seconds: int = 3) -> None:
        for _ in range(seconds):
            self.beat()

    def two_cards(self) -> None:
        """Two promises, then a pause: the check finds a to-do and a calendar slot."""
        self.say(PROMISE)
        self.say(TUESDAY, others=True)
        self.quiet(3)

    def card_ids(self) -> dict[str, str]:
        return {card["kind"]: card["id"] for card in self.board.body()["cards"]}

    def press(self, key: str, card: str = "") -> bool:
        return self.ui.on_meeting("meeting", key, card)

    def stop(self) -> None:
        self.m.stop()
        settle()


class TicksTests(LiveBase):
    def test_the_ticks_show_only_with_live_on_and_always_open_unticked(self) -> None:
        self.make()
        card = self.open_card()
        for tick in (card.helper_tick, card.summary_tick, card.keep_tick):
            self.assertTrue(tick.isVisibleTo(card))
            self.assertFalse(tick.isChecked())
        self.assertEqual(card.helper_tick.text(), "Live helper: captions and cards")
        self.assertEqual(card.summary_tick.text(), "Summarise as we go")
        self.assertEqual(card.keep_tick.text(), "Also keep the audio for 7 days")
        self.assertIn("on the GPU", card.helper_note.text())
        self.assertIn("Every few minutes the new lines go to Claude", card.summary_note.text())
        self.assertEqual(card.keep_note.text(), "Off: no audio file is written.")
        card.tick.click()
        for tick in (card.helper_tick, card.summary_tick, card.keep_tick):
            tick.click()
        card.cancel_button.click() if hasattr(card, "cancel_button") else card.close_card()
        settle()
        again = self.open_card()
        for tick in (again.tick, again.helper_tick, again.summary_tick, again.keep_tick):
            self.assertFalse(tick.isChecked(), "never remembered")

    def test_the_card_names_the_cpu_and_a_local_only_summary(self) -> None:
        self.make(extra='device = "cpu"\nlive_claude = false\n')
        card = self.open_card()
        self.assertIn("on the CPU", card.helper_note.text())
        self.assertEqual(card.summary_note.text(),
                         "Cards come from the summary at the end; nothing goes to Claude during the call.")
        self.assertFalse(self.ui.claude_on())

    def test_with_live_off_the_card_is_as_it_was(self) -> None:
        self.make(live=False)
        card = self.open_card()
        for widget in (card.helper_tick, card.helper_note, card.keep_tick, card.keep_note):
            self.assertFalse(widget.isVisibleTo(card))
        self.assertIsNone(self.c.meeting_live)
        self.assertIsNone(self.m.live)

    def test_the_request_carries_the_ticks(self) -> None:
        self.make()
        asked: list[mt.StartRequest] = []
        card = self.open_card()
        card.startClicked.connect(asked.append)
        card.tick.click()
        card.helper_tick.click()
        card.keep_tick.click()
        card.start_button.click()
        self.assertEqual((asked[0].live_helper, asked[0].keep_audio, asked[0].summarise), (True, True, False))
        self.assertEqual((mt.StartRequest(mt.MeetingInfo(), True, START).live_helper,
                          mt.StartRequest(mt.MeetingInfo(), True, START).keep_audio), (False, False))


class StartTests(LiveBase):
    def test_start_is_refused_without_the_consent_tick(self) -> None:
        self.make()
        for bad in (None, "start", {"consent": True}):
            self.assertFalse(self.m.start_recording(bad))
        with self.assertRaises(mt.ConsentMissing):
            mt.StartRequest(mt.MeetingInfo(), False, START, live_helper=True)
        card = self.open_card()
        card.helper_tick.click()
        self.assertFalse(card.start_button.isEnabled())
        card._on_start()
        settle()
        self.assertFalse(self.m.is_recording())
        self.assertEqual(self.m.store.list(), [])
        self.assertEqual(self.board.sent, [])

    def test_a_missing_speech_model_or_add_on_refuses_the_start_with_a_plain_line(self) -> None:
        self.make()
        for code, words in (("addon", "faster-whisper"), ("model", "speech model")):
            self.ui.missing = lambda code=code: code
            card = self.open_card()
            card.tick.click()
            card.helper_tick.click()
            card.start_button.click()
            settle()
            self.assertFalse(self.m.is_recording(), code)
            self.assertEqual(self.m.store.list(), [], "nothing was recorded")
            self.assertTrue(card.problem_label.isVisibleTo(card))
            self.assertIn(words, card.problem_label.text())
            self.assertIn("never", card.problem_label.text())
            self.assertIn("Nothing was recorded", card.problem_label.text())
        self.assertEqual(self.board.sent, [])

    def test_the_record_and_the_recorder_carry_the_settings(self) -> None:
        self.make()
        record = self.start(helper=True, summarise=True, keep=True, info=self.info())
        saved = self.m.store.load(record.id)
        self.assertTrue(saved.live)
        self.assertTrue(saved.audio_kept)
        self.assertEqual(saved.live_settings, {"helper": True, "summarise": True, "model": "distil-large-v3",
                                               "claude": True})
        self.assertIsNotNone(self.m.recorder._tap)
        self.assertTrue(self.m.recorder.keep_audio)
        self.beat()
        self.assertTrue(self.m.store.audio_path(record.id, mt.MIC).is_file())
        self.stop()
        plain = self.start(helper=False, keep=False)
        self.assertFalse(self.m.recorder.keep_audio)
        self.assertEqual(self.m.store.load(plain.id).live_settings["helper"], False)
        self.beat()
        self.assertFalse(self.m.store.audio_path(plain.id, mt.MIC).exists(), "no audio file is written")
        self.stop()

    def test_with_live_off_the_start_and_stop_path_is_today(self) -> None:
        self.make(live=False)
        card = self.open_card()
        card.tick.click()
        card.start_button.click()
        settle()
        record = self.m.recorder.record
        self.assertFalse(record.live)
        self.assertTrue(record.audio_kept)
        self.assertIsNone(self.m.recorder._tap)
        self.assertEqual(self.m.recorder.keep_audio, True)
        self.backend.live(mt.MIC).feed(tone(2.0))
        self.m.recorder.tick()
        self.stop()
        saved = self.m.store.load(record.id)
        self.assertEqual(saved.status, mt.STATUS_TRANSCRIBING)
        self.assertEqual(len(FakeJob.jobs), 1, "the old writing down after Stop")
        self.assertEqual(self.board.sent, [])

    def test_the_screen_never_raises_or_focuses_the_window(self) -> None:
        self.make(stream("meeting_live_todo"))
        window = self.c.window
        with mock.patch.object(window, "raise_") as raised, mock.patch.object(window, "activateWindow") as activated, \
                mock.patch.object(window, "show") as shown, mock.patch.object(window, "setFocus") as focused:
            self.start()
            self.say(PROMISE)
            self.quiet(3)
            self.stop()
        for patched in (raised, activated, shown, focused):
            patched.assert_not_called()
        self.assertTrue(self.board.frames())


class CallTests(LiveBase):
    def test_a_scripted_call_shows_lines_a_to_do_a_calendar_card_and_the_timeline(self) -> None:
        self.make(stream("meeting_live_two"), busy=(CalendarEvent("Dentist", datetime(2026, 12, 8, 15, 15),
                                                                  datetime(2026, 12, 8, 16, 0)),))
        record = self.start(info=self.info())
        self.assertEqual(self.board.body()["phase"], "live")
        self.assertEqual(self.board.body()["lines"], [])
        self.assertEqual([a["key"] for a in self.board.body()["acts"]], ["end_call", "stop_listening"])
        self.say(PROMISE)
        self.say(TUESDAY, others=True)
        body = self.board.body()
        self.assertEqual([(line["who"], line["text"]) for line in body["lines"]],
                         [("you", PROMISE), ("others", TUESDAY)])
        self.quiet(3)
        body = self.board.body()
        kinds = {card["kind"]: card for card in body["cards"]}
        self.assertEqual(set(kinds), {"todo", "calendar"})
        self.assertEqual({card["status"] for card in body["cards"]}, {"waiting"})
        self.assertEqual(kinds["todo"]["title"], "Send Ana the deck")
        self.assertEqual(kinds["calendar"]["cal"]["guest"], "Ana")
        self.assertFalse(kinds["calendar"]["cal"]["invite"], "off by default")
        self.assertTrue(kinds["calendar"]["cal"]["busy"], "the busy strip comes from the calendar the app reads")
        self.assertTrue(kinds["calendar"]["cal"]["clash"])
        self.assertEqual({line["flag"] for line in body["lines"]}, {"todo", "calendar"})
        self.assertEqual(sorted(marker["kind"] for marker in body["markers"]), ["calendar", "todo"])
        self.assertEqual(self.calendar.asked[0][1] - self.calendar.asked[0][0], timedelta(days=14))
        self.assertEqual(self.runner.started[0].argv[self.runner.started[0].argv.index("--model") + 1], "haiku")
        self.assertEqual(len(mcd.load_cards(self.m.store.folder(record.id))), 2)
        sent = len(self.board.sent)
        self.assertFalse(self.ui.push(), "nothing changed: nothing is sent")
        self.assertEqual(len(self.board.sent), sent)

    def test_keep_undo_the_invite_tick_and_not_this(self) -> None:
        self.make(stream("meeting_live_two"))
        self.start(info=self.info())
        self.two_cards()
        ids = self.card_ids()
        todo, event = ids["todo"], ids["calendar"]
        self.assertEqual(self.notion.calls, [], "nothing is made before the click")
        self.assertTrue(self.press("keep", todo))
        self.assertEqual(len(self.notion.calls), 1)
        self.assertEqual(self.notion.calls[0][0], "POST")
        row = next(card for card in self.board.body()["cards"] if card["id"] == todo)
        self.assertEqual((row["status"], row["undo"]), ("kept", True))
        self.assertFalse(self.press("keep", todo), "a kept card is not made twice")
        self.assertEqual(len(self.notion.calls), 1)
        self.assertTrue(self.press("undo", todo))
        self.assertEqual(self.notion.calls[1][0], "PATCH")
        self.assertEqual(self.notion.calls[1][2], {"archived": True})
        # the calendar card: the invite tick is the owner's, off until pressed, and never the owner's own address
        self.assertTrue(self.press("invite:on", event))
        cal = next(card for card in self.board.body()["cards"] if card["id"] == event)["cal"]
        self.assertTrue(cal["invite"])
        self.assertTrue(self.press("invite:off", event))
        self.assertTrue(self.press("invite:on", event))
        self.assertEqual(self.calendar.created, [])
        self.assertTrue(self.press("keep", event))
        self.assertEqual(len(self.calendar.created), 1)
        self.assertEqual(self.calendar.created[0]["attendees"], ["ana@example.com"])
        self.assertNotIn("me@example.com", self.calendar.created[0]["attendees"])
        self.assertFalse(self.press("keep", "no-such-card"))
        self.assertFalse(self.press("keep", ""))

    def test_a_calendar_card_without_the_invite_tick_invites_no_one(self) -> None:
        self.make(stream("meeting_live_two"))
        self.start(info=self.info())
        self.two_cards()
        self.assertTrue(self.press("keep", self.card_ids()["calendar"]))
        self.assertEqual(self.calendar.created[0]["attendees"], [])

    def test_not_this_makes_nothing_and_tells_the_checker(self) -> None:
        self.make(stream("meeting_live_todo"))
        self.start()
        self.say(PROMISE)
        self.quiet(3)
        card = self.card_ids()["todo"]
        self.assertTrue(self.press("not_this", card))
        self.assertEqual(self.board.body()["cards"][0]["status"], "not this")
        self.assertEqual(self.notion.calls, [])
        self.assertEqual([found.status for found in self.ui._call.checker.found], ["not this"])
        self.assertFalse(self.press("keep", card), "a card that is not wanted is not kept")

    def test_a_reason_with_not_this_becomes_a_rule_exactly_as_the_approvals_field_does(self) -> None:
        self.make(stream("meeting_live_todo"))
        self.start()
        self.say(PROMISE)
        self.quiet(3)
        card = self.card_ids()["todo"]
        self.assertTrue(self.ui.on_meeting("meeting", "not_this", card, "never book my mornings"))
        self.assertEqual(self.board.body()["cards"][0]["status"], "not this")     # the decline stands
        self.assertEqual([rule.said for rule in self.c._rules.rules()],
                         ["I won't put anything on your calendar before 12 PM."])
        self.assertEqual(len(self.c._rule_undos), 1)                              # said back with its Undo, as on the HUD

    def test_other_words_with_not_this_are_kept_as_a_note_and_no_words_keep_nothing(self) -> None:
        self.make(stream("meeting_live_todo"), extra=MEMORY_ON)
        self.start()
        self.say(PROMISE)
        self.quiet(3)
        card = self.card_ids()["todo"]
        self.assertTrue(self.ui.on_meeting("meeting", "not_this", card, "too far from my dorm"))
        self.assertEqual([(note.text, note.source) for note in self.c.memory_store.entries()],
                         [("too far from my dorm", "rule")])
        self.assertEqual(self.c._rules.rules(), ())

    def test_a_reason_on_a_press_that_was_not_taken_or_on_another_key_is_dropped(self) -> None:
        self.make(stream("meeting_live_todo"), extra=MEMORY_ON)
        self.start()
        self.say(PROMISE)
        self.quiet(3)
        card = self.card_ids()["todo"]
        self.assertFalse(self.ui.on_meeting("meeting", "not_this", "no-such-card", "never book my mornings"))
        self.assertTrue(self.ui.on_meeting("meeting", "keep", card, "never book my mornings"))   # only a Not this takes one
        self.assertEqual((self.c._rules.rules(), list(self.c.memory_store.entries())), ((), []))

    def test_a_reason_is_ignored_while_rules_are_off(self) -> None:
        self.make(stream("meeting_live_todo"), extra=MEMORY_ON)
        self.start()
        self.c.config.autonomy.set_live("rules", False)
        self.say(PROMISE)
        self.quiet(3)
        card = self.card_ids()["todo"]
        self.assertTrue(self.ui.on_meeting("meeting", "not_this", card, "never book my mornings"))
        self.assertEqual((self.c._rules.rules(), list(self.c.memory_store.entries())), ((), []))

    def test_the_reason_never_reaches_the_log(self) -> None:
        self.make(stream("meeting_live_todo"))
        self.start()
        self.say(PROMISE)
        self.quiet(3)
        card = self.card_ids()["todo"]
        with self.assertLogs(level="INFO") as logged:
            self.ui.on_meeting("meeting", "not_this", card, "never book my zanzibarmornings")
        self.assertNotIn("zanzibarmornings", " ".join(logged.output))

    def test_a_press_that_is_not_ours_is_not_taken(self) -> None:
        self.make(stream("meeting_live_todo"))
        self.start()
        self.assertFalse(self.ui.on_meeting("other", "end_call"))
        self.assertFalse(self.ui.on_meeting("meeting", "no_such_key"))
        self.assertFalse(self.ui.on_meeting("meeting", "edit", "nope"))
        self.assertTrue(self.m.is_recording())

    def test_edit_opens_the_approval_editor_only_for_an_email_card(self) -> None:
        self.make(stream("meeting_live_todo"))
        self.start()
        self.say(PROMISE)
        self.quiet(3)
        with mock.patch.object(self.c, "edit_action") as editor:
            self.assertFalse(self.press("edit", self.card_ids()["todo"]))
        editor.assert_not_called()

    def test_end_call_and_stop_listening_stop_the_recording_the_screen_start_opens_the_card(self) -> None:
        self.make()
        for key in ("end_call", "stop_listening"):
            self.start()
            self.assertTrue(self.press(key))
            settle()
            self.assertFalse(self.m.is_recording(), key)
        self.m.stage.card.close_card()
        self.assertTrue(self.press("start"))
        settle()
        self.assertTrue(self.m.stage.card.isVisibleTo(self.m.stage))
        self.assertFalse(self.m.is_recording(), "start only opens the card")

    def test_a_check_that_fails_leaves_the_call_going(self) -> None:
        self.make([])                                       # a run that gives nothing
        self.start()
        self.say(PROMISE)
        self.quiet(3)
        self.assertEqual(self.board.body()["cards"], [])
        self.assertTrue(self.m.is_recording())
        self.assertEqual(len(self.board.body()["lines"]), 1)

    def test_the_screen_is_pushed_only_when_it_changed(self) -> None:
        self.make()
        self.start()
        before = len(self.board.sent)
        for _ in range(5):
            self.assertFalse(self.ui.push())
        self.assertEqual(len(self.board.sent), before)
        self.assertEqual(mlu.PUSH_MS, 250)
        self.assertLessEqual(1000 / mlu.PUSH_MS, 4)


class EndCallTests(LiveBase):
    def test_end_call_gives_the_transcript_at_once_and_writes_nothing_down_again(self) -> None:
        self.make(stream("meeting_live_todo"))
        record = self.start()
        self.say(PROMISE)
        self.quiet(3)
        self.stop()
        saved = self.m.store.load(record.id)
        self.assertEqual(saved.status, mt.STATUS_TRANSCRIBED)
        turns = json.loads(self.m.store.transcript_path(record.id).read_text(encoding="utf-8"))["turns"]
        self.assertEqual([turn["text"] for turn in turns], [PROMISE])
        self.assertEqual(FakeJob.jobs, [], "no re-transcription")
        self.assertEqual(self.board.body()["phase"], "saved")
        self.assertEqual([row["id"] for row in self.board.body()["recent"]], [record.id])
        self.assertTrue(self.board.body()["recent"][0]["new"])

    def test_the_final_pass_streams_the_overview_first_and_the_email_card_waits_for_the_click(self) -> None:
        self.make(stream("meeting_live_todo"), words_stream(SUMMARY, size=9))
        record = self.start(summarise=True, info=self.info())
        self.say(PROMISE)
        self.quiet(3)
        self.stop()
        summaries = [m["body"] for m in self.board.frames() if m["body"]["phase"] in ("ending", "done")]
        self.assertTrue(summaries)
        first_overview = next(i for i, body in enumerate(summaries) if body["summary"]["overview"])
        first_decided = next(i for i, body in enumerate(summaries) if body["summary"]["decided"])
        self.assertLess(first_overview, first_decided, "the overview comes first")
        self.assertFalse(summaries[first_overview]["summary"]["overview_done"])
        done = summaries[-1]
        self.assertEqual(done["phase"], "done")
        self.assertEqual(done["summary"]["overview"], SUMMARY["overview"])
        self.assertEqual(done["summary"]["decided"], SUMMARY["decisions"])
        self.assertEqual(done["summary"]["open"], SUMMARY["open_questions"])
        self.assertEqual([item["text"] for item in done["summary"]["actions"]], ["Send Ana the deck"])
        self.assertTrue(all(done["summary"][k] for k in ("overview_done", "decided_done", "actions_done", "open_done")))
        self.assertGreaterEqual(done["summary"]["full_ms"], done["summary"]["first_ms"])
        saved = self.m.store.load(record.id)
        self.assertEqual(saved.status, mt.STATUS_SUMMARY_READY)
        self.assertEqual(saved.summary_error, "")
        self.assertEqual(self.ui._call.phase, "done")
        # the follow-up email: a card in NEEDS YOUR OK and on the screen, nothing sent
        mail = [card for card in done["cards"] if card["kind"] == "email"]
        self.assertEqual(len(mail), 1)
        self.assertEqual(mail[0]["status"], "waiting")
        self.assertEqual(mail[0]["mail"]["to"], "Ana Lima")
        self.assertEqual(mail[0]["mail"]["tag"], "emailed_before")   # a guest of the invite: no NEW tick (C2)
        self.assertEqual(mail[0]["mail"]["subject"], "The deck")
        queued = [action for action in self.c._actions if action.id == mail[0]["id"]]
        self.assertEqual(len(queued), 1)
        self.assertTrue(queued[0].sends_mail)
        labels = [card.kind_label.full_text() for card in self.reading.approvals.cards()]
        self.assertTrue(any("EMAIL" in label for label in labels))
        for sender in self.app.senders.values():
            self.assertEqual(sender.sent, [], "nothing was sent")
        self.assertEqual(len(self.runner.started), 2, "one live check, one final pass")

    def test_send_to_a_guest_of_the_invite_needs_no_tick_and_starts_the_hold(self) -> None:
        self.make(stream("meeting_live_todo"), words_stream(SUMMARY))
        self.start(summarise=True, info=self.info())
        self.say(PROMISE)
        self.quiet(3)
        self.stop()
        card = next(c for c in self.board.body()["cards"] if c["kind"] == "email")["id"]
        self.reading.set_tab(ui.SCREEN_HOME)
        self.assertTrue(self.press("send", card))
        settle()
        self.assertIn(card, self.c._send_holds)                  # on the invite: Send is the same approval at once
        for sender in self.app.senders.values():
            self.assertEqual(sender.sent, [], "the hidden hold: nothing yet")

    def test_send_with_a_new_recipient_does_not_send_and_opens_the_approvals_card(self) -> None:
        self.make(stream("meeting_live_todo"), words_stream(SUMMARY))
        self.start(summarise=True, info=self.info())
        self.say(PROMISE)
        self.quiet(3)
        self.stop()
        card = next(c for c in self.board.body()["cards"] if c["kind"] == "email")["id"]
        # An address that is not on the invite (an edit typed it): the card is NEW again and waits for its tick.
        from dataclasses import replace
        asked = self.c._source_lists[ui.SOURCE_ASK]
        self.c._set_source(ui.SOURCE_ASK, [replace(a, invited=frozenset()) if a.id == card else a for a in asked])
        settle()
        self.reading.set_tab(ui.SCREEN_HOME)
        self.assertTrue(self.press("send", card))
        settle()
        self.assertIsNone(self.c._send_hold, "a NEW recipient with no tick: nothing counts down")
        for sender in self.app.senders.values():
            self.assertEqual(sender.sent, [])
        self.assertEqual(self.reading.current_tab(), ui.SCREEN_APPROVALS, "the card with the tick opens")
        # the tick is the owner's, on the approvals card; then Send is the same approval (the hidden hold, Undo)
        self.c.tick_recipient(card, "ana@example.com", True)
        settle()
        self.assertTrue(self.press("send", card))
        settle()
        self.assertIsNotNone(self.c._send_hold)
        self.assertEqual(self.c._send_hold.action.id, card)
        row = next(c for c in self.board.body()["cards"] if c["id"] == card)
        self.assertEqual((row["status"], row["undo"]), ("kept", True))
        self.assertTrue(self.press("undo", card))
        settle()
        self.assertIsNotNone(self.c._send_hold, "an Undo in the first double-click interval is ignored, as on Approvals")
        self.c._send_hold.started -= 5.0
        self.assertTrue(self.press("undo", card))
        settle()
        self.assertIsNone(self.c._send_hold)
        for sender in self.app.senders.values():
            self.assertEqual(sender.sent, [], "undone inside the hold: nothing left")

    def test_not_this_on_the_email_card_denies_it_and_edit_opens_its_editor(self) -> None:
        self.make(stream("meeting_live_todo"), words_stream(SUMMARY))
        self.start(summarise=True, info=self.info())
        self.say(PROMISE)
        self.quiet(3)
        self.stop()
        card = next(c for c in self.board.body()["cards"] if c["kind"] == "email")["id"]
        with mock.patch.object(self.c, "edit_action") as editor:
            self.assertTrue(self.press("edit", card))
        editor.assert_called_once_with(card)
        self.assertTrue(self.press("not_this", card))
        settle()
        self.assertEqual(next(c for c in self.board.body()["cards"] if c["id"] == card)["status"], "not this")
        for sender in self.app.senders.values():
            self.assertEqual(sender.sent, [])

    def test_a_summary_that_fails_keeps_the_transcript_and_says_so(self) -> None:
        self.make(stream("meeting_live_todo"), words_stream(dict(SUMMARY, decisions="not a list")))
        record = self.start(summarise=True, info=self.info())
        self.say(PROMISE)
        self.quiet(3)
        self.stop()
        saved = self.m.store.load(record.id)
        self.assertEqual(saved.status, mt.STATUS_TRANSCRIBED)
        self.assertEqual(saved.summary_error, "garbled")
        self.assertTrue(self.m.store.transcript_path(record.id).is_file())
        self.assertEqual(self.board.body()["phase"], "saved")

    def test_the_summary_off_runs_no_claude_and_lets_the_waiting_one_go(self) -> None:
        self.make(stream("meeting_live_todo"))
        record = self.start(summarise=False, info=self.info(minutes=2))      # the booked end is inside the early start
        self.say(PROMISE)
        self.quiet(3)
        final = self.ui._call.pipeline.final
        with mock.patch.object(final, "close", wraps=final.close) as closed:
            self.stop()
        closed.assert_called()
        self.assertEqual(len(self.runner.started), 1, "only the live check ran: no summary, no waiting process")
        self.assertEqual(self.m.store.load(record.id).status, mt.STATUS_TRANSCRIBED)
        self.assertFalse((self.m.store.folder(record.id) / mt.SUMMARY_FILE).exists())
        self.assertEqual(self.board.body()["phase"], "saved")

    def test_the_final_pass_waits_ahead_with_the_summary_asked_and_takes_the_waiting_one(self) -> None:
        self.make(words_stream(SUMMARY))
        record = self.start(summarise=True, info=self.info(minutes=2))
        self.say(CHAT)
        self.assertEqual(len(self.runner.started), 1, "started ahead of the booked end")
        self.assertEqual(self.runner.started[0].raw, "", "nothing was sent to it yet")
        self.stop()
        self.assertEqual(len(self.runner.started), 1, "the waiting one took the run")
        self.assertEqual(self.m.store.load(record.id).status, mt.STATUS_SUMMARY_READY)

    def test_a_plain_recording_on_the_same_path_shows_no_screen_and_keeps_the_words(self) -> None:
        self.make()
        record = self.start(helper=False)
        self.say(CHAT)
        self.say(PROMISE, others=True)
        self.quiet(3)
        self.assertEqual(self.board.sent, [], "no captions, no cards, no screen")
        self.stop()
        saved = self.m.store.load(record.id)
        self.assertEqual(saved.status, mt.STATUS_TRANSCRIBED)
        turns = json.loads(self.m.store.transcript_path(record.id).read_text(encoding="utf-8"))["turns"]
        self.assertEqual([turn["text"] for turn in turns], [CHAT, PROMISE])
        self.assertEqual(FakeJob.jobs, [])
        self.assertEqual(self.runner.started, [], "a plain recording's words never reach Claude by themselves")


class CarefulPassTests(LiveBase):
    def wavs(self, record: mt.MeetingRecord) -> None:
        for name in ("mic.wav", "loopback.wav"):
            self.assertTrue((self.m.store.folder(record.id) / name).is_file(), name)

    def run_call(self, *, fail: bool = False) -> mt.MeetingRecord:
        self.make()
        self.m.ready_to_write = lambda: True
        if fail:
            self.careful.fail = True
            self.careful.segments = {"mic.wav": [Segment(0.5, 1.0, "One"), Segment(1.0, 2.0, "Two")],
                                     "loopback.wav": []}
        record = self.start(keep=True)
        self.say(CHAT)
        self.quiet(2)
        self.wavs(record)
        self.ui.inline = False                      # the end of the call runs on workers, as in the app
        self.stop()
        join = self.ui.join
        self.assertTrue(wait_for(lambda: self.ui._call is not None and self.ui._call.phase == "saved", 10))
        join()
        settle()
        join()
        return record

    def test_keep_audio_runs_the_careful_pass_on_a_worker_and_replaces_the_transcript(self) -> None:
        record = self.run_call()
        self.assertTrue(wait_for(lambda: bool(self.careful.threads), 10))
        self.ui.join()
        self.assertEqual(self.ui._call.after, "careful_pass")
        self.assertTrue(all(name.startswith("meeting-live-ui") for name in self.careful.threads), self.careful.threads)
        self.assertNotEqual(threading.current_thread().name, self.careful.threads[0])
        self.assertEqual(FakeJob.jobs, [], "never today's TranscriptionProcess over a live meeting")
        turns = json.loads(self.m.store.transcript_path(record.id).read_text(encoding="utf-8"))["turns"]
        self.assertIn("Careful words", [turn["text"] for turn in turns])

    def test_a_failed_careful_pass_keeps_the_live_transcript(self) -> None:
        record = self.run_call(fail=True)
        self.assertTrue(wait_for(lambda: bool(self.careful.threads), 10))
        self.ui.join()
        settle()
        turns = json.loads(self.m.store.transcript_path(record.id).read_text(encoding="utf-8"))["turns"]
        self.assertEqual([turn["text"] for turn in turns], [CHAT])
        self.assertEqual(self.m.store.load(record.id).status, mt.STATUS_TRANSCRIBED)

    def test_no_careful_pass_without_the_audio(self) -> None:
        self.make()
        self.m.ready_to_write = lambda: True
        self.start(keep=False)
        self.say(CHAT)
        self.stop()
        self.assertEqual(self.careful.threads, [])


class QuietTests(LiveBase):
    def test_jarvis_is_silent_and_the_wake_word_held_for_the_whole_call_but_typing_works(self) -> None:
        self.make(ask_runs=(plan(),))
        self.c.ask.start()
        self.assertTrue(wait_for(lambda: self.c.ask.ready is not None))
        voice = self.app.voice
        said_before = list(voice.texts())
        self.assertNotIn(wake_ui.HOLD_MEETING, self.c._wake_holds())
        self.start()
        for _ in range(3):
            self.say(CHAT)
            self.assertTrue(self.c._meeting_recording())
            self.assertIn(wake_ui.HOLD_MEETING, self.c._wake_holds())
            self.assertFalse(self.c._say("notice", "One moment, sir."), "shown, never spoken")
        self.assertEqual(voice.texts(), said_before)
        # typing to Jarvis still works, in text only
        self.reading.command_bar.set_text(COMMAND)
        self.reading.command_bar.input.returnPressed.emit()
        settle()
        self.assertTrue(wait_for(lambda: not self.c.ask.busy, 10))
        self.assertTrue(self.c._actions, "the typed request made its cards")
        self.assertEqual(voice.texts(), said_before, "no spoken line during the call")
        self.assertIn(wake_ui.HOLD_MEETING, self.c._wake_holds())
        self.stop()
        self.assertNotIn(wake_ui.HOLD_MEETING, self.c._wake_holds())
        self.assertTrue(self.c._say("notice", "One moment, sir."))

    def test_the_text_only_tag_is_for_the_live_phase(self) -> None:
        self.make()
        self.start()
        self.assertEqual(self.board.body()["phase"], "live")
        self.stop()
        self.assertNotEqual(self.board.body()["phase"], "live")

    def test_a_live_call_with_the_helper_off_holds_them_too(self) -> None:
        self.make()
        self.start(helper=False)
        self.assertIn(wake_ui.HOLD_MEETING, self.c._wake_holds())
        self.assertFalse(self.c._say("notice", "One moment, sir."))
        self.stop()


class KeepAndDeleteTests(LiveBase):
    def saved_call(self) -> mt.MeetingRecord:
        record = self.start(summarise=False)
        self.say(CHAT)
        self.stop()
        self.assertEqual(self.board.body()["phase"], "saved")
        return record

    def test_keep_excludes_the_meeting_from_the_30_day_clean_up(self) -> None:
        self.make()
        record = self.saved_call()
        other = self.start()
        self.say(CHAT)
        self.stop()
        self.ui._call.phase = "saved"
        self.assertTrue(self.press("keep_transcript"))
        kept = [r for r in (self.m.store.load(record.id), self.m.store.load(other.id)) if r.kept]
        self.assertEqual([r.id for r in kept], [other.id], "the call on screen is the one that is kept")
        self.assertIsNotNone(kept[0].kept_at)
        self.assertTrue(self.board.body()["kept"])
        later = START + timedelta(days=mt.TEXT_DAYS + 1)
        audio, removed = self.m.store.cleanup(later)
        self.assertEqual(removed, 1)
        self.assertTrue(self.m.store.folder(other.id).exists())
        self.assertTrue(self.m.store.transcript_path(other.id).is_file())
        self.assertFalse(self.m.store.folder(record.id).exists())

    def test_a_kept_meetings_audio_still_goes_at_seven_days(self) -> None:
        self.make()
        record = self.start(keep=True)
        self.say(CHAT)
        self.stop()
        self.ui._call.phase = "saved"
        self.assertTrue(self.press("keep_transcript"))
        self.assertTrue(self.m.store.audio_path(record.id, mt.MIC).is_file())
        self.m.store.cleanup(START + timedelta(days=mt.AUDIO_DAYS + 1))
        self.assertFalse(self.m.store.audio_path(record.id, mt.MIC).exists())
        self.assertTrue(self.m.store.transcript_path(record.id).is_file())

    def test_the_recap_says_when_it_deletes_itself(self) -> None:
        self.make()
        self.saved_call()
        self.assertEqual(self.board.body()["delete_on"], f"{(START + timedelta(days=mt.TEXT_DAYS)):%a} "
                         f"{(START + timedelta(days=mt.TEXT_DAYS)).day} {(START + timedelta(days=mt.TEXT_DAYS)):%b}")
        self.assertFalse(self.board.body()["kept"])

    def test_delete_needs_two_presses_within_five_seconds(self) -> None:
        self.make()
        record = self.saved_call()
        voice = self.app.voice
        said = list(voice.texts())
        self.assertTrue(self.press("delete_transcript"))
        self.assertTrue(self.m.store.folder(record.id).exists(), "asked first")
        self.assertEqual(voice.texts(), said, "asked in text, not aloud")
        self.clock.advance(mlu.DELETE_CONFIRM_S + 1)
        self.assertTrue(self.press("delete_transcript"))
        self.assertTrue(self.m.store.folder(record.id).exists(), "too late: asked again")
        self.clock.advance(2.0)
        self.assertTrue(self.press("delete_transcript"))
        self.assertIsNone(self.m.store.load(record.id))
        self.assertFalse(self.m.store.folder(record.id).exists())
        self.assertEqual(self.board.sent[-1], {"type": "remove", "id": "meeting"})
        self.assertFalse(self.press("delete_transcript"), "nothing is left to delete")

    def test_delete_withdraws_the_waiting_drafts(self) -> None:
        self.make(stream("meeting_live_todo"), words_stream(SUMMARY))
        record = self.start(summarise=True, info=self.info())
        self.say(PROMISE)
        self.quiet(3)
        self.stop()
        self.assertTrue(any(c["kind"] == "email" for c in self.board.body()["cards"]))
        self.ui._call.phase = "saved"
        self.assertTrue(self.press("delete_transcript"))
        self.assertTrue(self.press("delete_transcript"))
        settle()
        self.assertIsNone(self.m.store.load(record.id))
        self.assertEqual([a for a in self.c._actions if a.sends_mail and not self.c._store.is_decided(a.id)], [])

    def test_open_the_transcript_the_list_and_a_row(self) -> None:
        self.make()
        record = self.saved_call()
        self.reading.set_tab(ui.SCREEN_HOME)
        self.assertTrue(self.press("open_meetings"))
        self.assertEqual(self.reading.current_tab(), ui.SCREEN_MEETINGS)
        self.reading.set_tab(ui.SCREEN_HOME)
        self.assertTrue(self.press("open_transcript"))
        self.assertEqual(self.reading.current_tab(), ui.SCREEN_MEETINGS)
        self.reading.set_tab(ui.SCREEN_HOME)
        self.assertTrue(self.press(f"open:{record.id}"))
        self.assertEqual(self.reading.current_tab(), ui.SCREEN_MEETINGS)

    def test_the_canvas_button_takes_the_list_away_and_brings_it_back(self) -> None:
        self.make()
        self.saved_call()                                    # the saved list is on the canvas after the call
        self.assertTrue(self.ui.go_meeting())
        self.assertEqual(self.board.sent[-1], {"type": "remove", "id": "meeting"})
        self.assertTrue(self.ui.go_meeting())
        self.assertEqual(self.board.body()["phase"], "saved")
        self.assertEqual(len(self.board.body()["recent"]), 1)


class LogTests(LiveBase):
    def test_no_title_name_caption_or_address_in_any_log_line(self) -> None:
        self.make(stream("meeting_live_two"), words_stream(SUMMARY))
        words = [TITLE, MARKER, "Ana", "Lima", "Okafor", "example.com", PROMISE, TUESDAY, "deck", "Budget", "Friday",
                 "vendor"]
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.start(summarise=True, info=self.info())
            self.say(CHAT)
            self.say(PROMISE)
            self.say(TUESDAY, others=True)
            self.quiet(3)
            ids = self.card_ids()
            self.press("keep", ids["todo"])
            self.press("undo", ids["todo"])
            self.press("invite:on", ids["calendar"])
            self.press("keep", ids["calendar"])
            self.stop()
            email = next(c for c in self.board.body()["cards"] if c["kind"] == "email")["id"]
            self.press("send", email)
            self.press("edit", email)
            self.press("keep_transcript")
            self.press("delete_transcript")
            self.press("delete_transcript")
            settle()
        text = "\n".join(logs.output)
        self.assertIn("Meeting live", text)
        for word in words:
            self.assertNotIn(word.casefold(), text.casefold(), word)


if __name__ == "__main__":
    unittest.main()
