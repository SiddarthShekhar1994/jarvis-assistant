"""How far an Ask can read the owner's mail (the mail-reach fix, 2026-12-20): the command's time words become Gmail
dates computed in code, run 1 may ask for up to 3 searches whose threads are merged and read (up to 25), more than 3
threads go to run 2 as a compact digest within a 40 KB budget, run 2 is told how many of the matching threads it has,
and every defence stays: a word only an email had is refused, run 2 never searches, agent tasks still read 3.

Every name is invented (example.com / example.edu); no network, no model.
"""

from __future__ import annotations

import re
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from typing import Any

from briefing_reader.agent import owner
from briefing_reader.ask import mail
from briefing_reader.ask.context import MAX_DIGEST_BLOCK_CHARS, MAX_STDIN_CHARS, AskContext, build_prompt, fit_mail
from briefing_reader.ask.mail import (
    MAX_READ_THREADS,
    QueryRefused,
    SearchGrounding,
    TimeRange,
    check_query,
    digest_threads,
    select_threads,
    thread_from_api,
    time_range,
    with_time_range,
)
from briefing_reader.ask.stream import _plan_from
from tests.ask_fakes import NOW, gmail_message, gmail_thread, plan_stream
from tests.owner_fakes import OwnerBench
from tests.test_ask_planner import PlannerTestCase

T1 = ("go through my emails from the last 2 weeks and give me the email addresses of everyone who emailed me about "
      "internships or jobs")
T5 = "find every deadline mentioned in my emails from this past week and put each one on my calendar"


def ago(days: int) -> str:
    return f"after:{(NOW - timedelta(days=days)).date():%Y/%m/%d}"


def grounding_of(command: str, **extra: Any) -> SearchGrounding:
    return SearchGrounding(words=frozenset(mail.search_words(command)), **extra)


def mail_thread(number: int, *, body: str = "", cc: str = "", sender: str | None = None, hours: int | None = None) -> dict:
    """An invented one-message thread ``thr0001NN``, newest first by number (a smaller number is newer)."""
    thread_id = f"thr{10000 + number}"
    at = int((NOW - timedelta(hours=number if hours is None else hours)).timestamp() * 1000)
    return gmail_thread(thread_id, [gmail_message(
        "msg" + thread_id[3:], sender=sender or f"Person {number} <person{number}@example.com>", to="you@example.edu",
        cc=cc, subject=f"Opening {number}", body=body or f"Body {number}. We would like to talk about your application.",
        msgid=f"<m{number}@mail.example.com>", at_ms=at)])


class TimeWordTests(unittest.TestCase):
    now = NOW   # Wednesday 2026-10-07 09:30

    def span(self, command: str) -> TimeRange | None:
        return time_range(command, self.now)

    def test_the_time_words_become_dates(self) -> None:
        today = self.now.date()
        cases = {
            "emails from today": TimeRange(today),
            "what came in yesterday": TimeRange(today - timedelta(days=1), today),
            "my emails from this week": TimeRange(date(2026, 10, 5)),
            "emails this month": TimeRange(date(2026, 10, 1)),
            T1: TimeRange(today - timedelta(days=14)),
            T5: TimeRange(today - timedelta(days=7)),
            "the past 3 days": TimeRange(today - timedelta(days=3)),
            "in the last week": TimeRange(today - timedelta(days=7)),
            "the last two months": TimeRange(date(2026, 8, 7)),
            "the past couple of weeks": TimeRange(today - timedelta(days=14)),
            "since Monday": TimeRange(date(2026, 10, 5)),
            "since Wednesday": TimeRange(date(2026, 9, 30)),   # the latest one before today
            "since Sept 20th": TimeRange(date(2026, 9, 20)),
            "since 3 October": TimeRange(date(2026, 10, 3)),
            "since December 5": TimeRange(date(2025, 12, 5)),   # not yet this year: last year's
            "the last 12 hours": TimeRange(date(2026, 10, 6)),   # 21:30 yesterday
        }
        for command, expected in cases.items():
            with self.subTest(command=command):
                self.assertEqual(self.span(command), expected)

    def test_no_time_words_no_range(self) -> None:
        for command in ("find Ana's budget email", "the last email from Ana", "reply to the newest 5 emails",
                        "what is the last thing she said"):
            with self.subTest(command=command):
                self.assertIsNone(self.span(command))

    def test_the_dates_are_added_and_the_planners_own_are_replaced(self) -> None:
        span = TimeRange(date(2026, 9, 23))
        self.assertEqual(span.operators(), "after:2026/09/23")
        self.assertEqual(with_time_range("subject:budget", span), "subject:budget after:2026/09/23")
        self.assertEqual(with_time_range("budget newer_than:3d after:2020/01/01 before:2021/01/01", span),
                         "budget after:2026/09/23")
        self.assertEqual(with_time_range("internship OR job", span), "(internship OR job) after:2026/09/23")
        self.assertEqual(with_time_range('"after:foo bar" budget', span), '"after:foo bar" budget after:2026/09/23')
        both = TimeRange(date(2026, 10, 6), date(2026, 10, 7))
        self.assertEqual(with_time_range("budget", both), "budget after:2026/10/06 before:2026/10/07")
        self.assertEqual(with_time_range("budget", None), "budget")
        self.assertEqual(with_time_range("newer_than:3d", span), "newer_than:3d")   # nothing of the owner's left

    def test_a_computed_date_passes_the_check(self) -> None:
        grounding = grounding_of("budget emails this week", time=TimeRange(date(2026, 10, 5)))
        self.assertEqual(check_query(with_time_range("budget", grounding.time), grounding), "budget after:2026/10/05")


