"""The latest-email search (ask.mail.RECENT_QUERY): "my most recent email that asks me to do something"
needs no word from the owner, but only in its one fixed form, only for an Ask about mail, with mailing
lists, automatic mail and account-security mail left out. Every other too-broad search is still refused.
"List my N newest emails" is not that search: Jarvis reads and lists the inbox's newest himself, unfiltered."""

from __future__ import annotations

import json
import unittest
import unittest.mock
from datetime import timedelta
from typing import Any

from briefing_reader import persona
from briefing_reader.ask import planner
from briefing_reader.ask.context import AccountInfo
from briefing_reader.ask.mail import (
    ALL_ACCOUNTS,
    NEWEST_QUERY,
    RECENT_MAX_IDS,
    RECENT_QUERY,
    QueryRefused,
    SearchGrounding,
    check_query,
    holds_newest_list,
    is_recent_query,
    newest_request,
    sensitive_thread,
    thread_from_api,
)
from briefing_reader.conversation import ROLE_JARVIS, ROLE_YOU, Turn
from tests.ask_fakes import FakeReader, MailReadError, gmail_message, gmail_thread, plan_stream
from tests.test_ask_planner import CONFIG, NOW, PlannerTestCase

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

    def test_the_latest_search_keeps_five(self) -> None:
        for number in range(1, 5):
            thread_id = f"thr000x{number}"
            self.personal.threads[thread_id] = thread(thread_id, sender=f"Person {number} <p{number}@example.com>",
                                                      subject=f"Note {number}", body=f"Body {number}.",
                                                      at_ms=1791000000000 + number * 1000)
        self.personal.found = ["thr000x4", "thr000x3", "thr000x2", "thr000x1", "thr000p1"]
        ask = self.make(plan_stream(self.first()), plan_stream({"say": "Here are your newest five.", "lines": []}))
        outcome = ask.plan("list my newest emails")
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


class NewestRequestTests(unittest.TestCase):
    ACCOUNTS = ("personal", "work")

    def test_a_numbered_request_for_the_newest_mail(self) -> None:
        cases = {"list my 10 newest emails": (10, ""), "Show my latest 5 emails.": (5, ""),
                 "what are my 3 most recent emails?": (3, ""), "What\u2019s my 1 latest email": (1, ""),
                 "show me my last two emails please": (2, ""), "list my newest ten messages": (10, ""),
                 "Jarvis, can you list my five newest e-mails": (5, ""), "my 4 latest emails": (4, ""),
                 "list my 25 newest emails": (25, ""), "list my twenty newest emails": (20, ""),
                 "list my 5 newest work emails": (5, "work"), "show my latest 3 emails in my work inbox": (3, "work"),
                 "give me the 3 newest emails on my personal account": (3, "personal"),
                 "list my 6 newest emails across both accounts": (6, ""),
                 "list my 5 newest emails from work": (5, "work"), "list my 5 newest emails from my work": (5, "work"),
                 "list my 5 newest emails from last week": (5, ""), "list my 5 newest emails from today": (5, ""),
                 "list my 5 newest emails since Monday": (5, ""), "list my 4 newest emails I got yesterday": (4, ""),
                 "show my latest 5 emails from the last 2 weeks": (5, ""),
                 "what are the 3 latest emails that came in this week": (3, ""),
                 "list my 3 newest work emails from today": (3, "work"),
                 "what are the 3 latest emails I got": (3, ""), "list my 5 newest emails in my inbox, sir": (5, "")}
        for command, wanted in cases.items():
            with self.subTest(command=command):
                self.assertEqual(newest_request(command, self.ACCOUNTS), wanted)

    def test_anything_more_is_the_planners(self) -> None:
        for command in ("list my 5 newest emails from Ana", "list my 5 newest emails about the budget",
                        "list my 5 newest unread emails", "list my 5 newest emails from last week from Ana",
                        "list my 5 newest emails from before yesterday", "list the last 5 emails I sent yesterday",
                        "list my 5 newest emails since Feb 30", "read me my last 2 emails", "tell me my last 2 emails",
                        "check my last 2 emails", "get my 3 newest emails", "can you read my 2 latest emails",
                        "list the last 5 emails I sent", "reply to the newest 5 emails", "list my newest emails",
                        "what is my most recent email that asks me to do something", "list my 0 newest emails",
                        "summarise my 5 newest emails", "list my 5 newest school emails", "show my latest 5 files",
                        "what emails came in the last 3 days", COMMAND):
            with self.subTest(command=command):
                self.assertIsNone(newest_request(command, self.ACCOUNTS))


