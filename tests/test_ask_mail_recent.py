"""The latest-email search (ask.mail.RECENT_QUERY): "my most recent email that asks me to do something"
needs no word from the owner, but only in its one fixed form, only for an Ask about mail, with mailing
lists, automatic mail and account-security mail left out. Every other too-broad search is still refused."""

from __future__ import annotations

import unittest
from typing import Any

from briefing_reader.ask.context import AccountInfo
from briefing_reader.ask.mail import (
    ALL_ACCOUNTS,
    RECENT_MAX_IDS,
    RECENT_QUERY,
    QueryRefused,
    SearchGrounding,
    check_query,
    is_recent_query,
    sensitive_thread,
    thread_from_api,
)
from tests.ask_fakes import FakeReader, gmail_message, gmail_thread, plan_stream
from tests.test_ask_planner import PlannerTestCase

COMMAND = "Pull the to-dos out of my most recent email that asks me to do something."
MAIL_WORDS = SearchGrounding(words=frozenset({"pull", "the", "to", "dos", "out", "of", "my", "most", "recent",
                                              "email", "that", "asks", "me", "do", "something"}))


def thread(thread_id: str, *, sender: str, subject: str, body: str, at_ms: int,
           headers: dict[str, str] | None = None) -> dict[str, Any]:
    message = gmail_message("m" + thread_id, sender=sender, to="you@example.edu", subject=subject, body=body,
                            msgid=f"<{thread_id}@mail.example.edu>", at_ms=at_ms)
    for name, value in (headers or {}).items():
        message["payload"]["headers"].append({"name": name, "value": value})
    return gmail_thread(thread_id, [message])


class RecentQueryTests(unittest.TestCase):
    def test_only_an_ask_about_mail_may_run_it(self) -> None:
        self.assertEqual(check_query(RECENT_QUERY, MAIL_WORDS, recent=True), RECENT_QUERY)
        shuffled = "-CATEGORY:forums  newer_than:7d -category:social in:inbox -category:updates -category:promotions"
        self.assertTrue(is_recent_query(shuffled))
        self.assertEqual(check_query(shuffled, MAIL_WORDS, recent=True), RECENT_QUERY)   # always the fixed form
        self.assertEqual(check_query(RECENT_QUERY, None, recent=True), RECENT_QUERY)
        with self.assertRaisesRegex(QueryRefused, "too broad"):   # the agent and a prep never pass recent
            check_query(RECENT_QUERY, MAIL_WORDS)
        with self.assertRaisesRegex(QueryRefused, "only when you ask about your email"):
            check_query(RECENT_QUERY, SearchGrounding(words=frozenset({"what", "is", "on", "today"})), recent=True)
        for word in ("mail", "inbox", "messages", "emails", "gmail"):
            with self.subTest(word=word):
                check_query(RECENT_QUERY, SearchGrounding(words=frozenset({"latest", word})), recent=True)

    def test_every_other_broad_search_is_still_refused(self) -> None:
        near = ["in:inbox newer_than:7d", "newer_than:7d", "in:inbox is:unread",
                "in:inbox newer_than:30d -category:promotions -category:social -category:updates -category:forums",
                RECENT_QUERY + " is:unread", RECENT_QUERY.replace(" -category:forums", ""),
                RECENT_QUERY.replace("in:inbox", "in:sent"), RECENT_QUERY.replace("-category:promotions", "category:promotions")]
        for query in near:
            with self.subTest(query=query):
                self.assertFalse(is_recent_query(query))
                with self.assertRaisesRegex(QueryRefused, "too broad"):
                    check_query(query, MAIL_WORDS, recent=True)
        with self.assertRaisesRegex(QueryRefused, "passwords"):   # the usual checks still come first
            check_query(RECENT_QUERY + " password", MAIL_WORDS, recent=True)

    def test_security_mail_is_never_handed_over(self) -> None:
        def made(sender: str, subject: str, reply_to: str = "") -> Any:
            data = thread("thr000t1", sender=sender, subject=subject, body="Hello", at_ms=1791200000000,
                          headers={"Reply-To": reply_to} if reply_to else None)
            return thread_from_api(data, "work")

        self.assertTrue(sensitive_thread(made("Google <no-reply@accounts.google.com>", "New sign-in on Windows")))
        self.assertTrue(sensitive_thread(made("Shop <hello@shop.example>", "Your verification code")))
        self.assertTrue(sensitive_thread(made("Pay <service@paypal.com>", "Receipt for your payment")))
        self.assertTrue(sensitive_thread(made("Ana <ana@example.edu>", "Bank details for the trip")))
        self.assertTrue(sensitive_thread(made("Ana <ana@example.edu>", "Lunch", reply_to="security@example.edu")))
        self.assertFalse(sensitive_thread(made("Ana Lima <ana@example.edu>", "Can you review the deck?")))


