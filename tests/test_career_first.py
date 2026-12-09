"""Tests for career first (career.py, rundown.ensure_career, the nudges): open Career to-dos of the Notion To-do's
database are never dropped from the rundown in a busy school week, stay while overdue, and are reminded of the day
before and on the due day. Every name here is invented. No model runs: Claude's answers are dicts parsed as the run's.
"""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from briefing_reader import career, rundown, todo_notion
from briefing_reader.agenda import Deadline
from briefing_reader.briefing_prefs import VERDICT_DONE, VERDICT_NOT_IMPORTANT, BriefingPrefs
from briefing_reader.models import BULLETED, HEADING, Briefing, FlatLine
from briefing_reader.notion_client import parse_header

NOW = datetime(2026, 12, 2, 7, 30)       # a Wednesday morning in finals week
TODAY = NOW.date()


def todo(title: str, due: date | None, *, kind: str = "Career", status: str = "Not started", do_only: bool = False,
         number: int = 1) -> todo_notion.NotionTodo:
    return todo_notion.NotionTodo(f"{number:032x}", title, status, due, kind=kind, do_date_only=do_only)


def days(offset: int) -> date:
    return TODAY + timedelta(days=offset)


def finals_page() -> Briefing:
    """A page of a busy finals week: six school deadlines within 48 hours, and the career section's own lines."""
    lines = [
        FlatLine(HEADING, "Updated: 2026-12-02 07:02 PST", 0, 0),
        FlatLine(HEADING, "Run: AM", 0, 0),
        FlatLine(HEADING, "Daily Briefing (auto)", 0, 1),
        FlatLine(HEADING, "School", 0, 2),
        FlatLine(HEADING, "Due", 0, 3),
        FlatLine(BULLETED, "MATH 10: Worksheet 41 due today 11:59 PM", 0),
        FlatLine(BULLETED, "MATH 10: Mock final 4 due today", 0),
        FlatLine(BULLETED, "CHEM 2: Lab report 11 due tomorrow", 0),
        FlatLine(BULLETED, "LING 5: Essay draft due tomorrow", 0),
        FlatLine(BULLETED, "CHEM 2: Pre-lab quiz due tomorrow", 0),
        FlatLine(BULLETED, "HIST 3: Reading response due today", 0),
    ]
    header, body = parse_header(lines)
    return Briefing("0" * 32, header, tuple(body), NOW)


CAREER_ROWS = (
    todo("Fabrikam: complete the Early Careers skills-based assessment", days(1), number=1),
    todo("Contoso: acknowledge the Anti-Nepotism Policy task in Workday (2027 Summer Intern)", days(2), number=2),
    todo("Northwind: complete the Applicant Nationality Questionnaire in Workday", days(2), number=3),
)


def request(rows: Any = CAREER_ROWS, *, now: datetime = NOW, prefs: Any = None) -> rundown.RundownRequest:
    return rundown.build_request(finals_page(), now=now, todos=rows, prefs=prefs)


def school_answer(**changes: Any) -> dict[str, Any]:
    """What a model gave in finals week before the fix: five school items, no career action."""
    items = [
        {"key": f"school {number}", "title": title, "why": "Due soon", "when": when, "kind": "school",
         "action_ref": "", "link": "", "lines": []}
        for number, (title, when) in enumerate((("MATH 10 Worksheet 41", "Today 11:59 PM"),
                                                ("MATH 10 Mock final 4", "Today"),
                                                ("CHEM 2 Lab report 11", "Tomorrow"),
                                                ("LING 5 Essay draft", "Tomorrow"),
                                                ("HIST 3 Reading response", "Today")), start=1)
    ]
    answer = {"say": "Good morning. Worksheet 41 is due tonight, mock final 4 today, the lab report and essay "
                     "tomorrow. More is on the board.",
              "items": items, "opportunities": [], "newsletters": [], "questions": []}
    answer.update(changes)
    return answer


def later_answer(**changes: Any) -> dict[str, Any]:
    """The same busy week with nothing due today: the homework is due tomorrow and on Thursday."""
    answer = school_answer(**changes)
    for item, when in zip(answer["items"], ("Tomorrow 11:59 PM", "Tomorrow", "Tomorrow", "Thu Dec 3", "Thu Dec 3")):
        item["when"] = when
    answer.setdefault("say", "Good morning. Worksheet 41 is due tomorrow night. More is on the board.")
    return answer


def claude(req: rundown.RundownRequest, answer: dict[str, Any]) -> rundown.Rundown:
    parsed = rundown.parse_answer(answer, req)
    assert parsed is not None
    return rundown.ensure_career(parsed, req)


def rundown_ui_acts(item: rundown.RundownItem) -> tuple[str, ...]:
    from briefing_reader import rundown_ui

    return rundown_ui.item_acts(item, None)


def titles(made: rundown.Rundown) -> list[str]:
    return [item.title for item in made.items]


def career_titles(made: rundown.Rundown) -> list[str]:
    return [item.title for item in made.items if item.kind == rundown.KIND_CAREER]


# --------------------------------------------------------------------------
# career.py
# --------------------------------------------------------------------------

