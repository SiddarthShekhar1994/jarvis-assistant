"""Two live-test findings (2026-12-20), "who am I still waiting on a reply from? check my sent emails from the last 3
weeks" and "summarise my inbox from today":

1. A search with only a folder and dates ran into "too broad", so those commands could never work. Now a search with no
   word, name or subject runs when, and only when, Jarvis put the dates of a period the command ties to the mail on it
   and that period starts at most 31 days back, on the inbox or sent mail. The planner's own dates never count.
2. When run 1 asked for a mail search and none ran, the answer is not run 1's promise ("Certainly, I'll go through your
   mail ..."): it is one plain sentence saying the mail was not searched and why, run 1's cards stay, a real answer beside
   the promise stays, and the run is recorded as refused.

Agent tasks and standing rules never get date-only searches. Invented names only (example.com / example.edu); no network,
no model."""

from __future__ import annotations

import json
import unittest
from dataclasses import replace
from datetime import date, timedelta

from briefing_reader import traces
from briefing_reader.actions import parse_action_line
from briefing_reader.agent import owner
from briefing_reader.ask import mail, planner
from briefing_reader.ask.context import AccountInfo, BriefingContext
from briefing_reader.ask.mail import (ALL_ACCOUNTS, MAX_DATE_ONLY_DAYS, RECENT_MAX_IDS, RECENT_QUERY, QueryRefused,
                                      SearchGrounding, TimeRange, check_query, date_search_allowed, mail_time_range,
                                      newest_request, only_dates, time_range)
from briefing_reader.ask.planner import not_searched_words
from briefing_reader.ask_ui import AskController
from briefing_reader.gmail import local_days
from briefing_reader.standing import filters
from tests.ask_fakes import NOW, FakeReader, plan_stream
from tests.owner_fakes import OwnerBench
from tests.test_ask_mail_reach import mail_thread
from tests.test_ask_planner import BRIEFING_REPLY, PlannerTestCase

WAITING = "who am I still waiting on a reply from? check my sent emails from the last 3 weeks"
INBOX_TODAY = "summarise my inbox from today"
PROMISE = ("Certainly, sir. I'll go through the mail you've sent from both accounts over the last three weeks, then see "
           "who hasn't answered.")
TODAY = NOW.date()


def day(days_back: int) -> str:
    return f"after:{TODAY - timedelta(days=days_back):%Y/%m/%d}"


class DateOnlyCheckTests(unittest.TestCase):
    """check_query alone: the folder rule, and that nothing else was loosened."""

    grounding = SearchGrounding(words=frozenset({"summarise", "inbox", "from", "today"}))

    def check(self, query: str, **kwargs: object) -> str:
        return check_query(query, self.grounding, date_only=True, **kwargs)  # type: ignore[arg-type]

    def test_a_folder_and_a_date_pass_when_jarvis_put_the_date_on(self) -> None:
        self.assertEqual(self.check("in:sent after:2026/09/16"), "in:sent after:2026/09/16")
        self.assertEqual(self.check("in:inbox after:2026/10/07"), "in:inbox after:2026/10/07")
        self.assertEqual(self.check("after:2026/10/07"), "in:inbox after:2026/10/07")        # no folder: the inbox
        self.assertEqual(self.check("is:unread after:2026/10/07"), "in:inbox is:unread after:2026/10/07")

    def test_without_the_flag_it_stays_too_broad(self) -> None:
        for query in ("in:sent after:2026/09/16", "after:2026/10/07", "in:inbox after:2026/10/07 before:2026/10/08"):
            with self.subTest(query=query), self.assertRaisesRegex(QueryRefused, "too broad"):
                check_query(query, self.grounding)

    def test_no_date_no_pass(self) -> None:
        with self.assertRaisesRegex(QueryRefused, "too broad"):
            self.check("in:inbox")
        with self.assertRaisesRegex(QueryRefused, "too broad"):
            self.check("in:inbox -after:2026/10/07")

    def test_only_the_inbox_and_sent_and_never_spam_or_trash(self) -> None:
        for query in ("in:spam after:2026/10/07", "in:trash after:2026/10/07", "in:anywhere after:2026/10/07"):
            with self.subTest(query=query), self.assertRaisesRegex(QueryRefused, "never spam or trash"):
                self.check(query)
        for query in ("in:starred after:2026/10/07", "in:important after:2026/10/07", "-in:inbox after:2026/10/07",
                      "in:inbox -in:sent after:2026/10/07"):
            with self.subTest(query=query), self.assertRaisesRegex(QueryRefused, "too broad"):
                self.check(query)

    def test_no_shape_of_query_reaches_past_the_folder(self) -> None:
        for query in ("-(in:inbox)", "-{in:sent}", "- in:inbox", "(in:inbox OR is:starred)", "in:inbox OR has:attachment",
                      "{in:inbox is:starred}", "from:(in:inbox)", "subject:(in:sent)", "in:inbox from:", "(in:inbox)"):
            with self.subTest(query=query), self.assertRaises(QueryRefused):
                self.check(f"{query} after:2026/10/07")

    def test_everything_else_still_refused(self) -> None:
        for query, why in (("in:inbox after:2026/10/07 password", "passwords"), ("in:inbox after:2026/10/07 from:noreply@accounts.google.com", "security|account"),
                           ("in:inbox after:2026/10/07 secretword", "words you didn't type"),
                           ("in:inbox after:2026/10/07 https://example.com", "web address")):
            with self.subTest(query=query), self.assertRaisesRegex(QueryRefused, why):
                self.check(query)

    def test_the_period_must_be_recent_and_tied(self) -> None:
        today = date(2026, 10, 7)
        self.assertTrue(date_search_allowed(TimeRange(today), today))
        self.assertTrue(date_search_allowed(TimeRange(today - timedelta(days=MAX_DATE_ONLY_DAYS)), today))
        self.assertFalse(date_search_allowed(TimeRange(today - timedelta(days=MAX_DATE_ONLY_DAYS + 1)), today))
        self.assertFalse(date_search_allowed(TimeRange(today + timedelta(days=1)), today))
        self.assertFalse(date_search_allowed(None, today))
        self.assertFalse(date_search_allowed(TimeRange(None, today), today))

    def test_the_owners_sentences_tie_a_period_to_the_mail(self) -> None:
        cases = {WAITING: TimeRange(TODAY - timedelta(days=21)), INBOX_TODAY: TimeRange(TODAY),
                 "today's emails": TimeRange(TODAY), "what came in yesterday": TimeRange(TODAY - timedelta(days=1), TODAY),
                 "my sent emails from the last 3 weeks": TimeRange(TODAY - timedelta(days=21)),
                 "emails I sent this week": TimeRange(date(2026, 10, 5))}
        for command, expected in cases.items():
            with self.subTest(command=command):
                self.assertEqual(mail_time_range(command, NOW), expected)


