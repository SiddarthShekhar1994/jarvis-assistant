"""Capture does the owner-only parts on its own (less friction part 4: ``[autonomy] capture``, capture_ui.py,
calendar_auto.py): a file or text dropped (or pasted) is read at once, and a capture's own-calendar cards (a Calendar
event, which never carries guests, or a to-do's block) are added at once with the click's own path and its Undo.

Covered: the drop reads at once and a link or a read Ask cannot take now still waits in the tray; the switch off (and the
master switch off) is the old behaviour (tray, Read it, cards wait for a click); an auto-added capture event has its Undo,
an ACTIVITY line and one log entry (the title in the file, never in a log); a capture RSVP / Move / Cancel / Email never
goes; a card in the past waits; ``kind_of`` without the config is still None for a capture card. Offscreen; fakes only; every
name is invented."""

from __future__ import annotations

import dataclasses
import logging
import unittest
from pathlib import Path

from PySide6.QtCore import QMimeData
from PySide6.QtWidgets import QApplication

from briefing_reader import actions, autonomy, autonomy_log, calendar_auto, capture_ui, config, hud
from briefing_reader.actions import MODE_CAPTURE, SOURCE_CAPTURE, parse_action_line
from tests.test_calendar_auto import AutoCase, card_of
from tests.test_capture_app import TERM, drop, mime_files
from tests.ui_fakes import AppHarness, fonts, settle, wait_for

_app: QApplication | None = None
ON = "\n[autonomy]\ncapture = true\n"
CAP_EVENT = "Calendar: Captured talk | 2026-10-07 19:00-21:00 | | Hall |"
CAP_PAST = "Calendar: Captured old talk | 2026-10-01 19:00-21:00 | | Hall |"
CAP_BLOCK = "Todo: title=Read chapter 9 | due=2026-10-08 | block=2026-10-06 19:00-21:00 | acct= | link="
CAP_RSVP = ("RSVP: acct=work | event=jts0001aa | cal=primary | answer=no | notify=external | title=Jarvis test sync | "
            "at=2026-10-05 14:00-15:00 | due= | link= | body=")
CAP_MOVE = ("Move: acct=work | event=jts0001aa | cal=primary | title=Jarvis test sync | at=2026-10-05 14:00-15:00 | "
            "to=2026-10-06 14:00-15:00 | notify=none | link= | body=")


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_capture_auto", "-platform", "offscreen"])
    fonts()


def cap(line: str) -> actions.ProposedAction:
    return card_of(line, SOURCE_CAPTURE, mode=MODE_CAPTURE)


class CardsGoTests(AutoCase):
    """The capture cards through the app's own list, as capture_ui hands them over."""

    extra = ON

    def test_a_capture_event_and_a_todo_block_are_added_at_once_with_undo(self) -> None:
        self.go()
        event, block = cap(CAP_EVENT), cap(CAP_BLOCK)
        self.c._take_capture_cards([("cap1", event), ("cap1", block)])        # noqa: SLF001
        self.done(event, block)
        titles = [call[1] for call in self.writes(self.personal)]
        self.assertEqual(sorted(titles), ["Captured talk", "Read chapter 9"])
        self.assertEqual(self.card(event).undo_text(), "Undo")
        self.assertEqual(self.log().get(event.id).kind, autonomy.CAPTURE)
        self.click_undo(event)
        self.assertTrue(any(call[0] == "undo" or call[0] == "delete" for call in self.personal.calls)
                        or self.log().get(event.id).undone)
        self.assertTrue(self.log().get(event.id).undone)

    def test_the_activity_line_and_the_logs(self) -> None:
        self.go()
        event = cap(CAP_EVENT)
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.c._take_capture_cards([("cap1", event)])                     # noqa: SLF001
            self.done(event)
        rows = [" ".join(entry) for entry in self.reading.activity.entries()]
        self.assertTrue(any("Added on my own: Captured talk" in row and calendar_auto.UNDO_SUB in row for row in rows),
                        rows)
        text = "\n".join(logs.output).casefold()
        for word in ("captured talk", "hall"):
            self.assertNotIn(word, text)

    def test_the_switch_off_the_master_off_and_calendar_alone_leave_the_card_waiting(self) -> None:
        for extra in ("\n[autonomy]\ncapture = false\n", "\n[autonomy]\nenabled = false\ncapture = true\n",
                      "\n[autonomy]\ncalendar = true\ncapture = false\n"):
            with self.subTest(extra=extra):
                self.extra = extra
                self.go()
                event = cap(CAP_EVENT)
                self.c._take_capture_cards([("cap1", event)])                 # noqa: SLF001
                wait_for(lambda: False, 0.3)
                self.waits(event)
                self.assertEqual(self.writes(self.personal), [])

    def test_a_rsvp_a_move_a_card_in_the_past_and_a_failed_one_keep_their_click(self) -> None:
        self.go()
        cards = [cap(CAP_RSVP), cap(CAP_MOVE), cap(CAP_PAST)]
        self.c._take_capture_cards([("cap1", card) for card in cards])        # noqa: SLF001
        wait_for(lambda: False, 0.4)
        self.quiet()
        self.assertEqual(self.writes(self.personal) + self.writes(self.work), [])
        for card in cards:
            self.assertEqual(self.reading.action_card(card.id).status(), hud.CARD_PENDING)
            self.assertIsNone(self.app.store.get(card.id))

    def test_the_shape_alone_is_none_without_the_config(self) -> None:
        event = cap(CAP_EVENT)
        self.assertIsNone(calendar_auto.kind_of(event))                        # as before this part
        self.assertEqual(calendar_auto.kind_of(event, config.load_config(config.PROJECT_ROOT)), autonomy.CAPTURE)
        off = dataclasses.replace(config.load_config(config.PROJECT_ROOT),
                                  autonomy=config.AutonomyConfig(capture=False))
        self.assertIsNone(calendar_auto.kind_of(event, off))
        for line in (CAP_RSVP, CAP_MOVE):
            self.assertIsNone(calendar_auto.kind_of(cap(line), config.load_config(config.PROJECT_ROOT)))
        # a standing agent's card is still never by itself, whatever the switches
        agent = card_of(CAP_EVENT, actions.SOURCE_STANDING, mode=actions.MODE_STANDING_RULE)
        self.assertIsNone(calendar_auto.kind_of(agent, config.load_config(config.PROJECT_ROOT)))


