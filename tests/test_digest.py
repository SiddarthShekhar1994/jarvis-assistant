"""Chief of staff E7: one "needs you" digest instead of announcing every card as it arrives.

Pure parts first (which card is urgent, the times, held, "Yes to these N" 's own-things set, the ledger), then the app:
a standing run that is not urgent is not said as it comes (an urgent one is), the digest line is said once at its time
(never in quiet hours, on a call, locked or while a meeting records; a time missed while Jarvis was closed is said at
the next open), the canvas frame is titled "Needs you - 1 PM" for the hour after, nothing is ever hidden (the count and
the Approvals cards stay), "Yes to these N" carries out only the owner's own undoable cards, and [autonomy] digest off
is exactly as it was. Qt runs offscreen; fakes only; every name and address is invented."""

from __future__ import annotations

import dataclasses
import json
import logging
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from briefing_reader import approvals_view, digest, hud, owner_rules, standing_ui, ui
from briefing_reader.actions import (MODE_MEETING, MODE_PLAN, SOURCE_ASK, SOURCE_BRIEFING, SOURCE_CAPTURE,
                                     SOURCE_STANDING, parse_action_line)
from briefing_reader.board import resting
from briefing_reader.speech import KIND_NOTICE
from briefing_reader.standing.store import AppState
from tests.standing_fakes import (STANDING_ON, SUBJECT, agent_data, card_receipt, consent, files_of, rule_data,
                                  save_jobs, tell_receipt, todo_record, write_run)
from tests.test_canvas import CARDS, CanvasApp
from tests.ui_fakes import B_CALENDAR, CAL_LINE, MOVE_LINE, NOW, AppHarness, fonts, settle, wait_for

_app: QApplication | None = None
PDT = timezone(timedelta(hours=-7))
TIMES = ("09:00", "13:00", "17:30")
DIGEST_ON = "\n[autonomy]\ndigest = true\n"
TODO_BLOCK = "Todo: title=Read chapter 4 | due=2026-10-09 | block=2026-10-07 19:00-21:00 | acct= | link="
TODO_PLAIN = "Todo: title=Read chapter 5 | due=2026-10-09 | block= | acct= | link="
CAL_THIRD = "Calendar: Lab safety talk | 2026-10-08 10:00-11:00 | | Science hall |"
EMAIL_OK = ("Email: acct=work | to=ana@example.edu | cc= | subject=Budget numbers | due= | link= | "
            "body=Hi Ana,\\nThe numbers are in.\\nThanks")
REPLY_URGENT = ("Reply: acct=work | thread=thr0000555 | msgid=<AB1@mail.example.com> | gmid=msg0000555 | "
                "to=boss@school.example | cc= | subject=Re: Zq7 Budget | replied=no | due= | link= | body=Hi,\\nOn it.")
RSVP_YES = ("RSVP: acct=work | event=jts0001aa | cal=primary | answer=yes | notify=external | title=Zq7 Sync | "
            "at=2026-10-04 14:00-15:00 | due= | link= | body=")
CANCEL_LINE = ("Cancel: acct=work | event=jts0001aa | cal=primary | notify=all | title=Zq7 Sync | "
               "at=2026-10-05 14:00-15:00 | link= | body=")
OPEN_LINE = "Open: title=Lab form | link=https://docs.google.com/forms/lab"


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_digest", "-platform", "offscreen"])
    fonts()


def line(text: str, **changes):
    card = parse_action_line(text)
    assert not card.error, card.error
    return dataclasses.replace(card, **changes) if changes else card


def at(hour: int, minute: int = 0, *, days: int = 0) -> datetime:
    return datetime(2026, 10, 4, hour, minute, tzinfo=PDT) + timedelta(days=days)


def cfg(**auto):
    base = dict(enabled=True, digest=True, digest_times=TIMES)
    base.update(auto)
    return SimpleNamespace(autonomy=SimpleNamespace(**base))


def rules_with(test: unittest.TestCase, *sentences: str):
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    store = owner_rules.Store(Path(folder.name))
    for sentence in sentences:
        found = owner_rules.parse(sentence)
        assert not isinstance(found, owner_rules.Refusal) and found is not None, sentence
        store.add(found)
    return store


# --------------------------------------------------------------------------
# Which card is urgent
# --------------------------------------------------------------------------

