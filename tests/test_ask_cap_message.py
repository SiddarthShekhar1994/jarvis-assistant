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
from tests.ask_fakes import NOW, plan_stream
from tests.test_ask_planner import EMAIL_LINE, PlannerTestCase

PROMISE = "Certainly, I'll look through your emails from the last two weeks."
LIMIT_WORDS = "I have only one of this hour's 20 Ask runs left and a mail search needs two; mail search is back at "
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
        self.assertEqual(self.entries()[-1]["outcome"], "ok")


if __name__ == "__main__":
    unittest.main()
