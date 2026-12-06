"""A voiceprint-matched "yes" approves a card that touches only the owner's own things (less friction part D1:
voice_approve.py, ui.py's _check_yes / _spoken_yes, talk_ui's yes_check, [wake] approve_by_voice).

Covered: the yes words, the verdict and its log bucket; which card shapes may ever be approved by voice (and that every
other shape says "That one needs your click."); the app (AppHarness: Qt offscreen, fake calendars and a fake PC settings
seam that only record, a fake voiceprint that returns the verdict a test gives it - no microphone, no model): a matched
yes approves a calendar event, a to-do's block and a PC setting through the click's own path (the same Undo); a yes that
is not matched (a mismatch, a clip too short to tell, no voice recorded, no voiceprint at all) approves nothing and says
the card still waits; a never kind (Reply, Email, Cancel, Open, Unsubscribe, Startup apps / Clear Temp, the earned-trust
question, a Move with a guest) is refused with its line and nothing is sent or changed; more than one card waiting is
not guessed at; the switch off (in config.toml or live) refuses; the logs hold kinds, matched yes / no and a bucket only;
talk_ui hands a yes's clip to the check first and drops the audio. Every name, address and id is invented."""

from __future__ import annotations

import dataclasses
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import actions, config, hud, live, talk_ui, trust, ui, voice_approve, voiceprint
from briefing_reader.actions import parse_action_line
from briefing_reader.talk_speech import Heard
from tests import test_docs_app as tda
from tests import test_talk_ui as ttu
from tests.desktop_fakes import FakeSettings
from tests.test_ask_nudge import REPLY_LINE
from tests.ui_fakes import B_CALENDAR, CAL_LINE, MOVE_LINE, AppHarness, fonts, settle, wait_for

_app: QApplication | None = None
TODO_BLOCK = "Todo: title=Read chapter 4 | due=2026-10-07 | block=2026-10-06 19:00-21:00 | acct= | link="
EMAIL_OK = ("Email: acct=work | to=ana@example.edu | cc= | subject=Budget numbers | due= | link= | "
            "body=Hi Ana,\\nThe numbers are in.\\nThanks")
CANCEL_LINE = ("Cancel: acct=work | event=jts0001aa | cal=primary | notify=all | title=Jarvis test sync | "
               "at=2026-10-05 14:00-15:00 | link= | body=")
RSVP_NO = ("RSVP: acct=work | event=jts0001aa | cal=primary | answer=no | notify=external | title=Jarvis test sync | "
           "at=2026-10-05 14:00-15:00 | due= | link= | body=")
OPEN_LINE = "Open: title=Lab form | link=https://docs.google.com/forms/lab"
UNSUB_LINE = ("Unsubscribe: acct=personal | thread=18c2aa01 | gmid=18c2aa02 | method=one_click | "
              "url=https://mail.example/unsub?token=abcdefghijklmnopqrstuvwxyz012345")
MATCH = voiceprint.Verdict(voiceprint.MATCH, 0.86)
MISMATCH = voiceprint.Verdict(voiceprint.MISMATCH, 0.21)
SHORT = voiceprint.unchecked(voiceprint.WHY_SHORT)
NO_VOICE = voiceprint.unchecked(voiceprint.WHY_NO_TEMPLATE)
WORDS = "yes"


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_voice_approve", "-platform", "offscreen"])
    fonts()


def card_of(line: str, **changes) -> actions.ProposedAction:
    return dataclasses.replace(parse_action_line(line), source=actions.SOURCE_BRIEFING, **changes)


class FakeVoiceprint:
    """voiceprint_ui.VoiceprintController's ``check(pcm, done)`` with the verdict a test chose (nothing is embedded)."""

    def __init__(self, verdict) -> None:
        self.verdict = verdict
        self.clips: list[bytes] = []

    def check(self, pcm: bytes, done) -> None:
        self.clips.append(bytes(pcm))
        done(self.verdict)


