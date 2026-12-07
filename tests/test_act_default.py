"""Chief of staff E5: act if no answer ("I'll do this at 5 PM unless you say no").

Pure parts first (which shapes get a default and which never do, the deadline rule, due), then the app: a standing agent's
own-calendar card that waits carries the line, "Do it now" and "No"; at its time Jarvis carries it out through the "on my
own" path (autonomy_log, the usual Undo); a card whose rule, slot or time changed is not done and says why; nothing happens
while locked or on a call, or with [autonomy] defaults off; voice never says yes for it. Qt runs offscreen; fakes only;
every name and address is invented."""

from __future__ import annotations

import dataclasses
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import act_default, actions, approvals_view, hud, owner_rules, ui
from briefing_reader.actions import (MODE_CAPTURE, MODE_STANDING_AGENT, MODE_STANDING_RULE, SOURCE_ASK, SOURCE_BRIEFING,
                                     SOURCE_CAPTURE, SOURCE_STANDING, parse_action_line)
from briefing_reader.board import resting
from briefing_reader.gcal import CalendarEvent
from tests import test_calendar_auto as tca
from tests.ui_fakes import MOVE_LINE, PDT, fonts, settle, wait_for

_app: QApplication | None = None
ON = "\n[autonomy]\ndefaults = true\n"
CAL = "Calendar: Agent block | 2026-10-06 19:00-21:00 | | |"
BLOCK = "Todo: title=Read chapter 4 | due=2026-10-07 | block=2026-10-06 19:00-21:00 | acct= | link="
PLAIN_TODO = "Todo: title=Read chapter 5 | due=2026-10-09 | block= | acct= | link="
RSVP = ("RSVP: acct=work | event=jts0001aa | cal=primary | answer=yes | notify=external | title=Sync | "
        "at=2026-10-06 14:00-15:00 | due= | link= | body=")
CANCEL = ("Cancel: acct=work | event=jts0001aa | cal=primary | notify=all | title=Sync | "
          "at=2026-10-06 14:00-15:00 | link= | body=")
EMAIL = ("Email: acct=work | to=ana@example.edu | cc= | subject=Budget numbers | due= | link= | "
         "body=Hi Ana,\\nThe numbers are in.\\nThanks")
REPLY = ("Reply: acct=work | thread=thr0000555 | msgid=<AB1@mail.example.com> | gmid=msg0000555 | "
         "to=boss@school.example | cc= | subject=Re: Budget | replied=no | due= | link= | body=Hi,\\nOn it.")
UNSUB = "Unsubscribe: acct=work | thread=thr0000888 | gmid=msg0000888"
OPEN = "Open: title=Lab form | link=https://docs.google.com/forms/lab"


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_act_default", "-platform", "offscreen"])
    fonts()


def card(text: str, source: str = SOURCE_STANDING, mode: str = MODE_STANDING_AGENT, **changes) -> actions.ProposedAction:
    return dataclasses.replace(parse_action_line(text), source=source, mode=mode, **changes)


def cfg(*, defaults: bool = True, enabled: bool = True, capture: bool = True, at: str = "17:00",
        quiet: tuple[str, str] = ("22:00", "08:00")) -> SimpleNamespace:
    return SimpleNamespace(autonomy=SimpleNamespace(enabled=enabled, defaults=defaults, capture=capture, defaults_at=at),
                           productivity=SimpleNamespace(quiet_from=quiet[0], quiet_until=quiet[1]))


def at(hour: int, minute: int = 0, *, days: int = 0) -> datetime:
    """A naive wall time on 2026-10-04 (+ days)."""
    return datetime(2026, 10, 4, hour, minute) + timedelta(days=days)