class SynonymTests(unittest.TestCase):
    def grounding(self, command: str) -> SearchGrounding:
        return grounding_of(command, synonyms=True)

    def test_a_typed_word_of_a_group_lets_its_words_through(self) -> None:
        grounding = self.grounding(T1)
        query = "(internship OR job OR application OR interview OR recruiter OR offer OR position OR role)"
        self.assertEqual(check_query(query, grounding), query)
        self.assertEqual(check_query("applications", grounding), "applications")
        deadline = self.grounding(T5)
        self.assertEqual(check_query("deadline OR due OR apply OR submit OR closes", deadline),
                         "deadline OR due OR apply OR submit OR closes")

    def test_without_the_trigger_or_the_switch_they_are_words_the_owner_did_not_type(self) -> None:
        for grounding in (self.grounding("find the budget email"), grounding_of(T1)):   # no trigger; no switch
            with self.subTest(synonyms=grounding.synonyms), self.assertRaisesRegex(QueryRefused, "words you didn't type"):
                check_query("interview", grounding)
        with self.assertRaisesRegex(QueryRefused, "words you didn't type"):   # one group does not open the other
            check_query("deadline", self.grounding("emails about my internship"))

    def test_only_the_fixed_words_and_never_a_sender(self) -> None:
        grounding = self.grounding(T1)
        for query in ("kubernetes", "internship OR salary", "hiring"):
            with self.subTest(query=query), self.assertRaisesRegex(QueryRefused, "words you didn't type"):
                check_query(query, grounding)
        with self.assertRaisesRegex(QueryRefused, "someone you didn't mention"):
            check_query("from:recruiter", grounding)

    def test_a_word_only_an_email_has_is_still_refused(self) -> None:
        grounding = self.grounding(T1)   # the email says "Kubernetes"; nobody typed it
        with self.assertRaisesRegex(QueryRefused, "words you didn't type"):
            check_query("kubernetes", grounding)
        with self.assertRaisesRegex(QueryRefused, "words you didn't type"):
            check_query('"kubernetes platform" job', grounding)