# --------------------------------------------------------------------------
class WordsAndShapeTests(unittest.TestCase):
    def test_the_yes_words_are_the_settings_cards(self) -> None:
        for words in ("yes", "Yes.", "yeah", "do it", "go ahead", "yes please", "Jarvis, yes", "approve"):
            with self.subTest(words=words):
                self.assertTrue(voice_approve.is_yes(words))
        for words in ("no", "yes and send it to everyone", "", "what's on my calendar", "deny", "don't"):
            with self.subTest(words=words):
                self.assertFalse(voice_approve.is_yes(words))

    def test_only_a_match_counts(self) -> None:
        self.assertTrue(voice_approve.matched(MATCH))
        for verdict in (MISMATCH, SHORT, NO_VOICE, None, voiceprint.unchecked("off")):
            with self.subTest(verdict=verdict):
                self.assertFalse(voice_approve.matched(verdict))

    def test_the_log_bucket_is_coarse(self) -> None:
        self.assertEqual(voice_approve.bucket(None), voice_approve.BUCKET_NONE)
        self.assertEqual(voice_approve.bucket(SHORT), voice_approve.BUCKET_NONE)
        self.assertEqual(voice_approve.bucket(MISMATCH), voice_approve.BUCKET_LOW)
        self.assertEqual(voice_approve.bucket(voiceprint.Verdict(voiceprint.MATCH, 0.55)), voice_approve.BUCKET_MATCH)
        self.assertEqual(voice_approve.bucket(MATCH), voice_approve.BUCKET_HIGH)

    def test_the_switch_reads_the_config_each_time(self) -> None:
        self.assertTrue(voice_approve.enabled(SimpleNamespace()))                     # a stub config: the defaults
        wake = config.WakeConfig()
        self.assertTrue(voice_approve.enabled(SimpleNamespace(wake=wake)))
        wake.set_live("approve_by_voice", False)
        self.assertFalse(voice_approve.enabled(SimpleNamespace(wake=wake)))

    def test_the_owner_only_undoable_shapes_may_be_approved(self) -> None:
        for name, line in (("calendar", B_CALENDAR), ("plan block", CAL_LINE), ("todo block", TODO_BLOCK),
                           ("move", MOVE_LINE), ("rsvp", RSVP_NO)):
            with self.subTest(name=name):
                self.assertTrue(voice_approve.card_ok(card_of(line)))

    def test_every_other_shape_keeps_its_click(self) -> None:
        for name, line in (("reply", REPLY_LINE), ("email", EMAIL_OK), ("cancel", CANCEL_LINE), ("open", OPEN_LINE),
                           ("unsubscribe", UNSUB_LINE), ("todo without a block", "Todo: title=Read | due= | block= | acct= | link="),
                           ("share", "Share: acct=work | file=1AbCdEfGhIjKlMnOpQrStUvWxYz0123 | who=ana@example.edu"),
                           ("slack", "Slack: channel=D00000000 | said=hello | body=hello")):
            with self.subTest(name=name):
                self.assertFalse(voice_approve.card_ok(card_of(line)))
        flagged = card_of(B_CALENDAR, error="the time is missing")
        self.assertFalse(voice_approve.card_ok(flagged))
        self.assertFalse(voice_approve.card_ok(card_of(B_CALENDAR, web=True)))
        self.assertFalse(voice_approve.card_ok(card_of(B_CALENDAR, warnings=("starts in the past",))))