class AskDateSearchTests(PlannerTestCase):
    SECOND = {"say": "Here is the summary.", "lines": []}

    def setUp(self) -> None:
        super().setUp()
        self.reader.threads.clear()
        traces.configure(self.root / "data")
        self.addCleanup(traces.configure, None)

    def stock(self, count: int = 2) -> None:
        for number in range(count):
            self.reader.threads[f"thr{10000 + number}"] = mail_thread(number)
        self.reader.found = list(self.reader.threads)

    def first(self, *queries: str, say: str = PROMISE, lines: tuple[str, ...] = ()) -> dict:
        searches = [{"account": "work", "query": query, "why": "the owner's period"} for query in queries]
        return {"say": say, "lines": list(lines), "gmail_searches": searches}

    def entries(self) -> list[dict]:
        return json.loads(self.usage.path.read_text(encoding="utf-8"))["runs"]

    def trace_rows(self) -> list[dict]:
        rows: list[dict] = []
        for path in sorted(traces.folder().glob("traces-*.jsonl")):
            rows += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        return rows

    # ---- 1: date-only searches --------------------------------------------------------------------------------------

    def test_the_sent_mail_of_the_last_three_weeks_runs(self) -> None:
        self.stock()
        ask = self.make(plan_stream(self.first("in:sent newer_than:21d")), plan_stream(self.SECOND))
        outcome = ask.plan(WAITING)
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual((outcome.runs, outcome.say), (2, "Here is the summary."))
        self.assertEqual(self.reader.searches, [f"in:sent {day(21)}"])      # Jarvis's date, not the planner's
        self.assertEqual(len(self.reader.reads), 2)
        self.assertIn("Jarvis read all 2 matching threads.", self.stdin(1))

    def test_the_inbox_from_today_runs(self) -> None:
        self.stock()
        ask = self.make(plan_stream(self.first("in:inbox")), plan_stream(self.SECOND))
        outcome = ask.plan(INBOX_TODAY)
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual(self.reader.searches, [f"in:inbox {day(0)}"])
        self.assertEqual(outcome.runs, 2)

    def test_no_folder_means_the_inbox(self) -> None:
        self.stock()
        ask = self.make(plan_stream(self.first("is:unread")), plan_stream(self.SECOND))
        self.assertTrue(ask.plan("what unread mail came in yesterday").ok)
        self.assertEqual(self.reader.searches, [f"in:inbox is:unread {day(1)} before:{TODAY:%Y/%m/%d}"])

    def test_the_people_first_order_and_the_note_apply_too(self) -> None:
        self.stock(4)
        self.reader.threads["thr10000"] = mail_thread(0, sender="Noreply <noreply@news.example.com>")
        ask = self.make(plan_stream(self.first("in:inbox")), plan_stream(self.SECOND))
        self.assertTrue(ask.plan(INBOX_TODAY).ok)
        self.assertIn("Jarvis read all 4 matching threads.", self.stdin(1))

    def test_a_planners_own_date_with_no_period_in_the_command_is_still_too_broad(self) -> None:
        self.stock()
        ask = self.make(plan_stream(self.first("in:inbox newer_than:30d")))
        outcome = ask.plan("summarise my inbox")
        self.assertEqual((self.reader.searches, outcome.runs), ([], 1))
        self.assertIn("too broad", outcome.message)

    def test_a_period_the_mail_is_not_tied_to_is_too_broad(self) -> None:
        self.stock()
        outcome = self.make(plan_stream(self.first("in:inbox newer_than:2d"))).plan("what is due this week in my inbox")
        self.assertEqual(self.reader.searches, [])
        self.assertIn("too broad", outcome.message)

    def test_a_period_over_31_days_with_no_word_is_refused(self) -> None:
        self.stock()
        for command in ("summarise my emails from the last 2 months", "summarise my emails from the last 5 weeks"):
            with self.subTest(command=command):
                outcome = self.make(plan_stream(self.first("in:inbox"))).plan(command)
                self.assertEqual(self.reader.searches, [])
                self.assertIn("too broad", outcome.message)

    def test_a_period_over_31_days_still_runs_with_a_word(self) -> None:
        self.stock()
        ask = self.make(plan_stream(self.first("budget")), plan_stream(self.SECOND))
        self.assertTrue(ask.plan("find the budget emails from the last 2 months").ok)
        self.assertEqual(len(self.reader.searches), 1)

    def test_spam_and_trash_with_a_date_are_refused(self) -> None:
        self.stock()
        for query in ("in:spam", "in:trash", "in:anywhere", "in:spam newer_than:1d"):
            with self.subTest(query=query):
                outcome = self.make(plan_stream(self.first(query))).plan(INBOX_TODAY)
                self.assertEqual(self.reader.searches, [])
                self.assertIn("never spam or trash", outcome.message)

    def test_a_folder_that_is_not_the_inbox_or_sent_is_refused(self) -> None:
        self.stock()
        outcome = self.make(plan_stream(self.first("in:starred"))).plan(INBOX_TODAY)
        self.assertEqual(self.reader.searches, [])
        self.assertIn("too broad", outcome.message)

    def test_a_security_thread_a_date_search_finds_is_never_handed_over(self) -> None:
        self.stock(3)
        self.reader.threads["thr10001"] = mail_thread(1, sender="Google <no-reply@accounts.google.com>")
        ask = self.make(plan_stream(self.first("in:inbox")), plan_stream(self.SECOND))
        self.assertTrue(ask.plan(INBOX_TODAY).ok)
        self.assertNotIn("accounts.google.com", self.stdin(1))
        self.assertIn("Jarvis read all 2 matching threads.", self.stdin(1))

    def test_run_2_never_searches(self) -> None:
        self.stock()
        greedy = dict(self.SECOND, gmail_searches=[{"account": "work", "query": "in:inbox", "why": "more"}])
        outcome = self.make(plan_stream(self.first("in:inbox")), plan_stream(greedy)).plan(INBOX_TODAY)
        self.assertEqual((outcome.runs, len(self.reader.searches)), (2, 1))
        self.assertNotIn("gmail_searches", self.schema(1)["properties"])

    # ---- 2: no empty promise ----------------------------------------------------------------------------------------

    def refused_plain_sentence(self, outcome: object) -> None:
        self.assertTrue(outcome.ok)                                                    # type: ignore[attr-defined]
        self.assertRegex(outcome.say, r"^I didn't search your mail: the search is too broad")   # type: ignore[attr-defined]
        for word in ("Certainly", "I'll go through", "see who"):
            self.assertNotIn(word, outcome.say)                                        # type: ignore[attr-defined]

    def test_every_search_refused_gives_the_plain_sentence_and_no_promise(self) -> None:
        self.stock()
        ask = self.make(plan_stream(self.first("in:sent newer_than:21d", "in:inbox newer_than:21d")))
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            outcome = ask.plan("who am I still waiting on a reply from?")            # no period: nothing ties dates on
        self.refused_plain_sentence(outcome)
        self.assertEqual((outcome.runs, self.reader.searches), (1, []))
        self.assertIn("Jarvis didn't search your mail", outcome.message)
        text = "\n".join(logs.output)
        for secret in ("Certainly", "waiting on a reply", "newer_than"):
            self.assertNotIn(secret, text)                                             # ids, kinds, counts only

    def test_the_log_status_is_refused_not_ok(self) -> None:
        self.stock()
        outcome = self.make(plan_stream(self.first("in:inbox newer_than:21d"))).plan("go through my inbox")
        self.refused_plain_sentence(outcome)
        self.assertEqual(self.entries()[-1]["outcome"], "refused")
        self.assertEqual(self.usage.counts(NOW), (1, 1))                               # it still counts as a run
        row, = [row for row in self.trace_rows() if row["result"] == "refused"]
        self.assertEqual((row["kind"], row["what"]), ("ask", "search"))

    def test_run_ones_cards_survive_a_run_where_no_search_ran(self) -> None:
        self.stock()
        briefing = BriefingContext(pending=(parse_action_line(BRIEFING_REPLY),))
        run_one = self.first("in:inbox newer_than:21d", say="Let me go through my emails for you, sir.",
                             lines=(BRIEFING_REPLY,))
        outcome = self.make(plan_stream(run_one)).plan("reply to Ana's briefing item and go through my inbox",
                                                        briefing=briefing)
        self.assertEqual([(card.kind, card.error) for card in outcome.cards], [("reply", "")])
        self.assertRegex(outcome.say, r"^I didn't search your mail: the search is too broad")
        self.assertNotIn("Let me go through", outcome.say)
        self.assertEqual(self.entries()[-1]["outcome"], "refused")

    def test_run_ones_question_survives_too(self) -> None:
        self.stock()
        run_one = dict(self.first("in:inbox newer_than:21d"), question="Which account did you mean?")
        outcome = self.make(plan_stream(run_one)).plan("go through my inbox")
        self.assertEqual(outcome.question, "Which account did you mean?")
        self.assertRegex(outcome.say, r"^I didn't search your mail")

    def test_a_real_answer_beside_the_promise_survives(self) -> None:
        self.stock()
        real = "Your Project sync is tomorrow at two."
        run_one = self.first("in:inbox newer_than:21d", say=f"{real} I'll look through your emails for the budget one.")
        outcome = self.make(plan_stream(run_one)).plan("when is my sync, and is there an email about it")
        self.assertTrue(outcome.say.startswith(real), outcome.say)
        self.assertNotIn("I'll look", outcome.say)               # the promise itself goes: nothing will follow it
        self.assertRegex(outcome.say, r"I didn't search your mail: the search is too broad[^.]*\)\.$")
        self.assertEqual(self.entries()[-1]["outcome"], "refused")

    def test_a_search_that_finds_nothing_does_not_leave_a_promise(self) -> None:
        run_one = self.first("in:inbox", say="Certainly, sir. I'll go through today's emails.")
        outcome = self.make(plan_stream(run_one)).plan("summarise my inbox from today")
        self.assertEqual(outcome.say, "I found no email matching that search.")
        self.assertEqual(len(self.reader.searches), 1)
        self.assertEqual(self.entries()[-1]["outcome"], "ok")    # it did search

    def test_a_gmail_failure_does_not_leave_a_promise(self) -> None:
        from briefing_reader.gmail import MailReadError

        self.reader.error = MailReadError("Gmail is limiting requests right now; try again later", status=429)
        run_one = self.first("in:inbox", say="Certainly, sir. I'll go through today's emails.")
        outcome = self.make(plan_stream(run_one)).plan("summarise my inbox from today")
        self.assertTrue(outcome.say.startswith("I couldn't search your mail"), outcome.say)

    def test_dropping_the_promise_keeps_the_rest_as_written(self) -> None:
        self.assertEqual(planner._without_promise("Lunch is at 2.30 p.m. I'll check your inbox. It's room 4.5."),
                         "Lunch is at 2.30 p.m. It's room 4.5.")

    def test_an_answer_that_promises_nothing_is_kept_and_still_says_the_mail_was_not_searched(self) -> None:
        self.stock()
        run_one = self.first("in:inbox newer_than:21d", say="Your Project sync is tomorrow at two.")
        outcome = self.make(plan_stream(run_one)).plan("when is my sync, and is there an email about it")
        self.assertRegex(outcome.say, r"^Your Project sync is tomorrow at two\. I didn't search your mail: the search is too")
        self.assertIn("too broad", outcome.message)
        self.assertEqual(self.entries()[-1]["outcome"], "refused")

    def test_a_promise_with_no_search_asked_for_is_not_the_answer(self) -> None:
        self.stock()
        run_one = dict(self.first("in:inbox"), gmail_searches=None, gmail_search=None,
                       say="Certainly, sir. I\u2019ll go through your emails.")
        outcome = self.make(plan_stream(run_one)).plan("go through my inbox")
        self.assertTrue(outcome.say.startswith("I didn't search your mail: ask again with"), outcome.say)
        self.assertEqual(self.reader.searches, [])

    def test_one_refused_and_one_empty_search_says_both(self) -> None:
        run_one = self.first("in:spam", "in:inbox", say="Certainly, sir. I'll go through today's emails.")
        outcome = self.make(plan_stream(run_one)).plan("summarise my inbox from today")
        self.assertTrue(outcome.say.startswith("I found nothing in the mail I could search, and one search did not run: "),
                        outcome.say)

    def test_what_is_only_a_promise(self) -> None:
        for say in ("Certainly, sir. I\u2019ll go through your emails.", "I'll summarise today's inbox.",
                    "Certainly, sir, right away. Let me fetch your messages.", "Checking your sent mail.",
                    "Certainly, I'll go through your emails from Dr. Smith, then see who hasn't answered.",
                    "Going through your inbox now.",
                    "Certainly, sir. I'll go through the mail you've sent from both accounts over the last three weeks, "
                    "then see who hasn't answered."):
            with self.subTest(say=say):
                self.assertEqual(planner._mail_promise(say), "only")

    def test_what_is_a_real_answer(self) -> None:
        for say in ("You have two unread messages, and I'll check the calendar for the 3 pm clash.",
                    "Ana replied yesterday that the budget is approved, so I'll look at the calendar next.",
                    "Let me check: your sync is at 3, and the thread with Ana is resolved.",
                    "I'll see you at the 2 pm sync; the message from Ben is about the agenda.",
                    "You have two unread messages, and I'll go through your inbox.",
                    "I'll check your mail, but your sync is at three.", "Let me know if you'd like a reply sent.",
                    "Reading the email from Ana, the deadline is Friday.", "At two."):
            with self.subTest(say=say):
                self.assertEqual(planner._mail_promise(say), "")
                self.assertEqual(planner._without_promise(say), say)

    def test_one_search_refused_and_another_ran_run_2_answers(self) -> None:
        self.stock()
        ask = self.make(plan_stream(self.first("in:spam", "in:sent")), plan_stream(self.SECOND))
        outcome = ask.plan(WAITING)
        self.assertEqual((outcome.runs, outcome.say), (2, "Here is the summary."))
        self.assertEqual(self.reader.searches, [f"in:sent {day(21)}"])
        self.assertIn("Jarvis didn't search your mail", outcome.message)              # the note names the refusal
        self.assertEqual(self.entries()[-1]["outcome"], "ok")

    def test_no_account_that_can_be_read_does_not_leave_a_promise_either(self) -> None:
        self.sources.accounts_list = [replace(account, read_mail="no (not set up)") for account in self.sources.accounts_list]
        # the planner is not offered a search then; one that asks for it anyway is not run and promises nothing
        self.stock()
        outcome = self.make(plan_stream(self.first("in:inbox", say="Certainly, I'll go through your emails."))).plan(INBOX_TODAY)
        self.assertEqual(self.reader.searches, [])
        self.assertTrue(outcome.say.startswith("I didn't search your mail"), outcome.say)
        self.assertEqual(self.entries()[-1]["outcome"], "refused")

    def test_a_card_with_no_readable_account_keeps_its_words(self) -> None:
        self.sources.accounts_list = [replace(account, read_mail="no (not set up)") for account in self.sources.accounts_list]
        briefing = BriefingContext(pending=(parse_action_line(BRIEFING_REPLY),))
        say = "I'll go ahead and draft the reply to Ana."
        run_one = {"say": say, "lines": [BRIEFING_REPLY]}
        outcome = self.make(plan_stream(run_one)).plan("reply to Ana's briefing item", briefing=briefing)
        self.assertEqual(outcome.say, say)
        self.assertEqual(self.entries()[-1]["outcome"], "ok")

    def test_matches_kept_back_are_never_told_as_no_email(self) -> None:
        self.stock(1)
        self.reader.threads["thr10000"] = mail_thread(0, sender="Google <no-reply@accounts.google.com>")
        outcome = self.make(plan_stream(self.first("in:inbox"))).plan(INBOX_TODAY)
        self.assertEqual(outcome.say, "I left out the emails that matched (account, security or payment mail).")

    def test_one_refused_and_one_failed_search_does_not_say_nothing_was_found(self) -> None:
        from briefing_reader.gmail import MailReadError

        self.reader.error = MailReadError("Gmail is limiting requests right now; try again later", status=429)
        outcome = self.make(plan_stream(self.first("in:spam", "in:inbox"))).plan(INBOX_TODAY)
        self.assertTrue(outcome.say.startswith("I didn't search your mail: "), outcome.say)
        self.assertNotIn("found nothing", outcome.say)
        self.assertEqual(self.entries()[-1]["outcome"], "refused")

    def test_the_sentence_is_worded_for_the_owner(self) -> None:
        self.assertEqual(not_searched_words("Jarvis didn't search your mail: the search is too broad (it needs a word)"),
                         "I didn't search your mail: the search is too broad (it needs a word).")
        self.assertEqual(not_searched_words("Jarvis couldn't read your work mail: sign in to the work account first"),
                         "I couldn't read your work mail: sign in to the work account first.")
        self.assertEqual(not_searched_words("Jarvis can't read work mail: add it"), "I can't read work mail: add it.")