class ActionsTests(unittest.TestCase):
    def test_only_open_career_rows_with_a_real_due_date_in_the_window(self) -> None:
        rows = (
            todo("Fabrikam: assessment", days(0), number=1),
            todo("Homework 3", days(0), kind="Homework", number=2),
            todo("LinkedIn check-in", days(0), do_only=True, number=3),          # a plan block, not a deadline
            todo("Contoso: interview prep", days(0), status="Done", number=4),
            todo("Old Corp: application", days(-8), number=5),                   # past the week the frame shows
            todo("Later Corp: application", days(3), number=6),                  # past the two days ahead
            todo("Tailspin: Workday task", days(-7), number=7),
            todo("Litware: form", days(2), status="In progress", number=8),
            todo("Undated: application", None, number=9),
        )
        kept = [row.title for row in career.actions(rows, TODAY)]
        self.assertEqual(kept, ["Fabrikam: assessment", "Tailspin: Workday task", "Litware: form"])

    def test_type_is_compared_without_case(self) -> None:
        self.assertTrue(career.is_action(todo("Fabrikam: assessment", TODAY, kind=" career ")))

    def test_weight(self) -> None:
        self.assertEqual(career.weight("Fabrikam: complete the skills-based assessment"), 0)
        self.assertEqual(career.weight("Contoso: acknowledge the policy task in Workday"), 0)
        self.assertEqual(career.weight("Revel: reply to the CEO or book the 30-min call"), 0)
        self.assertEqual(career.weight("Tailspin: submit the next-step form and a demo"), 0)
        self.assertEqual(career.weight("Litware: finish the Data Intern application"), 1)
        self.assertEqual(career.weight("Reply to Pat Example on LinkedIn"), 2)
        self.assertEqual(career.weight("Career Center: register for the card studio (optional)"), 3)

    def test_pick_upcoming_cards_and_one_overdue_card(self) -> None:
        rows = (
            todo("Reply to Pat Example on LinkedIn", days(1), number=1),
            todo("Litware: finish the application", days(2), number=2),
            todo("Revel: book the 30-min call", days(2), number=3),
            todo("Wingtip: complete the questionnaire", days(0), number=7),
            todo("Fabrikam: complete the assessment", days(-3), number=4),
            todo("Contoso: acknowledge the task in Workday", days(-2), number=5),
            todo("Tailspin: resubmit the application", days(-1), number=6),
        )
        ahead, behind = career.pick(rows, TODAY, 4)
        self.assertEqual([row.title for row in ahead], ["Wingtip: complete the questionnaire",
                                                        "Revel: book the 30-min call",
                                                        "Litware: finish the application"])
        self.assertEqual([row.title for row in behind], ["Contoso: acknowledge the task in Workday",
                                                         "Fabrikam: complete the assessment",
                                                         "Tailspin: resubmit the application"])

    def test_pick_a_lone_overdue_one_and_no_overdue(self) -> None:
        one = (todo("Fabrikam: complete the assessment", days(-3), number=1),
               todo("Litware: application", days(1), number=2))
        self.assertEqual([len(part) for part in career.pick(one, TODAY, 4)], [1, 1])
        ahead_only = tuple(todo(f"Org{n}: complete the assessment", days(n % 3), number=n) for n in range(1, 7))
        self.assertEqual([len(part) for part in career.pick(ahead_only, TODAY, 4)], [4, 0])
        self.assertEqual(career.pick(one, TODAY, 0), ([], []))

    def test_short_names_and_the_overdue_list(self) -> None:
        self.assertEqual(career.short_name("Fabrikam: complete the Early Careers skills-based assessment"),
                         "Fabrikam assessment")
        self.assertEqual(career.short_name("Contoso: acknowledge the Anti-Nepotism Policy task in Workday (2027"),
                         "Contoso Workday task")
        self.assertEqual(career.short_name("Northwind: complete the Applicant Nationality Questionnaire in Workday"),
                         "Northwind questionnaire")
        self.assertEqual(career.short_name("Reply to Pat Example (Litware) on LinkedIn"),
                         "Reply to Pat Example on LinkedIn")
        rows = [todo("Contoso: Workday task", days(-2)), todo("Fabrikam: assessment", days(-3)),
                todo("Litware: application", days(-1)), todo("Tailspin: form", days(-1))]
        self.assertEqual(career.overdue_list(rows, TODAY),
                         "Contoso Workday task, 2 days; Fabrikam assessment, 3 days; Litware application, 1 day; "
                         "and one more")
        self.assertEqual(career.overdue_list(rows[:1], TODAY), "Contoso Workday task, 2 days")

    def test_when_words_and_labels(self) -> None:
        self.assertEqual(career.when_words(todo("x y", days(0)), TODAY), "due today")
        self.assertEqual(career.when_words(todo("x y", days(1)), TODAY), "due tomorrow")
        self.assertEqual(career.when_words(todo("x y", date(2026, 12, 4)), TODAY), "due Friday")
        self.assertEqual(career.when_words(todo("x y", days(-1)), TODAY), "overdue 1 day")
        self.assertEqual(career.when_words(todo("x y", days(-4)), TODAY), "overdue 4 days")
        self.assertEqual(career.when_label(todo("x y", days(-4)), TODAY), "Overdue 4 days")
        self.assertEqual(career.when_label(todo("x y", days(0)), TODAY), "")

    def test_spoken_title(self) -> None:
        self.assertEqual(career.spoken_title("Contoso: acknowledge the Anti-Nepotism Policy task in Workday (2027 "
                                             "Summer Software Engineering Intern"),
                         "Contoso, acknowledge the Anti-Nepotism Policy task in Workday")
        self.assertEqual(career.spoken_title("Tailspin Talent: submit the next-step form and a 2-minute demo of "
                                             "something you built"), "Tailspin Talent, submit the next-step form")
        self.assertEqual(career.spoken_title("Fabrikam: complete the assessment"), "Fabrikam, complete the assessment")
        self.assertEqual(career.spoken_title("Revel: reply to Pat Example (CEO) or book the 30-min call"),
                         "Revel, reply to Pat Example")              # past 9 words: cut before "or"
        self.assertEqual(career.spoken_title("Litware: sign in to [litware.example](http://litware.example) today"),
                         "Litware, sign in to litware.example today")