class RecentSearchTests(PlannerTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.sources.accounts_list = [
            AccountInfo("personal", "you@example.com", "yes", True, "yes", "America/Los_Angeles"),
            AccountInfo("work", "you@example.edu", "yes", True, "yes", "America/Los_Angeles")]
        self.personal = FakeReader("personal", {
            "thr000p1": thread("thr000p1", sender="Ben Park <ben@example.com>", subject="Saturday",
                         body="Could you send me the photos and book the table?", at_ms=1791300000000),
            "thr000p2": thread("thr000p2", sender="Deals <deals@shop.example>", subject="Our $48.50/mo plan",
                         body="Act now: reply to upgrade.", at_ms=1791400000000,
                         headers={"List-Unsubscribe": "<mailto:leave@shop.example>"}),
            "thr000p3": thread("thr000p3", sender="Google <no-reply@accounts.google.com>", subject="Security alert",
                         body="G-482913 is your code.", at_ms=1791500000000),
        }, found=["thr000p3", "thr000p2", "thr000p1"])
        self.reader.threads.update({
            "thr000w1": thread("thr000w1", sender="Ana Lima <ana@example.edu>", subject="Deck",
                         body="Please review the deck by Friday.", at_ms=1791250000000),
            "thr000w2": thread("thr000w2", sender="Robot <robot@example.edu>", subject="Build finished", body="All green.",
                         at_ms=1791450000000, headers={"Auto-Submitted": "auto-generated"}),
        })
        self.reader.found = ["thr000w2", "thr000w1", "thr000w9", "thr000w8", "thr000w7", "thr000w6", "thr000w5"]   # w5..w9 are not there
        self.sources.readers["personal"] = self.personal

    def first(self, account: str = ALL_ACCOUNTS, query: str = RECENT_QUERY) -> dict[str, Any]:
        return {"say": "Let me look at your latest email.", "lines": [],
                "gmail_search": {"account": account, "query": query, "why": "the latest ask"}}

    def test_every_account_newest_first_without_lists_automatic_or_security_mail(self) -> None:
        ask = self.make(plan_stream(self.first()), plan_stream({"say": "Ben asks for two things.", "lines": []}))
        outcome = ask.plan(COMMAND)
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual(outcome.runs, 2)
        self.assertEqual((outcome.search, outcome.search_account), (RECENT_QUERY, ALL_ACCOUNTS))
        self.assertEqual(self.personal.searches, [RECENT_QUERY])
        self.assertEqual(self.reader.searches, [RECENT_QUERY])
        self.assertEqual(len(self.reader.reads), RECENT_MAX_IDS)   # never more than 5 per account
        second = self.stdin(1)
        self.assertLess(second.index("Could you send me the photos"), second.index("Please review the deck"))
        for left_out in ("48.50", "Act now", "G-482913", "Security alert", "All green"):
            self.assertNotIn(left_out, second)
        self.assertEqual((outcome.mail.threads, outcome.mail.messages), (2, 2))

    def test_the_named_account_only(self) -> None:
        ask = self.make(plan_stream(self.first("work")), plan_stream({"say": "Ana asks for a review.", "lines": []}))
        outcome = ask.plan(COMMAND)
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual((self.personal.searches, self.reader.searches), ([], [RECENT_QUERY]))
        self.assertIn("Please review the deck", self.stdin(1))

    def test_refused_without_a_search(self) -> None:
        cases = [(COMMAND, self.first(ALL_ACCOUNTS, "from:ana subject:deck"), "every account"),
                 (COMMAND, self.first("work", "in:inbox newer_than:7d"), "too broad"),
                 ("what is on today?", self.first(), "only when you ask about your email")]
        for command, first, words in cases:
            with self.subTest(command=command, query=first["gmail_search"]["query"]):
                self.personal.searches.clear()
                self.reader.searches.clear()
                outcome = self.make(plan_stream(first)).plan(command)
                self.assertTrue(outcome.ok, outcome)
                self.assertEqual(outcome.runs, 1)
                self.assertEqual((self.personal.searches, self.reader.searches), ([], []))
                self.assertIn(words, outcome.message)

    def test_list_my_newest_emails_gets_five(self) -> None:
        for number in range(1, 5):
            thread_id = f"thr000x{number}"
            self.personal.threads[thread_id] = thread(thread_id, sender=f"Person {number} <p{number}@example.com>",
                                                      subject=f"Note {number}", body=f"Body {number}.",
                                                      at_ms=1791000000000 + number * 1000)
        self.personal.found = ["thr000x4", "thr000x3", "thr000x2", "thr000x1", "thr000p1"]
        ask = self.make(plan_stream(self.first()), plan_stream({"say": "Here are your newest five.", "lines": []}))
        outcome = ask.plan("list my 5 newest emails")
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual(outcome.runs, 2)
        self.assertEqual(outcome.mail.threads, 5)   # 6 from people across both accounts, the newest 5 kept
        second = self.stdin(1)
        for kept in ("Could you send me the photos", "Please review the deck", "Note 4", "Note 3", "Note 2"):
            self.assertIn(kept, second)
        self.assertNotIn("Note 1", second)

    def test_nothing_from_a_person(self) -> None:
        self.personal.found = ["thr000p2", "thr000p3"]
        self.reader.found = ["thr000w2"]
        outcome = self.make(plan_stream(self.first())).plan(COMMAND)
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual(outcome.runs, 1)
        self.assertIn("no email from a person in your inbox in the last 7 days", outcome.message)

    def test_the_prompts_say_how(self) -> None:
        from importlib import resources

        for name in ("planner_prompt.md", "planner_prompt_agent.md"):
            text = resources.files("briefing_reader.ask").joinpath("assets", name).read_text(encoding="utf-8")
            with self.subTest(prompt=name):
                self.assertIn(RECENT_QUERY, " ".join(text.split()))
                self.assertIn('"account": "all"', text)
                self.assertIn("Skip sales, marketing", text)


if __name__ == "__main__":
    unittest.main()
