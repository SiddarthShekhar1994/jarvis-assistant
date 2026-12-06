"""Meetings do the owner-only parts on their own (less friction part 4: ``[autonomy] meetings``, meeting_cards.py,
meeting_live_ui.py, meetings_view.py, meetings_ui.py, meetings.py, ui.py).

Covered: a call's to-do and own-calendar hold are kept as they are found (a Notion row, an event with NO guests and nobody
told) with the 10-minute Undo, one ACTIVITY line and one autonomy-log entry each; "Invite too" never goes by itself; a hold
that clashes with a busy time, Notion or the calendar not set up or refusing, leave the card waiting for a click with
nothing more said; the switch (and the master switch) off is the old behaviour; the start card remembers its three ticks
(also after a restart) but never the consent; "Everyone knows - start" is the consent and Start in one click, a stale or
future consent never starts a recording and nothing records without the click (voice's "start" only opens the card);
Add block after a call is one step with the normal Undo; logs hold no title, name or address. Offscreen; every fake
(audio, speech, Claude Code, Notion, calendar) records only; every name is invented."""

from __future__ import annotations

import logging
import unittest
from datetime import datetime, timedelta
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import autonomy, autonomy_log, gcal, hud
from briefing_reader import meeting_cards as mcd
from briefing_reader import meetings as mt
from briefing_reader import meetings_view as mv
from briefing_reader import ui
from briefing_reader.actions import CALENDAR, MODE_MEETING
from briefing_reader.gcal import CalendarEvent
from tests import test_meeting_summary_app as tsa
from tests.ask_fakes import plan_stream, stream
from tests.test_meeting_cards import error
from tests.test_meeting_live_ui import PROMISE, START, TITLE, LiveBase
from tests.ui_fakes import fonts, settle, wait_for

_app: QApplication | None = None
ON = "\n[autonomy]\nmeetings = true\n"
DENTIST = CalendarEvent("Dentist", datetime(2026, 12, 8, 15, 15), datetime(2026, 12, 8, 16, 0))


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_meeting_auto", "-platform", "offscreen"])
    fonts()


class AutoLive(LiveBase):
    def go(self, *runs, extra: str = ON, busy=(), info: bool = True, **kw) -> None:
        self.make(*(runs or (stream("meeting_live_two"),)), extra=extra, busy=busy, **kw)
        self.record = self.start_one(info=self.info() if info else None, old="meetings = false" in extra
                                     or "enabled = false" in extra)

    def start_one(self, *, info=None, old: bool = False) -> mt.MeetingRecord:
        """The one-button start (no consent tick to click) with the live helper ticked; ``old``: the tick and Start."""
        card = self.open_card(info)
        if old:
            card.tick.click()
        card.helper_tick.click()
        card.start_button.click()
        settle()
        self.assertTrue(self.m.is_recording())
        return self.m.recorder.record

    def cards(self) -> dict[str, dict]:
        return {card["kind"]: card for card in self.board.body()["cards"]}

    def rows(self) -> list[str]:
        return [" ".join(entry) for entry in self.reading.activity.entries()]


