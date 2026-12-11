"""The "Next up" plan, part 3b: Later and Schedule of a NEXT UP row by typed or said words (next_up_say, NextUp.say, the Ask bar's gate).

Covered: the forms next_up_say reads (and the ordinary questions and sentences it leaves to Ask), the thing matched to ONE open row by
its own words (one, several, none), the time (tonight, tomorrow and its parts of the day, weekday names, "at 8", "8 PM", "this
weekend"; past, outside 7 AM-11 PM and beyond 7 days refused), and the app (AppHarness: Qt offscreen, fake calendars that only
record): a typed Schedule makes the same Calendar card the board's button makes (30 minutes for a survey, the row's Go link in the
notes, the calendar rule and the owner's rules decide: at once with an Undo, or waiting in Approvals), a typed Later hides the row
like the board's, "undo" takes the last of them back (typed only: voice never undoes), Notion is never written, and a handled phrase
makes no Claude run. Every name is made up."""

from __future__ import annotations

import types
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import actions, canvas_now, next_up_say, next_up_time
from briefing_reader.go_links import GoLinks
from briefing_reader.next_up_say import KIND_LATER, KIND_SCHEDULE, KIND_UNDO
from tests import test_calendar_auto as auto
from tests.test_next_up_later import PAGE, PAGE2, ScheduleFlowCase
from tests.ui_fakes import AppHarness, fonts, settle, wait_for

_app: QApplication | None = None

NOW = datetime(2026, 12, 10, 9, 41)                  # a Thursday
FORM = "https://forms.example.com/abc123/viewform"
DEMO = "https://forms.example.com/demo/viewform"
ROWS = [
    {"ref": "nt-" + PAGE, "text": "Fill the Fabrikam survey", "summary": "Survey link in the mail.", "link": FORM},
    {"ref": "nt-" + PAGE2, "text": "Lab write-up for Northwind class", "summary": "", "link": ""},
    {"ref": "ti-" + "a" * 20, "text": "Review the Contoso demo script", "summary": "", "link": DEMO},
    {"ref": "ti-" + "b" * 20, "text": "Fill the Harbor Lights survey", "summary": "", "link": ""},
]


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_next_up_say", "-platform", "offscreen"])
    fonts()


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute)


# --------------------------------------------------------------------------
class ParseTests(unittest.TestCase):
    def read(self, text: str) -> next_up_say.Said | None:
        return next_up_say.parse(text)

    def test_the_schedule_forms(self) -> None:
        for text, thing in (("I'll do the Fabrikam survey tonight at 8", "the fabrikam survey"),
                            ("i will do the Fabrikam survey tonight at 8.", "the fabrikam survey"),
                            ("do the lab write-up Saturday at 10", "the lab write-up"),
                            ("schedule the Contoso demo for tomorrow afternoon", "the contoso demo"),
                            ("Jarvis, please schedule the Contoso demo for tomorrow afternoon", "the contoso demo"),
                            ("block time for the lab write-up on Sunday at 3 pm", "the lab write-up"),
                            ("book the Contoso demo this evening", "the contoso demo"),
                            ("finish the Fabrikam survey at 8 tonight", "the fabrikam survey"),
                            ("I need to work on the lab write-up tomorrow at 2:30 PM", "the lab write-up")):
            found = self.read(text)
            self.assertIsNotNone(found, text)
            self.assertEqual((found.kind, found.thing), (KIND_SCHEDULE, thing), text)

    def test_the_later_forms(self) -> None:
        for text, thing, said in (("postpone the survey to tomorrow", "the survey", "tomorrow"),
                                  ("push the lab write-up to the weekend", "the lab write-up", "weekend"),
                                  ("push back the Contoso demo until Friday", "the contoso demo", "weekday"),
                                  ("later the Contoso demo", "the contoso demo", ""),
                                  ("snooze the Fabrikam survey", "the fabrikam survey", ""),
                                  ("remind me about the survey tonight", "the survey", "tonight"),
                                  ("remind me to do the lab write-up tomorrow morning", "the lab write-up", "tomorrow")):
            found = self.read(text)
            self.assertIsNotNone(found, text)
            self.assertEqual((found.kind, found.thing, found.when.day if found.when else ""), (KIND_LATER, thing, said), text)

    def test_undo(self) -> None:
        for text in ("undo", "Undo that", "undo it.", "take that back", "please undo"):
            self.assertEqual(self.read(text), next_up_say.Said(KIND_UNDO), text)

    def test_ordinary_words_are_left_to_ask(self) -> None:
        for text in ("what's due tomorrow?", "do I have a survey tonight?", "what should I do tonight", "do the survey",
                     "schedule", "schedule a meeting", "remind me about the survey", "remind me tomorrow at 9 am to stretch",
                     "open my gmail", "move the interview to Friday at 2", "reschedule the survey to tomorrow at 3",
                     "I'll do it tonight", "how do I do the survey tonight at 8?", "plan my day", "never book my mornings",
                     "", "   ", "do the survey 10", "do the survey tomorrow and thursday at 13 pm"):
            found = self.read(text)
            self.assertTrue(found is None or found.kind != KIND_SCHEDULE or found.when is not None, text)
            if text in ("do the survey 10", "do the survey tomorrow and thursday at 13 pm", "remind me about the survey"):
                self.assertIsNone(found, text)
            if text.endswith("?") or text in ("plan my day", "never book my mornings", "open my gmail", "", "   "):
                self.assertIsNone(found, text)

    def test_a_time_with_two_days_is_not_for_sure(self) -> None:
        self.assertIsNone(self.read("do the survey tonight at 8 tomorrow"))