class UrgentTests(unittest.TestCase):
    NOW = at(12, 0)

    def test_a_calendar_event_in_the_next_two_hours_is_urgent_a_later_one_is_not(self) -> None:
        soon = line("Calendar: Lab talk | 2026-10-04 13:30-14:30 | | Hall |")
        edge = line("Calendar: Lab talk | 2026-10-04 14:00-15:00 | | Hall |")
        later = line("Calendar: Lab talk | 2026-10-04 14:01-15:00 | | Hall |")
        tomorrow = line(B_CALENDAR)
        self.assertTrue(digest.urgent(soon, self.NOW))
        self.assertTrue(digest.urgent(edge, self.NOW))                       # exactly two hours: still
        self.assertFalse(digest.urgent(later, self.NOW))
        self.assertFalse(digest.urgent(tomorrow, self.NOW))
        under_way = line("Calendar: Lab talk | 2026-10-04 11:30-12:30 | | Hall |")
        self.assertTrue(digest.urgent(under_way, self.NOW))                  # on now
        over = line("Calendar: Lab talk | 2026-10-04 09:00-10:00 | | Hall |")
        self.assertFalse(digest.urgent(over, self.NOW))

    def test_an_rsvp_or_move_for_a_meeting_in_the_next_two_hours_is_urgent(self) -> None:
        self.assertTrue(digest.urgent(line(RSVP_YES), self.NOW))             # at= 2 PM, two hours away
        self.assertFalse(digest.urgent(line(RSVP_YES), at(9, 0)))            # five hours away
        self.assertFalse(digest.urgent(line(MOVE_LINE), self.NOW))           # days away, to days away
        self.assertTrue(digest.urgent(line(CANCEL_LINE.replace("2026-10-05", "2026-10-04")), self.NOW))

    def test_a_deadline_due_today_is_urgent(self) -> None:
        today = line(TODO_PLAIN.replace("2026-10-09", "2026-10-04"))
        later = line(TODO_PLAIN)
        self.assertTrue(digest.urgent(today, self.NOW))
        self.assertFalse(digest.urgent(later, self.NOW))
        block_soon = line("Todo: title=Read | due=2026-10-09 | block=2026-10-04 13:00-14:00 | acct= | link=")
        self.assertTrue(digest.urgent(block_soon, self.NOW))

    def test_mail_an_owner_rule_marks_urgent_is_urgent(self) -> None:
        rules = rules_with(self, "anything from boss@school.example is urgent")
        reply = line(REPLY_URGENT)
        self.assertTrue(digest.urgent(reply, self.NOW, rules))
        self.assertFalse(digest.urgent(reply, self.NOW, None))               # no rules: an ordinary reply
        self.assertFalse(digest.urgent(reply, self.NOW, rules_with(self, "always file mail from news@shop.example")))
        other = line(EMAIL_OK)
        self.assertFalse(digest.urgent(other, self.NOW, rules))

    def test_a_sign_in_or_account_problem_is_urgent(self) -> None:
        for problem in ("expired", "binding", "identity", "signed_out"):
            self.assertTrue(digest.urgent(SimpleNamespace(problem=problem), self.NOW), problem)
        self.assertFalse(digest.urgent(SimpleNamespace(problem=""), self.NOW))
        self.assertFalse(digest.urgent(SimpleNamespace(problem="capped"), self.NOW))

    def test_what_the_owner_caused_himself_is_never_held(self) -> None:
        far = line(B_CALENDAR)
        for changes in (dict(source=SOURCE_ASK), dict(source=SOURCE_CAPTURE), dict(mode=MODE_MEETING),
                        dict(mode=MODE_PLAN), dict(mode="prep"), dict(mode="nudge")):
            self.assertTrue(digest.urgent(dataclasses.replace(far, **changes), self.NOW), changes)
        self.assertFalse(digest.urgent(dataclasses.replace(far, source=SOURCE_BRIEFING), self.NOW))
        self.assertFalse(digest.urgent(dataclasses.replace(far, source=SOURCE_STANDING), self.NOW))

    def test_ordinary_hand_offs_wait(self) -> None:
        for text in (OPEN_LINE, EMAIL_OK, B_CALENDAR, TODO_PLAIN):
            self.assertFalse(digest.urgent(line(text), self.NOW), text)

    def test_held_is_every_card_urgent_lets_by_not(self) -> None:
        soon = line("Calendar: Lab talk | 2026-10-04 13:00-14:00 | | Hall |")
        calm = line(B_CALENDAR)
        asked = dataclasses.replace(line(CAL_THIRD), source=SOURCE_ASK)
        self.assertEqual(digest.held([soon, calm, asked, line(EMAIL_OK)], self.NOW), [calm, line(EMAIL_OK)])
        self.assertEqual(digest.held([], self.NOW), [])
        self.assertEqual(digest.held(None, self.NOW), [])