class AgentsAndRulesStayWithoutDateSearchesTests(unittest.TestCase):
    def test_an_agent_task_refuses_a_date_only_search(self) -> None:
        bench = OwnerBench(self, "go through my inbox from today")
        bench.things.reader.found = ["thr1"]
        for words in ("in:inbox", "in:inbox after:2026/10/07", "in:sent newer_than:3d", "after:2026/10/07"):
            with self.subTest(words=words):
                result = bench.call("mail_search", words=words)
                self.assertTrue(result.is_error)
                self.assertEqual(result.code, owner.MAIL_REFUSED)
        self.assertEqual(bench.things.reader.searches, [])

    def test_the_agent_and_standing_groundings_never_allow_it(self) -> None:
        self.assertFalse(filters.grounding_of("anything from today").date_only)
        self.assertFalse(SearchGrounding().date_only)
        with self.assertRaises(QueryRefused):
            check_query("in:inbox after:2026/10/07", filters.grounding_of("my inbox from today"))
        with self.assertRaises(QueryRefused):
            check_query("in:inbox after:2026/10/07", mail.SearchGrounding(time=TimeRange(TODAY), synonyms=True,
                                                                          words=frozenset({"inbox", "today"})))

    def test_a_standing_filter_cannot_be_a_date(self) -> None:
        for query in ("in:inbox", "in:inbox after:2026/10/07", "in:inbox newer_than:1d", "after:2026/10/07"):
            with self.subTest(query=query), self.assertRaises(filters.FilterRefused):
                filters.check_filter(query, "tell me about my inbox from today")


