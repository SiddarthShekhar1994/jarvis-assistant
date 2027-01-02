"""Tests for briefing_reader.ask.routes: the typed shortcuts that are not an Ask (memory, the day plan
and the meeting brief).

Every name and note is invented.
"""

from __future__ import annotations

import unittest

from briefing_reader.ask.routes import asks_what_i_owe, followups_again
from briefing_reader.ask.routes import (
    ROUTE_FOLLOWUPS,
    MEMORY_ROUTES,
    PART_AFTERNOON,
    PART_DAY,
    PART_EVENING,
    PART_MORNING,
    PART_TOMORROW,
    ROUTE_MEMORY_FORGET,
    ROUTE_MEMORY_SAVE,
    ROUTE_MEMORY_SHOW,
    ROUTE_NONE,
    ROUTE_PLAN,
    ROUTE_PREP,
    ROUTE_CODE,
    ROUTE_DESKTOP,
    ROUTE_SETTING,
    Route,
    RouteFlags,
    route,
)
from briefing_reader.desktop import settings_pick

ON = RouteFlags(memory=True)


class MemoryRouteTests(unittest.TestCase):
    def test_saves(self) -> None:
        cases = {
            "remember Ana is my project lead": "Ana is my project lead",
            "remember that Ana is my project lead": "Ana is my project lead",
            "jarvis, remember: I prefer mornings": "I prefer mornings",
            "Jarvis remember, gym on Tuesdays": "gym on Tuesdays",
            "please remember that Ben is the lab manager.": "Ben is the lab manager.",
            "REMEMBER THAT the lab opens at 9!": "the lab opens at 9!",
            "remember   that   Ana  leads": "Ana leads",
            "remember that that report is due Friday": "that report is due Friday",
            "remember the milk is in the fridge": "the milk is in the fridge",
        }
        for text, note in cases.items():
            with self.subTest(text=text):
                self.assertEqual(route(text, ON), Route(ROUTE_MEMORY_SAVE, note))

    def test_the_that_form_wins(self) -> None:
        found = route("remember that Ana is my project lead", ON)
        self.assertFalse(found.payload.casefold().startswith("that "))

    def test_never_a_note(self) -> None:
        for text in ("remember to call Ana", "remember when we met?", "remember what Ana said",
                     "remember that meeting we had?", "remember who organizes the sync",
                     "remember how to file the report", "remember whether Ana replied",
                     "remember if Ben said yes", "remember why we moved it", "remember where the lab is",
                     "remember which room it was", "remember", "remember that", "remember:", "remember:   ",
                     "web: remember that x", "do you remember the address?", "I remember Ana",
                     "remember Ana's number?"):
            with self.subTest(text=text):
                self.assertEqual(route(text, ON).kind, ROUTE_NONE)

    def test_forget(self) -> None:
        for text, words in (("forget that Ana is my lead", "Ana is my lead"), ("forget about Ana", "Ana"),
                            ("forget: gym", "gym"), ("Jarvis, please forget about the lab.", "the lab.")):
            with self.subTest(text=text):
                self.assertEqual(route(text, ON), Route(ROUTE_MEMORY_FORGET, words))
        for text in ("forget it", "forget", "forget that", "don't forget the report", "forget about"):
            with self.subTest(text=text):
                self.assertEqual(route(text, ON).kind, ROUTE_NONE)

    def test_show(self) -> None:
        for text in ("what do you remember?", "What do you remember", "show my memory", "show me my memory",
                     "show memory", "open memory", "jarvis, open memory.", "please show me memory!"):
            with self.subTest(text=text):
                self.assertEqual(route(text, ON), Route(ROUTE_MEMORY_SHOW))
        for text in ("what do you remember about Ana?", "show my memory of Friday", "open memory.json"):
            with self.subTest(text=text):
                self.assertEqual(route(text, ON).kind, ROUTE_NONE)

    def test_the_spec_must_not_match_list(self) -> None:
        for text in ("remember to call Ana", "remember when we met?", "remember what Ana said",
                     "remember that meeting we had?", "web: remember that x", "planet news",
                     "plan my day and email Ana", "prepare the report", "brief me on the news", "forget it"):
            with self.subTest(text=text):
                self.assertNotIn(route(text, ON).kind, MEMORY_ROUTES)

    def test_flags_off_is_a_normal_ask(self) -> None:
        for text in ("remember that Ana is my project lead", "forget about Ana", "what do you remember?"):
            with self.subTest(text=text):
                self.assertEqual(route(text, RouteFlags()).kind, ROUTE_NONE)
                self.assertEqual(route(text, RouteFlags(plan=True, prep=True, followups=True)).kind, ROUTE_NONE)
        self.assertEqual(route("", ON).kind, ROUTE_NONE)

    def test_repr_has_no_words(self) -> None:
        found = route("remember that Zq7 is my lead", ON)
        self.assertEqual(repr(found), "Route(memory_save)")
        self.assertNotIn("Zq7", repr(found))


