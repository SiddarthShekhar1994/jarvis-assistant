"""Ask's and the briefing's own-calendar cards, and RSVP answers, are carried out at once (less friction part 2:
autonomy_log.py, calendar_auto.py, ui.py's _ca_* methods and approve_action(auto=True)).

Covered: the ``[autonomy]`` switches ``calendar`` and ``rsvp``; the log (file, reload, 30 days, LF and ascii); which card
shapes may go (``kind_of``); Google's guest count (``EventDetails.other_guests`` -> ``EventCheck.others``); and the app
(AppHarness: Qt offscreen, fake calendars that only record, nothing real reached): each automatic kind goes at once through
the click's own path with its Undo; an Undo marks the log and the card never goes by itself again; standing, capture,
meeting and web cards never go; a Move goes only when Google shows no other guest; not signed in, an account question, a
check that is not back, a mismatch and an RSVP note the card cuts all leave the card waiting and open nothing; one card
at a time; the switches; the ACTIVITY line; the logs hold no title. Also Add all without a dialog, the "Open" cards that
retire after a day (also across a restart) and the briefing run that brings only cards shown before. Every name, address
and id is invented.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import (actions, autonomy, autonomy_log, calendar_auto, config, executor, gcal, hud, live,
                             text_prep, ui)
from briefing_reader.actions import (MODE_CAPTURE, MODE_MEETING, MODE_PLAN, MODE_STANDING_RULE, SOURCE_ASK,
                                     SOURCE_BRIEFING, SOURCE_CAPTURE, SOURCE_STANDING, parse_action_line)
from briefing_reader.notion_client import fetch_briefing
from tests.ui_fakes import B_CALENDAR, CAL_LINE, MOVE_LINE, NOW, PDT, AppHarness, FakeCalendar, fonts, settle, wait_for

_app: QApplication | None = None
ON = "\n[autonomy]\ncalendar = true\nrsvp = true\n"
TODO_BLOCK = "Todo: title=Read chapter 4 | due=2026-10-07 | block=2026-10-06 19:00-21:00 | acct= | link="
RSVP_NO = ("RSVP: acct=work | event=jts0001aa | cal=primary | answer=no | notify=external | title=Jarvis test sync | "
           "at=2026-10-05 14:00-15:00 | due= | link= | body=")
RSVP_OTHER_TITLE = RSVP_NO.replace("title=Jarvis test sync", "title=A completely different meeting")
LONG_NOTE = "See you there. " + "Some harmless words to fill the card. " * 22
CANCEL_LINE = ("Cancel: acct=work | event=jts0001aa | cal=primary | notify=all | title=Jarvis test sync | "
               "at=2026-10-05 14:00-15:00 | link= | body=")
EMAIL_OK = ("Email: acct=work | to=ana@example.edu | cc= | subject=Budget numbers | due= | link= | "
            "body=Hi Ana,\\nThe numbers are in.\\nThanks")
OPEN_LINE = "Open: title=Lab form | link=https://docs.google.com/forms/lab"
OPEN_LINE_2 = "Open: title=Dorm survey | link=https://docs.google.com/forms/dorm"
CAL_THIRD = "Calendar: Lab safety talk | 2026-10-08 10:00-11:00 | | Science hall |"
CAL_FOURTH = "Calendar: Poster session | 2026-10-09 10:00-11:00 | | Gym |"
TITLES = ("Club general meeting", "Jarvis test sync", "Read chapter 4", "Study block", "Lab safety talk")


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_calendar_auto", "-platform", "offscreen"])
    fonts()


def card_of(line: str, source: str = SOURCE_BRIEFING, **changes) -> actions.ProposedAction:
    return dataclasses.replace(parse_action_line(line), source=source, **changes)


# --------------------------------------------------------------------------
class SwitchTests(unittest.TestCase):
    def load(self, text: str) -> config.Config:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.toml").write_text(text, encoding="utf-8")
            return config.load_config(root, environ={"LOCALAPPDATA": str(root / "local")})

    def test_both_switches_are_on_by_default_and_the_table_may_be_absent(self) -> None:
        self.assertEqual(config.AutonomyConfig(), config.AutonomyConfig(enabled=True, todos=True, calendar=True, rsvp=True))
        for text in ("", "[autonomy]\n"):
            cfg = self.load(text)
            self.assertTrue(autonomy.allowed(cfg, autonomy.CALENDAR))
            self.assertTrue(autonomy.allowed(cfg, autonomy.RSVP))
        # (part 4 added meetings, capture and docs to the kinds: the list is asserted on purpose)
        self.assertEqual(autonomy.KINDS, ("todos", "calendar", "rsvp", "settings", "meetings", "capture", "docs"))

    def test_each_switch_and_the_master_switch_turn_off(self) -> None:
        self.assertFalse(autonomy.allowed(self.load("[autonomy]\ncalendar = false\n"), autonomy.CALENDAR))
        self.assertTrue(autonomy.allowed(self.load("[autonomy]\ncalendar = false\n"), autonomy.RSVP))
        self.assertFalse(autonomy.allowed(self.load("[autonomy]\nrsvp = false\n"), autonomy.RSVP))
        self.assertTrue(autonomy.allowed(self.load("[autonomy]\nrsvp = false\n"), autonomy.CALENDAR))
        off = self.load("[autonomy]\nenabled = false\n")
        self.assertFalse(autonomy.allowed(off, autonomy.CALENDAR))
        self.assertFalse(autonomy.allowed(off, autonomy.RSVP))
        self.assertTrue(autonomy.allowed(object(), autonomy.RSVP))       # a config without the table: the defaults

    def test_the_shipped_config_lists_both_switches_on(self) -> None:
        shipped = config.load_config(config.PROJECT_ROOT, environ={"LOCALAPPDATA": str(Path(TemporaryDirectory().name))})
        self.assertTrue(shipped.autonomy.calendar)
        self.assertTrue(shipped.autonomy.rsvp)
        text = (config.PROJECT_ROOT / "config.toml").read_text(encoding="utf-8")
        self.assertIn("\ncalendar = true\n", text)
        self.assertIn("\nrsvp = true\n", text)


# --------------------------------------------------------------------------
class LogTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_a_record_survives_a_reload_and_an_undo_is_kept(self) -> None:
        log = autonomy_log.Log(self.dir)
        log.record("k1", "calendar", "Study block", NOW)
        self.assertIsNotNone(log.get("k1"))
        self.assertIsNone(log.get("k2"))
        again = autonomy_log.Log(self.dir)
        entry = again.get("k1")
        self.assertEqual((entry.kind, entry.title, entry.undone, entry.failed), ("calendar", "Study block", False, False))
        self.assertTrue(again.mark_undone("k1"))
        self.assertFalse(again.mark_undone("never-done"))
        self.assertTrue(autonomy_log.Log(self.dir).get("k1").undone)
        again.mark_failed("k1")
        self.assertTrue(autonomy_log.Log(self.dir).get("k1").failed)

    def test_the_file_is_lf_and_ascii_whatever_the_title(self) -> None:
        log = autonomy_log.Log(self.dir)
        log.record("k1", "calendar", "Café – plan", NOW)
        raw = (self.dir / autonomy_log.LOG_FILE).read_bytes()
        self.assertNotIn(b"\r", raw)
        raw.decode("ascii")
        self.assertEqual(autonomy_log.Log(self.dir).get("k1").title, "Café – plan")
        self.assertEqual(json.loads(raw)["version"], autonomy_log.VERSION)

    def test_entries_older_than_thirty_days_go_and_a_newer_one_stays(self) -> None:
        log = autonomy_log.Log(self.dir)
        log.record("old", "rsvp", "x", NOW - timedelta(days=31))
        log.see(["old-seen"], NOW - timedelta(days=31))
        log.record("new", "rsvp", "y", NOW)
        self.assertIsNone(log.get("old"))
        self.assertIsNotNone(log.get("new"))
        self.assertNotIn("old-seen", log.seen)
        self.assertIsNone(autonomy_log.Log(self.dir).get("old"))

    def test_today_lists_what_was_done_since_midnight_newest_first_without_failures(self) -> None:
        log = autonomy_log.Log(self.dir)
        log.record("a", "calendar", "A", NOW - timedelta(hours=3))
        log.record("b", "rsvp", "B", NOW - timedelta(hours=1))
        log.record("c", "calendar", "C", NOW - timedelta(hours=2))
        log.mark_failed("c")
        log.record("yesterday", "calendar", "Y", NOW - timedelta(days=1))
        self.assertEqual([entry.key for entry in log.today(NOW)], ["b", "a"])

    def test_seen_keeps_the_first_time_and_open_cards_retire_after_a_day(self) -> None:
        log = autonomy_log.Log(self.dir)
        self.assertEqual(log.see(["k1", "k2"], NOW), 2)
        self.assertEqual(log.see(["k1", "k3"], NOW + timedelta(hours=30)), 1)        # k1 keeps its first time
        self.assertEqual(log.first_seen("k1"), NOW)
        self.assertFalse(log.retired("k1", NOW + timedelta(hours=24)))
        self.assertTrue(log.retired("k1", NOW + timedelta(hours=24, seconds=1)))
        self.assertFalse(log.retired("unseen", NOW + timedelta(days=9)))
        self.assertTrue(autonomy_log.Log(self.dir).retired("k1", NOW + timedelta(hours=25)))   # across a restart

    def test_a_broken_or_foreign_file_is_ignored(self) -> None:
        path = self.dir / autonomy_log.LOG_FILE
        for text in ("{not json", '{"version": 99, "done": {}}', "[]"):
            path.write_text(text, encoding="utf-8")
            with self.assertLogs("briefing_reader.autonomy_log", level="WARNING"):
                log = autonomy_log.Log(self.dir)
            self.assertEqual((log.done, log.seen), ({}, {}))

    def test_the_logs_hold_no_title(self) -> None:
        with self.assertLogs("briefing_reader", level="DEBUG") as logged:
            log = autonomy_log.Log(self.dir)
            log.record("k1", "calendar", "Secret title", NOW)
            log.mark_undone("k1")
            log.see(["k1"], NOW)
            logging.getLogger("briefing_reader.test_calendar_auto").info("probe")   # (assertLogs needs one line)
        self.assertNotIn("Secret", "\n".join(logged.output))


# --------------------------------------------------------------------------
class ShapeTests(unittest.TestCase):
    def test_which_cards_may_go(self) -> None:
        both = {
            "calendar": card_of(B_CALENDAR),
            "ask calendar": card_of(B_CALENDAR, SOURCE_ASK),
            "todo block": card_of(TODO_BLOCK),
            "plan block": card_of(CAL_LINE, SOURCE_ASK, mode=MODE_PLAN),
            "move": card_of(MOVE_LINE),
        }
        for name, card in both.items():
            self.assertEqual(calendar_auto.kind_of(card), autonomy.CALENDAR, name)
        self.assertEqual(calendar_auto.kind_of(card_of(RSVP_NO)), autonomy.RSVP)
        self.assertEqual(calendar_auto.kind_of(card_of(RSVP_NO, SOURCE_ASK)), autonomy.RSVP)

    def test_every_other_shape_keeps_its_click(self) -> None:
        keeps = {
            "standing": card_of(B_CALENDAR, SOURCE_STANDING, mode=MODE_STANDING_RULE),
            "capture": card_of(B_CALENDAR, SOURCE_CAPTURE, mode=MODE_CAPTURE),
            "meeting block": card_of(B_CALENDAR, SOURCE_ASK, mode=MODE_MEETING),
            "web": card_of(B_CALENDAR, SOURCE_ASK, web=True),
            "warning": card_of(B_CALENDAR, warnings=("check the room",)),
            "cancel": card_of(CANCEL_LINE),
            "email": card_of(EMAIL_OK),
            "open": card_of(OPEN_LINE),
            "todo without a block": card_of("Todo: title=Print the poster | due=2026-10-08 | block= | acct= | link="),
            "an error": parse_action_line("Calendar: broken"),
            "plan rsvp": card_of(RSVP_NO, SOURCE_ASK, mode=MODE_PLAN),
        }
        for name, card in keeps.items():
            self.assertIsNone(calendar_auto.kind_of(card), name)

    def test_only_zero_other_guests_is_alone(self) -> None:
        self.assertTrue(calendar_auto.alone(executor.EventCheck("t", True, others=0)))
        self.assertFalse(calendar_auto.alone(executor.EventCheck("t", True, others=1)))
        self.assertFalse(calendar_auto.alone(executor.EventCheck("t", True)))        # not known
        self.assertFalse(calendar_auto.alone(None))


class GuestCountTests(unittest.TestCase):
    def details(self, item: dict) -> gcal.EventDetails:
        item = {"id": "e1", "summary": "x", "start": {"dateTime": "2026-10-05T14:00:00-07:00"},
                "end": {"dateTime": "2026-10-05T15:00:00-07:00"}, **item}
        return gcal._event_details(item, "e1", "primary")   # noqa: SLF001

    def test_no_attendees_means_no_other_guest(self) -> None:
        self.assertEqual(self.details({"organizer": {"email": "me@example.edu", "self": True}}).other_guests, 0)

    def test_only_you_on_the_list_is_no_other_guest(self) -> None:
        item = {"organizer": {"email": "me@example.edu", "self": True},
                "attendees": [{"email": "me@example.edu", "self": True, "organizer": True}]}
        self.assertEqual(self.details(item).other_guests, 0)

    def test_a_guest_or_a_room_or_a_foreign_organizer_counts(self) -> None:
        mine = {"email": "me@example.edu", "self": True}
        base = {"organizer": {"email": "me@example.edu", "self": True}}
        self.assertEqual(self.details({**base, "attendees": [mine, {"email": "sam@example.com"}]}).other_guests, 1)
        self.assertEqual(self.details({**base, "attendees": [mine, {"email": "room@example.com", "resource": True}]}
                                      ).other_guests, 1)
        theirs = {"organizer": {"email": "boss@example.com"}, "attendees": [mine]}
        self.assertEqual(self.details(theirs).other_guests, 1)

    def test_guests_google_left_out_are_unknown(self) -> None:
        item = {"organizer": {"email": "me@example.edu", "self": True}, "attendeesOmitted": True,
                "attendees": [{"email": "me@example.edu", "self": True}]}
        self.assertIsNone(self.details(item).other_guests)

    def test_the_check_carries_the_count_and_equality_ignores_it(self) -> None:
        item = self.details({"organizer": {"email": "me@example.edu", "self": True}})
        check = executor.check_event(card_of(MOVE_LINE), item, NOW.date())
        self.assertEqual(check.others, 0)
        self.assertEqual(check, dataclasses.replace(check, others=3))
        self.assertIsNone(executor.EventCheck("t", True).others)


# --------------------------------------------------------------------------
class AutoCase(unittest.TestCase):
    """One app on fake calendars with the two switches ON (the harness turns them off unless asked)."""

    extra = ON
    lines: tuple[str, ...] = ()
    alone = True                # the work event has no guest but the owner (Google's view): a Move may go by itself

    def make(self, *lines: str, personal_signed_in: bool = True) -> None:
        self.app = AppHarness(self, ask=False, lines=lines or self.lines, config_extra=self.extra)
        for calendar in self.app.calendars.values():
            calendar.stamps = True
        self.personal, self.work = self.app.calendars["personal"], self.app.calendars["work"]
        self.personal.signed_in = personal_signed_in
        if self.alone:
            self.work.events["jts0001aa"] = dataclasses.replace(self.work.events["jts0001aa"], other_guests=0)
        self.c = self.app.c
        self.reading = self.c.window.reading

    def start(self) -> None:
        self.app.reading(autoplay=False)
        self.reading.set_tab(ui.SCREEN_APPROVALS)
        self.c._accounts_state["personal"] = (self.personal.signed_in, "", "")   # the worker's check, as it reports it
        self.c._accounts_state["work"] = (True, "", "")
        self.c._refresh_actions_ui()
        self.c._ca_schedule()           # noqa: SLF001
        settle()

    def go(self, *lines: str, **kw) -> None:
        self.make(*lines, **kw)
        self.start()

    def card_of_kind(self, kind: str) -> actions.ProposedAction:
        return next(action for action in self.c._actions if action.kind == kind)

    def card(self, action: actions.ProposedAction) -> hud.ActionCard:
        view = self.reading.action_card(action.id)
        self.assertIsNotNone(view)
        return view

    def quiet(self) -> None:
        """Nothing is running and nothing is queued: whatever was going to happen has."""
        self.assertTrue(wait_for(lambda: not self.c._jobs and not self.c._ca_pending and not self.c._ca_inflight, 10))
        settle()

    def done(self, *actions_: actions.ProposedAction) -> None:
        self.assertTrue(wait_for(lambda: all((self.app.store.get(a.id) or {}).get("status") in (
            actions.STATUS_CREATED, actions.STATUS_EXISTS, actions.STATUS_SENT) for a in actions_), 10))
        self.quiet()

    def waits(self, action: actions.ProposedAction) -> None:
        """The card waits for a click as ever, and nothing was opened or started for it."""
        self.quiet()
        self.assertIsNone(self.app.store.get(action.id))
        self.assertEqual(self.card(action).status(), hud.CARD_PENDING)
        self.assertIsNone(self.c._dialog)
        self.assertIsNone(self.c._account_dialog)
        self.assertFalse(self.c._connect_running)
        self.assertNotIn("sign_in", [call[0] for cal in (self.personal, self.work) for call in cal.calls])

    def writes(self, calendar: FakeCalendar) -> list[tuple]:
        return [call for call in calendar.calls if call[0] in ("create", "respond", "move", "cancel")]

    def click_undo(self, action: actions.ProposedAction) -> None:
        offer = self.c._undos.get(action.id)
        if offer is not None:
            offer.shown -= 5                       # past the double-click guard
        self.card(action).undo_button.click()
        settle()
        self.assertTrue(wait_for(lambda: action.id not in self.c._jobs, 10))
        settle()

    def log(self) -> autonomy_log.Log:
        return autonomy_log.Log(self.c.config.data_dir)


class EachKindTests(AutoCase):
    def test_a_calendar_event_is_added_at_once_with_its_undo(self) -> None:
        self.go(B_CALENDAR)
        action = self.card_of_kind("calendar")
        self.done(action)
        self.assertEqual([call[0] for call in self.writes(self.personal)], ["create"])
        view = self.card(action)
        self.assertEqual((view.status(), view.undo_text()), (hud.CARD_ADDED, "Undo"))
        self.assertTrue(view.result_text().startswith("ADDED"), view.result_text())
        self.assertIsNone(self.c._send_hold)                          # no hold, no countdown: the click's own path
        self.assertIn(action.id, self.c._undos)

    def test_a_todo_block_is_added_at_once_with_its_undo(self) -> None:
        self.go(TODO_BLOCK)
        action = self.card_of_kind("todo")
        self.done(action)
        self.assertEqual([call[0] for call in self.writes(self.personal)], ["create"])
        self.assertEqual((self.card(action).status(), self.card(action).undo_text()), (hud.CARD_ADDED, "Undo"))

    def test_a_day_plan_block_is_added_at_once_and_one_that_has_passed_waits(self) -> None:
        self.go()
        ahead = card_of(CAL_LINE, SOURCE_ASK, mode=MODE_PLAN)         # Oct 6, 7 PM: still ahead of Sunday Oct 4
        gone = card_of("Calendar: Early block | 2026-10-04 09:00-10:00 | | |", SOURCE_ASK, mode=MODE_PLAN)
        self.c._take_ask_cards([ahead, gone])                         # noqa: SLF001
        self.done(ahead)
        self.assertEqual([call[0] for call in self.writes(self.personal)], ["create"])
        self.assertEqual(self.card(ahead).undo_text(), "Undo")
        self.waits(gone)                                              # (nothing hinted either: it is silent)
        self.assertEqual(self.card(gone).note(), "")

    def test_an_rsvp_is_answered_at_once_with_its_undo(self) -> None:
        self.go(RSVP_NO)
        action = self.card_of_kind("rsvp")
        self.done(action)
        self.assertIn(("respond", "jts0001aa", "no"), self.work.calls)
        self.assertEqual(self.work.events["jts0001aa"].self_response, "declined")
        view = self.card(action)
        self.assertTrue(view.result_text().startswith("DECLINED"), view.result_text())
        self.assertEqual(view.undo_text(), "Undo")

    def test_a_move_of_an_event_with_no_other_guest_goes_at_once_with_its_undo(self) -> None:
        self.go(MOVE_LINE)
        action = self.card_of_kind("move")
        self.done(action)
        self.assertEqual(self.work.events["jts0001aa"].start, datetime(2026, 10, 9, 14, tzinfo=PDT))
        self.assertEqual(self.card(action).undo_text(), "Undo")

    def test_ask_cards_go_the_same_way(self) -> None:
        self.go()
        ask = card_of(B_CALENDAR, SOURCE_ASK)
        self.c._take_ask_cards([ask])                                 # noqa: SLF001
        self.done(ask)
        self.assertEqual([call[0] for call in self.writes(self.personal)], ["create"])

    def test_the_result_path_is_the_clicks_so_a_second_run_is_the_same_as_a_click_would_make(self) -> None:
        self.go(B_CALENDAR)
        action = self.card_of_kind("calendar")
        self.done(action)
        saved = self.app.store.get(action.id)
        self.assertEqual(saved["status"], actions.STATUS_CREATED)
        self.assertEqual(saved["kind"], "calendar")


class UndoTests(AutoCase):
    def test_an_undo_ends_the_card_as_declined_and_it_is_never_done_or_proposed_again(self) -> None:
        # The fixes of 2026-12-03 (bug 1 of the live test): part 2 put the card back waiting with Approve / Deny after an
        # Undo, and it needed a Deny. An Undo of what Jarvis did by itself now means "I didn't want it": the card ends.
        self.go(B_CALENDAR)
        action = self.card_of_kind("calendar")
        self.done(action)
        self.assertFalse(self.log().get(action.id).undone)
        self.click_undo(action)
        self.assertEqual([call[0] for call in self.personal.calls if call[0].startswith("undo")], ["undo_create"])
        self.assertTrue(self.log().get(action.id).undone)
        view = self.card(action)
        self.assertEqual((view.status(), view.result_text(), view.undo_text()), (hud.CARD_DENIED, "UNDONE", ""))
        self.assertEqual(self.app.store.get(action.id)["status"], actions.STATUS_DENIED)
        self.assertNotIn(action.id, [card.id for card in self.c._pending_actions()])   # noqa: SLF001
        queue = self.reading.approvals_stage.queue
        self.assertIsNone(queue.tile(action.id))                      # not in NEEDS YOUR OK: in Decided today
        self.assertEqual([row.stamp for row in queue.decided_rows()], ["UNDONE"])
        for _ in range(2):                                            # scanned again and again: nothing is redone
            self.c._ca_schedule()                                     # noqa: SLF001
            self.c._ca_scan()                                         # noqa: SLF001
            self.quiet()
        self.c._set_actions(self.c._merged_actions())                 # noqa: SLF001 - the cards shown again
        settle()
        self.assertEqual(len(self.writes(self.personal)), 1)
        self.assertEqual(self.card(action).status(), hud.CARD_DENIED)

    def test_the_live_step_of_a_card_done_on_my_own_says_so(self) -> None:
        # Bug 4 of the live test: the ACTIVITY step list said "You approved" for what Jarvis did by itself.
        self.go(B_CALENDAR)
        action = self.card_of_kind("calendar")
        self.done(action)
        steps = [step.title for task in self.c.live.snapshot() for step in task.steps
                 if step.kind == live.ACTION_APPROVED]
        self.assertEqual(steps, [ui.AUTO_APPROVED_STEP])
        self.assertEqual(ui.AUTO_APPROVED_STEP, "Done on my own")

    def test_a_card_done_once_is_not_done_again_even_when_its_decision_is_forgotten(self) -> None:
        self.go(B_CALENDAR)
        action = self.card_of_kind("calendar")
        self.done(action)
        self.app.store.forget(action.id, (actions.STATUS_CREATED,))   # as if it had never been decided
        self.c._ca_schedule()                                         # noqa: SLF001
        self.quiet()
        self.assertEqual(len(self.writes(self.personal)), 1)

    def test_a_restart_remembers_it_too(self) -> None:
        self.go(B_CALENDAR)
        action = self.card_of_kind("calendar")
        self.done(action)
        key = action.id
        data_dir = self.c.config.data_dir

        def seed(cfg) -> None:                                        # a new run finds the log the first one left
            (cfg.data_dir).mkdir(parents=True, exist_ok=True)
            (cfg.data_dir / autonomy_log.LOG_FILE).write_bytes((data_dir / autonomy_log.LOG_FILE).read_bytes())

        second = AppHarness(self, ask=False, lines=(B_CALENDAR,), config_extra=ON, prepare=seed)
        second.reading(autoplay=False)
        second.c._accounts_state["personal"] = (True, "", "")         # noqa: SLF001
        second.c._ca_schedule()                                       # noqa: SLF001
        settle()
        wait_for(lambda: False, 0.4)
        self.assertEqual(second.calendars["personal"].calls and [c[0] for c in second.calendars["personal"].calls
                                                                  if c[0] == "create"], [])
        self.assertIsNotNone(autonomy_log.Log(second.c.config.data_dir).get(key))


class NotByItselfTests(AutoCase):
    def test_standing_capture_meeting_and_web_cards_wait_for_a_click(self) -> None:
        # Part 4: a capture's and a meeting's own-calendar cards go only under [autonomy] capture / meetings, which this
        # config (calendar and rsvp only) leaves off; tests/test_capture_auto.py and tests/test_meeting_auto.py cover them on.
        self.go()
        standing = card_of("Calendar: Agent block | 2026-10-06 19:00-21:00 | | |", SOURCE_STANDING, mode=MODE_STANDING_RULE)
        self.c._take_standing_cards([standing])                       # noqa: SLF001
        capture = card_of("Calendar: Captured talk | 2026-10-07 19:00-21:00 | | |", SOURCE_CAPTURE, mode=MODE_CAPTURE)
        self.c._take_capture_cards([("cap1", capture)])               # noqa: SLF001
        meeting = card_of("Calendar: Follow-up block | 2026-10-08 19:00-21:00 | | |", SOURCE_ASK, mode=MODE_MEETING)
        web = card_of("Calendar: Web found | 2026-10-09 19:00-21:00 | | |", SOURCE_ASK, web=True)
        self.c._take_ask_cards([meeting, web])                        # noqa: SLF001
        wait_for(lambda: False, 0.4)
        self.quiet()
        self.assertEqual(self.writes(self.personal), [])
        for card in (standing, capture, meeting, web):
            self.assertEqual(self.reading.action_card(card.id).status(), hud.CARD_PENDING)
            self.assertIsNone(self.app.store.get(card.id))

    def test_a_cancel_and_a_reply_and_an_email_keep_their_click(self) -> None:
        self.go(CANCEL_LINE, EMAIL_OK)
        wait_for(lambda: False, 0.5)
        self.quiet()
        self.assertEqual(self.writes(self.work), [])
        self.assertEqual(self.app.senders["work"].sent, [])
        self.assertIsNone(self.c._send_hold)
        for action in self.c._actions:
            self.assertIsNone(self.app.store.get(action.id))

    def test_a_move_with_other_guests_keeps_its_click(self) -> None:
        self.alone = False
        self.make(MOVE_LINE)
        self.work.events["jts0001aa"] = dataclasses.replace(self.work.events["jts0001aa"], other_guests=2)
        self.start()
        action = self.card_of_kind("move")
        self.assertTrue(wait_for(lambda: action.id in self.c._checks, 5))
        wait_for(lambda: False, 0.3)
        self.waits(action)
        self.assertEqual(self.writes(self.work), [])

    def test_a_move_whose_guest_count_is_not_known_keeps_its_click(self) -> None:
        self.alone = False
        self.go(MOVE_LINE)                                            # the fake's EventDetails has other_guests None
        action = self.card_of_kind("move")
        self.assertTrue(wait_for(lambda: action.id in self.c._checks, 5))
        self.assertIsNone(self.c._checks[action.id].others)
        wait_for(lambda: False, 0.3)
        self.waits(action)
        self.c.approve_action(action.id)                               # (the owner's click still carries it out)
        self.done(action)
        self.assertEqual(len(self.writes(self.work)), 1)

    def test_not_signed_in_nothing_is_started_and_no_sign_in_opens(self) -> None:
        self.go(B_CALENDAR, personal_signed_in=False)
        action = self.card_of_kind("calendar")
        wait_for(lambda: False, 0.4)
        self.waits(action)
        self.assertEqual(self.personal.calls and [c for c in self.personal.calls if c[0] in ("create", "sign_in")], [])

    def test_an_account_whose_google_account_is_not_confirmed_asks_nothing_by_itself(self) -> None:
        self.make(B_CALENDAR, RSVP_NO)
        for calendar in (self.personal, self.work):
            calendar.pending_confirmation = lambda: "someone@example.org"
            calendar.needs_confirmation = lambda: True
        self.start()
        wait_for(lambda: False, 0.5)
        self.quiet()
        self.assertIsNone(self.c._account_dialog)                      # the question is the click's, not Jarvis's
        self.assertEqual(self.writes(self.personal) + self.writes(self.work), [])
        for action in self.c._actions:
            self.assertIsNone(self.app.store.get(action.id))

    def test_a_check_that_is_not_back_keeps_the_card_waiting_and_it_goes_when_it_arrives(self) -> None:
        self.make(RSVP_NO)
        gate = threading.Event()
        real = self.work.get_event

        def slow(*args, **kwargs):
            gate.wait(5)
            return real(*args, **kwargs)

        self.work.get_event = slow
        self.start()
        action = self.card_of_kind("rsvp")
        wait_for(lambda: False, 0.3)
        self.assertNotIn(action.id, self.c._checks)
        self.assertEqual(self.writes(self.work), [])
        self.assertIsNone(self.app.store.get(action.id))
        self.assertEqual(self.card(action).note(), "")                 # no "checking first" note: nothing was clicked
        gate.set()
        self.done(action)
        self.assertEqual([call[:2] for call in self.writes(self.work)], [("respond", "jts0001aa")])

    def test_a_check_that_says_no_keeps_the_click(self) -> None:
        self.make(RSVP_NO)
        del self.work.events["jts0001aa"]                              # Google: no such event
        self.start()
        action = self.card_of_kind("rsvp")
        self.assertTrue(wait_for(lambda: action.id in self.c._checks, 5))
        self.waits(action)

    def test_a_mismatch_is_never_answered_by_itself(self) -> None:
        self.go(RSVP_OTHER_TITLE)
        action = self.card_of_kind("rsvp")
        self.assertTrue(wait_for(lambda: action.id in self.c._checks, 5))
        self.assertTrue(self.c._checks[action.id].mismatch)
        wait_for(lambda: False, 0.3)
        self.waits(action)
        self.assertNotIn(action.id, self.c._mismatch_seen)             # not even the "say it once" step ran
        self.assertEqual(self.card(action).note(), "")

    def test_an_rsvp_note_the_card_cuts_is_never_sent_unread_and_no_dialog_opens(self) -> None:
        self.go(RSVP_NO + LONG_NOTE)
        action = self.card_of_kind("rsvp")
        self.assertTrue(wait_for(lambda: action.id in self.c._checks, 5))
        self.assertTrue(self.card(action).body_cut())
        wait_for(lambda: False, 0.3)
        self.waits(action)
        self.assertEqual(self.writes(self.work), [])

    def test_an_rsvp_with_a_short_note_goes(self) -> None:
        self.go(RSVP_NO + "Running late")
        action = self.card_of_kind("rsvp")
        self.done(action)
        self.assertEqual(len(self.writes(self.work)), 1)

    def test_an_edited_card_waits_for_its_owner(self) -> None:
        self.make(RSVP_NO)
        gate = threading.Event()
        real = self.work.get_event
        self.work.get_event = lambda *a, **k: (gate.wait(5), real(*a, **k))[1]
        self.start()
        action = self.card_of_kind("rsvp")
        self.c._edits[action.id] = executor.ActionEdit(answer="maybe")   # noqa: SLF001 - the owner changed it in Edit
        gate.set()
        wait_for(lambda: action.id in self.c._checks, 5)
        self.c._ca_schedule()                                          # noqa: SLF001
        wait_for(lambda: False, 0.3)
        self.assertEqual(self.writes(self.work), [])


class QueueTests(AutoCase):
    def test_one_card_at_a_time_the_next_when_the_running_one_ends(self) -> None:
        self.make(B_CALENDAR, CAL_THIRD, CAL_FOURTH)
        gate = threading.Event()
        real = self.personal.create_event

        def slow(action, *args, **kwargs):
            gate.wait(5)
            return real(action, *args, **kwargs)

        self.personal.create_event = slow
        self.start()
        self.assertTrue(wait_for(lambda: len(self.c._jobs) == 1, 5))
        wait_for(lambda: False, 0.3)
        self.assertEqual(len(self.c._jobs), 1)                         # one at a time
        self.assertLessEqual(len(self.writes(self.personal)), 1)
        started = [call for call in self.personal.calls if call[0] == "create"]
        self.assertLessEqual(len(started), 1)
        gate.set()
        every = [a for a in self.c._actions if a.kind == "calendar"]
        self.done(*every)
        self.assertEqual(len(self.writes(self.personal)), 3)           # each exactly once
        self.assertEqual(len({call[1] for call in self.writes(self.personal)}), 3)
        self.assertEqual(len([e for e in self.log().done.values() if e.kind == autonomy.CALENDAR]), 3)

    def test_a_running_approval_of_the_owner_holds_the_queue_and_the_card_goes_after_it(self) -> None:
        self.make(B_CALENDAR)
        self.personal.signed_in = True
        self.c._jobs["owner-card"] = "working"                          # noqa: SLF001 - another approval is running
        self.start()
        wait_for(lambda: False, 0.3)
        self.assertEqual(self.writes(self.personal), [])
        self.c._jobs.pop("owner-card")                                  # noqa: SLF001
        self.c._ca_schedule()                                           # noqa: SLF001
        self.done(self.card_of_kind("calendar"))
        self.assertEqual(len(self.writes(self.personal)), 1)

    def test_a_failed_card_is_not_tried_again_and_waits_for_a_click(self) -> None:
        self.make(B_CALENDAR)
        calls = []

        def broken(action, *args, **kwargs):
            calls.append(action.title)
            raise gcal.CalendarError("Could not reach Google Calendar (OSError)")

        self.personal.create_event = broken
        self.start()
        action = self.card_of_kind("calendar")
        self.assertTrue(wait_for(lambda: (self.app.store.get(action.id) or {}).get("status") == actions.STATUS_FAILED, 10))
        self.quiet()
        for _ in range(2):
            self.c._ca_schedule()                                       # noqa: SLF001
            self.quiet()
        self.assertEqual(len(calls), 1)                                 # no loop: Retry is the owner's click
        self.assertTrue(self.log().get(action.id).failed)
        self.assertEqual(self.log().today(self.c._now()), [])           # a failure is not "done on my own"


class SwitchOffTests(AutoCase):
    lines = (B_CALENDAR, RSVP_NO)

    def goes(self) -> tuple[bool, bool]:
        self.go()
        wait_for(lambda: self.writes(self.personal) or self.writes(self.work), 1.5)
        self.quiet()
        return bool(self.writes(self.personal)), bool(self.writes(self.work))

    def test_both_on_both_go(self) -> None:
        self.assertEqual(self.goes(), (True, True))

    def test_the_master_switch_off_is_the_old_behaviour(self) -> None:
        self.extra = "\n[autonomy]\nenabled = false\ncalendar = true\nrsvp = true\n"   # (the kinds on, the master off)
        self.assertEqual(self.goes(), (False, False))
        for action in self.c._actions:
            self.assertEqual(self.card(action).status(), hud.CARD_PENDING)
            self.assertIsNone(self.app.store.get(action.id))
        self.assertEqual(self.log().done, {})
        self.card(next(a for a in self.c._actions if a.kind == "calendar")).approve_button.click()   # a click works
        self.assertTrue(wait_for(lambda: bool(self.writes(self.personal)), 10))

    def test_the_calendar_switch_off_leaves_calendar_cards_waiting_and_rsvps_going(self) -> None:
        self.extra = "\n[autonomy]\ncalendar = false\nrsvp = true\n"
        self.assertEqual(self.goes(), (False, True))

    def test_the_rsvp_switch_off_leaves_rsvps_waiting_and_calendar_cards_going(self) -> None:
        self.extra = "\n[autonomy]\ncalendar = true\nrsvp = false\n"
        self.assertEqual(self.goes(), (True, False))

    def test_a_move_follows_the_calendar_switch_not_the_rsvp_one(self) -> None:
        self.extra = "\n[autonomy]\ncalendar = false\nrsvp = true\n"
        self.go(MOVE_LINE)
        action = self.card_of_kind("move")
        self.assertTrue(wait_for(lambda: action.id in self.c._checks, 5))
        self.waits(action)


class SayingSoTests(AutoCase):
    def rows(self) -> list[str]:
        return [" ".join(entry) for entry in self.reading.activity.entries()]

    def test_one_activity_line_per_card_done_on_its_own(self) -> None:
        self.go(B_CALENDAR, RSVP_NO)
        self.done(*self.c._actions)
        rows = self.rows()
        own = [row for row in rows if "on my own" in row]
        self.assertEqual(len(own), 2)
        self.assertTrue(any("Added on my own: Club general meeting" in row and calendar_auto.UNDO_SUB in row
                            for row in own), own)
        self.assertTrue(any("Answered on my own:" in row for row in own), own)

    def test_a_click_makes_no_such_line(self) -> None:
        self.extra = "\n[autonomy]\nenabled = false\n"
        self.go(B_CALENDAR)
        action = self.card_of_kind("calendar")
        self.card(action).approve_button.click()
        self.done(action)
        self.assertEqual([row for row in self.rows() if "on my own" in row], [])

    def test_a_plan_block_is_named_by_its_kind_only(self) -> None:
        self.go()
        block = card_of("Calendar: Secret plan title | 2026-10-06 19:00-21:00 | | |", SOURCE_ASK, mode=MODE_PLAN)
        self.c._take_ask_cards([block])                                # noqa: SLF001
        self.done(block)
        rows = " ".join(self.rows())
        self.assertIn("Added on my own: a plan block", rows)
        self.assertNotIn("Secret plan title", rows)

    def test_the_logs_hold_ids_and_kinds_but_no_title(self) -> None:
        with self.assertLogs("briefing_reader", level="DEBUG") as logged:
            self.go(B_CALENDAR, RSVP_NO, TODO_BLOCK)
            self.done(*[a for a in self.c._actions if calendar_auto.kind_of(a)])
            for action in list(self.c._actions):
                if action.id in self.c._undos:
                    self.click_undo(action)
                    break
        text = "\n".join(logged.output)
        self.assertIn("on its own", text)
        for title in TITLES:
            self.assertNotIn(title, text)
        self.assertNotIn("evt-new", text)

    def test_the_log_file_names_the_card_its_kind_and_the_time(self) -> None:
        self.go(B_CALENDAR)
        action = self.card_of_kind("calendar")
        self.done(action)
        raw = (self.c.config.data_dir / autonomy_log.LOG_FILE).read_bytes()
        self.assertNotIn(b"\r", raw)
        entry = json.loads(raw)["done"][action.id]
        self.assertEqual(entry["kind"], "calendar")
        self.assertFalse(entry["undone"])
        self.assertTrue(entry["at"].startswith("2026-10-04T13:5"))


# --------------------------------------------------------------------------
class AddAllTests(AutoCase):
    """The bar's Add all starts at once: no confirm dialog (the cards are not done by themselves here: calendar off)."""

    extra = "\n[autonomy]\ncalendar = false\nrsvp = false\n"

    def test_the_bar_adds_the_listed_cards_at_once_and_opens_no_dialog(self) -> None:
        self.make(B_CALENDAR, CAL_THIRD, TODO_BLOCK)
        self.start()
        stage = self.reading.approvals_stage
        self.c._accounts_state["personal"] = (True, "", "")
        self.c._refresh_actions_ui()
        settle()
        self.assertEqual(stage.batch_bar.button.text(), "Add all 3 to calendar")
        with mock.patch.object(hud, "BatchConfirmDialog", side_effect=AssertionError("no dialog")):
            stage.batch_bar.button.click()
            settle()
        self.assertIsNone(self.c._batch_dialog)
        every = [a for a in self.c._actions if a.kind in ("calendar", "todo")]
        self.assertTrue(wait_for(lambda: self.c._batch is None and len(self.writes(self.personal)) == 3, 15))
        self.done(*every)
        for action in every:
            self.assertEqual(self.card(action).undo_text(), "Undo")     # every card keeps its Undo

    def test_a_second_click_during_it_starts_nothing_more(self) -> None:
        self.make(B_CALENDAR, CAL_THIRD)
        self.start()
        self.c._accounts_state["personal"] = (True, "", "")
        self.c._refresh_actions_ui()
        self.c.request_batch()
        self.c.request_batch()
        every = [a for a in self.c._actions if a.kind == "calendar"]
        self.done(*every)
        self.assertEqual(len(self.writes(self.personal)), 2)

    def test_the_old_confirm_text_is_gone_from_the_bar(self) -> None:
        from briefing_reader import approvals_view

        self.assertNotIn("...", approvals_view.BATCH_ADD_TEXT)
        self.assertNotIn("confirm", approvals_view.BATCH_TIP)