class SecondReviewTests(unittest.TestCase):
    """The second cold review's sentences: a promise after any lead-in goes, a stated fact beside one stays."""

    def test_a_promise_after_a_lead_in(self) -> None:
        for say in ("Alright, I'll look through your emails.", "Got it, I'll go through your inbox.",
                    "No problem, I'll check your mail.", "Thank you, sir. Let me go through your inbox.",
                    "I'll go through your inbox, and list what is due.",
                    "I'll go through the mail you've sent, then see who is still waiting.",
                    "I'll check your inbox, sir, to see which are unread."):
            with self.subTest(say=say):
                self.assertEqual(planner._mail_promise(say), planner.PROMISE_ONLY)
                self.assertEqual(planner._without_promise(say).replace("Thank you, sir.", ""), "")

    def test_a_fact_in_a_later_clause_stays(self) -> None:
        for say in ("I'll go through your inbox, and Ana's reply says Friday works.",
                    "Let me check \u2014 your sync is at three.", "Let me check - the sync's at three.",
                    "I'll start with the Ana email, which says the budget is approved.",
                    "No, I'll check your inbox for it."):
            with self.subTest(say=say):
                self.assertEqual(planner._without_promise(say, any_work=True), say)

    def test_a_folder_word_in_odd_letters_is_not_sent_mail(self) -> None:
        with self.assertRaises(QueryRefused):
            check_query("in:\u017fent after:2026/10/07", SearchGrounding(words=frozenset()), date_only=True)