# --------------------------------------------------------------------------
class ShapeTests(unittest.TestCase):
    def test_a_standing_agents_calendar_event_and_todo_block_get_a_default(self) -> None:
        for text in (CAL, BLOCK):
            for mode in (MODE_STANDING_AGENT, MODE_STANDING_RULE):
                self.assertEqual(act_default.default_for(card(text, mode=mode), cfg(), at(9), at(9)), at(17), (text, mode))

    def test_a_capture_card_gets_one_only_while_its_own_switch_is_on(self) -> None:
        capture = card(CAL, SOURCE_CAPTURE, MODE_CAPTURE)
        self.assertEqual(act_default.default_for(capture, cfg(capture=True), at(9), at(9)), at(17))
        self.assertIsNone(act_default.default_for(capture, cfg(capture=False), at(9), at(9)))

    def test_ask_and_the_briefing_cards_never_do(self) -> None:
        for source in (SOURCE_ASK, SOURCE_BRIEFING):
            self.assertIsNone(act_default.default_for(card(CAL, source, ""), cfg(), at(9), at(9)), source)

    def test_every_never_shape_gets_none(self) -> None:
        for text in (RSVP, CANCEL, EMAIL, REPLY, UNSUB, OPEN, MOVE_LINE, PLAIN_TODO):
            for source in (SOURCE_STANDING, SOURCE_CAPTURE):
                found = card(text, source, MODE_STANDING_AGENT if source == SOURCE_STANDING else MODE_CAPTURE)
                self.assertIsNone(act_default.default_for(found, cfg(), at(9), at(9)), (text, source))

    def test_a_card_with_an_error_a_warning_or_a_web_link_gets_none(self) -> None:
        self.assertIsNone(act_default.default_for(card(CAL, web=True), cfg(), at(9), at(9)))
        self.assertIsNone(act_default.default_for(card(CAL, warnings=("Looks odd",)), cfg(), at(9), at(9)))
        self.assertIsNone(act_default.default_for(card(CAL, error="No time"), cfg(), at(9), at(9)))

    def test_the_switch_off_means_no_default_anywhere(self) -> None:
        found = card(CAL)
        self.assertIsNone(act_default.default_for(found, cfg(defaults=False), at(9), at(9)))
        self.assertIsNone(act_default.default_for(found, cfg(enabled=False), at(9), at(9)))
        self.assertEqual(act_default.due([found], at(18), cfg(defaults=False), lambda _id: at(9)), [])

    def test_an_owner_rule_that_blocks_the_card_takes_the_default_away(self) -> None:
        class Rules:
            def blocks_calendar(self, start, end=None):
                return SimpleNamespace(short="never at night")

        self.assertIsNone(act_default.default_for(card(CAL), cfg(), at(9), at(9), Rules()))
        self.assertEqual(act_default.default_for(card(CAL), cfg(), at(9), at(9), None), at(17))