# --------------------------------------------------------------------------
# The rundown: the request, the ranking, the post-check
# --------------------------------------------------------------------------

class RequestTests(unittest.TestCase):
    def test_career_rows_are_fenced_and_kept(self) -> None:
        req = request()
        self.assertEqual(len(req.career), 3)
        self.assertIn(f"<<<CAREER {req.nonce}>>>", req.prompt)
        self.assertIn("2026-12-03 | due tomorrow | Fabrikam: complete the Early Careers", req.prompt)
        self.assertIn("CAREER his open career to-dos", req.prompt)

    def test_no_career_rows_no_block_and_the_same_cache_key(self) -> None:
        bare = request(())
        self.assertNotIn("<<<CAREER", bare.prompt)
        self.assertNotIn("|career:", bare.cache_key)
        self.assertIn("|career:", request().cache_key)

    def test_a_ticked_row_changes_the_cache_key(self) -> None:
        done = (replace(CAREER_ROWS[0], status="Done"),) + CAREER_ROWS[1:]
        self.assertNotEqual(request().cache_key, request(done).cache_key)


class RankingTests(unittest.TestCase):
    def test_fallback_keeps_career_actions_in_a_busy_school_week(self) -> None:
        made = rundown.fallback_rundown(request())
        self.assertEqual(len(made.items), rundown.MAX_ITEMS)
        self.assertEqual(career_titles(made)[:3], [
            "Fabrikam: complete the Early Careers skills-based assessment",
            "Contoso: acknowledge the Anti-Nepotism Policy task in Workday",
            "Northwind: complete the Applicant Nationality Questionnaire in Workday"])
        self.assertIn("Fabrikam, complete the Early Careers skills-based assessment", made.say)

    def test_before_the_fix_the_same_week_left_them_out(self) -> None:
        """The cause, kept as a check: without the to-do rows the five slots are all school."""
        made = rundown.fallback_rundown(request(()))
        self.assertEqual({item.kind for item in made.items}, {rundown.KIND_SCHOOL})

    def test_claude_answer_without_career_gets_them_and_a_sentence(self) -> None:
        req = request()
        made = claude(req, later_answer())
        self.assertEqual(len(career_titles(made)), 3)
        self.assertEqual(len(made.items), rundown.MAX_ITEMS)
        self.assertTrue(made.say.startswith("Good morning. Career first: Fabrikam, complete the Early Careers"),
                        made.say)
        self.assertIn("Contoso, acknowledge the Anti-Nepotism Policy task in Workday, due Friday.", made.say)
        self.assertLessEqual(len(made.say.split()), rundown.SAY_WORD_CAP)

    def test_an_exam_due_within_a_day_stays_first(self) -> None:
        req = request()
        answer = later_answer()
        answer["items"][1].update(title="MATH 10 final exam", when="Today 2 PM")
        made = claude(req, answer)
        self.assertEqual(made.items[0].title, "MATH 10 final exam")
        self.assertEqual([item.kind for item in made.items[1:4]], [rundown.KIND_CAREER] * 3)

    def test_an_exam_first_then_what_is_due_today_then_career_due_later(self) -> None:
        """No room for both on cards of their own: the two due today share one card, and no career action is lost."""
        answer = school_answer()
        answer["items"][1].update(title="MATH 10 final exam", when="Today 2 PM")
        made = claude(request(), answer)
        self.assertEqual(titles(made), ["MATH 10 final exam", "Two due today",
                                        "Fabrikam: complete the Early Careers skills-based assessment",
                                        "Contoso: acknowledge the Anti-Nepotism Policy task in Workday",
                                        "Northwind: complete the Applicant Nationality Questionnaire in Workday"])
        self.assertEqual(made.items[1].lines, ("MATH 10 Worksheet 41 at 11:59 PM", "HIST 3 Reading response"))
        self.assertIn("Also due today: MATH 10 Worksheet 41 at 11:59 PM; HIST 3 Reading response.", made.say)

    def test_room_for_each_keeps_a_card_each_ahead_of_career_due_later(self) -> None:
        answer = school_answer()
        answer["items"][1].update(title="MATH 10 final exam", when="Today 2 PM")
        made = claude(request(CAREER_ROWS[:2]), answer)
        self.assertEqual(titles(made), ["MATH 10 final exam", "MATH 10 Worksheet 41", "HIST 3 Reading response",
                                        "Fabrikam: complete the Early Careers skills-based assessment",
                                        "Contoso: acknowledge the Anti-Nepotism Policy task in Workday"])

    def test_homework_is_outranked_but_fills_the_last_slots(self) -> None:
        made = claude(request(CAREER_ROWS[:1]), later_answer())
        self.assertEqual(made.items[0].kind, rundown.KIND_CAREER)
        self.assertEqual([item.kind for item in made.items[1:]], [rundown.KIND_SCHOOL] * 4)

    def test_career_takes_at_most_four_slots(self) -> None:
        rows = tuple(todo(f"Org{n}: complete the assessment", days(1), number=n) for n in range(1, 7))
        made = claude(request(rows), later_answer())
        self.assertEqual(len(career_titles(made)), career.SLOTS)
        self.assertEqual(made.items[-1].kind, rundown.KIND_SCHOOL)

    def test_the_models_own_item_is_kept_not_doubled(self) -> None:
        req = request()
        answer = school_answer()
        answer["items"].insert(0, {"key": "northwind questionnaire", "title": "Northwind Workday questionnaire",
                                   "why": "Applicant step", "when": "Fri Dec 4", "kind": "career",
                                   "action_ref": "", "link": "", "lines": []})
        answer["items"] = answer["items"][:5]
        answer["say"] = "Good morning. The Northwind Workday questionnaire is due Friday. Worksheet 41 is due tonight."
        made = claude(req, answer)
        northwind = [item for item in made.items if "Northwind" in item.title]
        self.assertEqual(len(northwind), 1)
        self.assertEqual(northwind[0].title, "Northwind Workday questionnaire")    # the model's words kept
        self.assertEqual(made.say.count("Northwind"), 1)                            # named once: no extra sentence

    def test_the_models_other_career_items_rank_above_school(self) -> None:
        answer = later_answer()
        answer["items"][4] = {"key": "litware hack invite", "title": "Litware HACK 48 invite", "why": "Reply",
                              "when": "", "kind": "career", "action_ref": "", "link": "", "lines": []}
        made = claude(request(CAREER_ROWS[:1]), answer)
        self.assertEqual([item.kind for item in made.items[:2]], [rundown.KIND_CAREER] * 2)
        self.assertEqual(made.items[1].title, "Litware HACK 48 invite")

    def test_cached_rundown_gets_the_career_actions_too(self) -> None:
        req = request()
        with tempfile.TemporaryDirectory() as folder:
            cache = rundown.RundownCache(Path(folder) / rundown.CACHE_FILE)
            cache.put(rundown.parse_answer(later_answer(), req))
            made = rundown.cached_rundown(req, cache)
        self.assertIsNotNone(made)
        self.assertEqual(len(career_titles(made)), 3)