PLAN_ON = RouteFlags(plan=True)
BOTH = RouteFlags(memory=True, plan=True)


class PlanRouteTests(unittest.TestCase):
    def test_plan_variants(self) -> None:
        cases = {
            "plan my day": (PART_DAY, ""), "plan today": (PART_DAY, ""), "Plan the rest of my day": (PART_DAY, ""),
            "plan the rest of today.": (PART_DAY, ""), "plan tomorrow": (PART_TOMORROW, ""),
            "plan my day tomorrow": (PART_TOMORROW, ""), "plan my morning": (PART_MORNING, ""),
            "plan my afternoon please": (PART_AFTERNOON, ""), "please plan my evening for me": (PART_EVENING, ""),
            "jarvis, plan my day!": (PART_DAY, ""),
            "plan my day, keep the afternoon free": (PART_DAY, "keep the afternoon free"),
            "plan my day: gym and reading": (PART_DAY, "gym and reading"),
            "plan tomorrow; lab report first": (PART_TOMORROW, "lab report first"),
            "PLAN MY AFTERNOON for me , gym": (PART_AFTERNOON, "gym"),
        }
        for text, (part, extra) in cases.items():
            with self.subTest(text=text):
                self.assertEqual(route(text, PLAN_ON), Route(ROUTE_PLAN, extra, part))
                self.assertEqual(route(text, BOTH).kind, ROUTE_PLAN)

    def test_never_a_plan(self) -> None:
        for text in ("planet news", "plan my day and email Ana", "plan a trip to Lisbon", "plan my day,",
                     "can you plan my day", "plan my week", "web: plan my day", "plan", "planning my day"):
            with self.subTest(text=text):
                self.assertEqual(route(text, PLAN_ON).kind, ROUTE_NONE)

    def test_the_flag_turns_it_off(self) -> None:
        self.assertEqual(route("plan my day", ON).kind, ROUTE_NONE)   # memory only
        self.assertEqual(route("plan my day", RouteFlags()).kind, ROUTE_NONE)

    def test_memory_still_wins_its_own_words(self) -> None:
        self.assertEqual(route("remember that I plan my day at 8", BOTH).kind, ROUTE_MEMORY_SAVE)
        self.assertEqual(repr(route("plan my day, Zq7", BOTH)), "Route(plan)")

    def test_prep_words_never_route_with_plan_alone(self) -> None:
        self.assertEqual(route("prep me for my 2 PM", PLAN_ON).kind, ROUTE_NONE)

    def test_part_words_match_dayplan(self) -> None:
        from briefing_reader.ask import dayplan

        self.assertEqual((PART_DAY, PART_MORNING, PART_AFTERNOON, PART_EVENING, PART_TOMORROW),
                         (dayplan.PART_DAY, dayplan.PART_MORNING, dayplan.PART_AFTERNOON, dayplan.PART_EVENING,
                          dayplan.PART_TOMORROW))


PREP_ON = RouteFlags(prep=True)
ALL_ON = RouteFlags(memory=True, plan=True, prep=True)


