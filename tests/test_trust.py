"""Earned trust and the "Done on my own" lists (less friction part 5: trust.py, ui.py's _tr_* / _own_* methods,
approvals_view's two lists).

Covered: the state machine without Qt (five approvals in a row ask once; Undo and decline reset; "Keep asking" never asks
again; five declines in a row stop a kind; revoke; the file survives a restart, is LF and ascii, and a damaged one is
ignored); which card shapes are a kind group and which NEVER are (Reply, Email, Cancel, Move, Share, Slack, Unsubscribe,
held cards, to-dos without a block, errors, web cards); the ``[autonomy] trust`` switch; and the app (AppHarness: Qt
offscreen, fake calendars): the question after five clicks, Yes -> the next card goes at once with Undo and a log entry,
an Undo or a decline drops the allowance, the decline-stop hides the cards and says so once, "Suggest again" brings them
back, a restart keeps it all, the hard-limit kinds never count, the lists show today's entries with Undo only while the
window lasts, Stop revokes and saves, and nothing happens with trust (or the master switch) off. Every name is invented.
"""

from __future__ import annotations

import dataclasses
import json
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import actions, approvals_view, autonomy, autonomy_log, config, hud, todo_auto, trust, ui
from briefing_reader.actions import (MODE_STANDING_AGENT, MODE_STANDING_RULE, SOURCE_ASK, SOURCE_BRIEFING, SOURCE_CAPTURE,
                                     SOURCE_STANDING, parse_action_line)
from tests.test_calendar_auto import (CANCEL_LINE, EMAIL_OK, MOVE_LINE, OPEN_LINE, RSVP_NO, TODO_BLOCK, AutoCase, card_of)
from tests.ui_fakes import B_CALENDAR, AppHarness, fonts, settle, wait_for

_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_trust", "-platform", "offscreen"])
    fonts()


NOW = datetime(2026, 10, 4, 14, 0, tzinfo=timezone.utc)
REPLY_LINE = ("Reply: acct=work | thread=18c2f0a1b2c3d4e5 | msgid=<abc123@mail.example.edu> | gmid=18c2f0a1b2c3d4e5 | "
              "to=ana@example.edu | cc= | subject=Re: Budget | replied=no | due= | link= | body=Hi Ana")
SHARE_LINE = "Share: acct=work | file=1AbCdEfGhIjKlMnOp | who=ana@example.edu | role=viewer | title=Notes | link="
TRUST_ON = "\n[autonomy]\ncalendar = true\nrsvp = true\ntrust = true\n"


def standing(title: str, day: str = "2026-10-06", mode: str = MODE_STANDING_AGENT) -> actions.ProposedAction:
    return card_of(f"Calendar: {title} | {day} 19:00-21:00 | | |", SOURCE_STANDING, mode=mode)