# --------------------------------------------------------------------------
class OpenRetireTests(AutoCase):
    extra = ON

    def open_ids(self) -> list[str]:
        return [a.id for a in self.c._actions if a.kind == "open"]

    def test_an_open_card_first_shown_over_a_day_ago_is_no_longer_shown(self) -> None:
        self.go(OPEN_LINE, OPEN_LINE_2, B_CALENDAR)
        ids = self.open_ids()
        self.assertEqual(len(ids), 2)
        self.assertTrue(all(self.log().first_seen(i) is not None for i in ids))      # remembered when shown
        self.app.clock.advance(minutes=23 * 60)
        self.c._set_actions(self.c._merged_actions())                      # noqa: SLF001
        self.assertEqual(self.open_ids(), ids)                             # a day has not passed yet
        self.app.clock.advance(minutes=2 * 60)
        self.c._set_actions(self.c._merged_actions())                      # noqa: SLF001
        self.assertEqual(self.open_ids(), [])
        for open_id in ids:
            self.assertIsNone(self.app.store.get(open_id))                 # left out, never marked done
        self.assertEqual(len([a for a in self.c._actions if a.kind == "calendar"]), 1)

    def test_an_open_card_the_owner_decided_keeps_its_row(self) -> None:
        self.go(OPEN_LINE)
        open_card = next(a for a in self.c._actions if a.kind == "open")
        self.app.store.set(open_card.id, actions.STATUS_DONE, kind="open")
        self.app.clock.advance(minutes=30 * 60)
        self.c._set_actions(self.c._merged_actions())                      # noqa: SLF001
        self.assertEqual(self.open_ids(), [open_card.id])

    def test_it_survives_a_restart(self) -> None:
        card_id = parse_action_line(OPEN_LINE).id
        old = NOW - timedelta(hours=25)

        def seed(cfg) -> None:                                             # the first run showed it 25 hours ago
            autonomy_log.Log(cfg.data_dir).see([card_id], old)

        app = AppHarness(self, ask=False, lines=(OPEN_LINE, B_CALENDAR), config_extra=ON, prepare=seed)
        app.reading(autoplay=False)
        settle()
        self.assertEqual([a.id for a in app.c._actions if a.kind == "open"], [])      # noqa: SLF001
        self.assertEqual(len([a for a in app.c._actions if a.kind == "calendar"]), 1)   # noqa: SLF001

    def test_an_open_card_shown_a_moment_ago_is_shown(self) -> None:
        card_id = parse_action_line(OPEN_LINE).id

        def seed(cfg) -> None:
            autonomy_log.Log(cfg.data_dir).see([card_id], NOW - timedelta(hours=3))

        app = AppHarness(self, ask=False, lines=(OPEN_LINE,), config_extra=ON, prepare=seed)
        app.reading(autoplay=False)
        settle()
        self.assertEqual([a.id for a in app.c._actions if a.kind == "open"], [card_id])   # noqa: SLF001