# --------------------------------------------------------------------------
class VoiceCase(unittest.TestCase):
    """One app on fake calendars and a fake PC settings seam, every [autonomy] kind off (the card waits), a fake
    voiceprint that answers with ``verdict``."""

    extra = ""
    lines: tuple[str, ...] = (B_CALENDAR,)
    alone = True

    def make(self, *lines: str, extra: str | None = None, settings: bool = False, no_cards: bool = False) -> None:
        kwargs = {}
        if settings:
            tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
            self.addCleanup(tmp.cleanup)
            self.base = Path(tmp.name)
            self.fake = FakeSettings(self.base, visual_fx=0, apps_light=1, system_light=1)
            kwargs = {"settings_backend": lambda: self.fake, "settings_folder": lambda: self.base / "journal"}
        self.app = AppHarness(self, ask=True, lines=() if no_cards else (lines or self.lines),
                              config_extra=self.extra if extra is None else extra, **kwargs)
        for calendar in self.app.calendars.values():
            calendar.stamps = True
        self.personal, self.work = self.app.calendars["personal"], self.app.calendars["work"]
        if self.alone and "jts0001aa" in self.work.events:
            self.work.events["jts0001aa"] = dataclasses.replace(self.work.events["jts0001aa"], other_guests=0)
        self.c = self.app.c
        self.reading = self.c.window.reading
        self.app.reading(autoplay=False)
        self.reading.set_tab(ui.SCREEN_APPROVALS)
        self.c._accounts_state["personal"] = (True, "", "")
        self.c._accounts_state["work"] = (True, "", "")
        self.c._refresh_actions_ui()
        settle()
        self.said: list[str] = []
        patch = mock.patch.object(self.c, "_say", side_effect=lambda _kind, text, **_kw: self.said.append(text) or True)
        patch.start()
        self.addCleanup(patch.stop)

    def yes(self, verdict=MATCH) -> bool:
        """The owner says yes: the clip goes through the app's voiceprint check, then the words go in as spoken words,
        through Ask's gates (what the talk key does)."""
        self.c.voiceprint = None if verdict is None else FakeVoiceprint(verdict)
        taken: list[bool] = []
        self.c._check_yes(b"clip", lambda: taken.append(bool(self.c.ask._settings_gate(WORDS))))
        settle()
        self.assertEqual(len(taken), 1)
        self.assertIsNone(self.c._yes_verdict)              # the verdict is good for that one submit only
        return taken[0]

    def writes(self) -> list[tuple]:
        return [call for cal in (self.personal, self.work) for call in cal.calls
                if call[0] in ("create", "respond", "move", "cancel")]

    def card_of_kind(self, kind: str) -> actions.ProposedAction:
        return next(action for action in self.c._actions if action.kind == kind)

    def nothing_happened(self) -> None:
        settle()
        wait_for(lambda: False, 0.2)
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.c._jobs, {})
        self.assertEqual(self.c._send_holds, {})
        self.assertIsNone(self.c._batch)


