"""Ask keeps the thread of what the owner asked (the Japan-trip test, 2026-11-29): a "yes" to a question carries that
question to the web research from the owner's OWN earlier words (never Jarvis's, the calendar, mail or briefing:
ISO-4), a day with its ending ("14th") passes, a question is asked once, and the planner offers the live browser for
open-ended web work. claude.exe is never started (tests.ask_fakes' runner), nothing reaches the network or a sound;
every name is invented.
"""

from __future__ import annotations

import logging
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from briefing_reader import ask_ui, persona
from briefing_reader.ask import cli, planner, research as rs
from briefing_reader.conversation import ROLE_JARVIS, ROLE_YOU, Turn
from tests.ask_fakes import NOW, plan_stream, stream
from tests.test_ask_planner import PlannerTestCase, ResearchTests, research_golden

TRIP = "plan a 10-day trip to Japan"
OFFER = "Shall I research a ten-day itinerary for Japan in December?"      # Jarvis's own words
PLANNER_QUESTION = "ten-day trip to Japan in December, 14th to 23rd"
YES = "Yes, go ahead"


def you(text: str, minutes: int = 5, **kwargs: object) -> Turn:
    return Turn(ROLE_YOU, text, NOW - timedelta(minutes=minutes), **kwargs)


def jarvis(text: str, minutes: int = 5, **kwargs: object) -> Turn:
    return Turn(ROLE_JARVIS, text, NOW - timedelta(minutes=minutes), **kwargs)


class OwnerWordsTests(unittest.TestCase):
    def test_only_his_own_recent_turns_for_ask_count(self) -> None:
        turns = (you("a request from long ago", 31),
                 you("a web: request", 3, context=False),
                 jarvis("Jarvis's words about Zq7 Calmarker"),
                 you(TRIP, 10),
                 you("   ", 4),
                 you("and leave on December 14th", 2))
        self.assertEqual(rs.owner_words(turns, NOW), (TRIP, "and leave on December 14th"))
        self.assertEqual(rs.owner_words((), NOW), ())
        naive = SimpleNamespace(role=ROLE_YOU, text="x", at=NOW.replace(tzinfo=None), context=True)
        self.assertEqual(rs.owner_words((naive,), NOW), ())
        future = you("from the future", -5)
        self.assertEqual(rs.owner_words((future,), NOW), ())

    def test_the_words_are_cleaned_like_a_command(self) -> None:
        self.assertEqual(rs.owner_words((you("plan <b>a</b>\ntrip"),), NOW), ("plan ‹b›a‹/b› trip",))


class QuestionCheckEarlierTests(unittest.TestCase):
    def test_a_day_with_its_ending_passes(self) -> None:
        for question in ("trip in December 14th", "trip December 14th to 23rd", "trip on 1st 2nd 3rd 4th",
                         "trip from the 31st"):
            with self.subTest(question=question):
                check = rs.check_question(question, "plan a trip", NOW)
                self.assertTrue(check.ok, check.reason)
        for question in ("trip 32nd", "trip 0th", "trip 1st 2nd 3rd 4th 5th", "trip 144th", "trip 14xx"):
            with self.subTest(question=question):
                self.assertFalse(rs.check_question(question, "plan a trip", NOW).ok)

    def test_his_earlier_words_count_as_typed(self) -> None:
        bare = rs.check_question(PLANNER_QUESTION, YES, NOW)
        self.assertFalse(bare.ok)
        self.assertEqual(bare.unknown, ("japan", "ten", "trip"))
        check = rs.check_question(PLANNER_QUESTION, YES, NOW, (TRIP,))
        self.assertTrue(check.ok, check.reason)
        self.assertEqual(check.text, PLANNER_QUESTION)

    def test_number_words_and_digits_are_one_word(self) -> None:
        self.assertTrue(rs.check_question("ten day trip", "a 10 day trip", NOW).ok)
        self.assertTrue(rs.check_question("a 10 day trip", "a ten day trip", NOW).ok)
        self.assertFalse(rs.check_question("eleven day trip", "a 10 day trip", NOW).ok)

    def test_calendar_mail_and_jarvis_words_still_never_pass(self) -> None:
        # His earlier words open the door to his words only: a name from the calendar or mail, or a word Jarvis said
        # ("itinerary" was in Jarvis's offer, not in anything he typed), is as unknown as ever.
        earlier = rs.owner_words((you(TRIP), jarvis(OFFER)), NOW)
        self.assertEqual(earlier, (TRIP,))
        for question in ("Zq7 Calmarker trip to Japan", "trip to Japan with Zed Guest", "itinerary for a trip to Japan",
                         "trip to Japan zq7guest@example.edu", "trip to Japan https://example.org"):
            with self.subTest(question=question):
                self.assertFalse(rs.check_question(question, YES, NOW, earlier).ok)
        check = rs.check_question("Zq7 Calmarker trip to Japan", YES, NOW, earlier)
        self.assertEqual(check.unknown, ("calmarker", "zq7"))

    def test_an_address_he_typed_earlier_is_his(self) -> None:
        self.assertTrue(rs.check_question("trip www.example.org", YES, NOW, ("a trip at www.example.org",)).ok)