# --------------------------------------------------------------------------
class QuietRerunTests(AutoCase):
    """A briefing run whose undecided cards were all shown before says nothing more about them."""

    def make_with_seen(self, lines: tuple[str, ...], seen: tuple[str, ...]) -> AppHarness:
        ids = [parse_action_line(line).id for line in seen]

        def seed(cfg) -> None:
            autonomy_log.Log(cfg.data_dir).see(ids, NOW - timedelta(hours=6))

        app = AppHarness(self, ask=False, lines=lines, config_extra=self.extra, prepare=seed)
        app.reading(autoplay=False)
        settle()
        return app

    @staticmethod
    def script_has_needs_ok(app: AppHarness) -> bool:
        return any(section.key == text_prep.ACTIONS_KEY for section in app.c._build_script(False).sections)   # noqa: SLF001

    def test_a_first_run_names_its_cards_in_needs_your_ok(self) -> None:
        app = self.make_with_seen((EMAIL_OK, OPEN_LINE), ())
        self.assertTrue(self.script_has_needs_ok(app))
        self.assertEqual(len(app.c._fresh_page_actions()), 2)               # noqa: SLF001

    def test_the_same_undecided_cards_again_say_nothing(self) -> None:
        app = self.make_with_seen((EMAIL_OK, OPEN_LINE), (EMAIL_OK, OPEN_LINE))
        self.assertEqual(app.c._fresh_page_actions(), [])                   # noqa: SLF001
        self.assertFalse(self.script_has_needs_ok(app))
        self.assertEqual(len(app.c._pending_actions()), 2)                  # noqa: SLF001 - the list, chip and Ask have both
        self.assertEqual(len(app.c._pending_page_actions()), 2)             # noqa: SLF001
        self.assertEqual(app.c._context_facts(spoken=True).approvals, 0)    # noqa: SLF001 - no "two proposals ..." aloud
        self.assertEqual(app.c._context_facts().approvals, 2)               # noqa: SLF001 - the tile shows the truth
        self.assertEqual(app.c._greeting_context(), "")                     # noqa: SLF001

    def test_a_subset_of_what_was_shown_is_quiet_and_a_new_card_is_named_alone(self) -> None:
        app = self.make_with_seen((EMAIL_OK, OPEN_LINE), (EMAIL_OK, OPEN_LINE, OPEN_LINE_2))
        self.assertFalse(self.script_has_needs_ok(app))
        new = self.make_with_seen((EMAIL_OK, OPEN_LINE, OPEN_LINE_2), (EMAIL_OK, OPEN_LINE))
        fresh = new.c._fresh_page_actions()                                 # noqa: SLF001
        self.assertEqual([a.id for a in fresh], [parse_action_line(OPEN_LINE_2).id])
        section = next(s for s in new.c._build_script(False).sections if s.key == text_prep.ACTIONS_KEY)   # noqa: SLF001
        self.assertIn("One item needs your OK", section.items[0].spoken)
        self.assertIn("a link to check", section.items[0].spoken)
        self.assertEqual(new.c._context_facts(spoken=True).approvals, 1)    # noqa: SLF001

    def test_cards_are_remembered_when_shown_and_a_hidden_run_remembers_nothing(self) -> None:
        app = AppHarness(self, ask=False, lines=(EMAIL_OK, OPEN_LINE), config_extra=self.extra)
        app.briefing()                                                      # a page taken, nothing shown yet
        self.assertEqual(autonomy_log.Log(app.c.config.data_dir).seen, {})  # noqa: SLF001
        app.c.enter_reading(autoplay=False)
        settle()
        self.assertEqual(len(autonomy_log.Log(app.c.config.data_dir).seen), 2)   # noqa: SLF001

    def test_a_decided_card_is_not_remembered_as_waiting(self) -> None:
        app = AppHarness(self, ask=False, lines=(EMAIL_OK, OPEN_LINE), config_extra=self.extra)
        app.briefing()
        decided = parse_action_line(OPEN_LINE)
        app.store.set(decided.id, actions.STATUS_DONE, kind="open")
        app.c.enter_reading(autoplay=False)
        settle()
        self.assertEqual(set(autonomy_log.Log(app.c.config.data_dir).seen), {parse_action_line(EMAIL_OK).id})  # noqa: SLF001

    def test_a_newer_page_in_the_same_run_does_not_read_the_same_cards_again(self) -> None:
        app = self.make_with_seen((EMAIL_OK, OPEN_LINE), ())
        self.assertEqual(len(app.c._fresh_page_actions()), 2)               # noqa: SLF001 - first page: both are new
        app.c._actions_key = ""                                             # noqa: SLF001 - the page changed
        app.c._take_actions(fetch_briefing(app.client, app.config.page_id))   # noqa: SLF001 - as a newer page is taken
        self.assertEqual(app.c._fresh_page_actions(), [])                   # noqa: SLF001 - already shown in this run


if __name__ == "__main__":
    unittest.main()