class PrepRouteTests(unittest.TestCase):
    def test_prep_variants(self) -> None:
        cases = {
            "prep me": "", "prepare me": "", "meeting prep": "", "jarvis, prep me!": "", "please prep me.": "",
            "prep me for my 2 PM": "my 2 PM", "prep me for my 2 PM.": "my 2 PM",
            "prepare me for Project sync": "Project sync", "prep me on the budget review": "the budget review",
            "prep me for my call with Ben": "my call with Ben", "brief me on my next meeting": "my next meeting",
            "brief me for the call": "the call", "brief me on my 2 pm": "my 2 pm",
            "brief me on my 14:00 meeting": "my 14:00 meeting", "Brief me on the next call": "the next call",
            "PREP ME FOR TOMORROW'S SYNC": "TOMORROW'S SYNC",
        }
        for text, target in cases.items():
            with self.subTest(text=text):
                self.assertEqual(route(text, PREP_ON), Route(ROUTE_PREP, target))
                self.assertEqual(route(text, ALL_ON).kind, ROUTE_PREP)

    def test_never_a_prep(self) -> None:
        for text in ("prepare the report", "brief me on the news", "prep the slides", "prepare me a coffee",
                     "brief me", "brief me about Ana", "can you prep me", "web: prep me", "prep me?",
                     "meeting prep notes", "prep", "preparation for the meeting"):
            with self.subTest(text=text):
                self.assertEqual(route(text, PREP_ON).kind, ROUTE_NONE)

    def test_the_spec_must_not_match_list(self) -> None:
        for text in ("remember to call Ana", "remember when we met?", "remember what Ana said",
                     "remember that meeting we had?", "web: remember that x", "planet news",
                     "plan my day and email Ana", "prepare the report", "brief me on the news", "forget it"):
            with self.subTest(text=text):
                self.assertEqual(route(text, ALL_ON).kind, ROUTE_NONE)

    def test_the_flag_turns_it_off(self) -> None:
        self.assertEqual(route("prep me", BOTH).kind, ROUTE_NONE)              # memory and plan only
        self.assertEqual(route("prep me", RouteFlags()).kind, ROUTE_NONE)

    def test_memory_and_plan_keep_their_words(self) -> None:
        self.assertEqual(route("remember that I prep me notes on Fridays", ALL_ON).kind, ROUTE_MEMORY_SAVE)
        self.assertEqual(route("plan my day, prep me for nothing", ALL_ON), Route(ROUTE_PLAN, "prep me for nothing",
                                                                                  PART_DAY))

    def test_repr_has_no_words(self) -> None:
        found = route("prep me for Zq7 Sync", PREP_ON)
        self.assertEqual(repr(found), "Route(prep)")