class ApprovedTests(VoiceCase):
    def approved(self, action: actions.ProposedAction) -> None:
        self.assertTrue(wait_for(lambda: (self.app.store.get(action.id) or {}).get("status") in (
            actions.STATUS_CREATED, actions.STATUS_EXISTS, actions.STATUS_SENT), 10))
        self.assertTrue(wait_for(lambda: action.id not in self.c._jobs, 10))
        settle()

    def test_a_matched_yes_adds_the_calendar_event_and_it_keeps_its_undo(self) -> None:
        self.make(B_CALENDAR)
        action = self.card_of_kind("calendar")
        self.assertTrue(self.yes(MATCH))
        self.approved(action)
        self.assertEqual([call[0] for call in self.writes()], ["create"])
        self.assertIsNotNone(self.c._undos.get(action.id))                       # the card's Undo, as for a click
        self.assertNotIn(voice_approve.STILL_WAITS, self.said)                   # (the card's own result line is said)
        self.assertNotIn(voice_approve.NEEDS_CLICK, self.said)
        steps = [step.title for task in self.c.live.snapshot() for step in task.steps if step.kind == live.ACTION_APPROVED]
        self.assertEqual(steps, ["You approved"])                                # the owner said it: not "on my own"

    def test_a_matched_yes_adds_a_todos_block(self) -> None:
        self.make(TODO_BLOCK)
        action = self.card_of_kind("todo")
        self.assertTrue(self.yes(MATCH))
        self.approved(action)
        self.assertEqual([call[0] for call in self.writes()], ["create"])
        self.assertIsNotNone(self.c._undos.get(action.id))

    def test_a_matched_yes_answers_an_invitation(self) -> None:
        self.make(RSVP_NO)
        action = self.card_of_kind("rsvp")
        self.assertTrue(wait_for(lambda: self.c._checks.get(action.id) is not None, 10))
        self.assertTrue(self.yes(MATCH))
        self.approved(action)
        self.assertEqual([call[0] for call in self.writes()], ["respond"])
        self.assertIsNotNone(self.c._undos.get(action.id))

    def test_a_matched_yes_moves_an_event_with_no_guest(self) -> None:
        self.make(MOVE_LINE)
        action = self.card_of_kind("move")
        self.assertTrue(wait_for(lambda: self.c._checks.get(action.id) is not None, 10))
        self.assertTrue(self.yes(MATCH))
        self.approved(action)
        self.assertEqual([call[0] for call in self.writes()], ["move"])

    def test_a_matched_yes_with_a_guest_on_the_event_leaves_the_move_for_a_click(self) -> None:
        self.alone = False
        self.make(MOVE_LINE)
        action = self.card_of_kind("move")
        self.work.events["jts0001aa"] = dataclasses.replace(self.work.events["jts0001aa"], other_guests=2)
        self.c._request_peeks([action], force=True)
        self.assertTrue(wait_for(lambda: self.c._checks.get(action.id) is not None, 10))
        self.assertTrue(self.yes(MATCH))
        self.nothing_happened()
        self.assertEqual(self.said, [voice_approve.STILL_WAITS])

    def test_the_log_holds_the_kind_the_match_and_a_bucket_only(self) -> None:
        self.make(B_CALENDAR)
        action = self.card_of_kind("calendar")
        with self.assertLogs("briefing_reader", logging.INFO) as logs:
            self.assertTrue(self.yes(MATCH))
            self.approved(action)
        text = "\n".join(logs.output)
        self.assertIn("Voice yes: calendar, matched yes, score high", text)
        self.assertNotIn("Club general meeting", text)
        self.assertNotIn("0.86", text)