class MatchTests(unittest.TestCase):
    def match(self, thing: str) -> list[str]:
        return [row["text"] for row in next_up_say.match_rows(thing, ROWS)]

    def test_one_clear_row(self) -> None:
        self.assertEqual(self.match("the fabrikam survey"), ["Fill the Fabrikam survey"])
        self.assertEqual(self.match("my lab write-up"), ["Lab write-up for Northwind class"])
        self.assertEqual(self.match("the contoso demo"), ["Review the Contoso demo script"])
        self.assertEqual(self.match("harbor lights survey"), ["Fill the Harbor Lights survey"])
        self.assertEqual(self.match("the fabrikam form"), ["Fill the Fabrikam survey"])        # (the other words decide: a kind word is not)

    def test_a_kind_word_alone_matches_every_row_that_has_it(self) -> None:
        self.assertEqual(self.match("the survey"), ["Fill the Fabrikam survey", "Fill the Harbor Lights survey"])
        self.assertEqual(self.match("surveys"), ["Fill the Fabrikam survey", "Fill the Harbor Lights survey"])

    def test_none_when_a_distinctive_word_is_missing(self) -> None:
        for thing in ("a meeting with dana", "the adatum report", "the fabrikam and adatum", "it", "the", "up", ""):
            self.assertEqual(self.match(thing), [], thing)

    def test_an_exact_title_wins_over_a_longer_one(self) -> None:
        rows = [{"ref": "ti-" + "c" * 20, "text": "Fabrikam survey"}, {"ref": "ti-" + "d" * 20, "text": "Fabrikam survey follow-up"}]
        self.assertEqual([row["text"] for row in next_up_say.match_rows("the fabrikam survey", rows)], ["Fabrikam survey"])
        self.assertEqual(len(next_up_say.match_rows("fabrikam", rows)), 2)