# --------------------------------------------------------------------------
# The times
# --------------------------------------------------------------------------

class TimesTests(unittest.TestCase):
    def test_next_time_is_the_first_after_now_then_tomorrow(self) -> None:
        self.assertEqual(digest.next_time(at(8, 0), TIMES), at(9, 0))
        self.assertEqual(digest.next_time(at(9, 0), TIMES), at(13, 0))              # strictly after
        self.assertEqual(digest.next_time(at(14, 0), TIMES), at(17, 30))
        self.assertEqual(digest.next_time(at(18, 0), TIMES), at(9, 0, days=1))
        self.assertEqual(digest.next_time(at(18, 0), ("13:00", "bad", "09:00")), at(9, 0, days=1))
        self.assertIsNone(digest.next_time(at(8, 0), ()))
        self.assertIsNone(digest.next_time(at(8, 0), ("nope",)))

    def test_last_time_and_the_due_slot(self) -> None:
        self.assertEqual(digest.last_time(at(13, 0), TIMES), at(13, 0))
        self.assertEqual(digest.last_time(at(8, 0), TIMES), at(17, 30, days=-1))
        self.assertEqual(digest.due_slot(at(13, 5), TIMES, None), at(13, 0))
        self.assertIsNone(digest.due_slot(at(13, 5), TIMES, at(13, 0)))             # said already
        self.assertEqual(digest.due_slot(at(13, 5), TIMES, at(9, 0)), at(13, 0))
        self.assertIsNone(digest.due_slot(at(13, 5), (), None))

    def test_a_time_missed_while_closed_is_said_at_the_next_open_once(self) -> None:
        # Closed all day: 9, 13 and 17:30 all passed - one slot (the latest) is due, not three.
        self.assertEqual(digest.due_slot(at(18, 0), TIMES, at(17, 30, days=-1)), at(17, 30))
        # Opened at 8 AM the next day, the evening's was never said: it is said now (it is under a day old).
        self.assertEqual(digest.due_slot(at(8, 0, days=1), TIMES, at(13, 0)), at(17, 30))
        # Said, it is not due again.
        self.assertIsNone(digest.due_slot(at(8, 0, days=1), TIMES, at(17, 30)))

    def test_the_title(self) -> None:
        self.assertEqual(digest.title_for(at(13, 0)), "Needs you · 1 PM")
        self.assertEqual(digest.title_for(at(17, 30)), "Needs you · 5:30 PM")
        self.assertEqual(digest.title_for(at(9, 0)), "Needs you · 9 AM")
        self.assertEqual(digest.title_for(at(17, 30), True), "Needs you · 17:30")

    def test_the_switch_and_the_times_from_a_config(self) -> None:
        self.assertTrue(digest.active(cfg()))
        self.assertFalse(digest.active(cfg(digest=False)))
        self.assertFalse(digest.active(cfg(enabled=False)))
        self.assertTrue(digest.active(SimpleNamespace()))                           # no table: the defaults, on
        self.assertEqual(digest.times(cfg()), ((9, 0), (13, 0), (17, 30)))
        self.assertEqual(digest.times(cfg(digest_times=("17:30", "08:15", "x"))), ((8, 15), (17, 30)))
        self.assertEqual(digest.times(SimpleNamespace()), ((9, 0), (13, 0), (17, 30)))


# --------------------------------------------------------------------------
# "Yes to these N": the owner's own things that can be undone, nothing else
# --------------------------------------------------------------------------

class YesSetTests(unittest.TestCase):
    def test_only_own_calendar_events_and_blocks_are_in_it(self) -> None:
        yes = [line(B_CALENDAR), line(CAL_THIRD), line(TODO_BLOCK)]
        for card in yes:
            self.assertTrue(digest.yes_ok(card), card.kind)

    def test_every_other_kind_is_left_out(self) -> None:
        no = {"reply": line(REPLY_URGENT), "email": line(EMAIL_OK), "rsvp": line(RSVP_YES), "move": line(MOVE_LINE),
              "cancel": line(CANCEL_LINE), "open": line(OPEN_LINE), "plain to-do": line(TODO_PLAIN),
              "share": line("Share: acct=work | file=1AbCdEfGhIjKlMnOp | who=ana@example.edu | role=viewer | title=Notes | link="),
              "slack": line("Slack: channel=C0123456 | ts=1700000000.000100 | thread=1700000000.000100 | who=Ana | said=hi | link= | body=Sure")}
        for name, card in no.items():
            self.assertFalse(digest.yes_ok(card), name)

    def test_a_card_with_a_note_an_error_or_a_web_source_is_left_out(self) -> None:
        card = line(B_CALENDAR)
        self.assertFalse(digest.yes_ok(dataclasses.replace(card, warnings=("Check the time",))))
        self.assertFalse(digest.yes_ok(dataclasses.replace(card, web=True)))
        self.assertFalse(digest.yes_ok(dataclasses.replace(card, error="no title")))
        self.assertFalse(digest.yes_ok(object()))