class FollowupsRouteTests(unittest.TestCase):
    FLAGS = RouteFlags(memory=True, plan=True, prep=True, followups=True)

    def test_followups_variants(self) -> None:
        for text in ("follow-ups", "followups", "my follow ups", "show me my follow-ups", "any follow-ups?",
                     "jarvis, any followups.", "what's waiting on me?", "what is waiting on me",
                     "what am I waiting on?",
                     "what am i waiting for", "who owes me?", "who owes me a reply?", "who owes me an answer"):
            with self.subTest(text=text):
                self.assertEqual(route(text, self.FLAGS).kind, ROUTE_FOLLOWUPS)

    def test_which_side_a_typed_question_asks_about(self) -> None:
        from briefing_reader.ask.routes import followups_asked
        from briefing_reader.followups import OWED, WAITING

        for side, texts in ((OWED, ("who am I still waiting on a reply from? check my sent emails from the last 3 weeks",
                                    "what am I waiting on?", "who owes me a reply?", "who hasn\u2019t replied to me",
                                    "who haven't replied to me", "what replies am I waiting for?")),
                            (WAITING, ("who do I owe a reply to?", "who do I still owe an answer",
                                       "what replies do I owe?", "who haven't I replied to?", "what's waiting on me?",
                                       "anyone I still need to reply to", "anyone waiting on me?")),
                            ("", ("any follow-ups?", "my follow-ups", "what follow-ups do I have?",
                                  "do I have any follow-ups?"))):
            for text in texts:
                with self.subTest(text=text):
                    self.assertEqual(route(text, self.FLAGS).kind, ROUTE_FOLLOWUPS)
                    self.assertEqual(followups_asked(text), side)

    def test_never_a_followups_route(self) -> None:
        for text in ("follow up with Ana", "remember to follow up", "what's waiting on Ana?", "who owes me money",
                     "web: any follow-ups?", "plan my day"):
            with self.subTest(text=text):
                self.assertNotEqual(route(text, self.FLAGS).kind, ROUTE_FOLLOWUPS)
        self.assertEqual(route("any follow-ups?", ALL_ON).kind, ROUTE_NONE)    # the flag off: a normal Ask

    def test_the_owners_own_ways_of_asking(self) -> None:
        for text in ("who am I waiting on?", "who am I still waiting on", "Who am I still waiting on a reply from?",
                     "who am I waiting on for a reply", "who am I waiting for a response from",
                     "who hasn't replied", "who hasn't replied to me?", "who hasn\u2019t replied to me",
                     "who haven't replied to me", "who hasnt answered", "who has not responded to me",
                     "who haven't I replied to?", "who have not I replied to", "who do I owe a reply",
                     "who do I owe a reply to?", "who do I still owe an answer", "what replies am I waiting for?",
                     "what responses am I waiting on", "what replies do I owe?", "who still owes me a reply?",
                     "who still owes me", "anyone I need to get back to?", "is there anyone I need to get back to",
                     "anyone I still need to reply to", "anyone waiting on me?", "my follow-ups", "my follow ups",
                     "what follow-ups do I have?", "what follow ups do I have", "do I have any follow-ups?",
                     "Jarvis, who am I waiting on"):
            with self.subTest(text=text):
                self.assertEqual(route(text, self.FLAGS).kind, ROUTE_FOLLOWUPS)

    def test_a_time_phrase_after_the_question_still_routes(self) -> None:
        for text in ("who am I still waiting on a reply from? check my sent emails from the last 3 weeks",
                     "who am I waiting on, last 3 weeks", "my follow-ups from last week", "any follow-ups since Monday?",
                     "who hasn't replied to me this week", "what follow-ups do I have today",
                     "who am I waiting on in the past 10 days please", "any follow-ups, now", "my follow-ups please"):
            with self.subTest(text=text):
                self.assertEqual(route(text, self.FLAGS).kind, ROUTE_FOLLOWUPS)

    def test_a_time_alone_right_after_a_followup_question_is_that_question_again(self) -> None:
        before = "do I owe anyone an email from the last 30 days?"
        after = RouteFlags(followups=True, followups_before=before)
        for text, days in (("what about the last 3 weeks?", 21), ("What about the last three weeks", 21),
                           ("and the last 2 weeks?", 14), ("ok, how about just last week?", 7), ("last 60 days", 60),
                           ("what about today?", 1), ("and since yesterday?", 2), ("what about from yesterday?", 2)):
            with self.subTest(text=text):
                self.assertEqual(route(text, after).kind, ROUTE_FOLLOWUPS)
                self.assertEqual(route(text, RouteFlags(followups=True)).kind, ROUTE_NONE)     # nothing before it
                self.assertEqual(route(text, RouteFlags(followups_before=before)).kind, ROUTE_NONE)     # the list is off
                again = followups_again(text, before)
                self.assertEqual(again, f"do I owe anyone an email, last {days} days")
                self.assertTrue(asks_what_i_owe(again))
        for text in ("what about Ana?", "what about the meeting last week?", "what did I do last week?", "what about it?",
                     "what about tomorrow?", "how was last week?", "thanks for today", "what now today?", "what about emails from Ana in the last 3 weeks?"):
            with self.subTest(text=text):
                self.assertEqual(route(text, after).kind, ROUTE_NONE)

    def test_drafting_and_sending_a_follow_up_stay_with_the_planner(self) -> None:
        for text in ("draft a short follow-up email to Ana about the lab budget",
                     "draft a follow-up email to Dr. Park",
                     "send a follow-up to Sam", "write a follow up to the recruiter",
                     "write a follow-up to the recruiter from last week", "email Ana a follow-up",
                     "my follow-ups with Ana", "any follow-ups from Ben", "follow-up email to Ana",
                     "who am I waiting on to approve the budget", "who hasn't replied about the budget?",
                     "who do I owe a reply to about the lab", "what replies am I waiting for from Ana",
                     "my follow-ups and email Ana", "who am I waiting on, then draft a nudge to Ana last week",
                     "anyone I need to get back to about rent"):
            with self.subTest(text=text):
                self.assertNotEqual(route(text, self.FLAGS).kind, ROUTE_FOLLOWUPS)