class TimeTests(unittest.TestCase):
    def resolve(self, text: str, now: datetime = NOW):
        found = next_up_say.parse(text)
        self.assertIsNotNone(found, text)
        return next_up_say.resolve_when(found.when, now, need_time=found.kind == KIND_SCHEDULE)

    def test_the_times_of_a_schedule(self) -> None:
        for text, expect in (("do the survey tonight at 8", at(10, 20)),
                             ("do the survey at 8 tonight", at(10, 20)),
                             ("do the survey tonight", at(10, 19)),
                             ("do the survey saturday at 10", at(12, 10)),
                             ("do the survey on saturday at 10 am", at(12, 10)),
                             ("do the survey sunday at 3 pm", at(13, 15)),
                             ("do the survey friday at 2", at(11, 14)),
                             ("do the survey tomorrow at 7", at(11, 7)),
                             ("do the survey tomorrow afternoon", at(11, 14)),
                             ("do the survey tomorrow morning", at(11, 9)),
                             ("do the survey tomorrow evening", at(11, 19)),
                             ("do the survey tomorrow at 2:30 pm", at(11, 14, 30)),
                             ("do the survey 8 pm tomorrow", at(11, 20)),
                             ("do the survey this weekend", at(12, 10)),
                             ("do the survey this weekend at 3 pm", at(12, 15)),
                             ("do the survey at 8", at(10, 20)),
                             ("do the survey at noon", at(10, 12)),
                             ("do the survey this afternoon", at(10, 14)),
                             ("do the survey thursday at 3 pm", at(10, 15))):
            got = self.resolve(text)
            self.assertEqual((got.at, got.error), (expect, ""), text)

    def test_the_times_of_a_later(self) -> None:
        self.assertEqual(self.resolve("postpone the survey to tomorrow").word, "tomorrow")
        self.assertEqual(self.resolve("push the survey to the weekend").word, "weekend")
        self.assertEqual(self.resolve("remind me about the survey tonight").word, "tonight")
        self.assertEqual(self.resolve("later the survey").word, "tonight")
        self.assertEqual(self.resolve("later the survey", at(10, 18, 30)).word, "tomorrow")
        self.assertEqual(self.resolve("postpone the survey until friday").at, at(11, 9))
        self.assertEqual(self.resolve("postpone the survey to tomorrow at 2 pm").at, at(11, 14))
        self.assertEqual(self.resolve("push the survey to saturday morning").at, at(12, 9))
        self.assertEqual(self.resolve("remind me about the survey tonight at 9").at, at(10, 21))
        self.assertIn("too late", self.resolve("remind me about the survey tonight", at(10, 19)).error)

    def test_a_time_in_the_past_outside_the_window_or_off_the_half_hour_is_a_line_not_an_action(self) -> None:
        for text, now, line in (("do the survey today at 9 am", NOW, next_up_say.PASSED),
                                ("do the survey tonight at 8", at(10, 21), next_up_say.PASSED),
                                ("do the survey at 6 am tomorrow", NOW, next_up_say.OUTSIDE),
                                ("do the survey tonight at 11:30 pm", NOW, next_up_say.OUTSIDE),
                                ("do the survey tomorrow at 11 pm", NOW, ""),
                                ("do the survey tomorrow at 8:15 pm", NOW, next_up_say.NOT_HALF),
                                ("do the survey tomorrow", NOW, next_up_say.NEEDS_TIME),
                                ("do the survey saturday", NOW, next_up_say.NEEDS_TIME),
                                ("do the survey tonight at 9 am", NOW, next_up_say.UNSURE),
                                ("do the survey saturday at 10", at(12, 12), next_up_say.TOO_FAR),
                                ("do the survey thursday at 9 am", NOW, next_up_say.TOO_FAR)):      # (next Thursday: 7 days)
            got = self.resolve(text, now)
            self.assertEqual(got.error, line, text)
            self.assertEqual(got.at is None, bool(line), text)

    def test_a_bare_hour_on_a_later_day_is_read_as_a_working_day_does(self) -> None:
        for text, hour in (("do the survey tomorrow at 7", 7), ("do the survey tomorrow at 11", 11), ("do the survey tomorrow at 12", 12),
                           ("do the survey tomorrow at 1", 13), ("do the survey tomorrow at 6", 18),
                           ("do the survey tomorrow at 6 am", 6)):
            got = self.resolve(text)
            self.assertEqual(got.at.hour if got.at else None, hour if hour != 6 else None, text)