class KeptAsFoundTests(AutoLive):
    def test_a_to_do_and_a_hold_are_kept_as_found_with_undo_and_said_once(self) -> None:
        self.go()
        self.two_cards()
        self.assertEqual([call[0] for call in self.notion.calls], ["POST"])
        self.assertEqual(len(self.calendar.created), 1)
        self.assertEqual(self.calendar.created[0]["attendees"], [], "no guest is ever invited")
        self.assertEqual(self.calendar.created[0]["send_updates"], mcd.SEND_NONE, "nobody is told")
        cards = self.cards()
        self.assertEqual((cards["todo"]["status"], cards["todo"]["undo"]), ("kept", True))
        self.assertEqual((cards["calendar"]["status"], cards["calendar"]["undo"]), ("kept", True))
        own = [row for row in self.rows() if "on my own" in row]
        self.assertEqual(len(own), 2, own)
        self.assertTrue(any("Added on my own: a to-do from the call" in row and "Undo on its card" in row for row in own))
        self.assertTrue(any("Added on my own: a hold on your calendar from the call" in row for row in own))
        log = autonomy_log.Log(self.c.config.data_dir)
        self.assertEqual(sorted(entry.kind for entry in log.done.values()), [autonomy.MEETINGS] * 2)
        self.assertIn("Send Ana the deck", {entry.title for entry in log.done.values()})
        self.assertFalse(self.press("keep", cards["todo"]["id"]), "a kept card is not made twice")
        self.assertEqual(len(self.notion.calls), 1)
        self.beat()
        self.beat()
        self.assertEqual(len(self.notion.calls), 1, "later steps make nothing again")
        self.assertEqual(len(self.calendar.created), 1)

    def test_undo_takes_each_back_and_neither_comes_back_by_itself(self) -> None:
        self.go()
        self.two_cards()
        cards = self.cards()
        self.assertTrue(self.press("undo", cards["todo"]["id"]))
        self.assertTrue(self.press("undo", cards["calendar"]["id"]))
        self.assertEqual(self.notion.calls[1][0:3:2], ("PATCH", {"archived": True}))
        self.assertEqual(len(self.calendar.undone), 1)
        self.quiet(4)
        self.assertEqual({card["status"] for card in self.board.body()["cards"]}, {"undone"})
        self.assertEqual((len(self.notion.calls), len(self.calendar.created)), (2, 1), "undone: not done again")

    def test_invite_too_is_never_automatic(self) -> None:
        self.go()
        self.two_cards()
        event = self.cards()["calendar"]
        self.assertTrue(event["cal"]["guest"], "the guest tick exists on the card")
        self.assertFalse(event["cal"]["invite"], "and is off")
        self.assertEqual(self.calendar.created[0]["attendees"], [])
        self.assertFalse(self.press("invite:on", event["id"]), "a kept card has no tick to turn on")
        card = self.ui._call.cards.get(event["id"])
        self.assertEqual((card.fields["invite"], card.fields["invited"], card.send_updates), (False, 0, mcd.SEND_NONE))

    def test_a_hold_that_clashes_with_a_busy_time_waits_for_a_click(self) -> None:
        self.go(busy=(DENTIST,))
        self.two_cards()
        cards = self.cards()
        self.assertEqual(cards["todo"]["status"], "kept")
        self.assertEqual(cards["calendar"]["status"], "waiting")
        self.assertEqual(self.calendar.created, [])
        self.assertTrue(self.press("keep", cards["calendar"]["id"]), "the click is as it was")
        self.assertEqual(len(self.calendar.created), 1)

    def test_notion_or_the_calendar_not_set_up_leaves_the_cards_as_they_were(self) -> None:
        self.make(stream("meeting_live_two"), extra=ON)
        self.ui._todo_database = lambda: ""
        self.ui.calendar_for = lambda alias: None
        self.record = self.start_one(info=self.info())
        self.two_cards()
        self.assertEqual({card["status"] for card in self.board.body()["cards"]}, {"waiting"})
        self.assertEqual([card.get("note", "") for card in self.board.body()["cards"]], ["", ""], "nothing more is said")
        self.assertEqual((self.notion.calls, self.calendar.created), ([], []))
        self.assertEqual([row for row in self.rows() if "on my own" in row], [])

    def test_a_refusal_leaves_a_waiting_card_with_no_message_and_is_tried_once(self) -> None:
        self.make(stream("meeting_live_two"), extra=ON)
        self.notion.replies = [error(403, "restricted_resource")]
        self.calendar.create_error = gcal.CalendarError("Google said no")
        self.record = self.start_one(info=self.info())
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.two_cards()
            self.quiet(4)
        cards = self.board.body()["cards"]
        self.assertEqual({card["status"] for card in cards}, {"waiting"})
        self.assertEqual([card.get("note", "") for card in cards], ["", ""])
        self.assertEqual(len(self.notion.calls), 1, "tried once")
        self.assertEqual([row for row in self.rows() if "on my own" in row], [])
        self.assertEqual(autonomy_log.Log(self.c.config.data_dir).done, {})
        text = "\n".join(logs.output)
        self.assertNotIn("Google said no", text)
        # the owner's click still works as it always did
        self.calendar.create_error = None
        self.notion.replies = [self.notion.replies[0].__class__(200, {"object": "page", "id": "fedcba9876543210fedcba9876543210"})]
        self.assertTrue(self.press("keep", self.cards()["calendar"]["id"]))
        self.assertEqual(len(self.calendar.created), 1)

    def test_the_switch_off_and_the_master_switch_off_keep_every_card_waiting(self) -> None:
        for extra in ("\n[autonomy]\nmeetings = false\n", "\n[autonomy]\nenabled = false\nmeetings = true\n"):
            with self.subTest(extra=extra):
                self.go(extra=extra)
                self.two_cards()
                self.assertEqual({card["status"] for card in self.board.body()["cards"]}, {"waiting"})
                self.assertEqual((self.notion.calls, self.calendar.created), ([], []))
                self.assertTrue(self.press("keep", self.cards()["todo"]["id"]))     # the click, as ever
                self.assertEqual(len(self.notion.calls), 1)
                self.stop()

    def test_an_email_card_is_never_kept_on_its_own(self) -> None:
        cards = mcd.MeetingCards("m1", self.tmp_folder(), notion=object(), todo_database="x", calendar=object())
        email = mcd.MeetingCard("e1", mcd.KIND_EMAIL)
        cards._cards[email.id] = email                     # noqa: SLF001
        self.assertFalse(cards.can_keep_auto(email))
        self.assertIs(cards.keep_auto("e1"), email)
        self.assertEqual(email.status, mcd.STATUS_WAITING)

    def tmp_folder(self):
        import tempfile
        from pathlib import Path

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)

    def test_logs_hold_no_title_name_or_address(self) -> None:
        words = [TITLE, "Ana", "Lima", "example.com", PROMISE, "deck", "Budget", "Friday"]
        self.make(stream("meeting_live_two"), extra=ON)
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.record = self.start_one(info=self.info())
            self.two_cards()
            cards = self.cards()
            self.press("undo", cards["todo"]["id"])
            self.stop()
        text = "\n".join(logs.output)
        self.assertIn("kept on its own", text)
        for word in words:
            self.assertNotIn(word.casefold(), text.casefold(), word)