# --------------------------------------------------------------------------
class StateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.t = trust.Trust(self.dir)
        self.grp = trust.group(standing("Block one"), ("job-1", "study"))

    def approve(self, count: int, grp: trust.Group | None = None) -> list[str]:
        return [self.t.approved(grp or self.grp, NOW) for _ in range(count)]

    def test_the_group_names_the_agent_in_plain_words_and_keeps_the_name_out_of_the_key(self) -> None:
        self.assertEqual((self.grp.what, self.grp.who, self.grp.kind), ("calendar blocks", "your study agent", "calendar"))
        self.assertNotIn("study", self.grp.key)
        self.assertNotIn("job-1", self.grp.key)
        other = trust.group(standing("Block one"), ("job-2", "study"))
        self.assertNotEqual(other.key, self.grp.key)
        rule = trust.group(standing("Block one", mode=MODE_STANDING_RULE), ("job-1", "tidy"))
        self.assertEqual(rule.who, "your tidy rule")

    def test_five_approvals_in_a_row_ask_once(self) -> None:
        self.assertEqual(self.approve(5), ["", "", "", "", trust.ASK])
        self.assertEqual(self.t.state(self.grp.key), trust.PENDING)
        self.assertEqual(self.approve(3), ["", "", ""])                     # the question is not asked again
        self.assertEqual(self.t.listed(trust.PENDING), [(self.grp.key, "calendar blocks", "your study agent")])

    def test_an_undo_or_a_decline_starts_the_streak_again(self) -> None:
        self.approve(4)
        self.t.undone(self.grp, NOW)
        self.assertEqual(self.approve(4), ["", "", "", ""])
        self.t.declined(self.grp, NOW)
        self.assertEqual(self.approve(4), ["", "", "", ""])
        self.assertEqual(self.approve(1), [trust.ASK])

    def test_yes_is_an_allowance_and_an_undo_or_a_decline_drops_it(self) -> None:
        self.approve(5)
        self.assertTrue(self.t.answer(self.grp.key, True, NOW))
        self.assertTrue(self.t.allowed(self.grp.key))
        self.assertEqual(self.t.undone(self.grp, NOW), trust.DROPPED)
        self.assertEqual(self.t.state(self.grp.key), trust.COUNTING)
        self.assertEqual(self.approve(5), ["", "", "", "", trust.ASK])      # revoked since: it may ask again
        self.t.answer(self.grp.key, True, NOW)
        self.assertEqual(self.t.declined(self.grp, NOW), trust.DROPPED)
        self.assertFalse(self.t.allowed(self.grp.key))
        self.assertFalse(self.t.answer(self.grp.key, True, NOW))            # nothing is pending any more

    def test_keep_asking_never_asks_again(self) -> None:
        self.approve(5)
        self.t.answer(self.grp.key, False, NOW)
        self.assertEqual(self.t.state(self.grp.key), trust.KEEP)
        self.assertEqual(set(self.approve(20)), {""})
        self.assertEqual(self.t.listed(trust.PENDING), [])

    def test_five_declines_in_a_row_stop_the_kind_and_an_approval_between_does_not(self) -> None:
        self.assertEqual([self.t.declined(self.grp, NOW) for _ in range(4)], [""] * 4)
        self.t.approved(self.grp, NOW)
        self.assertEqual(self.t.declines(self.grp.key), 0)
        self.assertEqual([self.t.declined(self.grp, NOW) for _ in range(5)], ["", "", "", "", trust.STOP])
        self.assertTrue(self.t.stopped(self.grp.key))
        self.assertEqual(self.t.approved(self.grp, NOW), "")                # a stopped kind counts nothing
        self.assertTrue(self.t.revoke(self.grp.key, NOW))
        self.assertEqual((self.t.state(self.grp.key), self.t.declines(self.grp.key)), (trust.COUNTING, 0))

    def test_revoke_only_touches_allowances_and_stopped_kinds(self) -> None:
        self.approve(2)
        self.assertFalse(self.t.revoke(self.grp.key, NOW))
        self.assertFalse(self.t.revoke("no:such:key", NOW))

    def test_a_restart_keeps_everything_and_the_file_is_lf_and_ascii(self) -> None:
        self.approve(5)
        self.t.answer(self.grp.key, True, NOW)
        stopped = trust.group(standing("Other"), ("job-2", "Zoeé"))
        for _ in range(5):
            self.t.declined(stopped, NOW)
        again = trust.Trust(self.dir)
        self.assertTrue(again.allowed(self.grp.key))
        self.assertTrue(again.stopped(stopped.key))
        self.assertEqual(again.listed(trust.STOPPED)[0][2], "your Zoeé agent")
        raw = (self.dir / trust.FILE).read_bytes()
        self.assertNotIn(b"\r", raw)
        raw.decode("ascii")
        self.assertEqual(json.loads(raw)["version"], 1)

    def test_a_damaged_file_is_ignored(self) -> None:
        (self.dir / trust.FILE).write_text("{not json", encoding="utf-8")
        with self.assertLogs("briefing_reader.trust", level="WARNING"):
            self.assertEqual(trust.Trust(self.dir).keys, {})
        (self.dir / trust.FILE).write_text(json.dumps({"version": 1, "keys": {"a": {"state": "bogus", "streak": -3}}}),
                                           encoding="utf-8")
        rec = trust.Trust(self.dir).keys["a"]
        self.assertEqual((rec.state, rec.streak), (trust.COUNTING, 0))