# --------------------------------------------------------------------------
# What was said (digest.json)
# --------------------------------------------------------------------------

class LedgerTests(unittest.TestCase):
    def test_the_last_slot_and_the_told_ids_are_kept_in_an_ascii_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / digest.FILE
            ledger = digest.Ledger(path)
            self.assertIsNone(ledger.slot)
            ledger.mark_said(at(13, 0), at(13, 5), ["a" * 16, "b" * 16])
            again = digest.Ledger(path)
            self.assertEqual((again.slot, again.said_at), (at(13, 0), at(13, 5)))
            self.assertTrue(again.told("a" * 16) and not again.told("c" * 16))
            raw = path.read_bytes()
            self.assertNotIn(b"\r", raw)
            raw.decode("ascii")
            self.assertEqual(sorted(json.loads(raw)), ["at", "slot", "told", "version"])

    def test_the_title_is_carried_for_the_hour_after_it_was_said(self) -> None:
        ledger = digest.Ledger(None)
        self.assertIsNone(ledger.title_slot(at(13, 0)))
        ledger.mark_said(at(13, 0), at(13, 5), ["x"])
        self.assertEqual(ledger.title_slot(at(13, 5)), at(13, 0))
        self.assertEqual(ledger.title_slot(at(14, 4)), at(13, 0))
        self.assertIsNone(ledger.title_slot(at(14, 5)))
        ledger.mark_said(at(17, 30), at(17, 31), [], said=False)                    # nothing to tell: no title
        self.assertEqual(ledger.slot, at(17, 30))
        self.assertIsNone(ledger.title_slot(at(17, 32)))

    def test_it_keeps_only_the_newest_ids_and_a_bad_file_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / digest.FILE
            ledger = digest.Ledger(path)
            ledger.mark_told(f"id{n:04d}" for n in range(digest.MAX_TOLD + 20))
            self.assertFalse(ledger.told("id0000"))
            self.assertTrue(ledger.told(f"id{digest.MAX_TOLD + 19:04d}"))
            path.write_text("{not json", encoding="utf-8")
            with self.assertLogs("briefing_reader", level="WARNING"):
                empty = digest.Ledger(path)
            self.assertFalse(empty.told("id0001"))
            self.assertEqual(repr(digest.Ledger(None)), "Ledger(0 told)")


class FrameTitleTests(unittest.TestCase):
    def test_the_approvals_frame_takes_the_digest_title(self) -> None:
        rows = [("Reply", "Budget numbers"), ("Calendar", "Lab talk")]
        plain = resting.from_approvals(2, rows, frame_id="now-approvals").frame
        self.assertEqual((plain["title"], plain["kind"], plain["meta"]), (resting.APPROVALS_TITLE, "approvals", "2 waiting"))
        titled = resting.from_approvals(2, rows, frame_id="now-approvals", title="Needs you · 1 PM").frame
        self.assertEqual((titled["title"], titled["kind"], titled["meta"]), ("Needs you · 1 PM", "approvals", "2 waiting"))
        self.assertEqual(titled["body"], plain["body"])                              # the same frame, the same button
        self.assertEqual(resting.from_approvals(2, rows, frame_id="now-approvals", title="  ").frame["title"],
                         resting.APPROVALS_TITLE)
        self.assertIsNone(resting.from_approvals(0, [], frame_id="now-approvals", title="Needs you · 1 PM"))


# --------------------------------------------------------------------------
# The app: standing news, the digest line, the frame's title, the count
# --------------------------------------------------------------------------