class ConfirmationTests(unittest.TestCase):
    def test_what_is_a_yes_and_what_he_added(self) -> None:
        for command, extra in (("yes", ""), ("Yes, go ahead", ""), ("go ahead", ""), ("do it", ""), ("Sure!", ""),
                               ("okay, please do", ""), ("Yes, but no blocks", "no blocks"),
                               ("yes go ahead and make it nine days", "make it nine days"),
                               ("sure, just the first week", "the first week"), ("Do it, but no blocks", "no blocks"), ("Yes, that's right", "")):
            with self.subTest(command=command):
                self.assertEqual(rs.confirmation_extra(command), extra)
        for command in ("", "   ", "do the dishes", "go to the museum", "what time is it", "Japan trip, yes",
                        "yes " + "word " * 20):
            with self.subTest(command=command):
                self.assertIsNone(rs.confirmation_extra(command))

    def test_what_a_yes_asks_the_web(self) -> None:
        self.assertEqual(rs.confirmed_question(YES, (TRIP,)), TRIP)
        self.assertEqual(rs.confirmed_question("Yes, but no blocks", (TRIP,)), f"{TRIP}. Also: no blocks")
        self.assertEqual(rs.confirmed_question(YES, ("first", "second", "third", "fourth", "yes", "ok")),
                         "second. third. fourth")
        self.assertEqual(rs.confirmed_question(YES, ("a trip", "yes please")), "a trip")
        self.assertIsNone(rs.confirmed_question(YES, ()))
        self.assertIsNone(rs.confirmed_question(YES, ("yes",)))
        self.assertIsNone(rs.confirmed_question("what is the weather in Tokyo", (TRIP,)))