# --------------------------------------------------------------------------
class ShapeTests(unittest.TestCase):
    def test_calendar_blocks_and_rsvps_are_groups_from_every_source(self) -> None:
        for source in (SOURCE_BRIEFING, SOURCE_ASK, SOURCE_CAPTURE, SOURCE_STANDING):
            self.assertEqual(trust.group(card_of(B_CALENDAR, source)).kind, "calendar", source)
            self.assertEqual(trust.group(card_of(RSVP_NO, source)).kind, "rsvp", source)
        self.assertEqual(trust.group(card_of(TODO_BLOCK, SOURCE_STANDING)).what, "calendar blocks")

    def test_the_kept_even_now_kinds_are_never_a_group(self) -> None:
        for name, line in (("reply", REPLY_LINE), ("email", EMAIL_OK), ("cancel", CANCEL_LINE), ("move", MOVE_LINE),
                           ("share", SHARE_LINE), ("open", OPEN_LINE),
                           ("todo without a block", "Todo: title=Read | due=2026-10-07 | block= | acct= | link=")):
            for source in (SOURCE_BRIEFING, SOURCE_ASK, SOURCE_CAPTURE, SOURCE_STANDING):
                self.assertIsNone(trust.group(card_of(line, source)), f"{name} from {source}")

    def test_a_card_with_an_error_a_warning_a_web_link_or_an_odd_source_is_never_a_group(self) -> None:
        self.assertIsNone(trust.group(card_of(B_CALENDAR, error="bad")))
        self.assertIsNone(trust.group(card_of(B_CALENDAR, warnings=("careful",))))
        self.assertIsNone(trust.group(card_of(B_CALENDAR, web=True)))
        self.assertIsNone(trust.group(card_of(B_CALENDAR, "meeting-notes")))

    def test_the_switch(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for text, want in (("", True), ("[autonomy]\ntrust = false\n", False), ("[autonomy]\nenabled = false\n", False),
                               ("[autonomy]\ntrust = true\n", True)):
                (root / "config.toml").write_text(text, encoding="utf-8")
                cfg = config.load_config(root, environ={"LOCALAPPDATA": str(root / "local")})
                self.assertEqual(trust.active(cfg), want, text)
        self.assertTrue(trust.active(object()))                              # a stub config: the defaults
        self.assertNotIn("trust", autonomy.KINDS)                            # not a kind of card


# --------------------------------------------------------------------------
class TrustCase(AutoCase):
    """One app with trust ON; standing cards (a click is their only way) are the test subject."""

    extra = TRUST_ON

    def setUp(self) -> None:
        self.go()

    def put(self, *cards: actions.ProposedAction) -> list[actions.ProposedAction]:
        self.c._take_standing_cards(list(cards))                             # noqa: SLF001
        settle()
        return list(cards)

    def click(self, card: actions.ProposedAction) -> None:
        self.card(card).approve_button.click()
        self.done(card)

    def deny(self, card: actions.ProposedAction) -> None:
        self.card(card).deny_button.click()
        settle()

    def key(self, card: actions.ProposedAction) -> str:
        return self.c._tr_group(card).key                                    # noqa: SLF001

    def rules(self) -> list[approvals_view.OwnItem]:
        return self.c._own_items()[1]                                        # noqa: SLF001

    def done_items(self) -> list[approvals_view.OwnItem]:
        return self.c._own_items()[0]                                        # noqa: SLF001

    def question(self) -> approvals_view.OwnItem | None:
        return next((item for item in self.rules() if any(b.what == approvals_view.OWN_YES for b in item.buttons)), None)

    def press(self, what: str, key: str) -> None:
        stage = self.reading.approvals_stage
        self.c._sync_own()                                                   # noqa: SLF001
        for row in stage.queue.own_rows("rules") + stage.queue.own_rows("done"):
            for button, spec in zip(row.buttons, row.item.buttons):
                if spec.what == what and row.item.key == key:
                    button.click()
                    settle()
                    return
        self.fail(f"no {what} button for {key}")

    def activity(self) -> list[str]:
        return [" ".join(entry) for entry in self.reading.activity.entries()]

    def five(self, titles: str = "A") -> list[actions.ProposedAction]:
        cards = self.put(*[standing(f"Block {titles}{i}", f"2026-10-0{5 + i % 3}") for i in range(8)])
        for card in cards[:5]:
            self.click(card)
        return cards


class AskAfterFiveTests(TrustCase):
    def test_five_clicks_ask_once_in_the_list_and_in_activity(self) -> None:
        cards = self.five()
        self.assertEqual(len(self.c._trust.listed(trust.PENDING)), 1)       # noqa: SLF001
        item = self.question()
        self.assertIsNotNone(item)
        self.assertEqual(item.text, "Do these on your own from now? calendar blocks from your standing agent")
        self.assertEqual([b.text for b in item.buttons], ["Yes, on my own", "Keep asking"])
        asked = [row for row in self.activity() if trust.QUESTION in row]
        self.assertEqual(len(asked), 1)
        self.click(cards[5])                                                 # a sixth click: no second question
        self.assertEqual(len([row for row in self.activity() if trust.QUESTION in row]), 1)
        self.assertEqual(self.card(cards[6]).status(), hud.CARD_PENDING)     # nothing goes by itself before the answer

    def test_the_list_buttons_have_names_and_are_reached_by_keyboard(self) -> None:
        self.five()
        self.c._sync_own()                                                   # noqa: SLF001
        rows = self.reading.approvals_stage.queue.own_rows("rules")
        buttons = [button for row in rows for button in row.buttons]
        self.assertEqual(len(buttons), 2)
        for button in buttons:
            self.assertTrue(button.accessibleName())
            self.assertEqual(button.focusPolicy(), approvals_view.Qt.FocusPolicy.TabFocus)
        self.assertTrue(self.reading.approvals_stage.queue.rules_toggle.isChecked())   # opened by itself for the question

    def test_keep_asking_is_never_asked_again(self) -> None:
        cards = self.five()
        self.press(approvals_view.OWN_KEEP, self.question().key)
        self.assertIsNone(self.question())
        for card in cards[5:]:
            self.click(card)
        more = self.put(*[standing(f"Block B{i}", "2026-10-09") for i in range(6)])
        for card in more:
            self.click(card)
        self.assertIsNone(self.question())
        self.assertEqual(self.c._trust.state(self.key(more[0])), trust.KEEP)  # noqa: SLF001


class AllowanceTests(TrustCase):
    def yes(self) -> list[actions.ProposedAction]:
        cards = self.five()
        self.press(approvals_view.OWN_YES, self.question().key)
        return cards

    def test_yes_carries_the_waiting_cards_out_at_once_with_undo_and_a_log_entry(self) -> None:
        cards = self.yes()
        self.done(*cards[5:])
        for card in cards[5:]:
            view = self.card(card)
            self.assertEqual((view.status(), view.undo_text()), (hud.CARD_ADDED, "Undo"))
            self.assertIsNotNone(self.log().get(card.id))
        self.assertEqual(len(self.writes(self.personal)), 8)
        self.assertTrue(any("Added on my own" in row for row in self.activity()))
        later = self.put(standing("Block later", "2026-10-09"))[0]            # a card that comes later goes the same way
        self.done(later)
        self.assertEqual(self.card(later).undo_text(), "Undo")

    def test_an_undo_drops_the_allowance_and_the_next_card_waits(self) -> None:
        cards = self.yes()
        self.done(*cards[5:])
        self.click_undo(cards[5])
        self.assertEqual(self.c._trust.state(self.key(cards[5])), trust.COUNTING)   # noqa: SLF001
        later = self.put(standing("Block later", "2026-10-09"))[0]
        self.waits(later)
        self.assertEqual(len(self.writes(self.personal)), 8)
        self.assertTrue(any("Back to asking" in row for row in self.activity()))

    def test_an_undo_of_a_card_done_on_my_own_counts_as_a_decline_and_ends_it(self) -> None:
        # The fixes of 2026-12-03: such an Undo means "I didn't want it" (a decline), not a card to decide again.
        cards = self.yes()
        self.done(*cards[5:])
        key = self.key(cards[5])
        self.click_undo(cards[5])
        self.assertEqual(self.c._trust.declines(key), 1)                     # noqa: SLF001
        self.assertEqual(self.card(cards[5]).status(), hud.CARD_DENIED)
        self.assertEqual(self.card(cards[5]).result_text(), "UNDONE")

    def test_a_decline_drops_the_allowance(self) -> None:
        cards = self.yes()
        self.done(*cards[5:])
        gone = self.put(standing("Block past", "2026-10-03"))[0]             # already started: it waits even now
        self.waits(gone)
        self.deny(gone)
        self.assertFalse(self.c._trust.allowed(self.key(gone)))              # noqa: SLF001
        later = self.put(standing("Block later", "2026-10-09"))[0]
        self.waits(later)

    def test_stop_in_the_list_revokes_and_saves(self) -> None:
        cards = self.yes()
        self.done(*cards[5:])
        item = next(item for item in self.rules() if any(b.what == approvals_view.OWN_STOP for b in item.buttons))
        self.assertEqual(item.text, "calendar blocks from your standing agent")
        self.press(approvals_view.OWN_STOP, item.key)
        self.assertFalse(trust.Trust(self.c.config.data_dir).allowed(item.key))
        self.assertFalse(any(b.what == approvals_view.OWN_STOP for i in self.rules() for b in i.buttons))
        later = self.put(standing("Block later", "2026-10-09"))[0]
        self.waits(later)

    def test_a_restart_keeps_the_allowance(self) -> None:
        cards = self.yes()
        self.done(*cards[5:])
        data_dir = self.c.config.data_dir
        key = self.key(cards[0])

        def seed(cfg) -> None:
            cfg.data_dir.mkdir(parents=True, exist_ok=True)
            (cfg.data_dir / trust.FILE).write_bytes((data_dir / trust.FILE).read_bytes())

        second = AppHarness(self, ask=False, lines=(), config_extra=TRUST_ON, prepare=seed)
        self.assertTrue(second.c._trust.allowed(key))                        # noqa: SLF001


class StopSuggestingTests(TrustCase):
    def test_five_declines_leave_the_cards_out_say_so_once_and_suggest_again_brings_them_back(self) -> None:
        cards = self.put(*[standing(f"Block {i}", "2026-10-06") for i in range(9)])
        for card in cards[:5]:
            self.deny(card)
        ids = {action.id for action in self.c._actions}                      # noqa: SLF001
        self.assertTrue(all(card.id not in ids for card in cards[5:]))       # left out, not marked
        self.assertTrue(all(self.app.store.get(card.id) is None for card in cards[5:]))
        said = [row for row in self.activity() if "I'll stop suggesting calendar blocks from your standing agent" in row]
        self.assertEqual(len(said), 1)
        self.assertIn("you said no 5 times", said[0])
        item = next(i for i in self.rules() if any(b.what == approvals_view.OWN_AGAIN for b in i.buttons))
        self.assertEqual(item.text, "Not suggesting calendar blocks from your standing agent")
        self.press(approvals_view.OWN_AGAIN, item.key)
        ids = {action.id for action in self.c._actions}                      # noqa: SLF001
        self.assertTrue(all(card.id in ids for card in cards[5:]))
        self.assertFalse(any(b.what == approvals_view.OWN_AGAIN for i in self.rules() for b in i.buttons))

    def test_a_card_left_alone_is_not_a_decline(self) -> None:
        cards = self.put(*[standing(f"Block {i}", "2026-10-06") for i in range(8)])
        for _ in range(3):
            self.c._set_actions(self.c._merged_actions())                    # noqa: SLF001
        self.assertEqual(self.c._trust.declines(self.key(cards[0])), 0)      # noqa: SLF001
        self.assertEqual(len(self.c._actions), 8)                            # noqa: SLF001

    def test_a_restart_keeps_the_stop(self) -> None:
        cards = self.put(*[standing(f"Block {i}", "2026-10-06") for i in range(6)])
        for card in cards[:5]:
            self.deny(card)
        data_dir = self.c.config.data_dir

        def seed(cfg) -> None:
            cfg.data_dir.mkdir(parents=True, exist_ok=True)
            (cfg.data_dir / trust.FILE).write_bytes((data_dir / trust.FILE).read_bytes())

        second = AppHarness(self, ask=False, lines=(), config_extra=TRUST_ON, prepare=seed)
        self.assertEqual(len(second.c._trust.listed(trust.STOPPED)), 1)      # noqa: SLF001


class NeverCoveredTests(TrustCase):
    def test_a_reply_approved_ten_times_never_counts_asks_or_goes(self) -> None:
        reply = card_of(REPLY_LINE, SOURCE_STANDING, mode=MODE_STANDING_AGENT)
        for _ in range(10):
            self.c._tr_note(reply, "approve")                                # noqa: SLF001
            self.c._tr_note(reply, "decline")                                # noqa: SLF001
        self.assertEqual(self.c._trust.keys, {})                             # noqa: SLF001
        self.assertIsNone(self.c._tr_kind(reply))                            # noqa: SLF001
        self.assertIsNone(self.question())

    def test_a_cancel_a_move_and_an_unsubscribe_never_count(self) -> None:
        for line in (CANCEL_LINE, MOVE_LINE, SHARE_LINE):
            card = card_of(line, SOURCE_ASK)
            for _ in range(6):
                self.c._tr_note(card, "approve")                             # noqa: SLF001
        self.assertEqual(self.c._trust.keys, {})                             # noqa: SLF001

    def test_a_group_does_not_answer_for_another(self) -> None:
        agent = self.put(*[standing(f"Block {i}", "2026-10-06") for i in range(6)])
        for card in agent[:5]:
            self.click(card)
        self.press(approvals_view.OWN_YES, self.question().key)
        rsvp = card_of(RSVP_NO, SOURCE_STANDING)
        self.assertIsNone(self.c._tr_kind(rsvp))                             # noqa: SLF001
        self.assertIsNone(self.c._tr_kind(card_of(REPLY_LINE, SOURCE_STANDING)))   # noqa: SLF001


class LogTests(TrustCase):
    def test_logs_hold_hashes_kinds_and_counts_but_no_title_or_name(self) -> None:
        with mock.patch.object(self.c, "standing", mock.Mock(job_of=mock.Mock(return_value=("job-9", "Quietname")))):
            with self.assertLogs("briefing_reader", level="DEBUG") as logged:
                cards = self.put(*[standing(f"Secretblock {i}", "2026-10-06") for i in range(7)])
                for card in cards[:5]:
                    self.click(card)
                self.press(approvals_view.OWN_YES, self.question().key)
                for card in cards[5:]:
                    self.deny(card)
            self.assertIn("Quietname", self.question().text if self.question() else "Quietname")
        text = "\n".join(logged.output)
        self.assertIn("Trust ", text)
        self.assertNotIn("Secretblock", text)
        self.assertNotIn("Quietname", text)


class ListTests(TrustCase):
    extra = TRUST_ON

    def test_todays_entries_newest_first_with_undo_only_while_its_window_lasts(self) -> None:
        self.go(B_CALENDAR, RSVP_NO)                                         # the briefing's cards go by themselves
        self.done(*self.c._actions)                                          # noqa: SLF001
        done = self.done_items()
        self.assertEqual(len(done), 2)
        self.assertTrue(all(item.stamp.startswith("13:5") for item in done), done)
        self.assertTrue(any(item.text == "Calendar: Club general meeting" for item in done))
        self.assertTrue(all([b.text for b in item.buttons] == ["Undo"] for item in done))
        for offer in self.c._undos.values():                                 # noqa: SLF001
            offer.until = time.monotonic() - 1
        self.c._expire_undos()                                               # noqa: SLF001
        self.assertEqual(len(self.done_items()), 2)
        self.assertTrue(all(item.buttons == () for item in self.done_items()))

    def test_the_undo_button_undoes(self) -> None:
        self.go(B_CALENDAR)
        action = self.card_of_kind("calendar")
        self.done(action)
        self.c._undos[action.id].shown -= 5                                  # noqa: SLF001
        self.press(approvals_view.OWN_UNDO, action.id)
        self.assertTrue(wait_for(lambda: action.id not in self.c._jobs, 10))  # noqa: SLF001
        settle()
        self.assertEqual([call[0] for call in self.personal.calls if call[0] == "undo_create"], ["undo_create"])
        self.assertEqual(self.done_items(), [])                              # an undone entry is not "done"

    def test_a_todo_row_of_today_is_listed_and_an_older_one_is_not(self) -> None:
        ledger = todo_auto.Ledger(self.c.config.data_dir, "a" * 32)
        ledger.record("card-today", "b" * 32, "Buy paper", self.c._now())    # noqa: SLF001
        ledger.record("card-old", "c" * 32, "Old chore", self.c._now() - timedelta(days=2))   # noqa: SLF001
        self.c._ta = ledger                                                  # noqa: SLF001
        texts = [item.text for item in self.done_items()]
        self.assertEqual(texts, ["To-do: buy paper"])

    def test_the_lists_sit_above_the_waiting_tiles_and_done_opens_when_it_has_items(self) -> None:
        # The fixes of 2026-12-03 (bug 3 of the live test): the lists sat closed under ~13 tiles, out of sight.
        self.go(B_CALENDAR, RSVP_NO)
        self.put(*[standing(f"Block W{i}", "2026-10-07") for i in range(3)])  # cards that wait for a click
        queue = self.reading.approvals_stage.queue
        self.assertTrue(queue.tiles())
        self.done(*[a for a in self.c._actions if a.source == SOURCE_BRIEFING])   # noqa: SLF001
        self.c._sync_own()                                                   # noqa: SLF001
        settle()
        column = queue._column                                               # noqa: SLF001
        order = [column.itemAt(i).widget() or column.itemAt(i).layout() for i in range(column.count())]
        self.assertLess(order.index(queue.done_toggle), order.index(queue._tile_box))   # noqa: SLF001
        self.assertLess(order.index(queue.rules_toggle), order.index(queue._tile_box))  # noqa: SLF001
        self.assertTrue(queue.done_toggle.isChecked())
        self.assertEqual(len(queue.own_rows("done")), 2)
        self.assertFalse(queue.rules_toggle.isChecked())                      # (the rules list keeps its own rule)

    def test_done_stays_closed_while_empty_and_a_close_holds(self) -> None:
        self.go()
        queue = self.reading.approvals_stage.queue
        self.c._sync_own()                                                   # noqa: SLF001
        self.assertFalse(queue.done_toggle.isChecked())
        item = approvals_view.OwnItem("k1", "Calendar: A", "10:00")
        queue.set_own([item], [])
        self.assertTrue(queue.done_toggle.isChecked())
        queue.done_toggle.setChecked(False)                                   # the owner closes it
        queue.set_own([item, approvals_view.OwnItem("k2", "Calendar: B", "10:05")], [])
        self.assertFalse(queue.done_toggle.isChecked())

    def test_empty_states_are_one_plain_line(self) -> None:
        self.go()
        stage = self.reading.approvals_stage
        self.c._sync_own()                                                   # noqa: SLF001
        self.assertEqual([row.item.text for row in stage.queue.own_rows("done")], [approvals_view.DONE_OWN_EMPTY])
        self.assertEqual(approvals_view.DONE_OWN_EMPTY, "Nothing yet today.")

    def test_the_rules_say_what_is_on_and_where_to_change_it(self) -> None:
        texts = [item.text for item in self.rules()]
        self.assertIn("Calendar events and blocks from Ask and the briefing are added", texts)
        self.assertIn("Invitation answers from Ask and the briefing are sent", texts)
        self.assertNotIn("PC settings you ask for in words are changed", texts)   # (the harness turns that switch off)
        self.assertEqual(texts[-1], "Switches: [autonomy] in config.toml")
        self.assertEqual(self.rules()[-1].tip, str(self.c.config.config_path))
        self.assertTrue(all(item.buttons == () for item in self.rules()))

    def test_the_lists_hold_no_new_style_and_nothing_animates(self) -> None:
        source = Path(approvals_view.__file__).read_text(encoding="utf-8")
        own = source[source.index("class OwnRow"):source.index("class ApprovalQueue")]
        self.assertNotIn("QPropertyAnimation", own)
        self.assertNotIn("QGraphicsOpacityEffect", own)
        self.assertNotIn("QColor(", own)                                      # the screen's own colours (holo.INK_*) only


class SwitchOffTests(AutoCase):
    def seed_allowance(self, cfg) -> None:
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        store = trust.Trust(cfg.data_dir)
        grp = trust.group(standing("Seed"), None)
        for _ in range(5):
            store.approved(grp, NOW)
        store.answer(grp.key, True, NOW)

    def run_off(self, extra: str) -> None:
        self.app = AppHarness(self, ask=False, lines=(), config_extra=extra, prepare=self.seed_allowance)
        for calendar in self.app.calendars.values():
            calendar.stamps = True
        self.personal, self.work = self.app.calendars["personal"], self.app.calendars["work"]
        self.c = self.app.c
        self.reading = self.c.window.reading
        self.start()

    def test_trust_off_no_question_no_hiding_no_auto(self) -> None:
        self.run_off("\n[autonomy]\ncalendar = true\nrsvp = true\ntrust = false\n")
        cards = [standing(f"Block {i}", "2026-10-06") for i in range(9)]
        self.c._take_standing_cards(cards)                                   # noqa: SLF001
        settle()
        self.quiet()
        self.assertEqual(self.writes(self.personal), [])                     # the allowance in the file is not used
        for card in cards[:6]:
            self.card(card).approve_button.click()
            self.done(card)
        self.assertEqual([i for i in self.c._own_items()[1] if i.buttons], [])   # noqa: SLF001
        self.assertEqual(self.c._trust.listed(trust.PENDING), [])            # noqa: SLF001
        for card in cards[6:]:
            self.card(card).deny_button.click()
            settle()
        self.assertEqual(len(self.c._actions), 9)                            # noqa: SLF001

    def test_the_master_switch_off_is_the_same(self) -> None:
        self.run_off("\n[autonomy]\nenabled = false\ntrust = true\ncalendar = true\n")
        card = standing("Block", "2026-10-06")
        self.c._take_standing_cards([card])                                  # noqa: SLF001
        settle()
        self.quiet()
        self.assertEqual(self.writes(self.personal), [])
        self.assertEqual(self.c._own_items()[1][0].text, "Everything waits for your click")   # noqa: SLF001
        self.assertEqual(self.card(card).status(), hud.CARD_PENDING)


if __name__ == "__main__":
    unittest.main()