class DigestAppCase(unittest.TestCase):
    extra = DIGEST_ON
    clock_at: datetime | None = None

    def setUp(self) -> None:
        self.app = AppHarness(self, config_extra=STANDING_ON + self.extra, prepare=self.prepare, lines=())
        self.c = self.app.c
        self.s = self.c.standing
        self.c._locked = lambda: False
        self.s.busy_probe = lambda: False
        self.s.start_runner = lambda: True
        self.app.reading(autoplay=False)
        self.s.reload()
        settle()

    def prepare(self, config) -> None:
        save_jobs(config, agents=[agent_data()], rules=[rule_data()])
        consent(config)

    def said(self) -> list[tuple[str, str, str]]:
        return [item for item in self.app.voice.said if item[2].startswith(standing_ui.ANNOUNCE_KEY)]

    def digest_said(self) -> list[tuple[str, str, str]]:
        return [item for item in self.app.voice.said if item[2].startswith("digest:")]

    def own_card(self, key: str, title: str, *, due: str = "2026-10-09") -> dict:
        return todo_record(key=key, title=title, due=due)


class StandingNewsTests(DigestAppCase):
    def test_news_that_is_not_urgent_is_not_said_as_it_comes_and_nothing_is_hidden(self) -> None:
        todo = self.own_card("msg00000a1", "Pay $40.00")
        run_id = write_run(self.app.config, run_cards=[todo], receipts=[card_receipt(todo)])
        self.c.handle_activation({"cmd": "standing", "runs": [run_id]})
        settle()
        self.assertEqual(self.said(), [])                                           # nothing is said
        texts = [entry.text_label.text() for entry in self.c.window.reading.conversation.entry_widgets()]
        self.assertFalse(any("left 1 card" in text for text in texts))              # no entry either
        self.assertFalse(AppState(files_of(self.app.config)).is_announced(run_id))  # still to be told, by the digest
        self.assertEqual(self.c.window.reading.needs_ok_count(), 1)                 # the count shows it at once
        self.assertEqual([card.id for card in self.c._pending_actions()], [todo["id"]])   # and Approvals holds it
        self.assertEqual([run.id for run in self.s.digest_runs()], [run_id])
        self.assertFalse(self.s.has_news())                                         # --standing-show would not wake Jarvis

    def test_an_urgent_run_is_said_at_once_as_before(self) -> None:
        today = self.own_card("msg00000a2", "Pay $50.00", due="2026-10-04")         # a deadline due today
        run_id = write_run(self.app.config, run_cards=[today], receipts=[card_receipt(today)])
        self.c.handle_activation({"cmd": "standing", "runs": [run_id]})
        settle()
        said, = self.said()
        self.assertEqual((said[0], said[2]), (KIND_NOTICE, standing_ui.ANNOUNCE_KEY + run_id))
        self.assertIn("left 1 card for your OK", said[1])
        self.assertTrue(AppState(files_of(self.app.config)).is_announced(run_id))
        self.assertEqual(self.s.digest_runs(), [])

    def test_a_sign_in_problem_run_is_said_at_once(self) -> None:
        run_id = write_run(self.app.config, receipts=[tell_receipt()], problem="binding")
        self.s.reload(announce=True)
        settle()
        self.assertEqual(len(self.said()), 1)
        self.assertTrue(AppState(files_of(self.app.config)).is_announced(run_id))

    def test_an_old_held_run_is_still_counted_by_the_digest(self) -> None:
        run_id = write_run(self.app.config, started=NOW - timedelta(hours=20), receipts=[tell_receipt()])
        self.s.reload()
        self.assertEqual(self.said(), [])
        self.assertFalse(AppState(files_of(self.app.config)).is_announced(run_id))  # not dropped as "too old to say"
        self.assertEqual([run.id for run in self.s.digest_runs()], [run_id])