class NotApprovedTests(VoiceCase):
    def not_matched(self, verdict) -> None:
        self.make(B_CALENDAR)
        self.assertTrue(self.yes(verdict))                                      # taken: the words go no further
        self.nothing_happened()
        self.assertEqual(self.said, [voice_approve.STILL_WAITS])
        self.assertEqual(self.reading.action_card(self.card_of_kind("calendar").id).status(), hud.CARD_PENDING)

    def test_another_voice_approves_nothing_and_the_card_still_waits(self) -> None:
        self.not_matched(MISMATCH)

    def test_a_clip_too_short_to_tell_approves_nothing(self) -> None:
        self.not_matched(SHORT)

    def test_no_voice_recorded_approves_nothing(self) -> None:
        self.not_matched(NO_VOICE)

    def test_no_voiceprint_at_all_approves_nothing(self) -> None:
        self.not_matched(None)

    def test_a_yes_with_nothing_waiting_is_left_alone(self) -> None:
        self.make(B_CALENDAR)
        self.c.approve_action(self.card_of_kind("calendar").id)
        self.assertTrue(wait_for(lambda: not self.c._jobs, 10))
        self.said.clear()
        self.assertFalse(self.yes(MATCH))                                       # not ours: it goes on as before
        self.assertEqual(self.said, [])

    def test_more_than_one_card_waiting_is_not_guessed_at(self) -> None:
        self.make(B_CALENDAR, CAL_LINE)
        self.assertTrue(self.yes(MATCH))
        self.nothing_happened()
        self.assertEqual(self.said, [voice_approve.SEVERAL])

    def test_a_card_that_waits_with_a_mail_card_is_not_approved_either(self) -> None:
        self.make(B_CALENDAR, EMAIL_OK)
        self.assertTrue(self.yes(MATCH))
        self.nothing_happened()
        self.assertEqual(self.said, [voice_approve.SEVERAL])

    def never(self, line: str) -> None:
        self.make(line)
        self.assertEqual(len(self.c._pending_actions()), 1)
        self.assertTrue(self.yes(MATCH))
        self.nothing_happened()
        self.assertEqual(self.said, [voice_approve.NEEDS_CLICK])

    def test_a_reply_needs_a_click(self) -> None:
        self.never(REPLY_LINE)

    def test_an_email_needs_a_click(self) -> None:
        self.never(EMAIL_OK)

    def test_a_cancel_needs_a_click(self) -> None:
        self.never(CANCEL_LINE)

    def test_an_open_card_needs_a_click(self) -> None:
        self.never(OPEN_LINE)

    def test_the_refusal_is_the_one_line(self) -> None:
        self.assertEqual(voice_approve.NEEDS_CLICK, "That one needs your click.")

    def test_several_mail_cards_are_never_sent_or_unsubscribed_by_voice(self) -> None:
        self.make(EMAIL_OK, REPLY_LINE, UNSUB_LINE)
        with mock.patch.object(self.c, "request_send_all") as send_all, \
                mock.patch.object(self.c, "request_unsubscribe_all") as unsub_all:
            self.assertTrue(self.yes(MATCH))
        send_all.assert_not_called()
        unsub_all.assert_not_called()
        self.nothing_happened()

    def test_the_earned_trust_question_is_a_click(self) -> None:
        self.make(B_CALENDAR, extra="\n[autonomy]\ntrust = true\n")
        self.c.approve_action(self.card_of_kind("calendar").id)
        self.assertTrue(wait_for(lambda: not self.c._jobs, 10))
        self.said.clear()
        rec = trust._Rec("calendar blocks", "Ask")
        rec.state = trust.PENDING
        self.c._trust.keys["ask:calendar:"] = rec
        before = len(self.writes())
        self.assertTrue(self.yes(MATCH))
        self.assertEqual(self.said, [voice_approve.NEEDS_CLICK])
        self.assertEqual(len(self.writes()), before)
        self.assertEqual(self.c._trust.state("ask:calendar:"), trust.PENDING)

    def test_the_switch_off_in_config_toml_refuses(self) -> None:
        self.make(B_CALENDAR, extra="\n[wake]\napprove_by_voice = false\n")
        self.assertFalse(self.c.config.wake.approve_by_voice)
        self.c.voiceprint = FakeVoiceprint(MATCH)
        self.c._yes_verdict = MATCH
        self.assertFalse(self.c._spoken_yes(WORDS))                             # not taken: voice approves nothing
        self.c._yes_verdict = None
        self.nothing_happened()
        self.assertEqual(self.said, [])
        self.yes(MATCH)                                                         # (the clip is not even checked)
        self.assertEqual(self.c.voiceprint.clips, [])
        self.nothing_happened()

    def test_the_switch_turned_off_while_running_refuses_at_once(self) -> None:
        self.make(B_CALENDAR)
        self.c.config.wake.set_live("approve_by_voice", False)
        self.c._yes_verdict = MATCH
        self.assertFalse(self.c._spoken_yes(WORDS))
        self.nothing_happened()

    def test_words_that_are_not_just_yes_never_reach_it(self) -> None:
        self.make(B_CALENDAR)
        self.c._yes_verdict = MATCH
        for words in ("yes and send it to everyone", "what is on my calendar", "approve everything"):
            with self.subTest(words=words):
                self.assertFalse(self.c._spoken_yes(words))
        self.nothing_happened()

    def test_a_yes_while_the_app_is_closing_is_not_taken(self) -> None:
        self.make(B_CALENDAR)
        self.c._yes_verdict = MATCH
        with mock.patch.object(self.c, "state", ui.STATE_QUITTING):
            self.assertFalse(self.c._spoken_yes(WORDS))
        self.nothing_happened()