class WhatIOweRouteTests(unittest.TestCase):
    """2026-12-21: "do I owe anyone an email?" went to the planner and answered from the briefing."""

    FLAGS = RouteFlags(memory=True, plan=True, prep=True, followups=True, desktop=True, rules=True)
    OWE = ("do I owe anyone an email?", "Do I owe anyone a reply?", "do I still owe anybody a response",
           "do I owe someone an e-mail?", "do I owe anyone any emails?", "do I owe any replies?",
           "do I owe any messages to anyone", "who do I need to reply to?", "who do I still need to respond to",
           "who do I have to get back to?", "who should I reply to?", "who do I need to write back?",
           "who do I need to email back", "who do I owe an email?", "who do I owe a reply to?",
           "who do I still owe an answer", "what replies do I owe?", "who haven't I replied to?",
           "who haven\u2019t I replied to yet?", "who have I not got back to", "do I need to reply to anyone?",
           "do I have to get back to anybody", "anyone I still need to get back to?",
           "is there anyone I need to reply to", "anyone I owe a reply to?", "anyone I haven't replied to?",
           "jarvis, do I owe anyone an email?", "do I owe anyone an email from the last 2 weeks?",
           "who do I need to reply to, last 3 weeks", "who haven't I replied to since Monday?",
           "do I owe anyone a reply? check my sent emails from the last 2 weeks", "who do I need to reply to please",
           "any emails I need to reply to?", "what emails do I need to reply to?", "are there any messages I have to "
           "respond to?", "do I have to reply to anyone right now?", "whom do I need to reply to?",
           "whom do I owe a reply?", "do I owe anyone an email right now?")

    def test_questions_about_what_i_owe_take_the_list(self) -> None:
        for text in self.OWE:
            with self.subTest(text=text):
                self.assertEqual(route(text, self.FLAGS).kind, ROUTE_FOLLOWUPS)
                self.assertTrue(asks_what_i_owe(text))
        self.assertEqual(route("do I owe anyone an email?", RouteFlags(memory=True)).kind, ROUTE_NONE)  # flag off

    def test_drafting_money_and_named_people_are_not_taken(self) -> None:
        for text in ("do I owe Sam money", "do I owe anyone money?", "do I owe Sam an email?", "do I owe Sam a reply",
                     "reply to Sam's email", "draft a reply to Ana", "draft replies to anyone I owe",
                     "write back to Sam", "email Ana back", "who do I need to email about the event?",
                     "who do I need to email?", "who do I answer to?", "who should I reply to first and draft it",
                     "who do I need to reply to about the lab?", "do I owe anyone an email from Sam last week",
                     "do I owe anyone an email, then draft it", "do I need to reply to Sam?",
                     "what do I owe on my card?", "anyone I need to get back to about rent", "web: who do I owe an email",
                     "any emails I need to reply to from Sam?", "what emails do I need to reply to about rent?",
                     "do I owe Sam an email right now?", "what emails do I need to send?",
                     "whom do I need to email right now?"):
            with self.subTest(text=text):
                self.assertNotEqual(route(text, self.FLAGS).kind, ROUTE_FOLLOWUPS)

    def test_the_rest_of_the_list_questions_are_not_about_what_i_owe(self) -> None:
        for text in ("any follow-ups?", "what's waiting on me?", "who owes me a reply?", "who am I waiting on?",
                     "who hasn't replied to me?", "anyone waiting on me?", "what replies am I waiting for?",
                     "draft a reply to anyone I owe", "do I owe Sam money"):
            with self.subTest(text=text):
                self.assertFalse(asks_what_i_owe(text))


class CaptureRouteTests(unittest.TestCase):
    """Build plan item 3: "capture: <text>" is a capture of that text (always on); anything else stays as it was."""

    def test_capture_prefix(self) -> None:
        from briefing_reader.ask.routes import ROUTE_CAPTURE

        found = route("Capture:  Lab report due Friday 5 PM", RouteFlags())
        self.assertEqual((found.kind, found.payload), (ROUTE_CAPTURE, "Lab report due Friday 5 PM"))
        self.assertEqual(route("capture : remember that the exam is Monday", RouteFlags(memory=True)).kind,
                         ROUTE_CAPTURE)
        for text in ("capture", "capture:", "capture the flag", "what can you capture?", "please capture: x"):
            with self.subTest(text=text):
                self.assertNotEqual(route(text, RouteFlags()).kind, ROUTE_CAPTURE)
        self.assertNotIn("Lab", repr(found))