class DigestLineTests(DigestAppCase):
    def two_cards(self) -> list[str]:
        first, second = self.own_card("msg00000b1", "Pay $10.00"), self.own_card("msg00000b2", "Pay $20.00")
        write_run(self.app.config, run_cards=[first, second], receipts=[card_receipt(first), card_receipt(second, 1)])
        self.s.reload()
        settle()
        return [first["id"], second["id"]]

    def test_one_line_is_said_at_the_digest_time_and_the_frame_is_titled_for_the_hour_after(self) -> None:
        ids = self.two_cards()
        self.assertEqual(self.c.digest_title(), "")
        self.assertEqual(self.digest_said(), [])
        with self.assertLogs("briefing_reader", logging.INFO) as logs:
            self.c._digest_tick()                                                    # 13:52: the 1 PM digest has come
            settle()
        said, = self.digest_said()
        self.assertEqual((said[0], said[1]), (KIND_NOTICE, "Two proposals are waiting for your OK, sir."))
        self.assertEqual(said[2], "digest:202610041300")
        entries = [entry.text_label.text() for entry in self.c.window.reading.conversation.entry_widgets()]
        self.assertIn("Two proposals are waiting for your OK, sir.", entries)
        self.assertEqual(self.c.digest_title(), "Needs you · 1 PM")
        self.assertTrue(all(self.c._digest.told(card_id) for card_id in ids))
        self.assertTrue(AppState(files_of(self.app.config)).is_announced(self.s.runs[0].id))   # the run counts as told
        for record in logs.output:                                                   # counts only
            self.assertNotIn("Pay $", record)
        self.c._digest_tick()
        self.assertEqual(len(self.digest_said()), 1)                                 # said once
        self.app.clock.advance(59)
        self.assertEqual(self.c.digest_title(), "Needs you · 1 PM")             # 14:51: the hour is not over
        self.app.clock.advance(2)
        self.assertEqual(self.c.digest_title(), "")                                  # 14:53: back to its own title
        self.assertEqual(self.c.window.reading.needs_ok_count(), 2)                  # never hidden

    def test_the_canvas_frame_gets_the_title_through_the_host(self) -> None:
        self.two_cards()
        self.c._digest_tick()
        titled = resting.from_approvals(2, [("Todo", "Pay $10.00")], frame_id="now-approvals",
                                        title=self.c.digest_title()).frame
        self.assertEqual(titled["title"], "Needs you · 1 PM")

    def test_cards_told_once_are_not_told_again_by_the_next_digest(self) -> None:
        self.two_cards()
        self.c._digest_tick()
        self.app.clock.set(NOW.replace(hour=17, minute=40))
        self.c._digest_tick()                                                        # the 5:30 PM digest: nothing new
        self.assertEqual(len(self.digest_said()), 1)
        self.assertEqual(self.c.digest_title(), "")                                  # no title for a digest with no words
        third = self.own_card("msg00000b3", "Pay $30.00")
        write_run(self.app.config, run_cards=[third], receipts=[card_receipt(third, 2)])
        self.s.reload()
        self.app.clock.set(NOW.replace(hour=9, minute=5) + timedelta(days=1))
        self.c._digest_tick()                                                        # tomorrow 9: only the new one
        self.assertEqual([item[1] for item in self.digest_said()][-1], "One proposal is waiting for your OK, sir.")

    def test_urgent_cards_are_not_held_for_the_digest(self) -> None:
        today = self.own_card("msg00000c1", "Pay $60.00", due="2026-10-04")
        later = self.own_card("msg00000c2", "Pay $70.00")
        write_run(self.app.config, run_cards=[today, later], receipts=[card_receipt(today), card_receipt(later, 1)])
        self.s.reload()
        self.assertEqual([card.id for card in self.c._digest_cards(self.c._now())], [later["id"]])

    def test_each_quiet_hold_keeps_it_back_and_it_is_said_when_the_hold_ends(self) -> None:
        self.two_cards()
        for name, hold in (("locked", lambda: setattr(self.c, "_locked", lambda: True)),
                           ("meeting", lambda: setattr(self.c, "_meeting_recording", lambda: True)),
                           ("focus", lambda: setattr(self.c, "_focus_quiet", lambda: True)),
                           ("call", lambda: setattr(self.c, "_call_quiet", lambda: True))):
            with self.subTest(name):
                hold()
                self.c._digest_tick()
                self.assertEqual(self.digest_said(), [])
                self.assertIsNone(self.c._digest.slot)                               # not consumed: it waits
                self.c._locked = lambda: False
                for attr in ("_meeting_recording", "_focus_quiet", "_call_quiet"):
                    self.c.__dict__.pop(attr, None)
        self.c._digest_tick()
        self.assertEqual(len(self.digest_said()), 1)

    def test_quiet_hours_hold_it_until_morning(self) -> None:
        self.two_cards()
        self.app.clock.set(NOW.replace(hour=22, minute=30))                          # the 5:30 PM time has long passed
        self.c._digest_tick()
        self.assertEqual(self.digest_said(), [])
        self.app.clock.set(NOW.replace(hour=8, minute=5) + timedelta(days=1))        # 08:05: quiet hours are over
        self.c._digest_tick()
        said, = self.digest_said()
        self.assertEqual(said[2], "digest:202610041730")                             # the evening's, missed: said now, once

    def test_a_time_missed_while_closed_is_said_at_the_next_open_once(self) -> None:
        self.two_cards()
        self.app.clock.set(NOW.replace(hour=18, minute=10))                          # 9, 1 and 5:30 all passed
        self.c.state = ui.STATE_WAITING                                              # (Jarvis is not open)
        self.c._digest_tick()
        self.assertEqual(self.digest_said(), [])
        self.c.state = ui.STATE_READING                                              # the owner opens it
        self.c._digest_tick()
        said, = self.digest_said()
        self.assertEqual(said[2], "digest:202610041730")                             # one line, the latest time
        self.c._digest_tick()
        self.assertEqual(len(self.digest_said()), 1)

    def test_nothing_new_to_tell_passes_quietly(self) -> None:
        self.c._digest_tick()
        self.assertEqual(self.digest_said(), [])
        self.assertEqual(self.c._digest.slot, NOW.replace(hour=13, minute=0, second=0, microsecond=0))
        self.assertEqual(self.c.digest_title(), "")

    def test_the_digest_says_the_existing_line_for_items_only(self) -> None:
        write_run(self.app.config, receipts=[tell_receipt()])
        self.s.reload()
        self.c._digest_tick()
        said, = self.digest_said()
        self.assertIn("1 new item for you", said[1])
        self.assertEqual(self.said(), [])


