"""The honest message when Ask's hourly cap switches mail search off (live test 2026-12-20): the answer says plainly that
the limit is reached and when it frees up, the model is told the reason (not "only the latest-email search may look in
every account") and promised nothing, and the run is recorded as limited, not ok. Invented people only; no real model."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from briefing_reader import traces
from briefing_reader.ask import usage as ask_usage
from briefing_reader.ask.usage import CapCheck, limit_read_text, limit_words
from briefing_reader.actions import parse_action_line
from briefing_reader.ask.context import AccountInfo, BriefingContext
from briefing_reader.ask.followup_block import FollowupRow, FollowupsContext
from briefing_reader.ask.planner import unreadable_note
from tests.ask_fakes import NOW, plan_stream
from tests.test_ask_planner import BRIEFING_REPLY, EMAIL_LINE, PlannerTestCase

PROMISE = "Certainly, I'll look through your emails from the last two weeks."
LIMIT_WORDS = "I have only one of this hour's 20 Ask runs left and a mail search needs two; mail search is back at "
CONFIG_READ_OFF = """
[ask]
enabled = true
read_mail = false

[accounts.work]
features = ["calendar", "gmail_send", "gmail_read"]
"""
SEARCH = {"say": "Let me find Ana's budget email.", "lines": [],
          "gmail_search": {"account": "work", "query": "from:ana@example.edu subject:budget", "why": "the budget"}}


class LimitWordsTests(unittest.TestCase):
    def caps(self, **changes: object) -> CapCheck:
        base = dict(allowed=False, left_hour=0, left_day=30, message="Ask limit reached", retry_at=NOW + timedelta(minutes=45),
                    limit="hour")
        return CapCheck(**(base | changes))   # type: ignore[arg-type]

    def test_the_words(self) -> None:
        self.assertEqual(limit_words(self.caps(), 20, 60, NOW), "I've used this hour's 20 Ask runs; mail search is back at 10:15 AM.")
        self.assertEqual(limit_words(self.caps(left_hour=1), 20, 60, NOW),
                         LIMIT_WORDS + "10:15 AM.")
        self.assertEqual(limit_words(self.caps(limit="day", left_hour=5, left_day=0, retry_at=NOW + timedelta(hours=22)),
                                     20, 60, NOW),
                         "I've used today's 60 Ask runs; mail search is back at Thu 7:30 AM.")
        self.assertEqual(limit_words(self.caps(limit=""), 20, 60, NOW), "")        # not the Ask count: no words of ours
        self.assertEqual(limit_words(CapCheck(True, 5, 5), 20, 60, NOW), "")
        self.assertEqual(limit_read_text(self.caps(), NOW), "no (Ask limit used up; mail search back at 10:15 AM)")
        self.assertLessEqual(len(limit_read_text(self.caps(retry_at=NOW + timedelta(hours=22)), NOW)), 80)   # <accounts> cap
        self.assertEqual(limit_read_text(self.caps(limit=""), NOW), "")

    def test_the_real_check_names_its_count(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            log = ask_usage.UsageLog(Path(folder) / "ask_usage.json", max_per_hour=3, max_per_day=60, clock=lambda: NOW)
            for number in range(2):
                log.finish(log.start(NOW - timedelta(minutes=50 - number)), outcome="ok")
            caps = log.check(runs=2)
            self.assertEqual((caps.allowed, caps.limit, caps.left_hour), (False, "hour", 1))
            self.assertEqual(caps.retry_at, NOW + timedelta(minutes=10))     # when the oldest run leaves the hour
            self.assertEqual(log.check(runs=1).limit, "")
            log.finish(log.start(NOW - timedelta(minutes=40)), outcome="ok")
            self.assertEqual(log.check().limit, "hour")


class CapMessageTests(PlannerTestCase):
    def use_runs(self, count: int) -> None:
        for _ in range(count):
            self.usage.finish(self.usage.start(NOW - timedelta(minutes=5)), outcome="ok")

    def entries(self) -> list[dict]:
        return json.loads(self.usage.path.read_text(encoding="utf-8"))["runs"]

    def trace_rows(self) -> list[dict]:
        rows: list[dict] = []
        for path in sorted(traces.folder().glob("traces-*.jsonl")):
            rows += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        return rows

    def setUp(self) -> None:
        super().setUp()
        traces.configure(self.root / "data")
        self.addCleanup(traces.configure, None)

    def test_a_mail_request_at_the_cap_says_the_limit_and_when_not_a_promise(self) -> None:
        ask = self.make(plan_stream({"say": PROMISE, "question": "", "lines": []}))
        self.use_runs(19)
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            outcome = ask.plan("go through my emails from the last 2 weeks and find internships")
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.limited, "hour")
        self.assertRegex(outcome.say, r"^I have only one of this hour's 20 Ask runs left and a mail search needs two; "
                                      r"mail search is back at \d{1,2}:\d\d [AP]M\.$")
        self.assertNotIn("Certainly", outcome.say)
        self.assertNotIn("look through", outcome.say)
        self.assertEqual(outcome.runs, 1)
        # The model was told the true reason and given no search to promise
        self.assertNotIn("gmail_search", self.schema()["properties"])
        self.assertRegex(self.stdin(), r"read_mail=no \(Ask limit used up; mail search back at \d{1,2}:\d\d [AP]M\)")
        self.assertNotIn("only the latest-email search", self.stdin() + outcome.message)
        # Recorded as limited, not ok: the usage count (it still counts as a run) and the trace
        self.assertEqual(self.entries()[-1]["outcome"], "limited")
        self.assertEqual([entry["outcome"] for entry in self.entries()].count("ok"), 19)
        self.assertEqual(self.usage.counts(NOW), (20, 20))
        row, = [row for row in self.trace_rows() if row["result"] == "limited"]
        self.assertEqual((row["kind"], row["what"]), ("ask", "cap:hour"))
        text = "\n".join(logs.output)
        self.assertIn("limited by the Ask hour count", text)
        for secret in ("internships", "Certainly", "emails from the last"):
            self.assertNotIn(secret, text)                                  # ids, kinds, counts only

    def test_a_promise_alone_is_enough_even_without_mail_words(self) -> None:
        ask = self.make(plan_stream({"say": "Let me go through the Ana thread for you.", "lines": []}))
        self.use_runs(19)
        outcome = ask.plan("did Ana ever get that budget thing to me")
        self.assertEqual(outcome.limited, "hour")
        self.assertTrue(outcome.say.startswith("I have only one of this hour's"))

    def test_a_request_that_needs_no_mail_is_untouched_and_recorded_ok(self) -> None:
        ask = self.make(plan_stream({"say": "Your Project sync is tomorrow at two.", "lines": []}))
        self.use_runs(19)
        outcome = ask.plan("when is my Project sync")
        self.assertEqual((outcome.limited, outcome.say), ("", "Your Project sync is tomorrow at two."))
        self.assertEqual(self.entries()[-1]["outcome"], "ok")
        self.assertEqual([row for row in self.trace_rows() if row["result"] == "limited"], [])

    def test_a_draft_with_cards_is_untouched(self) -> None:
        ask = self.make(plan_stream({"say": "I've lined up a note to Ana.", "lines": [EMAIL_LINE]}))
        self.use_runs(19)
        outcome = ask.plan("email Ana that the sync moved")
        self.assertEqual((outcome.limited, outcome.say, len(outcome.cards)), ("", "I've lined up a note to Ana.", 1))
        self.assertEqual(self.entries()[-1]["outcome"], "ok")

    def test_with_runs_to_spare_nothing_changes(self) -> None:
        ask = self.make(plan_stream(SEARCH), plan_stream({"say": "Found it.", "lines": []}))
        self.reader.found = ["thr0000777"]
        outcome = ask.plan("find Ana's budget email")
        self.assertEqual((outcome.limited, outcome.say, outcome.runs), ("", "Found it.", 2))
        self.assertEqual({entry["outcome"] for entry in self.entries()}, {"ok"})
        self.assertIn("gmail_search", self.schema()["properties"])

    def test_the_second_run_the_cap_refuses_says_so_and_is_recorded_limited(self) -> None:
        ask = self.make(plan_stream({**SEARCH, "say": PROMISE}))
        self.reader.found = ["thr0000777"]
        real = self.usage.check
        when = NOW + timedelta(minutes=45)

        def check(*args: object, **kwargs: object) -> CapCheck:
            if self.runner.started and not args and not kwargs:   # after run 1: another process used the last run
                return CapCheck(False, 0, 40, "Ask limit reached; try again after 10:15 AM (20 planner runs an hour: "
                                              "[ask] max_per_hour)", when, limit="hour")
            return real(*args, **kwargs)     # type: ignore[arg-type]

        with mock.patch.object(self.usage, "check", side_effect=check):
            outcome = ask.plan("find Ana's budget email")
        self.assertEqual((outcome.ok, outcome.runs, outcome.limited), (True, 1, "hour"))
        self.assertEqual(outcome.say, "I found the emails, but I can't go through them now. "
                                      "I've used this hour's 20 Ask runs; mail search is back at 10:15 AM.")
        self.assertNotIn("Certainly", outcome.say)
        self.assertIn("Ask limit reached; try again after 10:15 AM", outcome.message)
        self.assertEqual(len(self.runner.started), 1)                      # no second run
        self.assertEqual(self.entries()[-1]["outcome"], "limited")
        self.assertEqual([row["what"] for row in self.trace_rows() if row["result"] == "limited"], ["cap:hour"])

    def test_a_refused_search_for_another_reason_keeps_its_own_note(self) -> None:
        """The "only the latest-email search may look in every account" note is for that refusal alone."""
        run = plan_stream({"say": "Let me look.", "lines": [],
                           "gmail_search": {"account": "all", "query": "budget", "why": "x"}})
        outcome = self.make(run).plan("find the budget email")
        self.assertIn("only the latest-email search may look in every account", outcome.message)
        self.assertEqual(outcome.limited, "")
        self.assertTrue(outcome.say.startswith("I didn't search your mail: "), outcome.say)   # never "Let me look."
        self.assertEqual(self.entries()[-1]["outcome"], "refused")


class ReviewFixTests(PlannerTestCase):
    """The cold review of 98d6c88 (2026-12-20): items 1, 2 and 10."""

    use_runs = CapMessageTests.use_runs
    entries = CapMessageTests.entries
    trace_rows = CapMessageTests.trace_rows

    def setUp(self) -> None:
        super().setUp()
        traces.configure(self.root / "data")
        self.addCleanup(traces.configure, None)

    def refuse_after_run_one(self, caps: CapCheck):  # type: ignore[no-untyped-def]
        real = self.usage.check

        def check(*args: object, **kwargs: object) -> CapCheck:
            if self.runner.started and not args and not kwargs:   # after run 1
                return caps
            return real(*args, **kwargs)     # type: ignore[arg-type]

        return mock.patch.object(self.usage, "check", side_effect=check)

    # ---- 1: a correct plain answer is not replaced --------------------------------------------------------------------

    def test_who_havent_i_replied_to_answered_from_the_list_at_the_cap_is_not_replaced(self) -> None:
        context = FollowupsContext((FollowupRow("owed", "Ana Lima", "ana@example.edu", "Budget", 3, "work"),), 14)
        answer = "You haven't replied to Ana Lima about the budget; it has been three days."
        ask = self.make(plan_stream({"say": answer, "lines": []}))
        self.use_runs(19)
        outcome = ask.plan("who haven't I replied to?", followups=context)
        self.assertEqual((outcome.limited, outcome.say), ("", answer))
        self.assertEqual(self.entries()[-1]["outcome"], "ok")
        self.assertEqual([row for row in self.trace_rows() if row["result"] == "limited"], [])

    def test_let_me_know_is_not_a_promise_of_mail_work(self) -> None:
        answer = "Let me know if you want me to move it; it's Friday at 2"
        ask = self.make(plan_stream({"say": answer, "lines": []}))
        self.use_runs(19)
        outcome = ask.plan("reply to Ana that the sync is Friday at 2")
        self.assertEqual((outcome.limited, outcome.say), ("", answer))
        self.assertEqual(self.entries()[-1]["outcome"], "ok")

    def test_a_verb_that_only_starts_with_a_work_verb_is_not_one(self) -> None:
        answer = "I'll be ready when you are; the email from Ana is seen as handled."   # "ready" / "seen" are not read / see
        ask = self.make(plan_stream({"say": answer, "lines": []}))
        self.use_runs(19)
        outcome = ask.plan("is the email from Ana handled")
        self.assertEqual((outcome.limited, outcome.say), ("", answer))

    def test_a_promise_with_content_of_its_own_stays(self) -> None:
        answer = "Your sync is at 2 on Friday. I'll look through your emails for the budget one."
        ask = self.make(plan_stream({"say": answer, "lines": []}))
        self.use_runs(19)
        outcome = ask.plan("when is my sync, and is there an email about it")
        self.assertEqual((outcome.limited, outcome.say), ("", answer))

    # ---- 2: run 1's cards survive a refused second run; only the Ask count is "limited" -------------------------------

    def refused_second_run(self, caps: CapCheck):  # type: ignore[no-untyped-def]
        self.reader.threads["18c0ffee00000001"] = {**self.reader.threads["thr0000777"], "id": "18c0ffee00000001"}
        self.reader.found = ["thr0000777"]
        briefing = BriefingContext(pending=(parse_action_line(BRIEFING_REPLY),))
        run_one = {**SEARCH, "say": PROMISE, "lines": [BRIEFING_REPLY]}
        ask = self.make(plan_stream(run_one))
        with self.refuse_after_run_one(caps):
            return ask.plan("reply to Ana's briefing item and also find the budget email", briefing=briefing)

    def test_run_ones_briefing_reply_card_survives_a_refused_second_run(self) -> None:
        when = NOW + timedelta(minutes=45)
        outcome = self.refused_second_run(CapCheck(False, 0, 40, "Ask limit reached", when, limit="hour"))
        self.assertEqual((outcome.runs, outcome.limited), (1, "hour"))
        self.assertEqual([(card.kind, card.error) for card in outcome.cards], [("reply", "")])
        self.assertTrue(outcome.say.startswith("I found the emails, but I can't go through them now."))
        self.assertEqual(self.entries()[-1]["outcome"], "limited")

    def test_a_usage_credits_hold_is_not_recorded_as_limited(self) -> None:
        when = NOW + timedelta(hours=2)
        outcome = self.refused_second_run(CapCheck(False, 0, 40, "Ask is paused until 12:15 PM", when, held=True))
        self.assertEqual((outcome.runs, outcome.limited), (1, ""))
        self.assertIn("Ask is paused until 12:15 PM", outcome.say)
        self.assertEqual([(card.kind, card.error) for card in outcome.cards], [("reply", "")])
        self.assertEqual(self.entries()[-1]["outcome"], "ok")
        self.assertEqual([row for row in self.trace_rows() if row["result"] == "limited"], [])

    def test_a_research_or_bundle_refusal_is_not_recorded_as_limited_either(self) -> None:
        for kind in ("research_limit", "bundle_limit"):
            with self.subTest(kind=kind):
                outcome = self.refused_second_run(CapCheck(False, 0, 40, "Another limit", NOW, **{kind: True}))
                self.assertEqual(outcome.limited, "")
                self.assertEqual(self.entries()[-1]["outcome"], "ok")

    # ---- 3: the planner honours read_mail, global and per account -----------------------------------------------------

    def followups(self) -> FollowupsContext:
        return FollowupsContext((FollowupRow("owed", "Ana Lima", "ana@example.edu", "Zq7 Budget", 3, "work"),
                                 FollowupRow("waiting", "Ben Fu", "ben@example.org", "Zq7 Room", 5, "personal")), 14)

    def test_read_mail_off_globally_gives_no_followups_block(self) -> None:
        self.write_config(CONFIG_READ_OFF)
        ask = self.make(plan_stream({"say": "Nothing to say.", "lines": []}))
        ask.plan("did Ana answer my budget question", followups=self.followups())
        self.assertNotIn("<followups>", self.stdin())
        self.assertNotIn("Zq7", self.stdin())

    def test_an_account_whose_mail_is_off_gives_no_rows(self) -> None:
        ask = self.make(plan_stream({"say": "Ana.", "lines": []}))
        ask.plan("did Ana answer my budget question", followups=self.followups())   # personal: needs a sign-in
        stdin = self.stdin()
        self.assertIn("Zq7 Budget", stdin)
        self.assertNotIn("Zq7 Room", stdin)
        self.assertNotIn("ben@example.org", stdin)

    # ---- 10 -----------------------------------------------------------------------------------------------------------

    def test_an_ask_that_starts_no_run_never_relabels_the_last_ones(self) -> None:
        ask = self.make(plan_stream({"say": "Fine.", "lines": []}))
        ask.plan("when is my Project sync")
        self.assertTrue(getattr(ask._reads, "run", ""))
        ask.plan("")                                        # an empty request: no run
        self.assertEqual(getattr(ask._reads, "run", None), "")

    def test_the_limit_read_text_is_said_in_words_by_the_note(self) -> None:
        said = limit_read_text(CapCheck(False, 0, 30, "x", NOW + timedelta(minutes=45), limit="hour"), NOW)
        note = unreadable_note("work", AccountInfo("work", "you@example.edu", "yes", True, said))
        self.assertEqual(note, "Jarvis didn't search your mail: the Ask limit is used up; mail search back at 10:15 AM")
        self.assertNotIn("couldn't read your work mail right now", note)


if __name__ == "__main__":
    unittest.main()