class SettingRouteTests(unittest.TestCase):
    """A Windows setting by recipe ("turn animations back on"): ROUTE_SETTING, always on (never gated on [desktop]) and
    checked before the desktop route; Route.payload is the recipe id and Route.part its value."""

    ASKS = ("turn animations back on", "Turn on the animation effects", "enable animations", "put the animations back on",
            "fix the animation effects", "Windows keeps disabling animation effects", "windows keeps turning off animations",
            "my animations are off", "my animations keep turning off", "Jarvis, please turn the animations back on.",
            "  turn   animations back on!  ")

    def test_the_owners_words_take_the_route_whatever_the_flags_say(self) -> None:
        every = RouteFlags(memory=True, plan=True, prep=True, followups=True, desktop=True, standing=True, briefing=True)
        for flags in (RouteFlags(), RouteFlags(desktop=True), every):
            for text in self.ASKS:
                with self.subTest(text=text, desktop=flags.desktop):
                    found = route(text, flags)
                    self.assertEqual((found.kind, found.payload, found.part), (ROUTE_SETTING, "animations", "on"))
        self.assertEqual(ROUTE_SETTING, "setting")
        self.assertEqual(repr(route("turn animations back on", RouteFlags())), "Route(setting)")

    PART4 = {"dark mode": ("theme", "dark"), "Jarvis, turn on light mode.": ("theme", "light"),
             "turn off light mode": ("theme", "dark"), "show file extensions": ("file_extensions", "show"),
             "hide the file name extensions": ("file_extensions", "hide"), "show hidden files": ("hidden_files", "show"),
             "show hidden files and folders": ("hidden_files", "show"), "show hidden items": ("hidden_files", "show"),
             "hide hidden files": ("hidden_files", "hide"), "keep the pc awake": ("keep_awake", "2"),
             "keep my laptop awake for three hours": ("keep_awake", "3"), "don't let the computer sleep": ("keep_awake", "2"),
             "stop the pc from sleeping": ("keep_awake", "2"), "keep the pc awake for an hour": ("keep_awake", "1"),
             "let the pc sleep again": ("keep_awake", "off"), "stop keeping the pc awake": ("keep_awake", "off")}

    def test_the_part_4_recipes_take_the_route_whatever_the_flags_say(self) -> None:
        every = RouteFlags(memory=True, plan=True, prep=True, followups=True, desktop=True, standing=True, briefing=True)
        for flags in (RouteFlags(), RouteFlags(desktop=True), every):
            for text, (recipe, value) in self.PART4.items():
                with self.subTest(text=text, desktop=flags.desktop):
                    found = route(text, flags)
                    self.assertEqual((found.kind, found.payload, found.part), (ROUTE_SETTING, recipe, value))

    def test_the_part_4_near_misses_are_not_taken(self) -> None:
        for text in ("dark", "what's dark mode", "dark mode is nice", "show file extensions and delete my files",
                     "turn on the dark", "stop the pc"):
            with self.subTest(text=text):
                self.assertNotEqual(route(text, RouteFlags(desktop=True)).kind, ROUTE_SETTING)
                self.assertNotEqual(route(text, RouteFlags()).kind, ROUTE_SETTING)
        # No recipe phrasing, but a settings ask: Claude only picks a recipe id (settings_pick; 20 hours -> "none").
        for text in ("keep the pc awake for 20 hours", "keep the pc awake for 0 hours", "keep awake"):
            with self.subTest(text=text):
                found = route(text, RouteFlags())
                self.assertEqual((found.kind, found.payload, found.part), (ROUTE_SETTING, settings_pick.PICK, ""))

    def test_the_part_4_words_do_not_steal_another_shortcut(self) -> None:
        self.assertEqual(route("capture: dark mode", RouteFlags()).kind, "capture")
        self.assertEqual(route("rule: show hidden files", RouteFlags(standing=True)).kind, "standing")
        self.assertEqual(route("remember that I like dark mode", ON).kind, ROUTE_MEMORY_SAVE)
        self.assertEqual(route("plan my day", PLAN_ON).kind, ROUTE_PLAN)
        self.assertEqual(route("turn the volume up", RouteFlags(desktop=True)).kind, ROUTE_DESKTOP)

    def test_it_does_not_need_the_desktop_flag(self) -> None:
        self.assertFalse(RouteFlags().desktop)
        self.assertEqual(route("fix the animations", RouteFlags()).kind, ROUTE_SETTING)
        self.assertEqual(route("fix the animations", RouteFlags(desktop=True)).kind, ROUTE_SETTING)   # before the desktop's

    def test_other_sentences_are_not_taken(self) -> None:
        for text in ("turn the volume up", "open my animations folder", "animations", "turn animations "
                     "back on and email Ana", "what are animation effects?", "remember that I turn animations back on"):
            with self.subTest(text=text):
                self.assertNotEqual(route(text, RouteFlags(desktop=True)).kind, ROUTE_SETTING)
                self.assertNotEqual(route(text, RouteFlags()).kind, ROUTE_SETTING)
        found = route("turn animations off", RouteFlags())         # no recipe turns them off: the picker says "none"
        self.assertEqual((found.kind, found.payload), (ROUTE_SETTING, settings_pick.PICK))
        self.assertEqual(route("turn the volume up", RouteFlags(desktop=True)).kind, ROUTE_DESKTOP)   # still the desktop's
        self.assertEqual(route("open my animations folder", RouteFlags(desktop=True)).kind, ROUTE_DESKTOP)
        self.assertEqual(route("open my animations folder", RouteFlags()).kind, ROUTE_NONE)
        self.assertEqual(route("remember that I turn animations back on", ON).kind, ROUTE_MEMORY_SAVE)

    def test_the_other_shortcuts_still_win_their_own_words(self) -> None:
        self.assertEqual(route("capture: turn animations back on", RouteFlags()).kind, "capture")
        self.assertEqual(route("rule: turn animations back on", RouteFlags(standing=True)).kind, "standing")
        self.assertEqual(route("plan my day", PLAN_ON).kind, ROUTE_PLAN)