class TicksAndStartTests(AutoLive):
    def test_the_three_ticks_are_remembered_across_cards_and_a_restart_but_never_the_consent(self) -> None:
        self.make(extra=ON)
        card = self.open_card()
        self.assertEqual([t.isChecked() for t in (card.helper_tick, card.summary_tick, card.keep_tick)],
                         [False, False, False], "the first time: unticked")
        for tick in (card.helper_tick, card.summary_tick, card.keep_tick):
            tick.click()
        card.start_button.click()
        settle()
        self.assertTrue(self.m.is_recording())
        self.stop()
        again = self.open_card()
        self.assertEqual([t.isChecked() for t in (again.helper_tick, again.summary_tick, again.keep_tick)],
                         [True, True, True])
        self.assertFalse(again.tick.isChecked(), "the consent is never remembered")
        self.assertEqual(mt.DevicePrefs(self.m.prefs.path.parent).ticks(), (True, True, True), "after a restart too")
        again.keep_tick.click()                                  # leave one unticked: that is what is remembered
        again.start_button.click()
        settle()
        self.stop()
        later = self.open_card(self.info())                       # linked to a meeting: the same ticks
        self.assertEqual([t.isChecked() for t in (later.helper_tick, later.summary_tick, later.keep_tick)],
                         [True, True, False])
        self.assertEqual(mt.DevicePrefs(self.m.prefs.path.parent).ticks(), (True, True, False))

    def test_with_the_switch_off_nothing_is_remembered_and_the_card_is_as_it_was(self) -> None:
        self.make(extra="\n[autonomy]\nmeetings = false\n")
        card = self.open_card()
        self.assertEqual(card.start_button.text(), mv.START_TEXT)
        self.assertTrue(card.tick.isVisibleTo(card))
        self.assertFalse(card.start_button.isEnabled(), "Start waits for the consent tick")
        card.tick.click()
        for tick in (card.helper_tick, card.summary_tick, card.keep_tick):
            tick.click()
        card.start_button.click()
        settle()
        self.stop()
        self.assertEqual(self.m.prefs.ticks(), (False, False, False))
        again = self.open_card()
        self.assertEqual([t.isChecked() for t in (again.tick, again.helper_tick, again.summary_tick, again.keep_tick)],
                         [False] * 4)
        self.assertEqual(self.m.card_extras(), {})

    def test_one_button_is_the_consent_and_start_in_one_click(self) -> None:
        self.make(extra=ON)
        card = self.open_card()
        self.assertEqual(card.start_button.text(), mv.ONE_CLICK_TEXT)
        self.assertFalse(card.tick.isVisibleTo(card), "no separate consent tick")
        self.assertTrue(card.start_button.isEnabled())
        self.assertFalse(self.m.is_recording(), "opening the card records nothing")
        self.clock.advance(120)
        asked: list[mt.StartRequest] = []
        card.startClicked.connect(asked.append)
        card.start_button.click()
        settle()
        self.assertTrue(self.m.is_recording())
        self.assertEqual(asked[0].consent_at, self.clock.wall(), "the click is the consent, as old as the click")
        saved = self.m.store.load(self.m.recorder.record.id)
        self.assertTrue(saved.consent_confirmed)
        self.assertEqual(saved.consent_at, self.clock.wall())
        self.stop()

    def test_a_card_left_open_records_nothing_and_a_problem_blocks_the_button(self) -> None:
        self.make(extra=ON)
        self.ui.missing = lambda: "model"
        card = self.open_card()
        self.clock.advance(3600)
        self.assertFalse(self.m.is_recording())
        card.start_button.click()
        settle()
        self.assertFalse(self.m.is_recording(), "a missing model still refuses the start")
        self.assertTrue(card.problem_label.isVisibleTo(card))

    def test_a_stale_or_future_consent_never_starts_a_recording(self) -> None:
        self.make(extra=ON)
        for age in (timedelta(minutes=6), timedelta(hours=1), timedelta(minutes=-10)):
            request = mt.StartRequest(mt.MeetingInfo(), True, self.clock.wall() - age)
            with self.assertLogs("briefing_reader", level="WARNING"):
                self.assertFalse(self.m.start_recording(request), age)
            self.assertFalse(self.m.is_recording())
            self.assertEqual(self.m.store.list(), [])
        fresh = mt.StartRequest(mt.MeetingInfo(), True, self.clock.wall() - timedelta(minutes=4))
        self.assertTrue(self.m.start_recording(fresh))
        self.stop()

    def test_the_old_tick_older_than_five_minutes_is_still_refused_with_the_switch_off(self) -> None:
        self.make(extra="\n[autonomy]\nmeetings = false\n")
        card = self.open_card()
        card.tick.click()
        self.clock.advance(mv.CONSENT_FRESH_S + 30)
        card._on_start()
        settle()
        self.assertFalse(self.m.is_recording())
        self.assertTrue(card.stale_label.isVisibleTo(card))

    def test_the_voices_start_only_opens_the_card(self) -> None:
        self.make(extra=ON)
        self.assertTrue(self.press("start"))
        settle()
        self.assertFalse(self.m.is_recording())
        self.assertEqual(self.m.store.list(), [])
        self.assertTrue(self.m.stage.card.isVisible())