class DropTests(unittest.TestCase):
    extra = ON

    def make(self, extra: str = ON, **kw) -> None:
        self.app = AppHarness(self, ask=True, config_extra=extra, **kw)
        self.c = self.app.c
        self.app.reading(autoplay=False)                  # the reading state: cards that may go by themselves go
        self.c.window.resize(1120, 700)
        self.c.window.show()
        self.c._accounts_state["personal"] = (True, "", "")      # noqa: SLF001 - the worker's check, as it reports it
        settle()
        self.bar = self.c.window.reading.command_bar
        self.capture = self.c.capture
        self.capture._run_async = False
        self.capture._zone = lambda: "America/Los_Angeles"
        self.capture._windows_zone = lambda _name: None
        self.capture._show_frame = lambda summary, approvals, words: None
        self.app.calendars["personal"].stamps = True
        self.term = self.app.root / "fall-term.ics"
        self.term.write_bytes(TERM.encode("utf-8"))

    def cards(self) -> list:
        return [action for action in self.c._actions if action.source == SOURCE_CAPTURE]

    def test_a_dropped_calendar_file_is_read_at_once_and_its_events_added(self) -> None:
        self.make()
        self.assertTrue(drop(self.c.window, mime_files(self.term)))
        settle()
        self.assertFalse(self.bar.tray_active(), "read on the drop: nothing waits in the tray")
        self.assertEqual(len(self.capture.store.captures()), 1)
        self.assertTrue(wait_for(lambda: any(call[0] == "create" and call[1] in ("Chem lab", "Midterm")
                                             for call in self.app.calendars["personal"].calls), 10))
        for _ in range(40):                      # one card at a time: the next goes when the last one's result is in
            if not self.c._jobs and not self.c._ca_inflight and not self.c._ca_pending:
                break
            wait_for(lambda: False, 0.1)
        created = sorted(call[1] for call in self.app.calendars["personal"].calls if call[0] == "create")
        self.assertEqual(created, ["Chem lab", "Midterm"])                    # the berlin series can't be added, as ever

    def test_a_link_stays_in_the_tray_and_ask_off_for_a_picture_or_text_too(self) -> None:
        self.make()
        link = capture_ui.Pending(capture_ui.KIND_LINK, "a calendar link", url="https://example.org/term.ics")
        self.capture.offer(link)
        self.assertTrue(self.bar.tray_active())                               # a fetch needs Read it
        self.assertEqual(self.capture.store.captures(), [])
        self.capture.remove()
        self.capture._ask_enabled = lambda: False
        self.capture.offer(capture_ui.Pending(capture_ui.KIND_PASTED_TEXT, "pasted text", text="Lab Friday 3 PM"))
        self.assertTrue(self.bar.tray_active())                               # Ask cannot read it now: it waits

    def test_a_text_that_cannot_start_waits_in_the_tray_once_and_does_not_loop(self) -> None:
        self.make()
        self.capture._submit_mode = lambda request, words: False              # Ask is busy
        self.capture.offer(capture_ui.Pending(capture_ui.KIND_PASTED_TEXT, "pasted text", text="Lab Friday 3 PM"))
        self.assertTrue(self.bar.tray_active())
        self.assertEqual(self.capture.counts["read"], 1)

    def test_the_switch_off_is_the_old_behaviour(self) -> None:
        for extra in ("\n[autonomy]\ncapture = false\n", "\n[autonomy]\nenabled = false\n"):
            with self.subTest(extra=extra):
                self.make(extra)
                self.assertTrue(drop(self.c.window, mime_files(self.term)))
                self.assertTrue(self.bar.tray_active())
                self.assertEqual(self.capture.store.captures(), [])
                self.assertEqual(self.cards(), [])
                self.bar.tray_read.click()
                settle()
                self.assertTrue(self.cards())
                wait_for(lambda: False, 0.4)
                self.assertEqual([c for c in self.app.calendars["personal"].calls if c[0] == "create"], [])

    def test_logs_hold_no_file_name_or_title(self) -> None:
        self.make()
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            drop(self.c.window, mime_files(self.term))
            settle()
            wait_for(lambda: False, 0.8)
        text = "\n".join(logs.output).casefold()
        for word in ("fall-term", "chem lab", "midterm", "example.org"):
            self.assertNotIn(word, text)
        self.assertIn("read at once", text)


if __name__ == "__main__":
    unittest.main()
