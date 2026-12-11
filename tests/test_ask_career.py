"""Bug hunt 2026-12-08, batch 1 item 2: Ask "what's due this week?" named only school work. Ask's <briefing> now
carries the owner's career actions (career.ask_lines: coming ones and overdue ones), first, and both planner prompts
say career actions come first when he asks what is due."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from briefing_reader import career, todo_notion
from briefing_reader.ask import cli
from briefing_reader.ask.context import BriefingContext, _briefing_block, briefing_from_script
from briefing_reader.ask.planner import briefing_context, career_lines

TODAY = date(2026, 12, 8)          # a Tuesday
NOW = datetime(2026, 12, 8, 18, 30)


def row(title: str, offset: int, *, kind: str = "Career", status: str = "Not started", number: int = 1,
        do_only: bool = False) -> todo_notion.NotionTodo:
    return todo_notion.NotionTodo(f"{number:032x}", title, status, TODAY + timedelta(days=offset), kind=kind,
                                  do_date_only=do_only)


ROWS = (
    row("Fabrikam: reply to the recruiter", 1, number=1),
    row("Contoso: Ways of Working survey", 2, number=2),
    row("Northwind HACK reply", 3, number=3),
    row("Tailspin: next-step form + 2-minute demo", 2, number=4),
    row("Woodgrove: complete the assessment", -5, number=5),
    row("Litware: Workday questionnaire", -2, number=6),
    row("Stale November task", -9, number=7),             # past the 7-day window
    row("Far-off career fair", 9, number=8),               # past a week ahead
    row("Done one", 1, status="Done", number=9),
    row("CS 1: homework", 1, kind="To Do", number=10),     # not Career
    row("Do-date only", 1, do_only=True, number=11),
)


class AskLinesTests(unittest.TestCase):
    def test_coming_ones_soonest_first_then_overdue(self) -> None:
        lines = career.ask_lines(ROWS, TODAY)
        self.assertEqual(lines, (
            "due 2026-12-09 (Wednesday, tomorrow) | Fabrikam: reply to the recruiter",
            "due 2026-12-10 (Thursday) | Tailspin: next-step form + 2-minute demo",
            "due 2026-12-10 (Thursday) | Contoso: Ways of Working survey",
            "due 2026-12-11 (Friday) | Northwind HACK reply",
            "OVERDUE 2 days (was due 2026-12-06) | Litware: Workday questionnaire",       # career.late's order
            "OVERDUE 5 days (was due 2026-12-03) | Woodgrove: complete the assessment",
        ))

    def test_due_today(self) -> None:
        self.assertEqual(career.ask_lines([row("Fabrikam call", 0)], TODAY), ("due 2026-12-08 (today) | Fabrikam call",))


class BriefingBlockTests(unittest.TestCase):
    def test_career_lines_come_first_and_cards_still_count(self) -> None:
        action = SimpleNamespace(structured=False, raw="Todo: title=x | due=2026-12-09", kind="todo", fields=())
        context = BriefingContext(pending=(action,), deadlines=("LING final | 2026-12-09 10:45",),
                                  career=career.ask_lines(ROWS, TODAY))
        text, shown = _briefing_block(context)
        self.assertTrue(text.startswith("Career actions"))
        self.assertLess(text.index("Woodgrove"), text.index("Waiting for your OK"))
        self.assertLess(text.index("Fabrikam"), text.index("LING final"))
        self.assertEqual(shown, 1)

    def test_none_means_no_block(self) -> None:
        text, _shown = _briefing_block(BriefingContext())
        self.assertNotIn("Career actions", text)

    def test_from_script_keeps_them(self) -> None:
        self.assertEqual(briefing_from_script((), (), (), ("a",)).career, ("a",))


class BriefingContextTests(unittest.TestCase):
    def config(self, folder: str, database: str = "a" * 32) -> SimpleNamespace:
        return SimpleNamespace(data_dir=Path(folder), todo=SimpleNamespace(notion_database=database),
                               sections=SimpleNamespace(ignore=(), announce=()))

    def test_app_rows_are_used(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            got = briefing_context(None, (), (), config=self.config(folder), now=NOW, todos=ROWS)
        self.assertEqual(got.career, career.ask_lines(ROWS, TODAY))

    def test_command_line_reads_the_saved_rows(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            store = todo_notion.TodoNotionStore(Path(folder), "a" * 32)
            store.rows = list(ROWS)
            store.read_at = NOW
            self.assertTrue(store._save_cache())
            got = career_lines(self.config(folder), NOW)
        self.assertEqual(got, career.ask_lines(ROWS, TODAY))

    def test_no_database_means_none(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(career_lines(self.config(folder, database=""), NOW), ())


class PromptTests(unittest.TestCase):
    def test_both_planner_prompts_put_career_first(self) -> None:
        for path in (cli.PROMPT_FILE, cli.ASSETS / "planner_prompt_agent.md"):
            text = " ".join(path.read_text(encoding="utf-8").split())
            self.assertIn("What's due, what to do, deadlines", text, path.name)
            self.assertIn("Name every \"Career actions\" line", text, path.name)
            self.assertIn("the calendar's time is right", text, path.name)


if __name__ == "__main__":
    unittest.main()