class AddBlockBase(tsa.SummaryAppCase):
    """Add block after a call: the summary of tests/test_meeting_summary_app.py, with ``extra`` as its [autonomy]."""

    extra = ON

    def setUp(self) -> None:
        patch = mock.patch.object(tsa, "MEETINGS_ON", tsa.MEETINGS_ON + self.extra)
        patch.start()
        self.addCleanup(patch.stop)

    def summarised(self):
        self.make(plan_stream(tsa.SUMMARY))
        for alias in ("personal", "work"):
            self.app.calendars[alias].stamps = True
        self.c._accounts_state["personal"] = (True, "", "")          # noqa: SLF001 - the worker's check
        meeting_id = self.meeting()
        self.m.summarise(meeting_id, "summarise")
        self.wait_done()
        return meeting_id, self.open(meeting_id)


class AddBlockTests(AddBlockBase):
    def test_add_block_is_one_step_with_the_normal_undo(self) -> None:
        meeting_id, view = self.summarised()
        calendar = self.app.calendars["personal"]
        view.action_rows()[0].add_button.click()
        settle()
        block, = self.meeting_cards(CALENDAR)
        self.assertTrue(wait_for(lambda: ("create", "Send Ana the numbers") in calendar.calls, 10))
        card = lambda: self.reading.action_card(block.id)               # noqa: E731
        self.assertTrue(wait_for(lambda: (card().status(), card().undo_text()) == (hud.CARD_ADDED, "Undo"), 10))
        self.assertTrue(any("Added on my own: a block from a meeting" in " ".join(row)
                            for row in self.reading.activity.entries()))
        self.assertEqual(autonomy_log.Log(self.c.config.data_dir).get(block.id).kind, autonomy.MEETINGS)
        offer = self.c._undos.get(block.id)
        if offer is not None:
            offer.shown -= 5                                                 # past the double-click guard
        card().undo_button.click()
        settle()
        self.assertTrue(wait_for(lambda: block.id not in self.c._jobs, 10))
        self.assertIn("undo_create", [call[0] for call in calendar.calls], "Undo took the event off the calendar")

    def test_a_follow_up_email_of_the_same_meeting_never_goes_by_itself(self) -> None:
        from briefing_reader import calendar_auto

        meeting_id, view = self.summarised()
        emails = self.meeting_cards()
        self.assertTrue(emails)
        for action in emails:
            self.assertIsNone(calendar_auto.kind_of(action, self.c.config), "it reaches other people: a click")
        wait_for(lambda: False, 0.4)
        self.assertEqual(self.app.senders["work"].sent, [])
        self.assertIsNone(self.c._send_hold)


class AddBlockOffTests(AddBlockBase):
    extra = "\n[autonomy]\nmeetings = false\n"

    def test_the_switch_off_leaves_the_proposed_block_waiting_for_its_own_add(self) -> None:
        meeting_id, view = self.summarised()
        calendar = self.app.calendars["personal"]
        view.action_rows()[0].add_button.click()
        settle()
        wait_for(lambda: False, 0.4)
        block, = self.meeting_cards(CALENDAR)
        self.assertFalse(any(str(call[0]).startswith("create") for call in calendar.calls), calendar.calls)
        self.assertEqual(self.reading.action_card(block.id).status(), hud.CARD_PENDING)
        self.assertEqual(self.reading.action_card(block.id).approve_text(), "Add block")


if __name__ == "__main__":
    unittest.main()