class OverdueTests(unittest.TestCase):
    def test_overdue_career_tasks_stay_on_one_card_and_are_said_with_how_late(self) -> None:
        later = datetime(2026, 12, 6, 9, 0)            # Saturday: all three are past due, none done
        made = claude(request(now=later), school_answer())
        card = next(item for item in made.items if item.key == rundown.CAREER_GROUP_KEY)
        self.assertEqual(made.items[0], card)          # (no exam today, no upcoming career action)
        self.assertEqual((card.title, card.when, card.kind), ("Three career tasks overdue", "Overdue", "career"))
        self.assertEqual(card.lines, (
            "Contoso: acknowledge the Anti-Nepotism Policy task in Workday - overdue 2 days",
            "Northwind: complete the Applicant Nationality Questionnaire in Workday - overdue 2 days",
            "Fabrikam: complete the Early Careers skills-based assessment - overdue 3 days"))
        self.assertIn("Overdue career tasks: Contoso Workday task, 2 days; Northwind questionnaire, 2 days; and "
                      "Fabrikam assessment, 3 days.", made.say)
        self.assertTrue(card.is_group)
        self.assertEqual(rundown_ui_acts(card), ("done",))

    def test_the_overdue_card_is_never_removed_by_a_saved_answer(self) -> None:
        later = datetime(2026, 12, 6, 9, 0)
        with tempfile.TemporaryDirectory() as folder:
            prefs = BriefingPrefs(Path(folder) / "prefs.json")
            prefs.answer("three career tasks overdue", "Three career tasks overdue", VERDICT_NOT_IMPORTANT)
            made = rundown.make_rundown(request(now=later, prefs=prefs), ask_enabled=False)
        self.assertIn(rundown.CAREER_GROUP_KEY, [item.key for item in made.items])

    def test_a_lone_overdue_one_is_a_card_of_its_own(self) -> None:
        made = claude(request(CAREER_ROWS[:1], now=datetime(2026, 12, 6, 9)), school_answer())
        self.assertEqual((made.items[0].title, made.items[0].when),
                         ("Fabrikam: complete the Early Careers skills-based assessment", "Overdue 3 days"))
        self.assertIn("Fabrikam, complete the Early Careers skills-based assessment, overdue 3 days.", made.say)

    def test_a_backlog_of_overdue_ones_never_pushes_out_an_upcoming_one(self) -> None:
        backlog = tuple(todo(f"Org{n}: complete the assessment", days(-n), number=10 + n) for n in range(1, 7))
        made = claude(request(backlog + CAREER_ROWS), later_answer())
        names = [item.title for item in made.items]
        self.assertEqual(names[:4], ["Six career tasks overdue",
                                     "Fabrikam: complete the Early Careers skills-based assessment",
                                     "Contoso: acknowledge the Anti-Nepotism Policy task in Workday",
                                     "Northwind: complete the Applicant Nationality Questionnaire in Workday"])
        self.assertIn("Overdue career tasks: Org1 assessment, 1 day; Org2 assessment, 2 days; Org3 assessment, 3 days; "
                      "and three more.", made.say)

    def test_without_a_greeting_career_comes_first(self) -> None:
        made = claude(request(), later_answer(say="Worksheet 41 is due tomorrow. More is on the board."))
        self.assertTrue(made.say.startswith("Career first: Fabrikam"), made.say)

    def test_overdue_stays_until_a_week_then_the_frame_and_rundown_let_it_go(self) -> None:
        row = (todo("Fabrikam: complete the assessment", date(2026, 12, 3)),)
        self.assertEqual(len(career_titles(claude(request(row, now=datetime(2026, 12, 10, 9)), school_answer()))), 1)
        self.assertEqual(career_titles(claude(request(row, now=datetime(2026, 12, 11, 9)), school_answer())), [])

    def test_ticked_done_leaves_the_rundown(self) -> None:
        rows = (replace(CAREER_ROWS[0], status="Done"),)
        self.assertEqual(career_titles(claude(request(rows), school_answer())), [])

    def test_a_done_or_not_important_answer_dismisses_it(self) -> None:
        req = request()
        first = rundown.fallback_rundown(req)
        item = next(item for item in first.items if item.title.startswith("Fabrikam"))
        for verdict in (VERDICT_DONE, VERDICT_NOT_IMPORTANT):
            with tempfile.TemporaryDirectory() as folder:
                prefs = BriefingPrefs(Path(folder) / "prefs.json")
                prefs.answer(item.key, item.title, verdict)
                again = rundown.make_rundown(request(prefs=prefs), ask_enabled=False)
            self.assertNotIn(item.title, titles(again), verdict)
            self.assertEqual(len(career_titles(again)), 2, verdict)

    def test_spoken_overdue_item_in_the_template(self) -> None:
        item = rundown.RundownItem(key="fabrikam", title="Fabrikam assessment", when="Overdue 3 days")
        self.assertEqual(rundown._spoken_item(item), "Fabrikam assessment, overdue 3 days")