class RowsTests(unittest.TestCase):
    def test_the_rows_are_the_open_ones_with_their_go_link_never_a_token(self) -> None:
        from tests.test_next_up import SURVEY, RundownItem, card, up  # noqa: F401

        links = GoLinks()
        mine = card("Fill the Fabrikam survey")
        store = SimpleNamespace(get=lambda _id: {"status": actions.STATUS_CREATED})
        item = RundownItem(key="k1", title="Fill the Fabrikam survey", why="Survey link in the mail.", link=SURVEY)
        rundown = SimpleNamespace(
            current=lambda _b: SimpleNamespace(items=(item,)),
            next_up_items=lambda made: [up(i.title, why=i.why, link=i.link or "", acts=("done",), token="0123abcd", key=i.key)
                                        for i in made.items],
            note_next_up=lambda *a: None)
        plan = SimpleNamespace(plan=lambda _hour24: next_up_time.Plan(None, datetime(2026, 11, 17, 10, 0)))
        host = SimpleNamespace(_actions=[mine], _merged_deadlines=[], _store=store, rundown=rundown, _briefing=object(),
                               _next_up_keys=None, next_up=plan)
        here = SimpleNamespace(host=host, desk=SimpleNamespace(go_links=links), _now=lambda: datetime(2026, 11, 17, 10, 0),
                               _hour24=lambda: False, _listed=frozenset())
        here._todos = lambda probe=False: canvas_now.NowController._todos(here, probe)  # noqa: SLF001
        rows = canvas_now.NowController.next_up_rows(here)
        self.assertEqual([row["text"] for row in rows], ["Fill the Fabrikam survey"])
        self.assertTrue(rows[0]["ref"])
        self.assertEqual(rows[0]["summary"], "Survey link in the mail.")
        self.assertTrue(rows[0]["link"].startswith("https://"), rows[0])
        self.assertFalse(here._listed)                                            # (a probe: nothing was noted)


# --------------------------------------------------------------------------
class SayCase(ScheduleFlowCase):
    """The app on fake calendars; the app's clock for the board is fixed at NOW (a Thursday, 9:41 AM)."""

    def go(self, *lines: str, **kw) -> None:
        super().go(*lines, **kw)
        patch = mock.patch.object(type(self.c), "_plan_now_wall", lambda _self: NOW)
        patch.start()
        self.addCleanup(patch.stop)

    def say(self, text: str, spoken: bool = False):
        return self.next_up.say(text, lambda: list(ROWS), spoken=spoken)

    def notion_calls(self) -> list:
        session = getattr(self.app.client, "session", None) or getattr(self.app.client, "_session", None)
        return list(getattr(session, "calls", []))