class ToldOnceTests(unittest.TestCase):
    """The window joins Jarvis's note and the answer: a search that gave nothing is told once, in the answer's words."""

    NOTE = "Jarvis didn't search your mail: the search is too broad"
    SAID = "I didn't search your mail: the search is too broad."

    def answer(self, say: str, message: str = NOTE, said: tuple[str, str] = (NOTE, SAID), **more) -> str:
        return AskController._answer(planner.AskOutcome(True, "ok", message, say=say, note_said=said, **more))

    def test_only_the_sentence(self) -> None:
        self.assertEqual(self.answer(self.SAID), self.SAID)

    def test_a_real_answer_beside_it_and_another_note_stay(self) -> None:
        self.assertEqual(self.answer("The sync is at three. " + self.SAID), self.SAID + " The sync is at three.")
        self.assertEqual(self.answer(self.SAID, self.NOTE + "; 2 lines left out"),
                         "I didn't search your mail: the search is too broad; 2 lines left out.")

    def test_a_question_is_still_asked(self) -> None:
        self.assertEqual(self.answer(self.SAID, question="Which week?"), self.SAID + " Which week?")

    def test_a_question_after_an_answer_that_asks_another_is_kept_and_the_same_one_is_asked_once(self) -> None:
        self.assertEqual(self.answer("Is it Ana? " + self.SAID, question="Which week?"),
                         self.SAID + " Is it Ana? Which week?")
        self.assertEqual(self.answer("Which week? " + self.SAID, question="Which week?"), self.SAID + " Which week?")

    def test_an_answer_without_the_sentence_keeps_the_note(self) -> None:
        self.assertEqual(self.answer("The sync is at three."), self.NOTE + ". The sync is at three.")
        self.assertEqual(self.answer("The sync is at three.", said=("", "")), self.NOTE + ". The sync is at three.")


# A range the owner states reaches every search of the Ask, wherever he put it (the live miss of 2026-12-21: the range
# opened the sentence, and the searches ran over all of the inbox).
T1_LEADING = ("last 2 weeks, give me the email addresses of everyone who emailed me about internships or jobs")
JOBS = "(internship OR job OR application OR interview OR recruiter OR offer)"


