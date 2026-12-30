"""NEXT UP shows one row per real task (2026-12-11: two Notion rows "MATH final: recall drill" and "... only" were both listed).

Covered: Notion rows of the same words (case, punctuation, a lead word and a last "only" aside) on the same due day fold to one
row, the one due soonest / with a course code / the longer title kept, with its own Go; the same words on different days do not
fold, nor do two different tasks that share a prefix, nor an open row and a done one; a briefing item that links a Notion row's
own page (or says its words without the "only") is that row, not a second one; the header count drops; other frames (not NEXT
UP) are as they were. Every title, id and link is made up."""

from __future__ import annotations

import unittest
from datetime import date, datetime

from briefing_reader import go_links
from briefing_reader.board import frames
from briefing_reader.board.frames import NextUpItem
from briefing_reader.todo_notion import NotionTodo

NOW = datetime(2026, 12, 10, 9, 41)
DAY = date(2026, 12, 12)
PAGES = [f"{n:032x}" for n in range(1, 9)]


def row(index: int, title: str, due: date | None = DAY, *, code: str = "", status: str = "Not started") -> NotionTodo:
    return NotionTodo(PAGES[index], title, status, due, code, kind="Homework")


def build(rows, *, next_up: bool = True, briefing=()):
    built = frames.from_todos([], [], frame_id="n1", now=NOW, notion=rows, next_up=next_up, briefing=briefing)
    return built.frame["body"]["rows"], built.frame


class FoldTests(unittest.TestCase):
    def test_identical_titles_same_day_fold(self) -> None:
        rows, _ = build([row(0, "Physics set recall drill"), row(1, "Physics set recall drill")])
        self.assertEqual([r["text"] for r in rows], ["Physics set recall drill"])

    def test_case_and_punctuation_aside(self) -> None:
        rows, _ = build([row(0, "Physics set: recall drill"), row(1, "PHYSICS SET - RECALL DRILL!")])
        self.assertEqual(len(rows), 1)

    def test_a_title_and_the_same_with_only_fold(self) -> None:
        rows, frame = build([row(0, "Physics final: recall drill"), row(1, "Physics final: recall drill only")])
        self.assertEqual(len(rows), 1)
        self.assertEqual(frame["meta"].split(frames.DOT)[0], "1")           # (the header count drops)

    def test_with_a_tie_the_course_code_wins_then_the_longer_title(self) -> None:
        rows, _ = build([row(0, "Chem lab write-up"), row(1, "Chem lab write-up only", code="CHEM 101")])
        self.assertEqual([r["key"] for r in rows], ["nt-" + PAGES[1]])
        rows, _ = build([row(0, "Chem lab write-up"), row(1, "Chem lab write-up only")])
        self.assertEqual([r["key"] for r in rows], ["nt-" + PAGES[1]])

    def test_a_timed_earlier_row_is_the_one_kept(self) -> None:
        late = NotionTodo(PAGES[0], "Essay draft", "Not started", datetime(2026, 12, 12, 18, 0))
        early = NotionTodo(PAGES[1], "Essay draft only", "Not started", datetime(2026, 12, 12, 8, 0))
        rows, _ = build([late, early])
        self.assertEqual([r["key"] for r in rows], ["nt-" + PAGES[1]])

    def test_both_undated_fold(self) -> None:
        rows, _ = build([row(0, "Read chapter notes", None), row(1, "Read chapter notes only", None)])
        self.assertEqual(len(rows), 1)

    def test_same_title_on_different_days_does_not_fold(self) -> None:
        rows, _ = build([row(0, "Daily vocab drill", date(2026, 12, 11)), row(1, "Daily vocab drill", date(2026, 12, 12))])
        self.assertEqual(len(rows), 2)
        rows, _ = build([row(0, "Daily vocab drill", date(2026, 12, 12)), row(1, "Daily vocab drill", None)])
        self.assertEqual(len(rows), 2)

    def test_different_tasks_sharing_a_prefix_do_not_fold(self) -> None:
        rows, _ = build([row(0, "Physics final: recall drill"), row(1, "Physics final: practice exam")])
        self.assertEqual(len(rows), 2)
        rows, _ = build([row(0, "Physics final: recall drill"), row(1, "Physics final: recall drill extra problems")])
        self.assertEqual(len(rows), 2)

    def test_an_open_row_and_a_done_row_do_not_fold(self) -> None:
        rows, _ = build([row(0, "Lab report"), row(1, "Lab report", status="Done")])
        self.assertEqual(len(rows), 2)

    def test_only_alone_is_a_title_not_a_filler(self) -> None:
        self.assertEqual(go_links.fold_key("Only"), "only")
        self.assertEqual(go_links.fold_key("DUE: Lab report only."), "lab report")

    def test_the_rest_of_big_view_has_no_repeats_either(self) -> None:
        rows = [row(i % 8, f"Task number {i}") for i in range(8)]
        twins = [NotionTodo(f"{100 + i:032x}", f"Task number {i} only", "Not started", DAY, "") for i in range(8)]
        built = frames.from_todos([], [], frame_id="n1", now=NOW, notion=rows + twins, next_up=True)
        body = built.frame["body"]
        shown = len(body["rows"]) + len(body.get("rest", []))
        self.assertLessEqual(shown, 9)                                       # (8 tasks; a "more" row may stand at the cap)
        self.assertEqual(built.frame["meta"].split(frames.DOT)[0], "8")

    def test_other_frames_are_as_they_were(self) -> None:
        rows, _ = build([row(0, "Lab report"), row(1, "Lab report")], next_up=False)
        self.assertEqual(len(rows), 2)


class OneSourceTests(unittest.TestCase):
    def test_an_item_that_links_a_rows_page_is_that_row(self) -> None:
        link = f"https://www.notion.so/Some-title-{PAGES[0]}"
        item = NextUpItem("A different wording of it", why="Because", link=link)
        rows, _ = build([row(0, "Quiz review sheet")], briefing=[item])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["key"], "nt-" + PAGES[0])
        self.assertEqual(rows[0].get("summary"), "Because")

    def test_an_item_for_another_page_stays_a_row_of_its_own(self) -> None:
        link = f"https://www.notion.so/{PAGES[3]}"
        item = NextUpItem("A different wording of it", link=link)
        rows, _ = build([row(0, "Quiz review sheet")], briefing=[item])
        self.assertEqual(len(rows), 2)

    def test_an_item_of_the_title_without_only_is_the_row_that_says_only(self) -> None:
        item = NextUpItem("Physics final: recall drill", why="Soon", due=DAY)
        rows, _ = build([row(0, "Physics final: recall drill only")], briefing=[item])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].get("summary"), "Soon")

    def test_notion_page_links_are_read_exactly(self) -> None:
        self.assertEqual(go_links.notion_page_of(f"https://www.notion.so/{PAGES[0]}"), PAGES[0])
        self.assertEqual(go_links.notion_page_of(f"https://notion.so/ws/Title-{PAGES[0]}?pvs=4"), PAGES[0])
        self.assertEqual(go_links.notion_page_of(f"https://evil.example/notion.so/{PAGES[0]}"), "")
        self.assertEqual(go_links.notion_page_of(f"https://www.notion.so.evil.example/{PAGES[0]}"), "")
        self.assertEqual(go_links.notion_page_of(""), "")
        self.assertEqual(go_links.notion_page_of(None), "")


if __name__ == "__main__":
    unittest.main()