class CodeRouteTests(unittest.TestCase):
    """"Jarvis codes for you": ROUTE_CODE, always on (never gated on [desktop]); Route.payload is the task as typed and
    Route.part the project's name words. Every name is invented."""

    ASKS = {
        "code: add dark mode to my planner app": ("add dark mode to my planner app", "planner"),
        "Code : fix the login bug": ("fix the login bug", ""),
        "jarvis, please code: rename the helper in my budget-tracker repo.": ("rename the helper in my budget-tracker repo",
                                                                              "budget-tracker"),
        "add dark mode to my planner app": ("add dark mode to my planner app", "planner"),
        "Fix the login bug in my planner project.": ("Fix the login bug in my planner project", "planner"),
        "update the readme in my cool_tool repo please": ("update the readme in my cool_tool repo please", "cool_tool"),
        "refactor the parser in my budget tracker website": ("refactor the parser in my budget tracker website",
                                                             "budget tracker"),
        "make the header sticky on my portfolio site, then run the tests": (
            "make the header sticky on my portfolio site, then run the tests", "portfolio"),
        "please write a test to my billing app": ("write a test to my billing app", "billing"),
    }

    def test_the_owners_words_take_the_route_whatever_the_flags_say(self) -> None:
        every = RouteFlags(memory=True, plan=True, prep=True, followups=True, desktop=True, standing=True, briefing=True)
        for flags in (RouteFlags(), RouteFlags(desktop=True), every):
            for text, (task, name) in self.ASKS.items():
                with self.subTest(text=text, desktop=flags.desktop):
                    found = route(text, flags)
                    self.assertEqual((found.kind, found.payload, found.part), (ROUTE_CODE, task, name))
        self.assertEqual(ROUTE_CODE, "code")
        self.assertEqual(repr(route("code: add dark mode to my planner app", RouteFlags())), "Route(code)")

    def test_other_sentences_are_not_coding(self) -> None:
        for text in ("add milk to my shopping list", "put it on my calendar", "make a note on my site",
                     "add an appointment to my planner", "open my planner app", "fix my planner app", "code",
                     "code:", "what is code: a poem?", "move the meeting to my other calendar",
                     "send the report to my project manager", "remove the event from my calendar", "update me on my app"):
            with self.subTest(text=text):
                self.assertNotEqual(route(text, RouteFlags(desktop=True)).kind, ROUTE_CODE)

    def test_the_other_shortcuts_still_win_their_own_words(self) -> None:
        self.assertEqual(route("capture: add dark mode to my planner app", RouteFlags()).kind, "capture")
        self.assertEqual(route("remember that I add dark mode to my planner app", ON).kind, ROUTE_MEMORY_SAVE)
        self.assertEqual(route("rule: add a label to my invoices", RouteFlags(standing=True)).kind, "standing")
        self.assertEqual(route("turn animations back on", RouteFlags()).kind, ROUTE_SETTING)
        self.assertEqual(route("plan my day", PLAN_ON).kind, ROUTE_PLAN)
        self.assertEqual(route("turn the volume up", RouteFlags(desktop=True)).kind, ROUTE_DESKTOP)

    def test_the_words_never_appear_in_the_repr(self) -> None:
        self.assertNotIn("planner", repr(route("add dark mode to my planner app", RouteFlags())))


if __name__ == "__main__":
    unittest.main()