# The reviews' sentences (NOW is Wednesday 2026-10-07): a range is forced only in a few clear shapes ...
FORCED = {
    T1_LEADING: "after:2026/09/23",
    "last 2 weeks, who emailed me about internship deadlines": "after:2026/09/23",
    "Jarvis, last 2 weeks, who wrote about jobs": "after:2026/09/23",
    "past 3 days, what came in about jobs": "after:2026/10/04",
    "past 3 days: who wrote about jobs": "after:2026/10/04",
    "since Monday, who emailed me about jobs": "after:2026/10/05",
    "since yesterday, who wrote about jobs": "after:2026/10/06",
    "this week, who emailed me about jobs": "after:2026/10/05",
    "this week, emails about jobs": "after:2026/10/05",
    "yesterday, emails about jobs": "after:2026/10/06 before:2026/10/07",
    "yesterday - any emails about jobs": "after:2026/10/06 before:2026/10/07",
    "emails from the last 2 weeks about jobs": "after:2026/09/23",
    "emails from the last 2 weeks about the event": "after:2026/09/23",
    "job emails I got this week": "after:2026/10/05",
    "show me the last 2 weeks of emails": "after:2026/09/23",
    "who emailed me in the last 2 weeks about jobs": "after:2026/09/23",
    "go through my emails from the last 2 weeks": "after:2026/09/23",
    "my sent emails from the last 3 weeks": "after:2026/09/16",
    "emails I sent to the team today": "after:2026/10/07",
    "the emails I received since Monday": "after:2026/10/05",
    "what mail did I get yesterday": "after:2026/10/06 before:2026/10/07",
    "what came in yesterday": "after:2026/10/06 before:2026/10/07",
    "anything in the last 3 days about budgets": "after:2026/10/04",
    "today's job emails": "after:2026/10/07",
    "yesterday's emails about the budget": "after:2026/10/06 before:2026/10/07",
    "during the last month": "after:2026/09/07",
    "summarise my inbox from today": "after:2026/10/07",
    "who emailed me about jobs since yesterday": "after:2026/10/06",
    "who emailed me about jobs since last Monday": "after:2026/10/05",
    "find job emails, last 2 weeks": "after:2026/09/23",
    "show me job emails, in the last 2 weeks please": "after:2026/09/23",
    "emails about jobs and internships this week": "after:2026/10/05",
    "emails about jobs from the last 2 weeks": "after:2026/09/23",
    "find emails about jobs since Monday please": "after:2026/10/05",
    "any messages about the hoodie this week?": "after:2026/10/05",
    "show me my emails this week": "after:2026/10/05",
    "yesterday who emailed me about jobs": "after:2026/10/06 before:2026/10/07",
    "last 2 weeks who emailed me about internships": "after:2026/09/23",
    "in the last month who emailed me about jobs": "after:2026/09/07",
    "who emailed me about jobs yesterday": "after:2026/10/06 before:2026/10/07",
    "who emailed me about jobs in the last month": "after:2026/09/07",
    "who sent me something about jobs this week": "after:2026/10/05",
    "yesterday did anyone email me about class": "after:2026/10/06 before:2026/10/07",
    "who wrote to me yesterday": "after:2026/10/06 before:2026/10/07",
    "who messaged me about the trip in the last 3 days": "after:2026/10/04",
    "who mailed me today": "after:2026/10/07",
    "send me my emails from last week": "after:2026/09/30",
    "show me my emails from last week": "after:2026/09/30",
    "get me my emails from last week": "after:2026/09/30",
    "since Monday, send me the job emails": "after:2026/10/05",
    # dictated: the opening period runs into any starter, or ends in a full stop
    "last 2 weeks can you give me the email addresses of everyone who emailed me about internships or jobs":
        "after:2026/09/23",
    "Last 2 weeks. Who emailed me about jobs": "after:2026/09/23",
    "last week could you show me job emails": "after:2026/09/30",
    "last week please find my job emails": "after:2026/09/30",
    "last week give me the job emails": "after:2026/09/30",
    "last week get me the job emails": "after:2026/09/30",
    "last week tell me who emailed about jobs": "after:2026/09/30",
    "last week pull up the job emails": "after:2026/09/30",
    "last week are there any emails about jobs": "after:2026/09/30",
    "last week is there an email from the school": "after:2026/09/30",
    "last week has anyone emailed me about jobs": "after:2026/09/30",
    "last week do I have any job emails": "after:2026/09/30",
    "last week search my inbox for jobs": "after:2026/09/30",
    "last week check my email": "after:2026/09/30",
    "last week summarize my emails": "after:2026/09/30",
    "last week send me the job emails": "after:2026/09/30",
    "since last week, who emailed me about jobs": "after:2026/09/30",
    "since last month, who emailed me about jobs": "after:2026/09/07",
    "since last week who emailed me about jobs": "after:2026/09/30",
    # asking what he received
    "do I have any new emails from today": "after:2026/10/07",
    "did I get any emails about jobs in the last week": "after:2026/09/30",
    "have I gotten any emails from Ana this week": "after:2026/10/05",
    "send me all of the job emails from last week": "after:2026/09/30",
    "send me a list of everyone who emailed me about internships, last 2 weeks": "after:2026/09/23",
    "who has emailed me about jobs this week": "after:2026/10/05",
    "who's emailed me about jobs in the last month": "after:2026/09/07",
    "who\u2019s emailed me today": "after:2026/10/07",
    # asked yes / no (the fourth review): the subject emailed, wrote or replied to him
    "did anyone email me about jobs in the last month?": "after:2026/09/07",
    "did Ana email me in the last 2 weeks?": "after:2026/09/23",
    "has anyone emailed me in the last 2 weeks?": "after:2026/09/23",
    "did anyone reply to me in the last week?": "after:2026/09/30",
    "has my professor written to me since Monday?": "after:2026/10/05",
    "did anyone email me yesterday?": "after:2026/10/06 before:2026/10/07",
    "who messages me this week": "after:2026/10/05",
    "who e-mailed me today": "after:2026/10/07",
}
# ... and every other one is left to the planner: it asks to write, is about what he did or what the mail says, or is no
# listed shape.
NOT_FORCED = (
    "did Ana email me about the meeting today?",
    "did the recruiter email me about the interview yesterday?",
    "did I email Ana in the last week?",
    "have Ana email me the slides today",
    "did Ana promise to get back to me this week?",
    "did Ana say she'd email me today?",
    "have him send me the notes this week",
    "did Ana email me if she's free today?",
    "did Ana email me whether she can make it today?",
    "reply to Ana and tell her I can't make it today",
    "tell him I was sick last week",
    "today, email Ana that I'm running late",
    "Reply to Ana. I've been sick since Monday.",
    "email Ana about lunch today",
    "email Ana that I am sick today",
    "can you message Ben about the shift today",
    "send Ana an email about lunch today",
    "write Ana a note about the trip this week",
    "make a draft of an email to Ana today",
    "draft a note to Ana saying I was away in the last week",
    "forward Ana's email and tell him I got it yesterday",
    "show me emails from today and reply to the newest",
    "I sent my application yesterday, did they reply?",
    "I got sick yesterday",
    "I've been sick since Monday",
    "I was away in the last week",
    "show job emails except the ones I got today",
    "emails excluding today",
    "excluding today, who emailed me about jobs",
    "emails other than this week's",
    "emails older than the last month about jobs",
    "who do I need to reply to from the last 3 days",
    "what do I have to reply to today",
    "find the rent invoice for last month",
    "did anyone email about class today?",
    "the email about yesterday",
    "any emails about today",
    "find the email asking me to confirm today",
    "an email asking me to do something today",
    "is there an email about the plan for this week",
    "the event last week",
    "find the email about the event last week",
    "emails about the event this week",
    "the last day to drop a class",
    "emails about the last day to apply",
    "who emailed me about the last day to register",
    "the email about the last day to RSVP",
    "my flight last month",
    "did I get anything about my flight last month",
    "my final round interview today",
    "any emails about my final round interview today",
    "the career fair today",
    "did anyone email me about the career fair today",
    "find the email about my interview today",
    "which assignments are due this week",
    "this week, what's due?",
    "this week what's due",
    "what's due, this week",
    "the email about the last day of classes",
    "the email that says the office closes in the last week of term",
    "find the notes from last week's meeting",
    "when is the meeting I was told about yesterday",
    "find the email about the deadline, today",
    "did anyone email me about the payment last month",
    "what did Ana say about the budget yesterday",
    "what did I miss for the last 3 days",
    "who emailed me about interviews this week",
    "today any news about jobs",
    "any job news since today",
    "this week, which assignment deadlines were sent",
    "since Monday, what changed",
    # a statement, not a topic
    "emails saying the office was closed yesterday",
    "find the email about what happened yesterday",
    "emails I got about the sale that ended yesterday",
    "emails mentioning tomorrow or today",
    "find the email with the zoom link for today",
    "what emails do I need to answer today",
    "find the email and then forward it today",
    "who emailed me about the meeting today",
    "who emailed me about the invoice for last month",
    "who emailed me saying the office closed yesterday",
    "yesterday who did I email",
    "send Ana the emails from last week",
    "send me to the shop today",
    "yesterday what did Ana say about the budget",
    # a possessive period before a thing that happens or is due
    "pull up today's interview email",
    "find today's meeting email",
    "yesterday's meeting email",
    "this week's deadline emails",
    # what the mail is about happens or is due
    "emails about internships closing this week",
    "any emails about the meeting with Ana today",
    "find the email with the zoom link today",
    "who emailed me about the midterm this week",
    "any messages about the sale this week?",
    "who emailed me about the sale yesterday",
    "emails about jobs ending this week",
    "emails about jobs starting this week",
    "emails about jobs opening this week",
    "emails about offers expiring this week",
    "emails about internships coming up this week",
    "emails about jobs later this week",
    "emails about the final today",
    "emails about finals this week",
    "emails about office hours today",
    "emails about practice today",
    "emails about the ceremony today",
    "find the email with my boarding pass today",
    "emails regarding the midterm from Ana today",
    # write requests behind an adverb, "can you" or the period
    "can you just email Ana the resume today",
    "quickly email Ana the address today",
    "today can you email Ana the resume",
    "last week please just reply to Ana",
    "send me a draft of an email to Ana today",
    # left out
    "skip today's emails",
    "ignore today's emails",
    "show me my emails without today's emails",
)