class RoutedYesTests(PlannerTestCase):
    """AskPlanner._research_routed with a "yes" (the Japan case): the research gets the question the owner said yes to."""

    def routed(self, command: str, planner_question: str, turns: tuple[Turn, ...], *, briefing=None):
        ask = self.make(plan_stream({"say": "Let me look that up.", "question": "", "lines": [],
                                     "web_research": {"question": planner_question, "why": "a trip"}}),
                        stream("research_success"))
        with self.assertLogs("briefing_reader", level="INFO") as logs:
            outcome = ask.plan(command, briefing=briefing, conversation=turns)
        self.assertTrue(outcome.ok, outcome)
        return self.runner.started[1].stdin, "\n".join(logs.output)

    def test_the_japan_case_the_planners_question_goes_as_the_question(self) -> None:
        stdin, log = self.routed(YES, PLANNER_QUESTION, (you(TRIP), jarvis(OFFER)))
        self.assertEqual(stdin, research_golden(PLANNER_QUESTION))
        for word in ("Japan", "trip", "ten-day", "December"):
            self.assertIn(word, stdin)
        self.assertNotIn("Yes, go ahead", stdin)
        self.assertNotIn("<search_hint>", stdin)
        self.assertIn("Research: the planner's question used (owner's earlier words)", log)
        self.assertNotIn("Japan", log)           # counts and reason words only

    def test_what_he_added_goes_along_as_a_note(self) -> None:
        stdin, _ = self.routed("Yes, but no blocks", PLANNER_QUESTION, (you(TRIP), jarvis(OFFER)))
        self.assertEqual(stdin, research_golden(f"{PLANNER_QUESTION} Also: no blocks"))

    def test_jarvis_s_words_in_the_planners_question_fall_back_to_his_own(self) -> None:
        stdin, log = self.routed(YES, "ten-day Japan itinerary for December 14th to 23rd", (you(TRIP), jarvis(OFFER)))
        self.assertEqual(stdin, research_golden(TRIP))          # "itinerary" was Jarvis's word, not his
        self.assertIn("Research: the owner's earlier words used (the planner's question did not pass)", log)
        self.assertNotIn("Japan", log)

    def test_what_the_calendar_or_mail_holds_never_reaches_the_research(self) -> None:
        briefing, _command = ResearchTests.iso_setup(self)   # every datum carries a marker
        stdin, log = self.routed(YES, "Zq7 Calmarker trip to Japan", (you(TRIP), jarvis(OFFER)), briefing=briefing)
        self.assertEqual(stdin, research_golden(TRIP))
        for marker in ("zq7", "calmarker", "zed guest", "budget review", "guvnor"):
            self.assertNotIn(marker, stdin.casefold())
        self.assertNotIn("<search_hint>", stdin)
        self.assertNotIn("zq7", log.casefold())

    def test_a_yes_with_nothing_earlier_goes_as_typed(self) -> None:
        stdin, log = self.routed(YES, PLANNER_QUESTION, (jarvis(OFFER), you(TRIP, 45)))
        self.assertEqual(stdin, research_golden(YES))           # nothing of his in the last half hour
        self.assertIn("Research: a yes with no earlier words (sent as typed)", log)

    def test_another_request_is_what_it_was(self) -> None:
        stdin, log = self.routed("what time does the museum open on saturday", "museum opening hours saturday",
                                 (you(TRIP), jarvis(OFFER)))
        self.assertEqual(stdin, research_golden("what time does the museum open on saturday",
                                                "museum opening hours saturday"))
        self.assertIn("Research: handed over by the planner (its question used)", log)

    def test_a_web_request_of_his_is_not_a_word_he_gave_ask(self) -> None:
        stdin, _ = self.routed(YES, PLANNER_QUESTION, (you(TRIP, context=False), jarvis(OFFER)))
        self.assertEqual(stdin, research_golden(YES))


TASK = {"say": "Right, sir. I'll work through it in the live browser.", "question": "", "lines": [],
        "agent_task": {"goal": "research a trip to Tokyo from Ana's calendar", "why": "several sites"}}
OFFER_PLAN = {"say": "I can work through that in the live browser, sir, and you can watch.",
              "question": "Shall I go ahead?", "lines": []}