# --------------------------------------------------------------------------
class DeadlineTests(unittest.TestCase):
    def test_it_is_5_pm_on_the_day_it_was_shown(self) -> None:
        self.assertEqual(act_default.deadline_at(cfg(), at(9), at(9)), at(17))
        self.assertEqual(act_default.deadline_at(cfg(at="18:30"), at(9), at(9)), at(18, 30))

    def test_a_card_shown_late_gets_3_hours_after_it_was_shown(self) -> None:
        self.assertEqual(act_default.deadline_at(cfg(), at(16), at(16)), at(19))
        self.assertEqual(act_default.deadline_at(cfg(), at(15, 30), at(15, 30)), at(18, 30))

    def test_it_never_falls_in_the_quiet_hours(self) -> None:
        # shown at 20:30: +3 h is 23:30, quiet: it waits for quiet_until the next morning
        self.assertEqual(act_default.deadline_at(cfg(), at(20, 30), at(20, 30)), at(8, days=1))
        # a deadline set inside the quiet hours by the owner's own time
        self.assertEqual(act_default.deadline_at(cfg(at="23:00"), at(9), at(9)), at(8, days=1))
        # quiet hours that do not cross midnight
        self.assertEqual(act_default.deadline_at(cfg(quiet=("16:00", "18:00")), at(9), at(9)), at(18))

    def test_the_line_says_the_time_in_the_owners_own_clock(self) -> None:
        self.assertEqual(act_default.line(at(17), at(9)), "I'll do this at 5 PM unless you say no")
        self.assertEqual(act_default.line(at(17, 30), at(9)), "I'll do this at 5:30 PM unless you say no")
        self.assertEqual(act_default.line(at(17), at(9), True), "I'll do this at 17:00 unless you say no")
        self.assertEqual(act_default.line(at(8, days=1), at(23)), "I'll do this at 8 AM tomorrow unless you say no")
        self.assertEqual(act_default.line(at(8, days=1), at(23), short=True), "At 8 AM tomorrow unless you say no")
        self.assertEqual(act_default.line(at(0), at(0)), "I'll do this at 12 AM unless you say no")

    def test_a_block_that_starts_before_the_deadline_gets_no_default(self) -> None:
        early = card("Calendar: Agent block | 2026-10-04 16:00-17:00 | | |")
        self.assertIsNone(act_default.default_for(early, cfg(), at(9), at(9)))
        at_deadline = card("Calendar: Agent block | 2026-10-04 17:00-18:00 | | |")
        self.assertIsNone(act_default.default_for(at_deadline, cfg(), at(9), at(9)))
        after = card("Calendar: Agent block | 2026-10-04 17:01-18:00 | | |")
        self.assertEqual(act_default.default_for(after, cfg(), at(9), at(9)), at(17))
        block = card("Todo: title=Read | due=2026-10-09 | block=2026-10-04 15:00-16:00 | acct= | link=")
        self.assertIsNone(act_default.default_for(block, cfg(), at(9), at(9)))

    def test_an_all_day_card_of_an_earlier_day_gets_none(self) -> None:
        past = card("Calendar: Agent day | 2026-10-03 | | |")
        self.assertIsNone(act_default.default_for(past, cfg(), at(9), at(9)))
        today = card("Calendar: Agent day | 2026-10-04 | | |")
        self.assertEqual(act_default.default_for(today, cfg(), at(9), at(9)), at(17))

    def test_a_card_not_shown_yet_is_never_due(self) -> None:
        found = card(CAL)
        for hour in (9, 12, 17, 19):
            deadline = act_default.default_for(found, cfg(), at(hour), None)
            self.assertGreaterEqual(deadline, at(hour) + timedelta(hours=3))          # it moves with now
        self.assertEqual(act_default.due([found], at(23), cfg(), lambda _id: None), [])


# --------------------------------------------------------------------------
class DueTests(unittest.TestCase):
    def test_a_card_is_due_when_its_time_has_come_and_it_was_shown_before(self) -> None:
        found = card(CAL)
        seen = {found.id: at(9)}
        self.assertEqual(act_default.due([found], at(16, 59), cfg(), seen.get), [])
        due = act_default.due([found], at(17), cfg(), seen.get)
        self.assertEqual([(item.action.id, item.deadline) for item in due], [(found.id, at(17))])

    def test_a_card_shown_just_before_5_pm_waits_3_hours_after_it_was_shown(self) -> None:
        found = card(CAL)
        seen = {found.id: at(16, 30)}                 # shown 30 minutes before 5 PM: its time moves to 7:30 PM
        self.assertEqual(act_default.due([found], at(17, 1), cfg(), seen.get), [])
        self.assertEqual(act_default.due([found], at(19, 29), cfg(), seen.get), [])
        self.assertEqual(len(act_default.due([found], at(19, 30), cfg(), seen.get)), 1)

    def test_a_card_never_shown_is_not_due(self) -> None:
        found = card(CAL)
        self.assertEqual(act_default.due([found], at(18), cfg(), lambda _id: None), [])

    def test_a_deadline_missed_by_half_a_day_is_dropped(self) -> None:
        found = card(CAL)
        self.assertEqual(len(act_default.due([found], at(17) + timedelta(hours=12), cfg(), lambda _id: at(9))), 1)
        self.assertEqual(act_default.due([found], at(17, 1) + timedelta(hours=12), cfg(), lambda _id: at(9)), [])

    def test_the_slot_check(self) -> None:
        block = card(CAL)
        span = (datetime(2026, 10, 4), datetime(2026, 10, 12))
        busy = CalendarEvent("Dentist", start=datetime(2026, 10, 6, 20, 0, tzinfo=PDT),
                             end=datetime(2026, 10, 6, 21, 0, tzinfo=PDT))
        self.assertTrue(act_default.slot_taken(block, [busy], span))
        free = dataclasses.replace(busy, start=datetime(2026, 10, 6, 21, 0, tzinfo=PDT),
                                   end=datetime(2026, 10, 6, 22, 0, tzinfo=PDT))
        self.assertFalse(act_default.slot_taken(block, [free], span))
        self.assertFalse(act_default.slot_taken(block, [dataclasses.replace(busy, declined=True)], span))
        self.assertFalse(act_default.slot_taken(block, [dataclasses.replace(busy, free=True)], span))
        self.assertFalse(act_default.slot_taken(block, [CalendarEvent("Holiday", all_day_start=datetime(2026, 10, 6).date(),
                                                                      all_day_end=datetime(2026, 10, 6).date())], span))
        twin = dataclasses.replace(busy, title="Agent block", start=datetime(2026, 10, 6, 19, 0, tzinfo=PDT))
        self.assertFalse(act_default.slot_taken(block, [twin], span))        # the card's own event, already there
        self.assertFalse(act_default.slot_taken(block, [busy], (datetime(2026, 10, 7), datetime(2026, 10, 12))))
        self.assertFalse(act_default.slot_taken(block, [busy], None))


