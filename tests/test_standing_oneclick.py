"""Tests for a standing rule's one Turn on (less-friction part B4).

A draft rule's Turn on runs its dry run inside the same click: when the dry run finds nothing wrong the rule is on and
its row says what the dry run found ("Would have starred 4 of the last 50"); a dry run that is refused or fails leaves
the rule as it was, with the reason on its card. The consent card stays its one separate yes. A rule that replies
still lines each reply up as a card that waits for its own click. Star and label need no narrow filter (an Undo takes
them back); an archive on its own needs one sender, and gmail.com or a broad filter holds it (test_standing_tidy). Qt
runs offscreen; Gmail, the sign-ins and Claude Code are fakes.
"""

from __future__ import annotations

import unittest
from datetime import timedelta
from typing import Any

from PySide6.QtWidgets import QApplication

from briefing_reader import standing_setup, standing_ui
from briefing_reader.standing.engine import KIND_RULE, KIND_SETUP
from briefing_reader.standing.model import STATUS_DRAFT, STATUS_LIVE, STATUS_TRIED, rule_from
from briefing_reader.standing.rules import Result, RuleAnswer
from briefing_reader.standing.store import Definitions
from tests.standing_fakes import RULE_ID, files_of, rule_data, save_jobs
from tests.test_standing_google import FakeReader, message
from tests.test_standing_setup import RULE_ANSWER, WORDS, Account, _Base
from tests.ui_fakes import NOW, fonts, settle

_app: QApplication | None = None
YES_ONE = RuleAnswer({1: Result(False), 2: Result(True, {"amount": "$40.00"})})


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_standing_oneclick", "-platform", "offscreen"])
    fonts()


def mails() -> FakeReader:
    reader = FakeReader([message(1, NOW - timedelta(days=2), sender="Example Billing <billing@example.org>",
                                 subject="Invoice 1043", body="Please pay $40.00 by October 8."),
                         message(2, NOW - timedelta(days=1), sender="Example Billing <billing@example.org>",
                                 subject="Invoice news", body="Our newsletter.")])
    reader.own_addresses = lambda: ["me@example.edu"]
    return reader


class OneTurnOnTests(_Base):

    def setUp(self) -> None:
        super().setUp()
        self.reader = mails()
        self.s.reader_for = lambda alias: self.reader
        self.c._google_accounts = {"work": Account("sub-work-1")}      # signed in: nothing waits but Turn on

    def stored(self) -> Any:
        return Definitions(files_of(self.app.config)).load()[1][0]

    def test_one_click_on_the_card_runs_the_dry_run_and_the_rule_is_on(self) -> None:
        self.engine.answers.append(RULE_ANSWER)
        self.type("rule: " + WORDS)
        self.assertEqual(self.stored().status, STATUS_DRAFT)
        self.engine.answers.append(YES_ONE)
        self.card().button("on").click()                               # the only click
        settle()
        self.assertEqual([kind for kind, _m, _p in self.engine.runs], [KIND_SETUP, KIND_RULE])   # dry run inside it
        rule = self.stored()
        self.assertEqual((rule.status, rule.bindings), (STATUS_LIVE, (("work", "sub-work-1"),)))
        self.assertEqual((rule.dry_run.matched, rule.dry_run.judged, rule.dry_run.yes), (2, 2, 1))
        self.assertIsNone(self.card())
        row = self.c.window.reading.agents_stage.job_row(rule.id)
        self.assertEqual(row.badge.text(), "LIVE")
        self.assertIn("would have lined up a to-do for 1 of the last 2", row.meta_label.text().lower())

    def test_the_row_of_a_draft_turns_on_in_one_click_and_says_what_the_dry_run_found(self) -> None:
        save_jobs(self.app.config, rules=[rule_data(status="draft", dry_run=None, tidy={"kind": "star"})])
        self.s.reload()
        row = self.c.window.reading.agents_stage.job_row(RULE_ID)
        self.assertTrue(row.turn_on_button.isEnabled())
        self.engine.answers.append(YES_ONE)
        row.turn_on_button.click()
        settle()
        self.assertEqual([kind for kind, _m, _p in self.engine.runs], [KIND_RULE])
        self.assertEqual(self.stored().status, STATUS_LIVE)
        row = self.c.window.reading.agents_stage.job_row(RULE_ID)
        self.assertIn("would have starred 1 of the last 2", row.meta_label.text().lower())
        self.assertTrue(row.pause_button.isEnabled())                  # Turn off (Pause) is there

    def test_a_refused_dry_run_leaves_the_rule_off_with_its_reason(self) -> None:
        self.engine.answers.append(RULE_ANSWER)
        self.type("rule: " + WORDS)
        self.reader.list_messages = lambda query, max_results: ([("m0000001", "t0000001")], 450)
        self.card().button("on").click()
        settle()
        self.assertEqual([kind for kind, _m, _p in self.engine.runs], [KIND_SETUP])     # no Claude run
        self.assertEqual(self.stored().status, STATUS_DRAFT)
        self.assertIn("about 450 emails", self.card().note_label.text())
        self.assertEqual(self.s._turn_on_after, "")

    def test_a_dry_run_that_fails_leaves_the_rule_off(self) -> None:
        from briefing_reader.ask.stream import failure
        from briefing_reader.standing.engine import StandingResult

        self.engine.answers.append(RULE_ANSWER)
        self.type("rule: " + WORDS)
        self.engine.answers.append(StandingResult(failure=failure("timeout", "slow"), started=True))
        original = self.engine.run

        def run(prompt: str, **kwargs: Any) -> Any:
            answer = self.engine.answers[0]
            if isinstance(answer, StandingResult):
                self.engine.answers.pop(0)
                self.engine.runs.append((kwargs["kind"], kwargs["model"], prompt))
                return answer
            return original(prompt, **kwargs)

        self.engine.run = run
        self.card().button("on").click()
        settle()
        self.assertIn(self.stored().status, (STATUS_DRAFT, STATUS_TRIED))
        self.assertNotEqual(self.stored().status, STATUS_LIVE)
        self.assertIn("too long", self.card().note_label.text())

    def test_a_replying_rule_goes_on_and_each_reply_still_waits_for_its_click(self) -> None:
        save_jobs(self.app.config, rules=[rule_data(status="draft", dry_run=None,
                                                    action={"kind": "reply"})])
        self.s.reload()
        self.engine.answers.append(RuleAnswer({1: Result(True, {"amount": "$40.00"}),
                                               2: Result(True, {"amount": "$40.00"})}))
        self.s.turn_on(RULE_ID)
        settle()
        rule = self.stored()
        self.assertEqual(rule.status, STATUS_LIVE)
        self.assertEqual(rule.action.kind, "reply")                    # it only lines a draft up, never sends
        self.assertIn("lined up a reply for", standing_setup.dry_words(rule))
        self.assertEqual(Definitions(files_of(self.app.config)).load()[1][0].tidy.kind, "")   # no tidy-up either