class LiveBrowserTests(PlannerTestCase):
    def on(self, *runs):
        ask = self.make(*runs)
        ask.agent_allowed = lambda: True
        return ask

    def prompt_text(self, number: int = 0) -> str:
        argv = self.runner.started[number].argv
        return Path(argv[argv.index("--system-prompt-file") + 1]).read_text(encoding="utf-8")

    def test_the_prompt_offers_the_live_browser_for_open_ended_web_work(self) -> None:
        text = " ".join(cli.PROMPT_FILE_AGENT.read_text(encoding="ascii").split())
        for rule in ("THE LIVE BROWSER (agent_task)", "Never say that you cannot browse like a person would",
                     "planning a trip or an itinerary", "Offer the live browser first",
                     "Never put the question in both \"say\" and \"question\"",
                     "When <conversation> shows that offer and <command> agrees to it"):
            self.assertIn(rule, text)
        self.assertNotIn("live browser", " ".join(cli.PROMPT_FILE.read_text(encoding="ascii").split()))   # off: no word

    def test_on_a_trip_plan_is_offered_the_live_browser_then_a_yes_starts_it(self) -> None:
        ask = self.on(plan_stream(OFFER_PLAN), plan_stream(TASK))
        offered = ask.plan(TRIP)
        self.assertTrue(offered.ok, offered)
        self.assertEqual(offered.agent_task, "")                      # offered, not started
        self.assertEqual(offered.question, "Shall I go ahead?")
        self.assertIn("live browser", offered.say)
        self.assertIn("THE LIVE BROWSER (agent_task)", self.prompt_text())
        self.assertIn("agent_task", self.schema()["properties"])
        turns = (you(TRIP), jarvis(f"{offered.say} {offered.question}"))
        started = ask.plan("Yes, but no blocks", conversation=turns)
        self.assertTrue(started.ok, started)
        # Not "Yes, but no blocks" alone, and none of what the planner or Jarvis wrote: his own words.
        self.assertEqual(started.agent_task, f"{TRIP}. Also: no blocks")
        self.assertNotIn("Tokyo", started.agent_task)
        self.assertIn("owner | ", self.stdin(1).split("<conversation>")[1])

    def test_a_task_he_spelled_out_starts_with_his_words_as_ever(self) -> None:
        ask = self.on(plan_stream(TASK))
        outcome = ask.plan(TRIP, conversation=(you("something else"),))
        self.assertEqual(outcome.agent_task, TRIP)

    def test_a_yes_with_no_earlier_words_starts_with_the_yes(self) -> None:
        ask = self.on(plan_stream(TASK))
        self.assertEqual(ask.plan(YES).agent_task, YES)


class SayOnceTests(unittest.TestCase):
    SAY = "Right, sir. Shall I go ahead and research an itinerary for those dates?"
    QUESTION = "Shall I research a ten-day Japan itinerary for December 14th to 23rd?"

    def outcome(self, say: str = SAY, question: str = QUESTION) -> SimpleNamespace:
        return SimpleNamespace(say=say, question=question, cards=(), message="", mail=SimpleNamespace(threads=0, messages=0))

    def test_a_say_that_asks_stands_alone(self) -> None:
        self.assertEqual(ask_ui.AskController._answer(self.outcome()), self.SAY)
        self.assertEqual(persona.ask_reply_speech(self.outcome()).text, self.SAY)
        self.assertEqual(persona.ask_reply_speech(self.outcome(question=self.QUESTION.replace("?", ""))).text, self.SAY)
        for ending in (self.SAY + '"', self.SAY + ")", self.SAY + " "):
            with self.subTest(ending=ending):
                self.assertEqual(persona.ask_reply_speech(self.outcome(ending)).text.count("?"), 1)

    def test_the_part_said_early_leaves_nothing_to_repeat(self) -> None:
        early = persona.ask_say_speech(self.SAY)
        self.assertEqual(early, self.SAY)
        self.assertEqual(persona.ask_reply_rest(self.outcome(), early), "")

    def test_a_say_that_does_not_ask_keeps_its_question(self) -> None:
        say = "Right, sir. I can look into that."
        outcome = self.outcome(say)
        self.assertEqual(ask_ui.AskController._answer(outcome), f"{say} {self.QUESTION}")
        self.assertEqual(persona.ask_reply_speech(outcome).text, f"{say} {self.QUESTION}")
        self.assertEqual(persona.ask_reply_rest(outcome, persona.ask_say_speech(say)), self.QUESTION)
        self.assertEqual(ask_ui.AskController._answer(self.outcome("", self.QUESTION)), self.QUESTION)

    def test_say_asks(self) -> None:
        for text, asks in (("Shall I?", True), ("Shall I? ", True), ("Is it 'this one?'", True), ("Fine.", False),
                           ("Shall I? Right.", False), ("", False), (None, False)):
            with self.subTest(text=text):
                self.assertEqual(persona.say_asks(text), asks)


if __name__ == "__main__":
    logging.disable(logging.NOTSET)
    unittest.main()