class SayScheduleTests(SayCase):
    def test_a_typed_schedule_is_the_boards_schedule_with_its_card_its_link_its_length_and_its_undo(self) -> None:
        self.go()
        before = self.notion_calls()
        reply = self.say("I'll do the Fabrikam survey tonight at 8")
        self.assertEqual(reply.text, "Done: Fill the Fabrikam survey, today 8 PM, on your calendar. Type undo to take it back.")
        card = self.ask()[0]
        self.assertEqual((card.kind, card.source, card.title), ("calendar", "ask", "Fill the Fabrikam survey"))
        self.assertEqual((card.start, card.end), (at(10, 20), at(10, 20, 30)))        # a survey: 30 minutes
        self.assertEqual((card.notes, card.recipients()), (FORM, ()))               # the row's Go link, no guests
        self.assertTrue(reply.toast.startswith("Adding to Google Calendar"), reply.toast)
        self.done(card)
        self.assertEqual([call[0] for call in self.writes(self.personal)], ["create"])
        self.assertIn(card.id, self.c._undos)
        self.assertEqual(self.next_up.plan().mark("nt-" + PAGE), ("✓ Today 8 PM", False))            # the row's mark, as the board's
        self.assertEqual(self.notion_calls(), before)                                       # Notion is never written
        self.assertFalse(any(item.kind == actions.TODO for item in self.c._actions))

    def test_the_other_phrase_forms_land_on_their_own_times_and_rows(self) -> None:
        self.go()
        cases = (("do the lab write-up Saturday at 10", "Lab write-up for Northwind class", at(12, 10), 60, "Saturday 10 AM"),
                 ("schedule the Contoso demo for tomorrow afternoon", "Review the Contoso demo script", at(11, 14), 60,
                  "tomorrow 2 PM"))
        for text, title, start, minutes, words in cases:
            reply = self.say(text)
            self.assertEqual(reply.text, f"Done: {title}, {words}, on your calendar. Type undo to take it back.", text)
            card = next(item for item in self.ask() if item.title == title)
            self.assertEqual((card.start, card.end - card.start), (start, timedelta(minutes=minutes)), text)
        self.assertEqual(next(item for item in self.ask() if "Contoso" in item.title).notes, DEMO)
        self.assertEqual(next(item for item in self.ask() if "Lab" in item.title).notes, "")

    def test_a_calendar_rule_that_makes_the_card_wait_says_so_and_nothing_is_written(self) -> None:
        self.extra = "\n[autonomy]\ncalendar = false\nrsvp = true\n"
        self.go()
        reply = self.say("do the lab write-up Saturday at 10")
        self.assertEqual(reply.text, "Okay: Lab write-up for Northwind class, Saturday 10 AM, is waiting for your OK in Approvals.")
        card = self.ask()[0]
        self.waits(card)
        self.assertEqual(self.writes(self.personal), [])
        self.assertEqual(self.next_up.plan().mark("nt-" + PAGE2), ("Sat 10 AM · waits", True))
        undo = self.say("undo")
        self.assertIn("still waiting in Approvals", undo.text)
        self.waits(card)                                                                  # undo never refused or approved it

    def test_the_owners_rule_leaves_a_morning_block_for_a_click(self) -> None:
        from briefing_reader import owner_rules

        self.go()
        self.c._rules.add(owner_rules.parse("never book my mornings"))
        reply = self.say("do the lab write-up tomorrow morning")
        self.assertIn("waiting for your OK in Approvals", reply.text)
        self.waits(self.ask()[0])

    def test_several_rows_get_a_line_naming_them_and_nothing_is_done(self) -> None:
        self.go()
        reply = self.say("I'll do the survey tonight at 8")
        self.assertEqual(reply.text, "Which one: Fill the Fabrikam survey or Fill the Harbor Lights survey? Say more of its name.")
        self.assertEqual((self.ask(), len(self.next_up.store)), ([], 0))
        many = [dict(ROWS[0], ref=f"ti-{number:020d}", text=f"Fill the Survey number {number} for Adatum") for number in range(5)]
        line = self.next_up.say("do the survey at 8 tonight", lambda: many).text
        self.assertTrue(line.startswith("Which one: Fill the Survey number 0 for Adatum, "), line)
        self.assertIn("and 2 more?", line)
        self.assertEqual(self.ask(), [])

    def test_no_row_is_an_ordinary_ask(self) -> None:
        self.go()
        for text in ("schedule a meeting with Dana", "what's due tomorrow?", "do the Adatum report tonight at 8",
                     "postpone the Adatum report", "undo", "tell me a joke"):
            self.assertIsNone(self.say(text), text)
        self.assertEqual((self.ask(), len(self.next_up.store)), ([], 0))

    def test_a_time_that_is_past_or_outside_the_window_is_a_line_and_no_card(self) -> None:
        self.go()
        for text, line in (("do the lab write-up today at 9 am", "That time has passed"),
                           ("do the lab write-up tomorrow at 6 am", "I only book between 7 AM and 11 PM"),
                           ("do the lab write-up tonight at 11:30 pm", "I only book between 7 AM and 11 PM"),
                           ("do the lab write-up tomorrow", "What time? Say, for example, tomorrow at 2 PM")):
            reply = self.say(text)
            self.assertEqual(reply.text, f"{line}, so nothing was done for Lab write-up for Northwind class.", text)
            self.assertEqual(reply.toast, "")
        self.assertEqual((self.ask(), len(self.next_up.store)), ([], 0))

    def test_undo_after_a_typed_schedule_is_the_cards_own_undo_and_voice_does_not_undo(self) -> None:
        self.go()
        self.say("do the lab write-up Saturday at 10")
        card = self.ask()[0]
        self.done(card)
        self.c._undos[card.id].shown -= 5                                                 # (past the double-click guard)
        spoken = self.say("undo", spoken=True)
        self.assertIn("a click, not voice", spoken.text)
        self.assertEqual([call[0] for call in self.personal.calls if call[0] == "undo_create"], [])
        reply = self.say("undo")
        self.assertEqual(reply.text, "Okay, taking Lab write-up for Northwind class off your calendar.")
        self.assertTrue(wait_for(lambda: card.id not in self.c._jobs, 10))
        settle()
        self.assertTrue(wait_for(lambda: any(call[0] == "undo_create" for call in self.personal.calls), 10))
        self.assertIsNone(self.next_up.plan().mark("nt-" + PAGE2))
        self.assertIsNone(self.say("undo"))                                               # used once: now an ordinary word

    def test_a_spoken_schedule_acts_the_same_and_points_at_the_click_for_undo(self) -> None:
        self.go()
        reply = self.say("do the lab write-up Saturday at 10", spoken=True)
        self.assertEqual(reply.text, "Done: Lab write-up for Northwind class, Saturday 10 AM, on your calendar. "
                                     "Undo is a click: press it on the card in Approvals.")
        self.assertEqual(len(self.ask()), 1)

    def test_undo_is_only_for_a_recent_one(self) -> None:
        self.go()
        clock = [0.0]
        self.next_up._clock = lambda: clock[0]
        self.say("postpone the lab write-up to tomorrow")
        clock[0] = next_up_say.UNDO_S + 1
        self.assertIsNone(self.say("undo"))
        self.assertTrue(self.next_up.plan().hidden("nt-" + PAGE2))