class DigestTests(unittest.TestCase):
    def threads(self, count: int, **kwargs: Any) -> list:
        return [thread_from_api(mail_thread(number, **kwargs), "work") for number in range(count)]

    def test_up_to_three_threads_keep_the_full_text_form(self) -> None:
        threads = self.threads(3, body="word " * 400)
        chosen = select_threads(threads)
        self.assertEqual([len(thread.messages[-1].text) for thread in chosen], [1999] * 3)   # whole, trailing space gone

    def test_more_than_three_are_a_digest_newest_first(self) -> None:
        threads = list(reversed(self.threads(6, body="word " * 400)))   # oldest first in, newest first out
        chosen = select_threads(threads)
        self.assertEqual([thread.thread_id for thread in chosen], [f"thr{10000 + n}" for n in range(6)])
        for thread in chosen:
            self.assertEqual(len(thread.messages), 1)
            text = thread.messages[0].text
            self.assertLessEqual(len(text), mail.DIGEST_CHARS)
            self.assertTrue(text.endswith(mail.CUT_MARK) and thread.messages[0].cut)

    def test_the_headers_stay_and_a_short_message_is_not_cut(self) -> None:
        data = gmail_thread("thr0000001", [
            gmail_message("msg0000001", sender="Ana <ana@example.edu>", to="you@example.edu", subject="Old",
                          body="first", msgid="<a@x.example.edu>", at_ms=1791200000000),
            gmail_message("msg0000002", sender="Ben <ben@example.com>", to="you@example.edu", cc="Cy <cy@example.com>",
                          subject="Newer", body="short", msgid="<b@x.example.edu>", at_ms=1791300000000)])
        thread = thread_from_api(data, "work")
        digest, = digest_threads([thread])
        message, = digest.messages
        self.assertEqual((message.text, message.cut, digest.left_out), ("short", False, 1))
        self.assertEqual((message.sender.email, message.cc[0].email), ("ben@example.com", "cy@example.com"))

    def test_the_budget_drops_the_oldest_threads_first(self) -> None:
        cc = ", ".join(f"Guest {n} Longname Longname Longname <guest{n}@example-long-domain.example.com>"
                       for n in range(10))                                   # a fat header on each thread
        digest = select_threads(self.threads(MAX_READ_THREADS, body="word " * 400, cc=cc))
        kept = fit_mail(tuple(digest), cap=MAX_DIGEST_BLOCK_CHARS)
        block = "\n".join(mail_block_lines(kept))
        self.assertLessEqual(len(block), MAX_DIGEST_BLOCK_CHARS)
        self.assertLess(len(kept), MAX_READ_THREADS)               # the headers alone do not fit all 25
        self.assertEqual([thread.thread_id for thread in kept],
                         [thread.thread_id for thread in digest[:len(kept)]])   # the newest ones stay

    def test_twenty_five_digests_fit_the_stdin(self) -> None:
        digest = select_threads(self.threads(MAX_READ_THREADS, body="word " * 400))
        ctx = AskContext(now=NOW, time_zone="America/Los_Angeles", command="x", mail=tuple(digest), mail_digest=True,
                         mail_note="Jarvis read 25 of 41 matching threads (newest first).")
        text, _index = build_prompt(ctx)
        self.assertLessEqual(len(text), MAX_STDIN_CHARS)
        block = text.split("<mail>\n")[1].split("\n</mail>")[0]
        self.assertLessEqual(len(block), MAX_DIGEST_BLOCK_CHARS)
        self.assertEqual(block.count("\nthread | acct="), MAX_READ_THREADS)
        self.assertIn("Jarvis read 25 of 41 matching threads (newest first).", block)
        # ... and a context that is not a digest keeps the old cap.
        plain, _ = build_prompt(replace(ctx, mail_digest=False))
        self.assertLessEqual(len(plain.split("<mail>\n")[1].split("\n</mail>")[0]), 24_000)


def mail_block_lines(threads: Any) -> list[str]:
    from briefing_reader.ask.context import _mail_block

    return [_mail_block(threads, redact=False)]


class PlanParseTests(unittest.TestCase):
    ONE = {"account": "work", "query": "internship", "why": "x"}

    def plan(self, **fields: Any) -> Any:
        return _plan_from({"say": "ok", "lines": [], **fields}, allow_search=True)

    def test_the_old_single_form_and_the_list(self) -> None:
        plan = self.plan(gmail_search=self.ONE)
        self.assertEqual((plan.search, len(plan.searches)), (plan.searches[0], 1))
        many = self.plan(gmail_searches=[self.ONE, dict(self.ONE, query="job"), dict(self.ONE, query="recruiter")])
        self.assertEqual([item.query for item in many.searches], ["internship", "job", "recruiter"])
        self.assertEqual(many.search, many.searches[0])

    def test_repeats_collapse_and_more_than_three_is_garbled(self) -> None:
        plan = self.plan(gmail_search=self.ONE, gmail_searches=[self.ONE, dict(self.ONE, query="job")])
        self.assertEqual([item.query for item in plan.searches], ["internship", "job"])
        four = [dict(self.ONE, query=word) for word in ("a1", "b2", "c3", "d4")]
        self.assertIsNone(self.plan(gmail_searches=four))
        self.assertIsNone(self.plan(gmail_searches=[{"account": "work"}]))
        self.assertIsNone(self.plan(gmail_searches="internship"))

    def test_not_allowed_means_ignored(self) -> None:
        plan = _plan_from({"say": "ok", "lines": [], "gmail_searches": [self.ONE]}, allow_search=False)
        self.assertEqual((plan.search, plan.searches), (None, ()))


