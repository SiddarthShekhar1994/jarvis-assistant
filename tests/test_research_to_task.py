"""Chrome extension, the research hand-over: a routed web research whose page reads a site the owner named all turn
away (BBC and Reuters refuse Claude Code's WebFetch) hands the owner's own words to a task while the agent is on; the
task's browser reads in Jarvis's window and then, when that is turned away too, in the owner's own Chrome. Off, forced
("web: ..."), a site that one read did return, or a site he never named: the research answers as before.
claude.exe is never started (tests.ask_fakes.FakeRunner). Every value is invented."""

from __future__ import annotations

import unittest

from briefing_reader.ask import planner
from briefing_reader.ask.research import (
    FETCH,
    FOUND_OTHER,
    RESULT_DENIED,
    RESULT_ERROR,
    RESULT_OK,
    WebCall,
    WebLog,
    WebResult,
    site_name,
    turned_away,
)
from tests.ask_fakes import fetch_call, fetch_result, plan_stream, research_answer, research_stream
from tests.test_ask_planner import PlannerTestCase

BBC = "https://www.bbc.co.uk/news"
BBC_COM = "https://www.bbc.com/news"
MIRROR = "https://www.example-news.org/bbc-top-stories"
COMMAND = "top 3 headlines on bbc news"
WEB_PLAN = {"say": "Let me look.", "question": "", "lines": [],
            "web_research": {"question": "bbc news top headlines", "why": "today's news"}}
ANSWER = "I couldn't open that site's pages."
FAILED = "Request failed with status code 403"


def log_of(*steps: tuple[str, str]) -> WebLog:
    """A run's web log: one page read per (url, status)."""
    calls = tuple(WebCall(f"toolu_f{n}", FETCH, n, url=url, found_by=FOUND_OTHER) for n, (url, _) in enumerate(steps, 1))
    results = tuple(WebResult(f"toolu_f{n}", FETCH, status) for n, (_, status) in enumerate(steps, 1))
    return WebLog(calls=calls, results=results, fetches=len(steps))


def run_of(*reads: tuple[str, str]) -> list[str]:
    """A research run's lines: one page read per (url, error text or "" for a page that came back)."""
    events: list = []
    for number, (url, error) in enumerate(reads, 1):
        events += [fetch_call(f"toolu_f{number}", url), fetch_result(f"toolu_f{number}", url, error=error)]
    return research_stream(*events, research_answer(ANSWER, [], []))


class SiteNameTests(unittest.TestCase):
    def test_the_name_part_of_a_host(self) -> None:
        for url, name in ((BBC, "bbc"), (BBC_COM, "bbc"), ("https://reuters.com/world/", "reuters"),
                          ("https://www.reuters.com", "reuters"), ("https://uk.indeed.com/jobs?q=x", "indeed"),
                          ("https://news.example.ac.uk/a", "example"), ("https://192.168.1.4/", ""),
                          ("https://localhost/", ""), ("not a url", ""), ("https://[::1/", "")):
            with self.subTest(url=url):
                self.assertEqual(site_name(url), name)


class TurnedAwayTests(unittest.TestCase):
    def test_a_named_site_whose_every_read_failed(self) -> None:
        self.assertEqual(turned_away(log_of((BBC, RESULT_ERROR), (BBC_COM, RESULT_ERROR)), COMMAND), ("bbc",))

    def test_a_named_site_one_read_returned_is_not(self) -> None:
        self.assertEqual(turned_away(log_of((BBC, RESULT_ERROR), (BBC_COM, RESULT_OK)), COMMAND), ())

    def test_only_the_owner_s_whole_words_name_a_site(self) -> None:
        log = log_of((BBC, RESULT_ERROR))
        for words in ("top headlines today", "headlines on bbcnews", ""):
            with self.subTest(words=words):
                self.assertEqual(turned_away(log, words), ())
        self.assertEqual(turned_away(log, "Top 3 headlines on BBC.co.uk, please"), ("bbc",))

    def test_a_permission_refusal_is_not_a_site_turning_away(self) -> None:
        self.assertEqual(turned_away(log_of((BBC, RESULT_DENIED)), COMMAND), ())

    def test_another_site_that_failed_does_not_count(self) -> None:
        self.assertEqual(turned_away(log_of((MIRROR, RESULT_ERROR)), COMMAND), ())

    def test_short_names_never_match(self) -> None:
        self.assertEqual(turned_away(log_of(("https://x.ab/", RESULT_ERROR)), "x ab"), ())


class HandOverTests(PlannerTestCase):
    def on(self, ask: planner.AskPlanner) -> planner.AskPlanner:
        ask.agent_allowed = lambda: True
        return ask

    def test_a_named_site_that_turned_research_away_goes_to_a_task(self) -> None:
        ask = self.on(self.make(plan_stream(WEB_PLAN), run_of((BBC, FAILED), (BBC_COM, FAILED))))
        with self.assertLogs("briefing_reader", level="INFO") as logs:
            outcome = ask.plan(f" {COMMAND} ")
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual(outcome.agent_task, COMMAND)                 # the owner's words, as for the planner's own
        self.assertTrue(outcome.say.startswith("That site turned my web reader away"), outcome.say)
        self.assertEqual((outcome.runs, outcome.cards, outcome.research), (2, (), None))
        self.assertNotIn(ANSWER, outcome.say)
        text = "\n".join(logs.output)
        self.assertIn("Research: 1 named site(s) turned the page reader away; handed to a task", text)
        self.assertNotIn("bbc", text.casefold())                     # no site, no address, no words in the log

    def test_an_http_error_page_counts_too(self) -> None:
        events = [fetch_call("toolu_f1", BBC), fetch_result("toolu_f1", BBC, code=403, code_text="Forbidden")]
        ask = self.on(self.make(plan_stream(WEB_PLAN), research_stream(*events, research_answer(ANSWER, [], []))))
        self.assertEqual(ask.plan(COMMAND).agent_task, COMMAND)

    def test_off_the_research_answers_as_before(self) -> None:
        ask = self.make(plan_stream(WEB_PLAN), run_of((BBC, FAILED)))
        outcome = ask.plan(COMMAND)
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual(outcome.agent_task, "")
        self.assertIsNotNone(outcome.research)

    def test_a_site_one_read_returned_stays_research(self) -> None:
        ask = self.on(self.make(plan_stream(WEB_PLAN), run_of((BBC, FAILED), (BBC_COM, ""))))
        outcome = ask.plan(COMMAND)
        self.assertEqual(outcome.agent_task, "")
        self.assertIsNotNone(outcome.research)

    def test_a_site_the_owner_did_not_name_stays_research(self) -> None:
        ask = self.on(self.make(plan_stream(WEB_PLAN), run_of((MIRROR, FAILED))))
        outcome = ask.plan(COMMAND)
        self.assertEqual(outcome.agent_task, "")
        self.assertIsNotNone(outcome.research)

    def test_a_forced_research_is_never_handed_over(self) -> None:
        ask = self.on(self.make(run_of((BBC, FAILED))))
        outcome = ask.plan(f"web: {COMMAND}")
        self.assertEqual(outcome.agent_task, "")
        self.assertIsNotNone(outcome.research)


if __name__ == "__main__":
    unittest.main()