class SettingsCardTests(VoiceCase):
    def request(self, recipe: str, value: str) -> None:
        self.c.settings_ui.on_route(recipe, value, f"{recipe} {value}")
        settle()

    def test_a_matched_yes_makes_a_pc_setting_with_its_undo(self) -> None:
        self.make(extra="", settings=True, no_cards=True)
        self.assertEqual(self.c._pending_actions(), [])
        self.request("theme", "dark")
        self.assertEqual(self.c.settings_ui.card_state(), "waits")                # [autonomy] settings is off here
        self.assertTrue(self.yes(MATCH))
        self.assertTrue(wait_for(lambda: self.c.settings_ui.card_state() == "done", 10))
        self.assertTrue(any(call[0].startswith("set") for call in self.fake.calls))
        self.assertTrue(self.c.settings_ui.on_click("undo"))                      # the card's Undo is there
        self.assertEqual(self.c.settings_ui.card_state(), "undone")

    def test_a_yes_that_is_not_matched_leaves_the_setting_alone(self) -> None:
        self.make(extra="", settings=True, no_cards=True)
        self.request("theme", "dark")
        before = len(self.fake.calls)
        self.assertTrue(self.yes(MISMATCH))
        self.assertEqual(self.c.settings_ui.card_state(), "waits")
        self.assertEqual(len(self.fake.calls), before)
        self.assertEqual(self.said[-1], voice_approve.STILL_WAITS)

    def test_clear_temp_and_startup_apps_are_a_click(self) -> None:
        self.make(extra="", settings=True, no_cards=True)
        self.fake.add_temp("a.tmp", size=10, age_days=10)
        self.request("clear_temp", "clear")
        self.assertEqual(self.c.settings_ui.card_state(), "waits")
        before = len(self.fake.calls)
        self.assertTrue(self.yes(MATCH))
        self.assertEqual(self.c.settings_ui.card_state(), "waits")
        self.assertEqual(len(self.fake.calls), before)
        self.assertEqual(self.said[-1], voice_approve.NEEDS_CLICK)
        self.assertIn("clear_temp", self.c.settings_ui._card.recipe_id)          # noqa: SLF001

    def test_a_card_and_a_setting_waiting_together_are_not_guessed_at(self) -> None:
        self.make(B_CALENDAR, extra="", settings=True)
        self.request("theme", "dark")
        self.assertTrue(self.yes(MATCH))
        self.assertEqual(self.said[-1], "It's on the card, sir. Click Make these changes.")   # the card's own old answer
        self.assertEqual(self.c.settings_ui.card_state(), "waits")
        self.assertEqual(self.writes(), [])


class ListedTests(VoiceCase):
    """"What I do on my own" lists the allowance while it is on and follows the Settings switch at once."""

    ROW = "Your own voice says yes to cards that only touch your own things"

    def rules(self) -> list[str]:
        return [item.text for item in self.reading.approvals_stage.queue._own[1]]    # noqa: SLF001

    def test_the_row_is_there_and_goes_when_the_switch_is_turned_off(self) -> None:
        self.make(B_CALENDAR)
        self.assertIn(self.ROW, self.rules())
        self.c.config.wake.set_live("approve_by_voice", False)                  # what Settings > On and off does ...
        self.reading.settings_page.switchChanged.emit("wake.approve_by_voice", False)   # ... then says so
        settle()
        self.assertNotIn(self.ROW, self.rules())
        self.c.config.wake.set_live("approve_by_voice", True)
        self.reading.settings_page.switchChanged.emit("wake.approve_by_voice", True)
        settle()
        self.assertIn(self.ROW, self.rules())