class SayLaterTests(SayCase):
    def test_a_typed_later_is_the_boards_later_with_its_store_its_toast_and_its_undo(self) -> None:
        self.go()
        before = self.notion_calls()
        reply = self.say("postpone the lab write-up to tomorrow")
        self.assertEqual(reply.text, "Okay, Lab write-up for Northwind class comes back tomorrow at 9 AM.")
        self.assertEqual(reply.toast, "Later: Tomorrow 9 AM")
        self.assertRegex(reply.undo, r"^u[0-9a-f]{12}$")
        self.assertTrue(self.next_up.plan().hidden("nt-" + PAGE2))
        self.assertEqual(self.next_up.store.label("nt-" + PAGE2), "Tomorrow 9 AM")
        self.assertEqual((self.ask(), self.writes(self.personal), self.notion_calls()), ([], [], before))
        self.assertTrue(self.next_up.undo(reply.undo))                                    # the toast's click works too
        self.assertFalse(self.next_up.plan().hidden("nt-" + PAGE2))

    def test_the_other_later_forms(self) -> None:
        self.go()
        cases = (("push the lab write-up to the weekend", "nt-" + PAGE2, "Saturday at 10 AM"),
                 ("later the Contoso demo", "ti-" + "a" * 20, "today at 7 PM"),
                 ("remind me about the Fabrikam survey tonight", "nt-" + PAGE, "today at 7 PM"),
                 ("snooze the Harbor Lights survey until friday", "ti-" + "b" * 20, "tomorrow at 9 AM"))
        for text, ref, words in cases:
            reply = self.say(text)
            self.assertTrue(reply.text.endswith(f"comes back {words}."), (text, reply.text))
            self.assertTrue(self.next_up.plan().hidden(ref), text)

    def test_a_later_that_is_not_possible_is_a_line_and_the_row_stays(self) -> None:
        self.go()
        evening = at(10, 19, 5)
        with mock.patch.object(type(self.c), "_plan_now_wall", lambda _self: evening):
            reply = self.say("remind me about the lab write-up tonight")
            self.assertEqual(reply.text, "Tonight is too late for that: say tomorrow, so nothing was done for Lab write-up for Northwind class.")
            self.assertFalse(self.next_up.plan().hidden("nt-" + PAGE2))

    def test_undo_brings_a_typed_later_back_at_once(self) -> None:
        self.go()
        self.say("postpone the lab write-up to tomorrow")
        spoken = self.say("undo", spoken=True)
        self.assertIn("a click, not voice", spoken.text)
        self.assertTrue(self.next_up.plan().hidden("nt-" + PAGE2))
        reply = self.say("undo that")
        self.assertEqual(reply.text, "Okay, Lab write-up for Northwind class is back on your list.")
        self.assertFalse(self.next_up.plan().hidden("nt-" + PAGE2))