BASE_MS = 1791000000000      # invented mail times: a bigger step is newer


class NewestListTests(PlannerTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.sources.accounts_list = [
            AccountInfo("personal", "you@example.com", "yes", True, "yes", "America/Los_Angeles"),
            AccountInfo("work", "you@example.edu", "yes", True, "yes", "America/Los_Angeles")]
        self.personal = FakeReader("personal")
        self.sources.readers["personal"] = self.personal
        self.reader.threads.clear()

    def add(self, reader: FakeReader, number: int, subject: str, *, sender: str = "",
            headers: dict[str, str] | None = None) -> None:
        """A thread of one inbox message, ``number`` steps after BASE_MS."""
        thread_id = f"thr{number:05d}"
        reader.threads[thread_id] = thread(thread_id, sender=sender or f"Person {number} <p{number}@example.com>",
                                           subject=subject, body=f"Bodytext {number}.",
                                           at_ms=BASE_MS + number * 60_000, headers=headers)

    def reply(self, reader: FakeReader, to: int, number: int, *, sender: str, labels: tuple[str, ...]) -> None:
        """A later message in thread ``to``."""
        message = gmail_message(f"mreply{number}", sender=sender, to="you@example.edu", subject="Re: Deck",
                                body="Noted.", msgid=f"<reply{number}@mail.example.edu>",
                                at_ms=BASE_MS + number * 60_000, labels=labels)
        reader.threads[f"thr{to:05d}"]["messages"].append(dict(message, threadId=f"thr{to:05d}"))

    def rows(self, say: str) -> list[str]:
        return say.split("\n")[1:]

    def test_the_real_newest_across_accounts_automatic_mail_too_and_no_planner_run(self) -> None:
        self.add(self.personal, 1, "Saturday", sender="Ben Park <ben@example.com>")
        self.add(self.reader, 2, "Build finished", headers={"Auto-Submitted": "auto-generated"})
        self.add(self.personal, 3, "Weekly club news", headers={"List-Unsubscribe": "<mailto:leave@club.example>"})
        self.add(self.reader, 4, "Your verification code is 482913", sender="Shop <hello@shop.example>")
        self.add(self.personal, 5, "Invitation", sender="Ana Lima <ana@example.edu>")
        self.add(self.reader, 0, "Oldest")
        ask = self.make()
        stages: list[str] = []
        outcome = ask.plan("list my 5 newest emails", on_stage=stages.append)
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual((outcome.runs, len(self.runner.started)), (0, 0))   # no model saw any mail
        self.assertEqual(stages, [planner.STAGE_MAIL])
        self.assertEqual(self.sources.calls, [])   # no calendar read
        self.assertEqual((self.personal.searches, self.reader.searches), ([NEWEST_QUERY], [NEWEST_QUERY]))
        self.assertEqual((outcome.search, outcome.search_account, outcome.mail.threads), (NEWEST_QUERY, "all", 5))
        self.assertTrue(outcome.say.startswith("Here are your 5 newest inbox emails, sir, newest first.\n"),
                        outcome.say)
        rows = self.rows(outcome.say)
        wanted = ("1) Ana Lima: Invitation - personal, ",
                  "2) Shop: (subject hidden) - work, ",
                  "3) Person 3: Weekly club news - personal, ", "4) Person 2: Build finished - work, ",
                  "5) Ben Park: Saturday - personal, ")
        self.assertEqual(len(rows), 5, outcome.say)
        for row, start in zip(rows, wanted):
            self.assertTrue(row.startswith(start), row)
        for absent in ("482913", "Oldest", "Bodytext", "@example"):
            self.assertNotIn(absent, outcome.say)
        self.assertEqual(self.usage.counts(NOW), (0, 0))

    def test_ten_is_ten_and_more_than_ten_says_so(self) -> None:
        for number in range(1, 15):
            self.add(self.personal if number % 2 else self.reader, number, f"Note {number}")
        for command, lead in (("list my 10 newest emails", "Here are your 10 newest inbox emails, sir, newest first."),
                              ("list my 25 newest emails", "The most I list is 10, sir. Here are your 10 newest "
                                                           "inbox emails, newest first.")):
            with self.subTest(command=command):
                outcome = self.make().plan(command)
                self.assertEqual(outcome.say.split("\n")[0], lead)
                subjects = [row.split(": ", 1)[1].split(" - ")[0] for row in self.rows(outcome.say)]
                self.assertEqual(subjects, [f"Note {number}" for number in range(14, 4, -1)])

    def test_emails_not_threads_and_a_sent_reply_moves_nothing(self) -> None:
        self.add(self.reader, 1, "Deck", sender="Ana Lima <ana@example.edu>")
        self.add(self.reader, 2, "Lunch")
        self.reply(self.reader, 1, 9, sender="You <you@example.edu>", labels=("SENT",))
        outcome = self.make().plan("list my 2 newest emails")
        self.assertEqual([row.split(" - ")[0] for row in self.rows(outcome.say)],
                         ["1) Person 2: Lunch", "2) Ana Lima: Deck"])
        self.reply(self.reader, 1, 3, sender="Ben Park <ben@example.com>", labels=("INBOX",))
        outcome = self.make().plan("list my 3 newest emails")
        self.assertEqual([row.split(" - ")[0] for row in self.rows(outcome.say)],
                         ["1) Ben Park: Re: Deck", "2) Person 2: Lunch", "3) Ana Lima: Deck"])
        self.assertEqual((outcome.mail.threads, outcome.mail.messages), (2, 3))

    def test_no_ask_limit_or_claude_code_holds_the_list_back(self) -> None:
        self.add(self.personal, 1, "Saturday")
        ask = self.make(auth=json.dumps({"loggedIn": False}))
        for _ in range(self.usage.max_per_hour):
            self.usage.start(NOW - timedelta(minutes=10))
        self.assertFalse(self.usage.check().allowed)
        outcome = ask.plan("list my 1 newest email")
        self.assertTrue(outcome.ok, outcome)
        self.assertIn("1) Person 1: Saturday - personal, ", outcome.say)
        self.assertEqual((outcome.runs, len(self.runner.started)), (0, 0))

    def test_ask_turned_off_still_refuses(self) -> None:
        self.write_config(CONFIG.replace("enabled = true", "enabled = false"))
        self.add(self.personal, 1, "Saturday")
        outcome = self.make().plan("list my 1 newest email")
        self.assertEqual((outcome.ok, outcome.kind), (False, planner.DISABLED))
        self.assertEqual(self.personal.searches, [])

    def test_a_stated_period_goes_on_the_search(self) -> None:
        self.add(self.personal, 1, "Saturday")
        week = NOW.date() - timedelta(days=7)
        outcome = self.make().plan("list my 3 newest emails from last week")
        query = f"{NEWEST_QUERY} after:{week:%Y/%m/%d}"
        self.assertEqual((self.personal.searches, outcome.search), ([query], query))
        since = f"since {planner._day(week)}"
        self.assertEqual(outcome.say.split("\n")[0], f"I found only 1 inbox email {since}, sir.")
        outcome = self.make().plan("list my 1 newest email I got yesterday")
        day = NOW.date() - timedelta(days=1)
        self.assertEqual(outcome.search, f"{NEWEST_QUERY} after:{day:%Y/%m/%d} before:{NOW:%Y/%m/%d}")
        self.assertEqual(outcome.say.split("\n")[0], f"Here is your newest inbox email from {planner._day(day)}, sir.")

    def test_a_subject_that_sounds_done_does_not_drop_the_warnings(self) -> None:
        self.add(self.personal, 1, "Your order was sent")
        outcome = self.make().plan("list my 25 newest emails")
        self.assertTrue(persona.claims_done(outcome.say))
        spoken = persona.ask_reply_speech(outcome)
        self.assertFalse(spoken.guarded)
        self.assertTrue(spoken.text.startswith("The most I list is 10, sir."), spoken.text)

    def test_the_list_in_the_conversation_stops_a_memory_note(self) -> None:
        self.add(self.personal, 1, "Saturday")
        self.add(self.reader, 2, "Deck")
        answer = self.make().plan("list my 5 newest emails").say
        self.assertTrue(holds_newest_list(answer))
        turns = (Turn(ROLE_YOU, "list my 5 newest emails", NOW), Turn(ROLE_JARVIS, answer, NOW))
        for conversation, offered in ((turns, False),
                                      ((Turn(ROLE_YOU, "hello", NOW), Turn(ROLE_JARVIS, "Hello, sir.", NOW)), True)):
            with self.subTest(offered=offered):
                ask = self.make(plan_stream({"say": "ok", "lines": []}))
                ask.memory, ask.memory_suggestions = (lambda: ()), True
                ask.plan("open the second one", conversation=conversation)
                self.assertEqual("remember" in self.schema()["properties"], offered)

    def test_fewer_than_asked_one_account_and_a_failed_search(self) -> None:
        self.add(self.personal, 1, "Saturday")
        self.add(self.reader, 2, "Deck")
        outcome = self.make().plan("list my 3 newest emails")
        self.assertEqual(outcome.say.split("\n")[0], "I found only 2 inbox emails, sir.")
        self.personal.searches.clear()
        outcome = self.make().plan("list my 1 newest work email")
        self.assertEqual(outcome.say.split("\n")[0], "Here is your newest inbox email, sir.")
        self.assertEqual((self.personal.searches, outcome.search_account), ([], "work"))
        self.personal.error = MailReadError("Gmail is busy")
        outcome = self.make().plan("list my 3 newest emails")
        self.assertEqual(outcome.say.split("\n")[0],
                         "I could only list 1 of your 3 newest inbox emails, sir: some of your mail couldn't be read.")
        self.assertIn("Jarvis couldn't search your personal mail (Gmail is busy)", outcome.message)
        self.reader.error = MailReadError("Gmail is busy")
        outcome = self.make().plan("list my 3 newest emails")
        self.assertTrue(outcome.say.startswith("I couldn't search your personal mail"), outcome.say)
        self.assertEqual(outcome.search, "")

    def test_an_account_that_cannot_be_read_is_named(self) -> None:
        self.sources.accounts_list[0] = AccountInfo("personal", "you@example.com", "yes", True,
                                                    "no (needs a Google sign-in)", "America/Los_Angeles")
        self.add(self.reader, 2, "Deck")
        outcome = self.make().plan("list my 1 newest email")
        self.assertIn("Your personal mail isn't included.", outcome.say)
        self.assertIn("personal mail", outcome.message)
        self.assertEqual((self.personal.searches, outcome.mail_needed), ([], "personal"))
        self.reader.threads.clear()
        outcome = self.make().plan("list my 1 newest email")
        self.assertEqual(outcome.say, "I found nothing in your inbox, sir. Your personal mail isn't included.")
        self.assertIn("Your personal mail isn't included.", persona.ask_reply_speech(outcome).text)


class NoEmptyPromiseTests(PlannerTestCase):
    SAY = "Certainly, sir. I'm looking through the newest inbox mail on both accounts now."

    def test_work_said_to_be_going_on_is_a_promise(self) -> None:
        for say in (self.SAY, "I am now searching your inbox.", "I'm just pulling up your latest emails.",
                    "I am going to check your mail."):
            with self.subTest(say=say):
                self.assertEqual(planner._mail_promise(say), planner.PROMISE_ONLY)
        for say in ("I'm going to reply to Ana once you OK it.", "I'm afraid I can't read your mail just now.",
                    "I'm not looking at your mail."):
            with self.subTest(say=say):
                self.assertEqual(planner._mail_promise(say), "")

    def test_words_about_what_was_read_are_not_a_promise(self) -> None:
        for say in ("I'm going by the newest email in your briefing.",
                    "I'm getting two different times from Ana's message.",
                    "I'm reading that as a request to reply to Ana."):
            with self.subTest(say=say):
                self.assertEqual(planner._mail_promise(say), "")
                self.assertFalse(planner._is_promise(say, any_work=True))

    def test_a_refused_search_leaves_no_claim_that_one_is_running(self) -> None:
        first = {"say": self.SAY, "lines": [],
                 "gmail_searches": [{"account": "work", "query": "in:inbox", "why": "newest"},
                                    {"account": "work", "query": "in:inbox newer_than:7d", "why": "newest"}]}
        outcome = self.make(plan_stream(first)).plan("what has come into my inbox lately?")
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual(self.reader.searches, [])
        self.assertTrue(outcome.say.startswith("I didn't search your mail: the search is too broad"), outcome.say)
        self.assertNotIn("looking", outcome.say)


if __name__ == "__main__":
    unittest.main()


class NewestLineScrubTests(unittest.TestCase):
    def test_a_secret_in_a_subject_is_taken_out(self):
        from datetime import datetime, timezone
        from types import SimpleNamespace

        from briefing_reader.ask import planner

        sent = datetime(2026, 10, 7, 9, 0, tzinfo=timezone.utc)
        message = SimpleNamespace(sender=SimpleNamespace(name="Ana", email="ana@example.com"),
                                  subject="Your OTP is 483920", sent_at=sent)
        mail = SimpleNamespace(messages=[message], subject="Your OTP is 483920", labels=(), thread_id="t1")
        with unittest.mock.patch.object(planner, "sensitive_thread", return_value=False):
            line = planner.newest_line(1, mail, sent, False)
        self.assertNotIn("483920", line)