# --------------------------------------------------------------------------
class DocsChangeTests(tda.DocsAppCase):
    """A change Jarvis proposed in a document waits in the item; a matched yes keeps it (a version is saved first, Undo
    is on the editor's notice); one that is not matched does not."""

    def make_runs(self) -> list:
        return [tda.doc_answer([tda.NEW_PACKING]), tda.plan_stream({"say": "Nothing to do.", "question": "", "lines": []})]

    def waiting(self) -> str:
        self.c._set_source(actions.SOURCE_BRIEFING, [])                        # noqa: SLF001 - no approval card beside it
        self.assertEqual(self.c._pending_actions(), [])                        # noqa: SLF001
        item_id, _ = self.store.create_doc("Trip plan", tda.DOC)
        self.docs.refresh_list()
        self.docs.ask_change(item_id, "add an adapter to packing")
        self.finish(1)
        self.assertEqual(len(self.pending(item_id)), 1)
        return item_id

    def yes(self, verdict) -> bool:
        self.c.voiceprint = FakeVoiceprint(verdict)
        taken: list[bool] = []
        self.c._check_yes(b"clip", lambda: taken.append(bool(self.c.ask._settings_gate(WORDS))))
        return taken[0]

    def test_a_matched_yes_keeps_the_change_and_it_can_be_undone(self) -> None:
        item_id = self.waiting()
        self.assertTrue(self.yes(MATCH))
        self.assertEqual(self.pending(item_id), [])
        self.assertIn("adapter", self.store.read_doc(item_id).text)
        self.assertIsNotNone(self.docs._undo)                                  # noqa: SLF001 - Undo is on the notice

    def test_a_yes_that_is_not_matched_keeps_nothing(self) -> None:
        item_id = self.waiting()
        self.assertTrue(self.yes(MISMATCH))
        self.assertEqual(len(self.pending(item_id)), 1)
        self.assertEqual(self.store.read_doc(item_id).text, tda.DOC)

    def test_a_change_marked_changed_since_it_was_read_is_left_for_its_own_click(self) -> None:
        item_id = self.waiting()
        doc = self.store.read_doc(item_id)
        self.store.save_doc(item_id, doc.text.replace("passport", "passport and visa"))
        self.assertEqual(len(self.pending(item_id)), 1)
        self.assertTrue(self.yes(MATCH))
        self.assertEqual(len(self.pending(item_id)), 1)                        # still waiting for its own Keep


# --------------------------------------------------------------------------
class TalkHandInTests(unittest.TestCase):
    """talk_ui: words that only say yes wait for the app's check of their clip; the audio goes with them and no further."""

    make = ttu.TalkControllerTests.make
    talk_through = ttu.TalkControllerTests.talk_through

    def say(self, words: str, check) -> talk_ui.TalkController:
        controller = self.make(heard=Heard(True, words, ms=300))
        controller.yes_check = check
        controller.toggle()
        self.talk_through(controller)
        return controller

    def test_a_yes_goes_in_after_its_clip_was_checked(self) -> None:
        seen: list[bytes] = []
        order: list[str] = []

        def check(clip: bytes, done) -> None:
            seen.append(clip)
            order.append(f"check:{len(self.calls.submitted)}")
            done()
            order.append(f"after:{len(self.calls.submitted)}")

        controller = self.say("Yes.", check)
        self.assertEqual(self.calls.submitted, ["Yes."])
        self.assertEqual(order, ["check:0", "after:1"])                         # the words go in from the check's done()
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0])
        self.assertEqual(controller._heard_clip, b"")                           # noqa: SLF001 - the audio is not kept

    def test_other_words_are_not_checked(self) -> None:
        checked: list[bytes] = []
        self.say(ttu.SAID, lambda clip, done: checked.append(clip))
        self.assertEqual(checked, [])
        self.assertEqual(self.calls.submitted, [ttu.SAID])

    def test_without_a_check_a_yes_goes_in_as_before(self) -> None:
        self.say("yes", None)
        self.assertEqual(self.calls.submitted, ["yes"])

    def test_a_check_that_fails_still_hands_the_words_in_once(self) -> None:
        def broken(clip: bytes, done) -> None:
            raise RuntimeError("the model would not run")

        with self.assertLogs("briefing_reader.talk_ui", logging.WARNING) as logs:
            self.say("yes", broken)
        self.assertEqual(self.calls.submitted, ["yes"])
        self.assertTrue(any("RuntimeError" in line and "would not run" not in line for line in logs.output))

    def test_a_check_that_answers_twice_hands_in_once(self) -> None:
        def twice(clip: bytes, done) -> None:
            done()
            done()

        self.say("yes", twice)
        self.assertEqual(self.calls.submitted, ["yes"])


if __name__ == "__main__":
    unittest.main()