class DigestOffTests(DigestAppCase):
    extra = "\n[autonomy]\ndigest = false\n"

    def test_off_is_exactly_as_today(self) -> None:
        todo = self.own_card("msg00000d1", "Pay $40.00")
        run_id = write_run(self.app.config, run_cards=[todo], receipts=[card_receipt(todo)])
        self.c.handle_activation({"cmd": "standing", "runs": [run_id]})
        settle()
        said, = self.said()                                                          # said at once
        self.assertIn("left 1 card for your OK", said[1])
        self.assertTrue(AppState(files_of(self.app.config)).is_announced(run_id))
        self.c._digest_tick()
        self.assertEqual(self.digest_said(), [])
        self.assertEqual(self.c.digest_title(), "")
        self.assertEqual(self.c._yes_group(), [])

    def test_the_master_switch_off_is_the_same(self) -> None:
        self.c.config.autonomy.set_live("enabled", False)
        self.assertEqual(self.c.digest_title(), "")
        self.c._digest_tick()
        self.assertEqual(self.digest_said(), [])


class NowApprovalsTitleTests(CanvasApp):
    """The canvas's "waits for your OK" frame in the real harness: titled "Needs you - 1 PM" for the hour after the digest."""

    def frame(self) -> dict:
        desk = self.c.look.desk
        group = desk.feed.group_for(self.canvas().now._answer)                       # noqa: SLF001
        frames = [desk.feed.frame_message(frame_id) for frame_id in desk.feed.group_order(group)] if group else []
        return next(one for one in frames if one["kind"] == "approvals")

    def test_the_frame_is_titled_for_the_hour_after_the_digest(self) -> None:
        self.make(resting=True, lines=CARDS, extra=DIGEST_ON)
        self.started()
        now = self.canvas().now
        now.refresh()
        settle(2)
        self.assertEqual(self.frame()["title"], resting.APPROVALS_TITLE)
        self.c._digest.mark_said(NOW.replace(hour=13, minute=0), NOW, ["x"])         # the 1 PM digest was said now
        self.assertEqual(self.c.digest_title(), "Needs you · 1 PM")
        now.refresh()
        settle(2)
        frame = self.frame()
        self.assertEqual((frame["title"], frame["kind"]), ("Needs you · 1 PM", "approvals"))
        self.assertEqual(frame["body"]["count"], self.c.window.reading.needs_ok_count())   # nothing hidden


# --------------------------------------------------------------------------
# "Yes to these N" on the Approvals screen
# --------------------------------------------------------------------------

class YesBase(unittest.TestCase):
    lines = (B_CALENDAR, MOVE_LINE, TODO_BLOCK, EMAIL_OK, CAL_LINE, CAL_THIRD, RSVP_YES, CANCEL_LINE, OPEN_LINE,
             TODO_PLAIN)
    extra = DIGEST_ON

    def setUp(self) -> None:
        self.app = AppHarness(self, ask=False, lines=self.lines, config_extra=self.extra)
        for calendar in self.app.calendars.values():
            calendar.stamps = True
        self.app.reading(autoplay=False)
        self.c, self.reading = self.app.c, self.app.c.window.reading
        self.reading.set_tab(ui.SCREEN_APPROVALS)
        self.personal = self.app.calendars["personal"]
        self.stage = self.reading.approvals_stage
        self.c._accounts_state["personal"] = (True, "", "")
        self.c._refresh_actions_ui()
        settle()

    def creates(self) -> list:
        return [call for call in self.personal.calls if call[0] == "create"]