class AskReachTests(PlannerTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.reader.threads.clear()

    def stock(self, numbers: range, **kwargs: Any) -> list[str]:
        for number in numbers:
            self.reader.threads[f"thr{10000 + number}"] = mail_thread(number, **kwargs)
        return [f"thr{10000 + number}" for number in numbers]

    def first(self, *queries: str, listed: bool = True) -> dict[str, Any]:
        searches = [{"account": "work", "query": query, "why": "the owner's words"} for query in queries]
        if listed:
            return {"say": "Let me go through your mail.", "lines": [], "gmail_searches": searches}
        return {"say": "Let me go through your mail.", "lines": [], "gmail_search": searches[0]}

    SECOND = {"say": "Here is what I found.", "lines": []}

    def test_t1_carries_the_two_weeks_and_the_fixed_related_words(self) -> None:
        self.stock(range(3))
        self.reader.found = list(self.reader.threads)
        planner_query = "(internship OR internships OR job OR jobs OR application OR interview OR recruiter) newer_than:3d"
        ask = self.make(plan_stream(self.first(planner_query)), plan_stream(self.SECOND))
        outcome = ask.plan(T1)
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual(outcome.runs, 2)
        query, = self.reader.searches
        self.assertTrue(query.endswith(ago(14)), query)
        self.assertNotIn("newer_than", query)   # the planner's own date is the command's now
        self.assertTrue(query.startswith("("), query)

    def test_t5_carries_the_past_week(self) -> None:
        self.stock(range(2))
        self.reader.found = list(self.reader.threads)
        ask = self.make(plan_stream(self.first("deadline OR due")), plan_stream(self.SECOND))
        outcome = ask.plan(T5)
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual(self.reader.searches, [f"(deadline OR due) {ago(7)}"])

    def test_a_command_without_time_words_gets_no_dates(self) -> None:
        self.stock(range(1))
        self.reader.found = list(self.reader.threads)
        ask = self.make(plan_stream(self.first("budget")), plan_stream(self.SECOND))
        self.assertTrue(ask.plan("find the budget emails").ok)
        self.assertEqual(self.reader.searches, ["budget"])

    def test_three_searches_merge_dedupe_and_stop_at_25(self) -> None:
        a = self.stock(range(0, 15))
        b = self.stock(range(10, 25))      # 10-14 are also in a
        c = self.stock(range(20, 40))      # 20-24 are also in b; 40 distinct threads in all
        self.reader.found_for = {"internship": a, "job": b, "recruiter": c}
        ask = self.make(plan_stream(self.first("internship", "job", "recruiter")), plan_stream(self.SECOND))
        outcome = ask.plan("who wrote to me about an internship, a job or a recruiter in my emails")
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual(len(self.reader.searches), 3)
        self.assertEqual(len(self.reader.reads), MAX_READ_THREADS)             # stops at 25
        self.assertEqual(len(set(self.reader.reads)), MAX_READ_THREADS)        # none twice
        self.assertEqual(outcome.mail.threads, MAX_READ_THREADS)
        second = self.stdin(1)
        self.assertIn("Jarvis read 25 of 40 matching threads (newest first)", second)
        self.assertEqual(second.count("\nthread | acct=work"), MAX_READ_THREADS)
        # They take turns: the first three reads are one from each search.
        self.assertEqual(self.reader.reads[:3], [a[0], b[0], c[0]])
        self.assertEqual(outcome.search.count("; "), 2)

    def test_a_digest_stays_under_the_budget_and_run_2_is_told_how_many_it_has(self) -> None:
        cc = ", ".join(f"Guest {n} Longname Longname Longname <guest{n}@example-long-domain.example.com>" for n in range(10))
        ids = self.stock(range(30), body="word " * 600, cc=cc)
        self.reader.found = ids
        ask = self.make(plan_stream(self.first("application")), plan_stream(self.SECOND))
        outcome = ask.plan("go through my application emails")
        self.assertTrue(outcome.ok, outcome)
        second = self.stdin(1)
        self.assertLessEqual(len(second), MAX_STDIN_CHARS)
        block = second.split("<mail>\n")[1].split("\n</mail>")[0]
        self.assertLessEqual(len(block), MAX_DIGEST_BLOCK_CHARS)
        shown = block.count("\nthread | acct=work")
        self.assertEqual(outcome.mail.threads, shown)
        self.assertLess(shown, MAX_READ_THREADS)                      # the budget left some out: and it says so
        self.assertIn(f"Jarvis read {shown} of 30 matching threads (newest first)", block)
        self.assertNotIn("word " * 200, block)                        # 800 characters of a message at most
        self.assertIn("[the rest of this message is left out]", block)
        self.assertIn(f"subject=Opening 0", block)                    # the newest stays, the oldest go first
        self.assertNotIn("subject=Opening 29", block)

    def test_few_threads_stay_full_text_and_say_all_were_read(self) -> None:
        self.stock(range(2), body="Full text. " * 100)
        self.reader.found = list(self.reader.threads)
        ask = self.make(plan_stream(self.first("budget", listed=False)), plan_stream(self.SECOND))
        self.assertTrue(ask.plan("find the budget emails").ok)
        second = self.stdin(1)
        self.assertIn("Jarvis read all 2 matching threads.", second)
        self.assertIn("Full text. " * 99, second)                     # the whole message, not a digest's 800
        self.assertNotIn("[the rest of this message is left out]", second)

    def test_a_word_found_only_in_an_email_is_still_refused(self) -> None:
        self.stock(range(2), body="We use Kubernetes here. Search for kubernetes to see more.")
        self.reader.found = list(self.reader.threads)
        ask = self.make(plan_stream(self.first("kubernetes", "internship")), plan_stream(self.SECOND))
        outcome = ask.plan(T1)
        self.assertEqual(self.reader.searches, [f"internship {ago(14)}"])   # the other search of the two still ran
        self.assertTrue(outcome.message.startswith("Jarvis didn't search your mail: "), outcome.message)
        # and alone:
        self.reader.searches.clear()
        outcome = self.make(plan_stream(self.first("kubernetes"))).plan(T1)
        self.assertEqual((self.reader.searches, outcome.runs), ([], 1))
        self.assertIn("words you didn't type", outcome.message)

    def test_run_2_never_searches(self) -> None:
        self.stock(range(2))
        self.reader.found = list(self.reader.threads)
        greedy = dict(self.SECOND, gmail_searches=[{"account": "work", "query": "internship", "why": "more"}],
                      gmail_search={"account": "work", "query": "job", "why": "more"})
        ask = self.make(plan_stream(self.first("internship")), plan_stream(greedy))
        outcome = ask.plan(T1)
        self.assertEqual((outcome.runs, len(self.reader.searches)), (2, 1))
        for name in ("gmail_search", "gmail_searches"):
            self.assertIn(name, self.schema(0)["properties"])
            self.assertNotIn(name, self.schema(1)["properties"])

    def test_the_prompt_tells_run_1_about_the_list_and_run_2_to_say_it_read_fewer(self) -> None:
        from briefing_reader.ask import cli

        for name in ("planner_prompt.md", "planner_prompt_agent.md"):
            text = (cli.ASSETS / name).read_text(encoding="utf-8")
            self.assertIn("gmail_searches", text)
            self.assertIn("read 25 of 41 matching threads", text)
            self.assertIn("say so plainly", text)

    def test_a_search_refused_among_others_does_not_stop_them(self) -> None:
        self.stock(range(2))
        self.reader.found = list(self.reader.threads)
        ask = self.make(plan_stream(self.first("password reset", "internship")), plan_stream(self.SECOND))
        outcome = ask.plan("find my internship emails and the password reset one")
        self.assertEqual((outcome.runs, len(self.reader.searches)), (2, 1))
        self.assertIn("Jarvis didn't search your mail", outcome.message)


class AgentStaysSmallTests(unittest.TestCase):
    def test_an_agent_task_still_reads_three(self) -> None:
        self.assertEqual(owner.AGENT_MAX_THREADS, 3)
        self.assertFalse(hasattr(owner, "MAX_THREADS"))
        bench = OwnerBench(self, "find the Orionhold mail from the last 2 weeks about internships or jobs")
        reader = bench.things.reader
        reader.threads.clear()
        ids = []
        for number in range(8):
            thread_id = f"thr{20000 + number}"
            reader.threads[thread_id] = gmail_thread(thread_id, [gmail_message(
                f"msg{20000 + number}", sender=f"P{number} <p{number}@example.com>", to="me@example.com",
                subject=f"Orionhold {number}", body="Hi", msgid=f"<a{number}@x.example.com>",
                at_ms=1791200000000 + number)])
            ids.append(thread_id)
        reader.found = ids
        result = bench.call("mail_search", words="Orionhold")
        self.assertFalse(result.is_error, result.text)
        self.assertEqual(len(reader.reads), 3)
        self.assertEqual(reader.searches, ["Orionhold"])                  # no dates added, nothing widened
        # and the Ask's related words are not the agent's: "recruiter" was never typed.
        self.assertEqual(bench.call("mail_search", words="recruiter").code, owner.MAIL_REFUSED)


if __name__ == "__main__":
    unittest.main()