class StatedRangeWordTests(unittest.TestCase):
    """NOW is Wednesday 2026-10-07."""

    def test_the_clear_shapes_force_their_range(self) -> None:
        for command, expected in FORCED.items():
            with self.subTest(command=command):
                span = mail_time_range(command, NOW)
                self.assertEqual(span.operators() if span else None, expected)

    def test_everything_else_forces_nothing(self) -> None:
        for command in NOT_FORCED:
            with self.subTest(command=command):
                self.assertIsNone(mail_time_range(command, NOW))

    def test_the_newest_list_takes_a_period_by_the_same_rule(self) -> None:
        for command in ("list my 5 newest emails from last week", "list my 5 newest emails since yesterday",
                        "list my 5 newest emails since last week", "list my 4 newest emails I got today",
                        "list my 5 newest emails, last 2 weeks", "yesterday show me my 3 newest emails"):
            with self.subTest(command=command):
                self.assertIsNotNone(newest_request(command))
                self.assertIsNotNone(mail_time_range(command, NOW))
        for command in ("list my 5 newest emails excluding today", "list my 5 newest emails about the event last week",
                        "list my 5 newest emails other than this week's"):
            with self.subTest(command=command):
                self.assertIsNone(newest_request(command))
                self.assertIsNone(mail_time_range(command, NOW))

    def test_a_newest_request_needs_no_shape_for_its_one_period(self) -> None:
        for command, expected in (("list my 5 newest emails today", "after:2026/10/07"),
                                  ("list my 5 newest emails yesterday", "after:2026/10/06 before:2026/10/07"),
                                  ("list my 5 newest emails this week", "after:2026/10/05"),
                                  ("list my 5 newest emails last week", "after:2026/09/30"),
                                  ("show my latest five emails today", "after:2026/10/07")):
            with self.subTest(command=command):
                self.assertIsNotNone(newest_request(command))
                self.assertEqual(time_range(command, NOW).operators(), expected)

    def test_a_search_of_dates_alone_is_seen_as_one(self) -> None:
        for query in ("newer_than:3d", "after:2026/10/01 before:2026/10/02", "newer_than:1d OR older_than:2d"):
            with self.subTest(query=query):
                self.assertTrue(only_dates(query))
        for query in ("", "in:inbox newer_than:3d", "job after:2026/10/01", 'after:2026/10/01 "odd'):
            with self.subTest(query=query):
                self.assertFalse(only_dates(query))