class YesBarTests(YesBase):
    def test_the_bar_offers_it_for_the_owners_own_things_only(self) -> None:
        bar = self.stage.batch_bar
        self.assertEqual(bar.yes_count(), 4)                                         # three events and a block
        self.assertTrue(bar.yes_button.isVisibleTo(bar))
        self.assertEqual(bar.yes_button.text(), "Yes to these 4")
        self.assertEqual(bar.yes_button.accessibleName(), "Yes to these 4")
        self.assertFalse(bar.button.isVisibleTo(bar))                                # one button for the set: no Add all beside it
        group = self.c._yes_group()
        self.assertEqual({action.kind for action in group}, {"calendar", "todo"})
        self.assertTrue(all(digest.yes_ok(action) for action in group))
        plain = next(action for action in self.c._actions if action.kind == "todo" and action.block_event() is None)
        self.assertNotIn(plain.id, {action.id for action in group})                  # a plain to-do is no "yes"

    def test_every_non_owner_only_kind_is_left_out(self) -> None:
        left_out = {action.kind for action in self.c._pending_actions()} - {action.kind for action in self.c._yes_group()}
        for kind in ("move", "email", "rsvp", "cancel", "open"):
            self.assertIn(kind, left_out)
            self.assertNotIn(kind, {action.kind for action in self.c._yes_group()})

    def test_the_click_carries_out_each_through_its_own_path_with_its_own_undo(self) -> None:
        own = list(self.c._yes_group())
        pending = self.reading.approvals_queue.count()
        carried: list[str] = []
        original = self.c._carry_out

        def carry(action) -> None:
            carried.append(action.id)
            original(action)

        self.c._carry_out = carry
        self.stage.batch_bar.yes_button.click()
        settle()
        self.assertTrue(wait_for(lambda: self.c._batch is None, 10), "it ends")
        settle()
        self.assertEqual(carried, [action.id for action in own])
        self.assertEqual(len(self.creates()), 4)
        for action in own:
            card = self.reading.action_card(action.id)
            self.assertEqual(card.status(), hud.CARD_ADDED)
            self.assertEqual(card.undo_text(), "Undo")
            self.assertIn(action.id, self.c._undos)
        for kind in ("move", "email", "rsvp", "cancel", "open"):                     # none of the others was touched
            card = next(a for a in self.c._actions if a.kind == kind)
            self.assertEqual(self.reading.action_card(card.id).status(), hud.CARD_PENDING, kind)
            self.assertIsNone(self.app.store.get(card.id))
        self.assertEqual(self.reading.approvals_queue.count(), pending - 4)

    def test_it_is_hidden_under_two_and_with_the_digest_off(self) -> None:
        adds = [a for a in self.c._actions if a.kind in ("calendar", "todo") and a.actionable]
        for action in adds[:3]:
            self.app.store.set(action.id, "denied", kind=action.kind)
        self.c._refresh_actions_ui()
        settle()
        self.assertEqual(self.stage.batch_bar.yes_count(), 0)                        # one is left: not offered
        self.assertFalse(self.stage.batch_bar.yes_button.isVisibleTo(self.stage.batch_bar))

    def test_turning_the_digest_off_takes_the_button_away(self) -> None:
        self.c.config.autonomy.set_live("digest", False)
        self.c._refresh_actions_ui()
        settle()
        self.assertEqual(self.stage.batch_bar.yes_count(), 0)
        self.assertFalse(self.stage.batch_bar.yes_button.isVisibleTo(self.stage.batch_bar))
        self.assertEqual(self.stage.batch_bar.button.text(), "Add all 4 to calendar")
        self.assertTrue(self.stage.batch_bar.button.isVisibleTo(self.stage.batch_bar))   # the digest off: Add all alone


class YesOffTests(YesBase):
    extra = "\n[autonomy]\ndigest = false\n"

    def test_off_is_exactly_as_today(self) -> None:
        bar = self.stage.batch_bar
        self.assertEqual(bar.yes_count(), 0)
        self.assertFalse(bar.yes_button.isVisibleTo(bar))
        self.assertEqual(bar.button.text(), "Add all 4 to calendar")
        self.assertTrue(bar.button.isVisibleTo(bar))
        self.assertEqual(self.c._yes_group(), [])
        self.c.request_yes_all()                                                      # does nothing with the digest off
        settle()
        self.assertIsNone(self.c._batch)
        self.assertEqual(self.creates(), [])


if __name__ == "__main__":
    unittest.main()