# --------------------------------------------------------------------------
class DefaultCase(tca.AutoCase):
    """One app with [autonomy] defaults on (calendar / rsvp / capture stay off, as the harness has them)."""

    extra = ON

    def put(self, *cards: actions.ProposedAction) -> None:
        self.c._take_standing_cards(list(cards))      # noqa: SLF001
        settle()

    def at_time(self, moment: datetime) -> None:
        self.app.clock.set(moment)

    def tick(self) -> None:
        self.c._ad_tick()                              # noqa: SLF001
        settle()

    def writes_of(self) -> list[tuple]:
        return self.writes(self.personal)


class DisplayTests(DefaultCase):
    def test_a_standing_card_says_when_and_its_buttons_read_do_it_now_and_no(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        view = self.card(found)
        self.assertEqual(view.default_line(), "I'll do this at 5 PM unless you say no")
        self.assertEqual(view.approve_text(), "Do it now")
        self.assertEqual(view.deny_text(), "No")
        self.assertIn("I'll do this at 5 PM unless you say no", view.note())
        self.assertIn("Do it now", view.approve_button.accessibleName())
        self.assertIn("No", view.deny_button.accessibleName())

    def test_the_approvals_tile_and_the_canvas_row_carry_the_line(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        self.reading.approvals_stage.sync_now()
        tile = self.reading.approvals_queue.tile(found.id)
        self.assertIsNotNone(tile)
        self.assertEqual(tile._meta, "I'll do this at 5 PM unless you say no")        # noqa: SLF001
        rows = resting.approval_rows(self.reading.approvals.cards(), approvals_view.WAITING)
        self.assertIn(("I'll do this at 5 PM unless you say no", "Agent block"), rows)

    def test_a_card_without_a_default_keeps_its_own_words(self) -> None:
        self.go(tca.B_CALENDAR)
        view = self.card(self.card_of_kind(actions.CALENDAR))
        self.assertEqual(view.default_line(), "")
        self.assertEqual(view.deny_text(), "Deny")
        self.assertNotEqual(view.approve_text(), "Do it now")
        self.assertEqual(view.note(), "")

    def test_a_long_line_is_cut_for_a_row(self) -> None:
        self.go()
        found = card(CAL)
        self.at_time(datetime(2026, 10, 4, 23, 30, tzinfo=PDT))
        self.put(found)
        view = self.card(found)
        self.assertEqual(view.default_line(), "I'll do this at 8 AM tomorrow unless you say no")
        rows = resting.approval_rows(self.reading.approvals.cards(), approvals_view.WAITING)
        self.assertIn(("At 8 AM tomorrow unless you say no", "Agent block"), rows)

    def test_a_decline_ends_it_like_any_decline(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        self.card(found).deny_button.click()
        settle()
        self.assertEqual(self.app.store.get(found.id)["status"], actions.STATUS_DENIED)
        self.at_time(datetime(2026, 10, 4, 18, 0, tzinfo=PDT))
        self.tick()
        self.quiet()
        self.assertEqual(self.writes_of(), [])

    def test_do_it_now_is_the_one_click_approve(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        self.card(found).approve_button.click()
        self.done(found)
        self.assertEqual(len(self.writes_of()), 1)
        self.assertIsNone(self.log().get(found.id))          # a click, not a default: not in "on my own"

    def test_the_switch_off_changes_nothing(self) -> None:
        self.extra = "\n[autonomy]\ndefaults = false\n"
        self.go()
        found = card(CAL)
        self.put(found)
        view = self.card(found)
        self.assertEqual((view.default_line(), view.approve_text(), view.deny_text()), ("", "Approve", "Deny"))
        self.at_time(datetime(2026, 10, 4, 18, 0, tzinfo=PDT))
        self.tick()
        self.quiet()
        self.assertEqual(self.writes_of(), [])
        self.waits(found)


class CarryOutTests(DefaultCase):
    def test_a_due_card_is_carried_out_on_its_own_with_its_undo(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        self.waits(found)
        self.at_time(datetime(2026, 10, 4, 16, 59, tzinfo=PDT))
        self.tick()
        self.waits(found)                                       # not yet
        self.at_time(datetime(2026, 10, 4, 17, 1, tzinfo=PDT))
        self.tick()
        self.done(found)
        self.assertEqual(len(self.writes_of()), 1)
        entry = self.log().get(found.id)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.kind, "calendar")
        self.assertIn(found.id, self.c._undos)                  # noqa: SLF001 - the usual Undo
        self.assertEqual(self.card(found).status(), hud.CARD_ADDED)
        self.assertEqual(self.card(found).default_line(), "")
        self.tick()
        self.quiet()
        self.assertEqual(len(self.writes_of()), 1)               # once

    def test_the_undo_ends_it_as_a_decline_and_it_is_not_done_again(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        self.at_time(datetime(2026, 10, 4, 17, 1, tzinfo=PDT))
        self.tick()
        self.done(found)
        self.click_undo(found)
        self.assertTrue(self.log().get(found.id).undone)
        self.tick()
        self.quiet()
        self.assertEqual(len([call for call in self.writes_of() if call[0] == "create"]), 1)

    def test_a_todo_block_is_carried_out_too(self) -> None:
        self.go()
        found = card(BLOCK)
        self.put(found)
        self.at_time(datetime(2026, 10, 4, 17, 1, tzinfo=PDT))
        self.tick()
        self.done(found)
        self.assertEqual(len(self.writes_of()), 1)

    def test_a_card_first_shown_at_4_pm_waits_for_7_pm(self) -> None:
        self.go()
        self.at_time(datetime(2026, 10, 4, 16, 0, tzinfo=PDT))
        found = card(CAL)
        self.put(found)
        self.assertEqual(self.card(found).default_line(), "I'll do this at 7 PM unless you say no")
        self.at_time(datetime(2026, 10, 4, 18, 59, tzinfo=PDT))
        self.tick()
        self.waits(found)
        self.at_time(datetime(2026, 10, 4, 19, 0, tzinfo=PDT))
        self.tick()
        self.done(found)

    def test_a_card_never_shown_does_not_go(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        del self.c._al.seen[found.id]                           # noqa: SLF001 - never shown
        self.at_time(datetime(2026, 10, 4, 18, 0, tzinfo=PDT))
        self.tick()
        self.waits(found)

    def test_a_card_the_digest_told_counts_as_shown(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        del self.c._al.seen[found.id]                           # noqa: SLF001
        self.c._digest.mark_told([found.id])                    # noqa: SLF001
        self.c._digest.mark_said(datetime(2026, 10, 4, 9, 0, tzinfo=PDT), datetime(2026, 10, 4, 9, 0, tzinfo=PDT),
                                 [found.id])                    # noqa: SLF001
        self.at_time(datetime(2026, 10, 4, 17, 1, tzinfo=PDT))
        self.tick()
        self.done(found)


class NotDoneTests(DefaultCase):
    def due_time(self) -> None:
        self.at_time(datetime(2026, 10, 4, 17, 1, tzinfo=PDT))

    def test_a_rule_that_blocks_it_means_not_done_and_a_line_why(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        self.assertNotEqual(self.card(found).default_line(), "")
        found_rule = owner_rules.parse("never book my evenings")
        self.assertFalse(isinstance(found_rule, owner_rules.Refusal) or found_rule is None)
        self.c._rules.add(found_rule)                            # noqa: SLF001
        self.due_time()
        self.c._ad_scan()                                        # noqa: SLF001 - the promise was still on its card
        settle()
        self.waits(found)
        self.assertEqual(self.writes_of(), [])
        self.assertIn("Your rule", self.card(found).note())
        self.assertEqual(self.card(found).default_line(), "")
        self.assertEqual(self.card(found).deny_text(), "Deny")

    def test_a_new_rule_takes_the_promise_away_at_once(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        self.assertNotEqual(self.card(found).default_line(), "")
        found_rule = owner_rules.parse("never book my evenings")
        self.c._rules.add(found_rule)                            # noqa: SLF001
        self.c._rules_changed()                                  # noqa: SLF001
        settle()
        self.assertEqual(self.card(found).default_line(), "")

    def test_a_taken_slot_means_not_done_and_a_line_why(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        self.c._agenda_events = [CalendarEvent("Dentist", start=datetime(2026, 10, 6, 20, 0, tzinfo=PDT),   # noqa: SLF001
                                               end=datetime(2026, 10, 6, 21, 0, tzinfo=PDT))]
        self.c._agenda_range = (datetime(2026, 10, 4, tzinfo=PDT), datetime(2026, 10, 12, tzinfo=PDT))      # noqa: SLF001
        self.due_time()
        self.tick()
        self.waits(found)
        self.assertEqual(self.writes_of(), [])
        self.assertIn(act_default.WHY_TAKEN, self.card(found).note())
        self.assertEqual(self.card(found).default_line(), "")
        self.tick()
        self.waits(found)

    def test_a_time_that_has_started_means_not_done_and_a_line_why(self) -> None:
        self.go()
        found = card("Calendar: Agent block | 2026-10-04 17:30-18:30 | | |")
        self.put(found)
        self.assertNotEqual(self.card(found).default_line(), "")     # 17:30 is after its 5 PM deadline
        self.at_time(datetime(2026, 10, 4, 17, 31, tzinfo=PDT))      # the clock moved past it while Jarvis was busy
        self.c._ad_scan()                                            # noqa: SLF001
        settle()
        self.waits(found)
        self.assertEqual(self.writes_of(), [])

    def test_a_card_that_no_longer_waits_is_left_alone(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        self.app.store.set(found.id, actions.STATUS_DENIED)          # answered by hand elsewhere
        self.due_time()
        self.tick()
        self.quiet()
        self.assertEqual(self.writes_of(), [])
        self.assertIsNone(self.log().get(found.id))

    def test_an_edited_or_failed_card_is_left_alone(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        self.app.store.set(found.id, actions.STATUS_FAILED, message="x")
        self.due_time()
        self.tick()
        self.quiet()
        self.assertEqual(self.writes_of(), [])

    def test_locked_or_on_a_call_it_waits_and_goes_after(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        self.due_time()
        with mock.patch.object(self.c, "_locked_now", return_value=True):
            self.tick()
            self.waits(found)
        with mock.patch.object(self.c, "_call_quiet", return_value=True):
            self.tick()
            self.waits(found)
        self.assertEqual(self.writes_of(), [])
        self.tick()
        self.done(found)

    def test_a_card_a_day_old_that_nobody_acted_on_is_left_waiting(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        self.at_time(datetime(2026, 10, 5, 8, 0, tzinfo=PDT))        # Jarvis was closed over 5 PM: 15 hours late
        self.tick()
        self.waits(found)
        self.assertEqual(self.card(found).default_line(), "")

    def test_voice_never_says_yes_for_it(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        ok, _what = self.c._voice_shape("card", self.c._current(found.id))    # noqa: SLF001
        self.assertFalse(ok)
        other = card(CAL.replace("Agent block", "Another block"), SOURCE_ASK, "")
        self.c._take_ask_cards([other])                                      # noqa: SLF001
        settle()
        self.assertTrue(self.c._voice_shape("card", self.c._current(other.id))[0])   # noqa: SLF001

    def test_nothing_runs_without_the_window_state(self) -> None:
        self.go()
        found = card(CAL)
        self.put(found)
        self.due_time()
        with mock.patch.object(self.c, "state", ui.STATE_QUITTING):
            self.c._ad_tick()                                                # noqa: SLF001
        self.waits(found)


if __name__ == "__main__":
    unittest.main()