class NoConsentTests(_Base):
    consented = False

    def test_the_consent_is_still_asked_first_and_turn_on_waits_for_it(self) -> None:
        save_jobs(self.app.config, rules=[rule_data(status="draft", dry_run=None)])
        self.c._google_accounts = {"work": Account("sub-work-1")}
        self.s.reader_for = lambda alias: mails()
        self.s.reload()
        self.s.turn_on(RULE_ID)
        self.assertEqual(self.engine.runs, [])                         # nothing ran: the consent comes first
        self.assertEqual(Definitions(files_of(self.app.config)).load()[1][0].status, STATUS_DRAFT)


class DryWordsTests(unittest.TestCase):

    def rule(self, **changes: Any) -> Any:
        return rule_from(rule_data(dry_run={"at": "2026-10-03T10:00:00-07:00", "matched": 12, "window_days": 30,
                                            "judged": 50, "yes": 4}, **changes))

    def test_the_words_follow_what_the_rule_does(self) -> None:
        self.assertEqual(standing_setup.dry_words(self.rule(tidy={"kind": "star"})),
                         "Would have starred 4 of the last 50")
        self.assertEqual(standing_setup.dry_words(self.rule(tidy={"kind": "archive"})),
                         "Would have archived 4 of the last 50")
        self.assertEqual(standing_setup.dry_words(self.rule(action={"kind": "tell"})),
                         "Would have reported 4 of the last 50")
        self.assertEqual(standing_setup.dry_words(rule_from(rule_data(
            dry_run={"at": "2026-10-03T10:00:00-07:00", "matched": 0, "window_days": 30, "judged": 0, "yes": 0}))),
            "No mail matched in the last 30 days")
        self.assertEqual(standing_setup.dry_words(rule_from(rule_data(status="draft", dry_run=None))), "")

    def test_a_card_says_an_archive_of_a_whole_domain_makes_cards_only(self) -> None:
        from briefing_reader.standing import dryrun

        rule = self.rule(tidy={"kind": "archive"}, query="from:gmail.com subject:invoice")
        outcome = standing_setup.DryOutcome(rule, dryrun.DryResult(12, narrow=True))
        self.assertTrue(any("not one sender" in line for line in standing_setup.dry_lines(rule, outcome)))
        one = self.rule(tidy={"kind": "archive"}, query="from:billing@example.org subject:invoice")
        self.assertFalse(any("never archive" in line for line in standing_setup.dry_lines(one, outcome)))
        star = self.rule(tidy={"kind": "star"}, query="from:gmail.com subject:invoice")
        self.assertFalse(any("never archive" in line for line in standing_setup.dry_lines(star, outcome)))


class TurnOnWordsTests(unittest.TestCase):

    def test_a_rule_with_no_dry_run_is_no_problem_for_turn_on(self) -> None:
        rule = rule_from(rule_data(status="draft", dry_run=None))
        self.assertEqual(standing_setup.turn_on_problem(rule, None, {"work": Account("sub")}, True), "")
        self.assertIn("First say yes", standing_setup.turn_on_problem(rule, None, {"work": Account("sub")}, False))
        self.assertIn("Sign the work account in first", standing_setup.turn_on_problem(rule, None, {}, True))
        self.assertEqual(standing_ui.TURN_ON_READY, "Turn on is ready.")


if __name__ == "__main__":
    unittest.main()