# --------------------------------------------------------------------------
class GateCase(SayCase):
    """The app with Ask on (the planner is a FakeRunner with no runs queued: a run would fail the test)."""

    def make(self, *lines: str, personal_signed_in: bool = True) -> None:
        self.app = AppHarness(self, ask=True, lines=lines or self.lines, config_extra=self.extra)
        for calendar in self.app.calendars.values():
            calendar.stamps = True
        self.personal, self.work = self.app.calendars["personal"], self.app.calendars["work"]
        self.personal.signed_in = personal_signed_in
        self.c = self.app.c
        self.reading = self.c.window.reading


class FakeLook:
    """The new look as far as the typed words go: its desk (the rows and the toast); every other hook does nothing."""

    def __init__(self, desk) -> None:
        self.desk = desk

    def __getattr__(self, name: str):
        return lambda *args, **kw: None


class GateTests(GateCase):
    def desk(self):
        toasts: list[tuple[str, str]] = []
        refreshed: list[int] = []
        return types.SimpleNamespace(next_up_rows=lambda: list(ROWS), toast=lambda text, undo="": toasts.append((text, undo)),
                                     _refresh_now=lambda: refreshed.append(1), toasts=toasts, refreshed=refreshed)

    def test_the_ask_bar_takes_the_words_before_any_planner_run(self) -> None:
        self.go()
        desk = self.desk()
        look = FakeLook(desk)
        self.assertIsNotNone(self.c.ask._next_up_gate)
        with mock.patch.object(self.c, "look", look):
            self.c.ask.submit("postpone the lab write-up to tomorrow")
            self.c.ask.submit_spoken("do the Contoso demo Saturday at 10")
        self.assertTrue(self.next_up.plan().hidden("nt-" + PAGE2))
        card = self.ask()[0]
        self.assertEqual((card.title, card.start), ("Review the Contoso demo script", at(12, 10)))
        self.assertEqual([text for text, _undo in desk.toasts][0], "Later: Tomorrow 9 AM")
        self.assertEqual(len(desk.refreshed), 2)
        runner = self.app.factory.runner
        self.assertTrue(runner is None or runner.started == [])                          # no Claude run for a handled phrase
        shown = [text for _role, _when, text, _sub in self.reading.conversation.entries()]
        self.assertIn("postpone the lab write-up to tomorrow", shown)                      # YOU
        self.assertIn("Okay, Lab write-up for Northwind class comes back tomorrow at 9 AM.", shown)    # JARVIS

    def test_ordinary_words_are_not_taken(self) -> None:
        self.go()
        look = FakeLook(self.desk())
        with mock.patch.object(self.c, "look", look):
            for text in ("what's due tomorrow?", "schedule a meeting with Dana", "undo", "do the lab write-up"):
                self.assertFalse(self.c._next_up_say(text, False), text)
        self.assertEqual((self.ask(), len(self.next_up.store)), ([], 0))

    def test_no_board_means_no_rows_and_an_ordinary_ask(self) -> None:
        self.go()
        with mock.patch.object(self.c, "look", None):
            self.assertFalse(self.c._next_up_say("postpone the lab write-up to tomorrow", False))


if __name__ == "__main__":
    unittest.main()