class StatedRangeSearchTests(PlannerTestCase):
    SECOND = {"say": "Here they are.", "lines": []}

    def setUp(self) -> None:
        super().setUp()
        self.sources.accounts_list = [
            AccountInfo("personal", "you@example.com", "yes", True, "yes", "America/Los_Angeles"),
            AccountInfo("work", "you@example.edu", "yes", True, "yes", "America/Los_Angeles")]
        self.personal = FakeReader("personal")
        self.sources.readers["personal"] = self.personal
        self.reader.threads.clear()
        self.reader.threads["thr10000"] = mail_thread(0)
        self.reader.found = ["thr10000"]

    def searched(self, command: str, *searches: tuple[str, str]) -> list[str]:
        """What Gmail was asked when run 1 planned ``searches`` (account, query) for ``command``."""
        self.reader.searches.clear()
        self.personal.searches.clear()
        first = {"say": "Looking.", "lines": [], "gmail_searches": [
            {"account": account, "query": query, "why": "asked"} for account, query in searches]}
        self.outcome = self.make(plan_stream(first), plan_stream(self.SECOND)).plan(command)
        self.assertTrue(self.outcome.ok, self.outcome)
        return self.personal.searches + self.reader.searches

    def test_the_newest_list_is_searched_with_its_period(self) -> None:
        for command in ("list my 5 newest emails today", "list my 5 newest work emails today"):
            with self.subTest(command=command):
                self.reader.searches.clear()
                self.personal.searches.clear()
                outcome = self.make().plan(command)
                self.assertTrue(outcome.ok, outcome)
                self.assertEqual(self.reader.searches, ["in:inbox after:2026/10/07"])

    def test_the_live_sentence_reaches_both_searches(self) -> None:
        query = f"in:inbox {JOBS}"                                   # no date, as the planner wrote it
        ran = self.searched(T1_LEADING, ("personal", query), ("work", query))
        final = f"({query}) after:2026/09/23"
        self.assertEqual(ran, [final, final])
        self.assertEqual(self.outcome.search, f"{final}; {final}")   # the "Mail search (...)" line shows it
        self.assertRegex(local_days(final), r" after:\d{9,}$")       # sent as this PC's midnight
        self.assertIn("Jarvis read all 1 matching thread.", self.stdin(1))

    def test_a_wider_narrower_or_other_planner_date_becomes_the_stated_one(self) -> None:
        for planned in ("job newer_than:2m", "job newer_than:3d", "job after:2020/01/01 before:2020/02/01", "job"):
            with self.subTest(planned=planned):
                self.assertEqual(self.searched(T1_LEADING.replace("internships or jobs", "a job"), ("work", planned)),
                                 ["job after:2026/09/23"])

    def test_a_closed_range_gets_both_ends(self) -> None:
        self.assertEqual(self.searched("yesterday, emails about jobs", ("work", "jobs")),
                         ["jobs after:2026/10/06 before:2026/10/07"])

    def test_a_search_of_the_planners_dates_alone_takes_the_stated_ones(self) -> None:
        self.assertEqual(self.searched("yesterday, what came in", ("work", "newer_than:60d")),
                         ["in:inbox after:2026/10/06 before:2026/10/07"])

    def test_the_latest_mail_search_takes_the_stated_range_too(self) -> None:
        command = "past 3 days, pull the to-dos out of my latest email that asks me to do something"
        ran = self.searched(command, (ALL_ACCOUNTS, RECENT_QUERY))
        final = ("in:inbox -category:promotions -category:social -category:updates -category:forums "
                 "after:2026/10/04")
        self.assertEqual(ran, [final, final])
        self.assertEqual((self.outcome.search, self.outcome.runs), (final, 2))

    def test_the_latest_mail_search_with_nothing_in_the_range_says_so_without_the_week(self) -> None:
        self.reader.found = []
        self.searched("yesterday, what is my latest email asking me", (ALL_ACCOUNTS, RECENT_QUERY))
        self.assertIn("in that period", self.outcome.message)
        self.assertNotIn("7 days", self.outcome.say + self.outcome.message)
        self.assertEqual(self.outcome.runs, 1)

    def test_the_latest_mail_search_that_read_only_the_newest_few_of_the_period_says_so(self) -> None:
        self.reader.threads.clear()
        for number in range(8):            # all automatic: none of the newest five is from a person
            data = mail_thread(number)
            data["messages"][0]["payload"]["headers"].append({"name": "Auto-Submitted", "value": "auto-generated"})
            self.reader.threads[data["id"]] = data
        self.reader.found = sorted(self.reader.threads)
        self.searched("past 3 days, what is my latest email asking me", (ALL_ACCOUNTS, RECENT_QUERY))
        self.assertIn(f"read only the newest {RECENT_MAX_IDS} of 8 emails in that period", self.outcome.message)
        self.assertNotIn("found no email", self.outcome.message)

    def test_the_latest_mail_search_whose_reads_all_failed_says_why(self) -> None:
        self.reader.threads.clear()
        self.reader.found = ["thr10000", "thr10001", "thr10002"]        # Gmail has none of them: every read fails
        self.searched("past 3 days, what is my latest email asking me", (ALL_ACCOUNTS, RECENT_QUERY))
        self.assertIn("couldn't read", self.outcome.message)
        self.assertNotIn("read only the newest", self.outcome.message)

    def test_words_for_someone_else_leave_the_planners_search_alone(self) -> None:
        self.assertEqual(self.searched("reply to Ana and tell her I can't make it today", ("work", "from:ana")),
                         ["from:ana"])
        self.assertEqual(self.searched("who emailed me about the last day to apply", ("work", "apply newer_than:2m")),
                         ["apply newer_than:2m"])

    def test_since_yesterday_keeps_today(self) -> None:
        self.assertEqual(self.searched("who emailed me about jobs since yesterday", ("work", "jobs")),
                         ["jobs after:2026/10/06"])

    def test_no_new_search_of_the_whole_inbox_without_mail_words(self) -> None:
        self.assertEqual(self.searched("since Monday, what changed", ("work", "newer_than:3d")), [])
        self.assertIn("too broad", self.outcome.message)

    def test_a_long_period_of_latest_mail_says_how_many_it_read(self) -> None:
        for number in range(8):
            self.reader.threads[f"thr{10000 + number}"] = mail_thread(number)
        self.reader.found = list(self.reader.threads)
        self.bulk("thr10001", "thr10003")
        command = "since Sept 1, pull the to-dos out of my latest email that asks me to do something"
        self.searched(command, ("work", RECENT_QUERY))
        self.assertEqual(self.outcome.runs, 2)
        self.assertIn(f"Jarvis read {RECENT_MAX_IDS - 2} of 6 matching threads; 2 more were automatic.", self.stdin(1))
        self.searched("my latest email that asks me to do something", ("work", RECENT_QUERY))   # no period: no note
        self.assertNotIn("matching thread", self.stdin(1))

    def bulk(self, *thread_ids: str) -> None:
        for thread_id in thread_ids:
            self.reader.threads[thread_id]["messages"][0]["payload"]["headers"].append(
                {"name": "List-Unsubscribe", "value": "<mailto:leave@list.example>"})

    def test_all_but_the_automatic_ones_read_is_said_so(self) -> None:
        for number in range(3):
            self.reader.threads[f"thr{10000 + number}"] = mail_thread(number)
        self.reader.found = list(self.reader.threads)
        self.bulk("thr10001")
        self.searched("since Sept 1, what is my latest email asking me to do", ("work", RECENT_QUERY))
        self.assertIn("Jarvis read all 2 matching threads; 1 more was automatic.", self.stdin(1))

    def test_no_stated_range_changes_nothing(self) -> None:
        self.assertEqual(self.searched("who emailed me about a job", ("work", "job newer_than:2m")),
                         ["job newer_than:2m"])
        self.assertEqual(self.searched("my latest email that asks me something", (ALL_ACCOUNTS, RECENT_QUERY)),
                         [RECENT_QUERY, RECENT_QUERY])


if __name__ == "__main__":
    unittest.main()