class DueTodayTests(unittest.TestCase):
    """Anything due today keeps its slot ahead of a career action due later (2026-12-08: the first career-first build
    traded a project due that night for three Workday tasks due on Thursday)."""

    DEC8 = datetime(2026, 12, 8, 16, 18)          # a Tuesday afternoon of finals week

    def dec8_rows(self) -> tuple[todo_notion.NotionTodo, ...]:
        thursday = date(2026, 12, 10)
        return (
            todo("Fabrikam: submit the engineering internship form and demo video", thursday, number=1),
            todo("Contoso: complete the online assessment", thursday, number=2),
            todo("Tailspin: reply to the recruiter with times for a call", thursday, number=3),
            todo("Northwind: complete the questionnaire in Workday", date(2026, 12, 4), number=4),
            todo("Litware: acknowledge the policy task in Workday", date(2026, 12, 4), number=5),
            todo("Wingtip: complete the skills-based assessment", date(2026, 12, 3), number=6),
        )

    def dec8_answer(self) -> dict[str, Any]:
        """Claude's Dec 8 answer, names invented: a project due tonight, an exam tomorrow morning, school and one
        career item later in the week."""
        rows = (("CS 11: Module 13 project", "Today 11:59 PM", "school"),
                ("MATH 10 final exam", "Tomorrow 10:45 AM", "school"),
                ("Fabrikam internship form and demo", "Tomorrow", "career"),
                ("CHEM 2: Lab report 12", "Thu Dec 10", "school"),
                ("Contoso online assessment", "Thu Dec 10", "career"))
        items = [{"key": title.casefold(), "title": title, "why": "Due soon", "when": when, "kind": kind,
                  "action_ref": "", "link": "", "lines": []} for title, when, kind in rows]
        return {"say": "Good afternoon. The Module 13 project is due tonight, the math final is tomorrow at 10:45, "
                       "then the Fabrikam form and the lab report.",
                "items": items, "opportunities": [], "newsletters": [], "questions": []}

    def test_dec8_the_project_due_tonight_keeps_its_slot(self) -> None:
        req = rundown.build_request(finals_page(), now=self.DEC8, todos=self.dec8_rows())
        made = claude(req, self.dec8_answer())
        names = titles(made)
        self.assertEqual(len(names), rundown.MAX_ITEMS)
        self.assertEqual(names[0], "MATH 10 final exam")                  # the exam within a day stays first
        self.assertIn("CS 11: Module 13 project", names)                  # due tonight: kept
        card = next(item for item in made.items if item.key == rundown.CAREER_GROUP_KEY)
        self.assertEqual(card.title, "Three career tasks overdue")         # every overdue one on its card
        self.assertLess(names.index("CS 11: Module 13 project"),
                        names.index("Fabrikam internship form and demo"))  # due today ahead of due Thursday
        self.assertEqual(len([item for item in made.items if item.kind == rundown.KIND_CAREER]), 3)
        self.assertIn("Module 13 project", made.say)

    def test_dec8_on_jarvis_own_ranking(self) -> None:
        lines = list(finals_page().lines) + [FlatLine(BULLETED, "CS 11: Module 13 project due today 11:59 PM", 0)]
        page = Briefing("0" * 32, finals_page().header, tuple(lines), self.DEC8)
        made = rundown.fallback_rundown(rundown.build_request(page, now=self.DEC8, todos=self.dec8_rows()))
        due_today = [item for item in made.items if item.when.startswith("Today")]
        self.assertTrue(any("Module 13" in item.title for item in made.items)
                        or any("Module 13" in line for item in due_today for line in item.lines), titles(made))
        self.assertIn(rundown.CAREER_GROUP_KEY, [item.key for item in made.items])
        self.assertIn("Module 13", made.say)

    def test_no_room_for_each_shares_one_card_and_none_is_dropped(self) -> None:
        rows = (todo("Fabrikam: complete the assessment", TODAY, number=1),
                todo("Contoso: complete the questionnaire in Workday", days(-2), number=2),
                todo("Northwind: acknowledge the policy task in Workday", days(-3), number=3))
        answer = school_answer()
        answer["items"][3]["when"] = "Today 5 PM"                    # four school items due today
        made = claude(request(rows), answer)
        self.assertEqual(len(made.items), rundown.MAX_ITEMS)
        self.assertTrue(made.items[0].title.startswith("Fabrikam"))   # the career action due today
        self.assertEqual(made.items[1].key, rundown.CAREER_GROUP_KEY)
        own = [item.title for item in made.items if item.kind == rundown.KIND_SCHOOL and not item.is_group]
        group = next(item for item in made.items if item.key == rundown.TODAY_GROUP_KEY)
        self.assertEqual(group.title, "Two more due today")
        self.assertEqual(len(own) + len(group.lines), 4)              # none of the four is dropped
        self.assertEqual(group.lines, ("LING 5 Essay draft at 5 PM", "HIST 3 Reading response"))
        self.assertTrue(group.is_group)
        self.assertEqual(rundown_ui_acts(group), ("done",))
        self.assertIn("Also due today:", made.say)

    def dec8_evening(self, answer: dict[str, Any], *, prefs: Any = None) -> rundown.Rundown:
        """Dec 8 at 6 PM, names invented: the model's answer left out all three of the page's deadlines due today."""
        evening = datetime(2026, 12, 8, 18, 9)
        deadlines = [Deadline("CS 11 Module 13 Reading", date(2026, 12, 8)),
                     Deadline("LING 5 Factchecking extra credit (optional)", datetime(2026, 12, 8, 23, 59)),
                     Deadline("CS 11 Module 13 Project", datetime(2026, 12, 8, 23, 59)),
                     Deadline("CHEM 2 quiz", datetime(2026, 12, 8, 9, 0)),               # already past
                     Deadline("LING 5 final exam and cheat sheet", datetime(2026, 12, 9, 10, 45))]
        req = rundown.build_request(finals_page(), deadlines=deadlines, now=evening, todos=self.dec8_rows(),
                                    prefs=prefs)
        return claude(req, answer)

    def evening_answer(self) -> dict[str, Any]:
        rows = (("LING 5 final and cheat sheet", "Tomorrow 10:45 AM", "school"),
                ("Overdue application tasks", "Overdue", "career"),
                ("Tailspin call", "Thu Dec 10", "career"),
                ("Fabrikam demo and Contoso assessment", "Thu Dec 10", "career"))
        items = [{"key": title.casefold(), "title": title, "why": "Due soon", "when": when, "kind": kind,
                  "action_ref": "", "link": "", "lines": []} for title, when, kind in rows]
        return {"say": "Your LING 5 final is tomorrow at 10:45, so finish the cheat sheet. Three career tasks are "
                       "overdue.", "items": items, "opportunities": [], "newsletters": [], "questions": []}

    def test_the_pages_deadlines_due_today_are_added_when_the_model_left_them_out(self) -> None:
        made = self.dec8_evening(self.evening_answer())
        self.assertEqual(made.items[0].title, "LING 5 final and cheat sheet")      # the exam within a day first
        group = next(item for item in made.items if item.key == rundown.TODAY_GROUP_KEY)
        self.assertEqual(group.title, "Three due today")
        self.assertEqual(group.lines, ("CS 11 Module 13 Reading", "LING 5 Factchecking extra credit (optional) at "
                                       "11:59 PM", "CS 11 Module 13 Project at 11:59 PM"))
        self.assertNotIn("CHEM 2 quiz", " ".join(group.lines))                 # its time has passed
        self.assertIn(rundown.CAREER_GROUP_KEY, [item.key for item in made.items])
        self.assertIn("Also due today: CS 11 Module 13 Reading;", made.say)
        self.assertIn("CS 11 Module 13 Project at 11:59 PM.", made.say)

    def test_a_quiz_due_tonight_from_the_page_is_first_and_said(self) -> None:
        evening = datetime(2026, 12, 8, 18, 9)
        req = rundown.build_request(finals_page(), now=evening, todos=self.dec8_rows(),
                                    deadlines=[Deadline("CHEM 2 pre-lab quiz", datetime(2026, 12, 8, 23, 59))])
        made = claude(req, self.evening_answer())
        self.assertEqual(made.items[0].title, "CHEM 2 pre-lab quiz")
        self.assertIn("CHEM 2 pre-lab quiz, today at 11:59 PM.", made.say)

    def test_a_long_list_due_today_is_counted_not_crowding_the_say(self) -> None:
        evening = datetime(2026, 12, 8, 18, 9)
        deadlines = [Deadline(f"HIST 3 reading {n}", datetime(2026, 12, 8, 23, 0)) for n in range(1, 9)]
        made = claude(rundown.build_request(finals_page(), now=evening, todos=self.dec8_rows(), deadlines=deadlines),
                      self.evening_answer())
        group = next(item for item in made.items if item.key == rundown.TODAY_GROUP_KEY)
        self.assertEqual(group.title, "Eight due today")
        self.assertEqual(len(group.lines), rundown.MAX_LINES)
        self.assertTrue(group.lines[-1].startswith("and five more: HIST 3 reading 4 at 11 PM;"), group.lines)
        self.assertIn("HIST 3 reading 4 at 11 PM; and four more on the deadline list.", made.say)
        self.assertLessEqual(len(made.say.split()), rundown.SAY_WORD_CAP)

    def test_a_page_deadline_the_model_has_is_not_doubled(self) -> None:
        answer = self.evening_answer()
        answer["items"][3] = {"key": "cs 11 module 13 project", "title": "CS 11 Module 13 project due tonight",
                              "why": "Due tonight", "when": "Today 11:59 PM", "kind": "school", "action_ref": "",
                              "link": "", "lines": []}
        made = self.dec8_evening(answer)
        text = " ".join(f"{item.title} {' '.join(item.lines)}" for item in made.items)
        self.assertEqual(text.count("Module 13 Project") + text.count("Module 13 project"), 1, titles(made))

    def test_a_page_deadline_answered_done_is_not_added(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            prefs = BriefingPrefs(Path(folder) / "prefs.json")
            for title in ("CS 11 Module 13 Reading", "LING 5 Factchecking extra credit (optional)",
                          "CS 11 Module 13 Project"):
                prefs.answer(rundown.normalise_key(title), title, VERDICT_DONE)
            made = self.dec8_evening(self.evening_answer(), prefs=prefs)
        self.assertNotIn(rundown.TODAY_GROUP_KEY, [item.key for item in made.items])
        self.assertFalse(any("Module 13" in item.title for item in made.items))

    def test_the_shared_card_is_never_removed_by_a_saved_answer(self) -> None:
        item = rundown.RundownItem(key=rundown.TODAY_GROUP_KEY, title="Two more due today", when="Today")
        with tempfile.TemporaryDirectory() as folder:
            prefs = BriefingPrefs(Path(folder) / "prefs.json")
            prefs.answer("two more due today", "Two more due today", VERDICT_NOT_IMPORTANT)
            made = rundown.apply_prefs(rundown.Rundown(say="", items=(item,)), prefs)
        self.assertEqual([kept.key for kept in made.items], [rundown.TODAY_GROUP_KEY])


# --------------------------------------------------------------------------
# Nudges
# --------------------------------------------------------------------------

class NudgeTests(unittest.TestCase):
    def test_day_before_and_due_day_once_each(self) -> None:
        rows = (todo("Fabrikam: complete the assessment", days(1), number=1),
                todo("Contoso: Workday task", days(0), number=2),
                todo("Northwind: application", days(2), number=3),
                todo("Homework 3", days(0), kind="Homework", number=4),
                todo("Litware: questionnaire", days(-1), number=5))
        sent: set[str] = set()
        nudges = career.due_nudges(rows, TODAY, sent)
        self.assertEqual([(nudge.row.title, nudge.phase) for nudge in nudges],
                         [("Contoso: Workday task", career.PHASE_DAY),
                          ("Fabrikam: complete the assessment", career.PHASE_EVE)])
        sent.update(nudge.key for nudge in nudges)
        self.assertEqual(career.due_nudges(rows, TODAY, sent), [])
        tomorrow = career.due_nudges(rows, days(1), sent)
        self.assertEqual([(nudge.row.title, nudge.phase) for nudge in tomorrow],
                         [("Fabrikam: complete the assessment", career.PHASE_DAY),
                          ("Northwind: application", career.PHASE_EVE)])

    def test_lines(self) -> None:
        one = career.due_nudges((todo("Fabrikam: complete the assessment", days(1)),), TODAY, ())
        self.assertEqual(career.nudge_line(one), "Career: Fabrikam, complete the assessment is due tomorrow, sir.")
        many = career.due_nudges(tuple(todo(f"Org{n}: assessment", days(0), number=n) for n in range(1, 5)), TODAY,
                                 ())
        self.assertEqual(career.nudge_line(many, ""),
                         "Four career tasks are due today: Org1, assessment, Org2, assessment and two more.")
        self.assertEqual(career.nudge_line([]), "")

    def test_ledger_keeps_what_was_sent_across_a_restart(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / career.NUDGE_FILE
            ledger = career.NudgeLedger(path)
            ledger.mark(["a|2026-12-03|eve"], TODAY)
            self.assertIn("a|2026-12-03|eve", career.NudgeLedger(path))
            self.assertNotIn(b"\r", path.read_bytes())
            later = career.NudgeLedger(path)
            later.mark(["b|2027-01-20|day"], date(2027, 1, 20))          # 30 days on: the old key goes
            self.assertNotIn("a|2026-12-03|eve", career.NudgeLedger(path))
            path.write_text("not json", encoding="utf-8")
            self.assertEqual(career.NudgeLedger(path).sent, {})


class CareerTickTests(unittest.TestCase):
    """ui.AppController._career_tick on a stand-in app: posts one toast, marks it, holds in the quiet hours."""

    def make(self, holds: str = "") -> SimpleNamespace:
        from briefing_reader import ui

        posted: list[tuple[str, str, str]] = []
        app = SimpleNamespace(
            state=ui.STATE_READING, _shut_down=False,
            _tn=SimpleNamespace(rows=[todo("Fabrikam: complete the assessment", days(1))], unshared=False),
            _now=lambda: NOW, _career_nudges=career.NudgeLedger(None), _digest_holds=lambda now: holds,
            _post_toast=lambda line, action, key: posted.append((line, action, key)), _address=lambda: "sir")
        app.posted = posted
        app.tick = lambda: ui.AppController._career_tick(app)
        return app

    def test_posts_once(self) -> None:
        from briefing_reader import ui

        app = self.make()
        app.tick()
        app.tick()
        self.assertEqual(len(app.posted), 1)
        self.assertEqual(app.posted[0][2], ui.TOAST_VIEW)
        self.assertIn("Fabrikam", app.posted[0][0])

    def test_quiet_hours_hold_it_for_later(self) -> None:
        app = self.make("quiet hours")
        app.tick()
        self.assertEqual(app.posted, [])
        app._digest_holds = lambda now: ""
        app.tick()
        self.assertEqual(len(app.posted), 1)

    def test_no_database_no_toast(self) -> None:
        app = self.make()
        app._tn = None
        app.tick()
        self.assertEqual(app.posted, [])


# --------------------------------------------------------------------------
# todo_notion: the Type and the To Do Date
# --------------------------------------------------------------------------

class NotionRowTests(unittest.TestCase):
    def page(self, page_id: str, *, kind: str | None, due: str | None, todo_date: str | None) -> dict[str, Any]:
        props: dict[str, Any] = {
            "Name": {"type": "title", "title": [{"plain_text": "Fabrikam: assessment"}]},
            "Status": {"type": "status", "status": {"name": "Not started"}},
            "Due date": {"type": "date", "date": {"start": due} if due else None},
            "To Do Date": {"type": "date", "date": {"start": todo_date} if todo_date else None},
            "Course code": {"type": "rich_text", "rich_text": []},
            "Year": {"type": "multi_select", "multi_select": []},
        }
        if kind is not None:
            props["Type"] = {"type": "select", "select": {"name": kind}}
        return {"object": "page", "id": page_id, "properties": props}

    def test_type_and_due_kind_are_read_and_kept_in_the_cache(self) -> None:
        parsed = todo_notion.parse_results([
            self.page("a" * 32, kind="Career", due="2026-12-03", todo_date="2026-12-02"),
            self.page("b" * 32, kind="Career", due=None, todo_date="2026-12-02"),
            self.page("c" * 32, kind=None, due="2026-12-03", todo_date=None),
        ])
        rows = {row.page_id[0]: row for row in parsed.rows}
        self.assertEqual((rows["a"].kind, rows["a"].do_date_only, rows["a"].due), ("Career", False, date(2026, 12, 3)))
        self.assertEqual((rows["b"].kind, rows["b"].do_date_only), ("Career", True))
        self.assertEqual((rows["c"].kind, rows["c"].do_date_only), ("", False))
        self.assertEqual(parsed.missing, ())                      # Type is never a "missing" property
        self.assertEqual([row.page_id[0] for row in career.actions(parsed.rows, TODAY)], ["a"])
        again = todo_notion._row_from_json(todo_notion._row_to_json(rows["b"]))
        self.assertEqual((again.kind, again.do_date_only), ("Career", True))

    def test_an_old_cache_row_without_the_type_is_read(self) -> None:
        row = todo_notion._row_from_json({"id": "a" * 32, "title": "x", "status": "Not started", "due": "2026-12-03",
                                          "code": ""})
        self.assertEqual((row.kind, row.do_date_only), ("", False))


if __name__ == "__main__":
    unittest.main()
