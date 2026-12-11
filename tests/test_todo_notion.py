"""The Notion to-do database as the To-dos frame's list (PLAN-todo part 2).

Covered: ``[todo] notion_database`` (config); the query (POST databases/{id}/query: filter, sort, pagination; the client's
ids and errors); the rows (archive, the 30-days-back to 14-days-ahead window, undated In progress, order, a missing or
renamed property, a hostile answer); the cache and its use offline (ASCII, LF, atomic); the tick (only a page of the last
read, the PATCH body is exactly the Status, an un-tick sets the status it had back); the outbox (kept on a failure,
flagged NOT SAVED, sent first at the next rescan and at the start, refused and put back on 401/403/404); the source switch
(the frame takes the database's rows and drops the page's and the calendar's deadlines, a card of the same day and words
gives way, off when unconfigured); not shared (the old sources and the note, no retry loop); the "nt-" key and the new
fields on both sides of the page (board.protocol, board.js); and that no log line holds a title. The network is a fake
session: nothing real is reached. Every name, title and id is invented.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import re
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import requests
from PySide6.QtWidgets import QApplication

from briefing_reader import actions, agenda, canvas_now, config, desk_ui, notion_client, todo_notion, todo_rescan, ui
from briefing_reader.board import frames, glance, protocol
from briefing_reader.notion_client import NotionAuthError, NotionClient, NotionError
from tests.ui_fakes import AppHarness, fonts, wait_for

ASSETS = Path(__file__).resolve().parent.parent / "briefing_reader" / "board" / "assets"
TODAY = date(2026, 11, 17)
NOON = datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc)
DATABASE = "0123456789abcdef0123456789abcdef"
OTHER_DATABASE = "fedcba9876543210fedcba9876543210"
TOKEN = "secret_" + "t" * 40
P1, P2, P3, P4 = ("a1" * 16, "b2" * 16, "c3" * 16, "d4" * 16)
ARCHIVED_PAGE = "e5" * 16
LISTED = frozenset({P1, P2, P3, P4})        # the pages a sync is told are in the list

_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_todo_notion", "-platform", "offscreen"])
    fonts()


def day(offset: int, base: date = TODAY) -> str:
    return (base + timedelta(days=offset)).isoformat()


def page(page_id: str, title: str, *, status: str = "Not started", due: str | None = None, todo: str | None = None,
         code: str | None = None, year: tuple[str, ...] = (), drop: tuple[str, ...] = (), **extra: Any) -> dict:
    """A row as Notion's query answers it (made up). ``drop``: property names the row lacks (a renamed one)."""
    props: dict[str, Any] = {
        "Name": {"id": "title", "type": "title", "title": [{"type": "text", "plain_text": title}]},
        "Status": {"id": "s", "type": "status", "status": {"id": "1", "name": status, "color": "gray"}},
        "Due date": {"id": "d", "type": "date", "date": {"start": due, "end": None} if due else None},
        "To Do Date": {"id": "t", "type": "date", "date": {"start": todo, "end": None} if todo else None},
        "Type": {"id": "y", "type": "select", "select": {"name": "Homework"}},
        "Course code": {"id": "c", "type": "rich_text", "rich_text": [{"plain_text": code}] if code else []},
        "Year": {"id": "r", "type": "multi_select", "multi_select": [{"name": name} for name in year]},
        "Course": {"id": "k", "type": "relation", "relation": []},
    }
    for name in drop:
        props.pop(name)
    return {"object": "page", "id": page_id, **extra, "properties": props}


class FakeResponse:
    def __init__(self, status_code: int, payload: Any = None, headers: dict[str, str] | None = None) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self._payload = payload

    def json(self) -> Any:
        if self._payload is None:
            raise ValueError("no JSON body")
        return self._payload


def failure(status: int, code: str = "object_not_found") -> FakeResponse:
    return FakeResponse(status, {"object": "error", "status": status, "code": code, "message": "Could not find it."})


class FakeNotion:
    """A requests-like session for the database: ``post`` answers the query, ``patch`` a page's Status; every call is
    recorded as (method, url, json). ``query_error`` / ``write_error``: None, an HTTP status, or "offline"."""

    def __init__(self, *batches: list[dict]) -> None:
        self.batches = [list(batch) for batch in batches] or [[]]
        self.calls: list[tuple[str, str, Any]] = []
        self.query_error: int | str | None = None
        self.write_error: int | str | None = None
        self.write_errors: dict[str, int | str] = {}
        self.status_of: dict[str, str] = {}              # page id -> the Status Notion holds (set by a write)
        self.gate: threading.Event | None = None         # a query waits for it (a worker still running)
        self.entered = threading.Event()

    def _fail(self, how: int | str | None, url: str = "") -> FakeResponse | None:
        if how is None:
            return None
        if how == "offline":
            raise requests.ConnectionError(f"Max retries exceeded with url: {url.replace('https://api.notion.com', '')}")
        return failure(int(how), "x")

    def post(self, url: str, json: Any = None, headers: dict | None = None, timeout: float | None = None) -> FakeResponse:
        self.calls.append(("POST", url, copy.deepcopy(json)))
        self.entered.set()
        if self.gate is not None:
            self.gate.wait(5)
        bad = self._fail(self.query_error, url)
        if bad is not None:
            return bad
        cursor = (json or {}).get("start_cursor")
        index = int(cursor[1:]) if cursor else 0
        more = index + 1 < len(self.batches)
        results = [row for row in self.batches[index] if self.status_of.get(row["id"]) != "Done"]
        return FakeResponse(200, {"object": "list", "results": results, "has_more": more,
                                  "next_cursor": f"c{index + 1}" if more else None})

    def patch(self, url: str, json: Any = None, headers: dict | None = None, timeout: float | None = None) -> FakeResponse:
        self.calls.append(("PATCH", url, copy.deepcopy(json)))
        page_id = url.rsplit("/", 1)[1]
        bad = self._fail(self.write_errors.get(page_id, self.write_error), url)
        if bad is not None:
            return bad
        self.status_of[page_id] = json["properties"]["Status"]["status"]["name"]
        return FakeResponse(200, {"object": "page", "id": page_id})

    def writes(self) -> list[tuple[str, str, Any]]:
        return [call for call in self.calls if call[0] == "PATCH"]

    def queries(self) -> list[tuple[str, str, Any]]:
        return [call for call in self.calls if call[0] == "POST"]


class TreeOnly:
    """A session that answers a block's children with nothing (the briefing page's own read)."""

    def get(self, url: str, params: dict | None = None, headers: dict | None = None, timeout: float | None = None):
        return FakeResponse(200, {"results": [], "has_more": False})


def client_for(session: Any, **kwargs: Any) -> NotionClient:
    return NotionClient(TOKEN, session=session, sleep=lambda _seconds: None, **kwargs)


def load(text: str) -> config.Config:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "config.toml").write_text(text, encoding="utf-8")
        return config.load_config(root, environ={"LOCALAPPDATA": str(root / "local")})


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------

class ConfigTests(unittest.TestCase):
    def test_it_is_off_by_default_and_when_empty(self) -> None:
        self.assertEqual(config.TodoConfig().notion_database, "")
        self.assertEqual(load("").todo.notion_database, "")
        self.assertEqual(load('[todo]\nnotion_database = ""\n').todo.notion_database, "")
        self.assertEqual(load("[todo]\nnotion_database = \"   \"\n").todo.notion_database, "")

    def test_an_id_is_taken_whole_dashed_or_as_the_databases_address(self) -> None:
        dashed = "01234567-89ab-cdef-0123-456789abcdef"
        self.assertEqual(load(f'[todo]\nnotion_database = "{DATABASE}"\n').todo.notion_database, DATABASE)
        self.assertEqual(load(f'[todo]\nnotion_database = "{dashed.upper()}"\n').todo.notion_database, DATABASE)
        url = f"https://www.notion.so/example-workspace/{DATABASE}?v=89abcdef"
        self.assertEqual(load(f'[todo]\nnotion_database = "{url}"\n').todo.notion_database, DATABASE)

    def test_a_bad_value_is_off_with_a_warning_that_does_not_repeat_it(self) -> None:
        for bad in ('"not an id"', "12", "true", '"https://example.org/0123456789abcdef0123456789abcdef"'):
            with self.subTest(bad=bad), self.assertLogs("briefing_reader.config", level="WARNING") as logs:
                self.assertEqual(load(f"[todo]\nnotion_database = {bad}\n").todo.notion_database, "")
            text = "\n".join(logs.output)
            self.assertIn("todo.notion_database", text)
            self.assertNotIn("not an id", text)

    def test_the_repo_s_config_toml_lists_it_empty_and_documented(self) -> None:
        text = (Path(__file__).resolve().parent.parent / "config.toml").read_text(encoding="utf-8")
        self.assertIn('notion_database = ""', text)
        self.assertNotRegex(text, r"notion_database\s*=\s*\"[^\"]")           # the owner's id is never in a public file


# --------------------------------------------------------------------------
# the query
# --------------------------------------------------------------------------

class QueryTests(unittest.TestCase):
    def test_the_body_filters_out_done_sorts_by_due_date_and_pages_by_a_hundred(self) -> None:
        self.assertEqual(todo_notion.query_body(), {
            "filter": {"property": "Status", "status": {"does_not_equal": "Done"}},
            "sorts": [{"property": "Due date", "direction": "ascending"}],
            "page_size": 100})

    def test_the_property_names_are_one_small_mapping(self) -> None:
        self.assertEqual(todo_notion.PROPS, {"title": "Name", "status": "Status", "due": "Due date",
                                             "do_date": "To Do Date", "course_code": "Course code", "year": "Year"})

    def test_the_client_posts_the_query_and_follows_the_cursor(self) -> None:
        session = FakeNotion([page(P1, "First")], [page(P2, "Second")], [page(P3, "Third")])
        rows = client_for(session).query_database(DATABASE, todo_notion.query_body())
        self.assertEqual([row["id"] for row in rows], [P1, P2, P3])
        url = f"https://api.notion.com/v1/databases/{DATABASE}/query"
        self.assertEqual([call[:2] for call in session.calls], [("POST", url)] * 3)
        first, second, third = (call[2] for call in session.calls)
        self.assertEqual(first, todo_notion.query_body())                          # (no cursor on the first)
        self.assertEqual(second, {**todo_notion.query_body(), "start_cursor": "c1"})
        self.assertEqual(third, {**todo_notion.query_body(), "start_cursor": "c2"})

    def test_a_query_is_a_post_with_the_notion_version_and_the_token_only_in_the_header(self) -> None:
        seen: list[dict] = []

        class Session(FakeNotion):
            def post(self, url: str, json: Any = None, headers: dict | None = None, timeout: float | None = None):
                seen.append(dict(headers or {}))
                return super().post(url, json, headers, timeout)

        session = Session([])
        client_for(session).query_database(DATABASE, todo_notion.query_body())
        self.assertEqual(seen[0]["Notion-Version"], "2022-06-28")
        self.assertEqual(seen[0]["Authorization"], f"Bearer {TOKEN}")
        self.assertNotIn(TOKEN, json.dumps(session.calls))

    def test_a_cursor_that_does_not_advance_or_never_ends_stops(self) -> None:
        class Stuck(FakeNotion):
            def post(self, url: str, json: Any = None, headers: dict | None = None, timeout: float | None = None):
                self.calls.append(("POST", url, json))
                return FakeResponse(200, {"results": [], "has_more": True, "next_cursor": "same"})

        with self.assertRaises(NotionError):
            client_for(Stuck()).query_database(DATABASE, todo_notion.query_body())

        class Endless(FakeNotion):
            def post(self, url: str, json: Any = None, headers: dict | None = None, timeout: float | None = None):
                self.calls.append(("POST", url, json))
                return FakeResponse(200, {"results": [], "has_more": True, "next_cursor": f"n{len(self.calls)}"})

        endless = Endless()
        with self.assertRaises(NotionError):
            client_for(endless).query_database(DATABASE, todo_notion.query_body())
        self.assertEqual(len(endless.calls), notion_client.MAX_QUERY_PAGES)

    def test_an_id_that_is_not_an_id_is_never_sent(self) -> None:
        session = FakeNotion()
        client = client_for(session)
        for bad in ("../blocks/x", "a" * 31, "z" * 32, "", "0123456789abcdef0123456789abcdef/query"):
            with self.subTest(bad=bad), self.assertRaises(NotionError):
                client.query_database(bad, todo_notion.query_body())
            with self.assertRaises(NotionError):
                client.update_page(bad, todo_notion.status_properties("Done"))
        self.assertEqual(session.calls, [])

    def test_a_missing_or_unshared_database_is_an_auth_error_that_names_the_database(self) -> None:
        for status in (401, 403, 404):
            session = FakeNotion()
            session.query_error = status
            with self.subTest(status=status), self.assertRaises(NotionAuthError) as caught:
                client_for(session).query_database(DATABASE, todo_notion.query_body())
            self.assertEqual(caught.exception.status, status)
            self.assertNotIn(TOKEN, str(caught.exception))
            if status != 401:
                self.assertIn("to-do database", str(caught.exception))
                self.assertNotIn("briefing page", str(caught.exception))
            self.assertEqual(len(session.calls), 1)                                  # never retried

    def test_the_client_logs_a_request_by_its_shape_and_never_an_id(self) -> None:
        down = FakeNotion([page(P1, "x")])
        down.write_error = "offline"
        with self.assertLogs("briefing_reader.notion_client", level="DEBUG") as logs:
            client = client_for(down)
            client.query_database(DATABASE, todo_notion.query_body())
            with self.assertRaises(NotionError):
                client.update_page(P1, todo_notion.status_properties("Done"))        # (its error text names the URL)
            client_for(TreeOnly()).list_children(P2)
        text = "\n".join(logs.output)
        for word in (DATABASE, P1, P2, TOKEN):
            self.assertNotIn(word, text, word)
        self.assertIn("DEBUG:briefing_reader.notion_client:POST databases/\u2026/query", text)
        self.assertIn("DEBUG:briefing_reader.notion_client:PATCH pages/\u2026", text)
        self.assertIn("GET blocks/\u2026/children", text)
        self.assertIn("Notion request failed: Max retries exceeded with url: /v1/pages/\u2026", text)

    def test_the_briefing_page_s_own_error_text_is_as_it_was(self) -> None:
        error = client_for(FakeNotion())._error_for(404, failure(404))               # noqa: SLF001
        self.assertIn("The briefing page was not found or is not shared", str(error))
        self.assertIn("Open the page in Notion", str(error))

    def test_a_write_is_a_patch_of_the_properties_alone_with_one_retry_at_most(self) -> None:
        session = FakeNotion()
        client_for(session).update_page(P1, todo_notion.status_properties("Done"))
        self.assertEqual(session.calls, [("PATCH", f"https://api.notion.com/v1/pages/{P1}",
                                          {"properties": {"Status": {"status": {"name": "Done"}}}})])
        down = FakeNotion()
        down.write_error = 500
        with self.assertRaises(NotionError):
            client_for(down).update_page(P1, todo_notion.status_properties("Done"))
        self.assertEqual(len(down.calls), 2)                                         # the first and one retry


# --------------------------------------------------------------------------
# the rows
# --------------------------------------------------------------------------

class ParseTests(unittest.TestCase):
    def shown(self, *pages: dict) -> list[todo_notion.NotionTodo]:
        parsed = todo_notion.parse_results(pages)
        return todo_notion.visible(parsed.rows, TODAY)

    def test_a_row_is_its_title_status_due_day_and_course_code(self) -> None:
        parsed = todo_notion.parse_results([page(P1, "Essay draft", status="In progress", due=day(3), code="BIO 101")])
        self.assertEqual(parsed.rows, (todo_notion.NotionTodo(P1, "Essay draft", "In progress", TODAY + timedelta(3),
                                                              "BIO 101", server="In progress", kind="Homework"),))
        self.assertEqual(parsed.rows[0].key, "nt-" + P1)
        self.assertEqual((parsed.missing, parsed.skipped), ((), 0))

    def test_the_to_do_date_stands_in_for_a_missing_due_date_and_a_time_is_cut_to_its_day(self) -> None:
        rows = self.shown(page(P1, "Plan", todo=day(2)), page(P2, "Lab", due="2026-11-20T15:00:00.000-08:00"))
        self.assertEqual([(row.title, row.due) for row in rows],
                         [("Plan", date(2026, 11, 19)), ("Lab", date(2026, 11, 20))])
        both = self.shown(page(P3, "Both", due=day(5), todo=day(1)))
        self.assertEqual(both[0].due, TODAY + timedelta(5))                          # the due date wins

    def test_a_row_with_archive_in_its_year_is_left_out(self) -> None:
        rows = self.shown(page(P1, "Old", due=day(1), year=("2024", "ARCHIVE")), page(P2, "Now", due=day(1), year=("2026",)),
                          page(P3, "Lower", due=day(1), year=("archive",)))
        self.assertEqual([row.title for row in rows], ["Now"])

    def test_a_trashed_or_done_row_and_a_result_without_an_id_are_skipped(self) -> None:
        results = [page(P1, "Gone", due=day(1), archived=True), page(P2, "Binned", due=day(1), in_trash=True),
                   page(P3, "Finished", status="Done", due=day(1)), {"object": "page", "properties": {}}, "junk", None,
                   page("not-an-id", "Odd", due=day(1)), page(P4, "Kept", due=day(1))]
        parsed = todo_notion.parse_results(results)
        self.assertEqual([row.title for row in parsed.rows], ["Kept"])
        self.assertEqual(parsed.skipped, 7)

    def test_the_window_is_seven_days_back_to_fourteen_ahead(self) -> None:
        rows = self.shown(page("01" * 16, "back7", due=day(-7)), page("02" * 16, "back8", due=day(-8)),
                          page("03" * 16, "ahead14", due=day(14)), page("04" * 16, "ahead15", due=day(15)),
                          page("05" * 16, "today", due=day(0)))
        self.assertEqual({row.title for row in rows}, {"back7", "ahead14", "today"})

    def test_an_undated_row_stays_only_when_in_progress(self) -> None:
        rows = self.shown(page(P1, "Reading", status="In progress"), page(P2, "Someday", status="Not started"),
                          page(P3, "Odd status", status="Waiting"))
        self.assertEqual([row.title for row in rows], ["Reading"])

    def test_today_first_then_the_newest_overdue_then_by_date_then_the_undated(self) -> None:
        rows = self.shown(page(P1, "undated", status="In progress"), page(P2, "later", due=day(9)),
                          page(P3, "overdue4", due=day(-4)), page(P4, "soon", due=day(1)),
                          page("05" * 16, "today", due=day(0)), page("06" * 16, "overdue1", due=day(-1)))
        self.assertEqual([row.title for row in rows], ["today", "overdue1", "overdue4", "soon", "later", "undated"])

    def test_the_today_first_key(self) -> None:
        key = todo_notion.today_first
        self.assertLess(key(TODAY, TODAY), key(TODAY - timedelta(1), TODAY))
        self.assertLess(key(TODAY - timedelta(1), TODAY), key(TODAY - timedelta(5), TODAY))
        self.assertLess(key(TODAY - timedelta(7), TODAY), key(TODAY + timedelta(1), TODAY))
        self.assertLess(key(TODAY + timedelta(1), TODAY), key(TODAY + timedelta(9), TODAY))
        self.assertLess(key(TODAY + timedelta(14), TODAY), key(None, TODAY))

    def test_the_cache_keeps_no_more_than_a_day_could_show(self) -> None:
        results = [page("01" * 16, "ancient", due=day(-200)), page("02" * 16, "far", due=day(90)),
                   page("03" * 16, "slack", due=day(-12)), page("04" * 16, "dull", status="Not started"),
                   page("05" * 16, "busy", status="In progress"), page("06" * 16, "edge", due=day(14))]
        parsed = todo_notion.parse_results(results, TODAY)
        self.assertEqual({row.title for row in parsed.rows}, {"slack", "busy", "edge"})
        self.assertEqual(parsed.outside, 3)

    def test_a_missing_or_renamed_property_leaves_its_field_out_and_is_named_once(self) -> None:
        results = [page(P1, "No dates", status="In progress", drop=("Due date", "To Do Date")),
                   page(P2, "No code", due=day(2), drop=("Course code", "Year")),
                   page(P3, "No status", due=day(3), drop=("Status",))]
        parsed = todo_notion.parse_results(results)
        self.assertEqual([row.title for row in parsed.rows], ["No dates", "No code", "No status"])
        self.assertEqual(parsed.rows[2].status, "")
        self.assertEqual(parsed.missing, ())                                          # each is missing from only SOME rows
        every = todo_notion.parse_results([page(P1, "A", drop=("Due date", "Course code")),
                                           page(P2, "B", drop=("Due date", "Course code"))])
        self.assertEqual(every.missing, ("due", "course_code"))
        self.assertEqual(every.rows[0].due, None)

    def test_a_hostile_answer_never_raises(self) -> None:
        odd = {"id": P1, "properties": {"Name": {"title": "not a list"}, "Status": {"status": "text"},
                                        "Due date": {"date": {"start": 12}}, "To Do Date": {"date": "x"},
                                        "Course code": {"rich_text": [None, 5, {"plain_text": 7}]},
                                        "Year": {"multi_select": ["ARCHIVE", None]}}}
        for results in ([odd], [{"id": P2, "properties": "no"}], [{"id": P3}], None, [], "text", [[1]], 5):
            with self.subTest(results=str(results)[:30]):
                try:
                    todo_notion.parse_results(results if isinstance(results, (list, type(None))) else [results])
                except Exception as exc:  # noqa: BLE001
                    self.fail(f"parse_results raised {type(exc).__name__}")
        row = todo_notion.parse_results([odd]).rows
        self.assertEqual((row[0].title, row[0].status, row[0].due, row[0].course_code), ("", "", None, ""))

    def test_a_date_that_is_not_a_date_is_no_date(self) -> None:
        rows = todo_notion.parse_results([page(P1, "x", due="soon"), page(P2, "y", due="2026-13-45")]).rows
        self.assertEqual([row.due for row in rows], [None, None])

    def test_the_words_are_one_line(self) -> None:
        row = todo_notion.parse_results([page(P1, "Two\n  lines\tand   space ", due=day(1))]).rows[0]
        self.assertEqual(row.title, "Two lines and space")


# --------------------------------------------------------------------------
# the store: the cache, the tick, the outbox
# --------------------------------------------------------------------------

class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def store(self) -> todo_notion.TodoNotionStore:
        return todo_notion.TodoNotionStore(self.dir, DATABASE, clock=lambda: NOON)

    def filled(self, *pages: dict) -> todo_notion.TodoNotionStore:
        store = self.store()
        store.replace_rows(todo_notion.parse_results(pages).rows, NOON)
        return store


class CacheTests(StoreCase):
    def test_the_last_good_read_is_kept_and_comes_back_with_its_time(self) -> None:
        store = self.filled(page(P1, "Essay draft", due=day(2), code="BIO 101"), page(P2, "Reading", status="In progress"))
        again = self.store()
        self.assertEqual(again.rows, store.rows)
        self.assertEqual(again.read_at, NOON)
        self.assertTrue(again.has_data)
        self.assertEqual([row.title for row in again.view(TODAY).rows], ["Essay draft", "Reading"])

    def test_with_no_file_there_is_no_data(self) -> None:
        store = self.store()
        self.assertFalse(store.has_data)
        self.assertIsNone(store.view(TODAY))

    def test_the_file_is_ascii_with_lf_line_ends_and_is_saved_whole(self) -> None:
        self.filled(page(P1, "Café — 日本", due=day(1), code="Ü 1"))
        raw = (self.dir / todo_notion.TODO_NOTION_FILE).read_bytes()
        self.assertNotIn(b"\r", raw)
        raw.decode("ascii")                                                          # (no non-ASCII byte at all)
        self.assertIn(b"\\u00e9", raw)
        self.assertEqual(self.store().rows[0].title, "Café — 日本")
        self.assertEqual([path.name for path in self.dir.iterdir() if path.suffix == ".tmp"], [])
        with mock.patch("briefing_reader.todo_notion.atomic.replace") as replace:
            self.filled(page(P2, "Again", due=day(1)))
            self.assertTrue(replace.called)                                          # through atomic.py

    def test_a_corrupt_or_foreign_file_counts_as_no_cache(self) -> None:
        path = self.dir / todo_notion.TODO_NOTION_FILE
        for text in ("{not json", "[]", '{"version": 9, "read_at": "2026-11-17T12:00:00+00:00", "rows": []}'):
            path.write_text(text, encoding="utf-8")
            with self.subTest(text=text[:20]), self.assertLogs("briefing_reader.todo_notion", level="WARNING"):
                self.assertFalse(self.store().has_data)
        for text in ('{"version": 1, "read_at": "yesterday", "rows": []}', '{"version": 1, "rows": []}'):
            path.write_text(text, encoding="utf-8")
            with self.subTest(text=text[:20]):
                self.assertFalse(self.store().has_data)                              # (no time: it was never a read)

    def test_a_bad_row_in_the_cache_is_dropped_and_the_rest_kept(self) -> None:
        self.filled(page(P1, "Kept", due=day(1)))
        path = self.dir / todo_notion.TODO_NOTION_FILE
        data = json.loads(path.read_text(encoding="ascii"))
        data["rows"] += [{"id": "nope", "title": "x", "code": "", "due": ""}, 5, {"id": P2, "title": "y", "code": "",
                                                                                 "due": "never"}]
        path.write_text(json.dumps(data), encoding="ascii")
        self.assertEqual([row.title for row in self.store().rows], ["Kept"])

    def test_offline_the_frame_shows_the_cache_with_the_last_read_time(self) -> None:
        self.filled(page(P1, "Essay draft", due=day(2)))
        store = self.store()                                                         # a new run, no network yet
        view = store.view(TODAY)
        built = frames.from_todos([], [], frame_id="t", now=datetime(2026, 11, 17, 18, 0), notion=view.rows,
                                  note=view.note, as_of=store.read_at)
        self.assertEqual([row["text"] for row in built.frame["body"]["rows"]], ["Essay draft"])
        self.assertEqual(built.frame["meta"], "1 · as of 12:00 PM")


class TickTests(StoreCase):
    def test_a_tick_marks_the_row_done_here_and_queues_one_change(self) -> None:
        store = self.filled(page(P1, "Essay draft", status="In progress", due=day(2)))
        self.assertEqual(store.tick(P1, True), "Done")
        self.assertTrue(store.row(P1).done)
        self.assertEqual(store.pending, {P1: "Done"})
        self.assertEqual(json.loads((self.dir / todo_notion.OUTBOX_FILE).read_text("ascii"))["pending"][P1]["status"],
                         "Done")

    def test_an_un_tick_sets_the_status_the_row_had_before(self) -> None:
        store = self.filled(page(P1, "Essay draft", status="In progress", due=day(2)),
                            page(P2, "Quiz", status="Not started", due=day(3)))
        store.tick(P1, True)
        store.tick(P2, True)
        self.assertEqual(store.tick(P1, False), "In progress")
        self.assertEqual(store.tick(P2, False), "Not started")
        self.assertEqual(store.pending, {P1: "In progress", P2: "Not started"})
        self.assertEqual((store.row(P1).status, store.row(P2).status), ("In progress", "Not started"))

    def test_only_a_page_of_the_last_read_or_the_cache_is_known(self) -> None:
        store = self.filled(page(P1, "Essay draft", due=day(2)))
        self.assertIsNone(store.tick(P2, True))
        self.assertIsNone(store.tick("zz" * 16, True))
        self.assertIsNone(store.tick("", True))
        self.assertEqual(store.pending, {})
        self.assertTrue(self.store().knows(P1))                                       # (the cache's, in a later run)
        self.assertIsNone(self.store().tick(P2, True))

    def test_a_tick_that_changes_nothing_is_not_taken(self) -> None:
        store = self.filled(page(P1, "Essay draft", due=day(2)))
        self.assertIsNone(store.tick(P1, False))                                      # open already
        store.tick(P1, True)
        self.assertIsNone(store.tick(P1, True))                                       # done already

    def test_a_new_read_keeps_a_change_not_sent_yet_on_its_row(self) -> None:
        store = self.filled(page(P1, "Essay draft", status="In progress", due=day(2)))
        store.tick(P1, True)
        store.failed.add(P1)
        store.replace_rows(todo_notion.parse_results([page(P1, "Essay draft", status="In progress", due=day(2))]).rows,
                           NOON + timedelta(hours=3))
        self.assertTrue(store.row(P1).done)
        self.assertEqual(store.row(P1).prior, "In progress")
        self.assertEqual(store.tick(P1, False), "In progress")

    def test_a_row_with_a_change_waiting_stays_when_a_read_no_longer_returns_it(self) -> None:
        store = self.filled(page(P1, "Essay draft", status="In progress", due=day(2)), page(P2, "Quiz", due=day(3)))
        store.tick(P1, True)                                                          # its Done write is on its way ...
        store.tick(P1, False)                                                         # ... and the owner un-ticks
        store.replace_rows(todo_notion.parse_results([page(P2, "Quiz", due=day(3))]).rows, NOON + timedelta(hours=1))
        self.assertEqual([row.title for row in store.view(TODAY).rows], ["Essay draft", "Quiz"])
        row = next(row for row in store.view(TODAY).rows if row.page_id == P1)
        self.assertEqual((row.status, row.done), ("In progress", False))                # an open row
        self.assertEqual(store.pending, {P1: "In progress"})
        self.assertEqual(self.store().row(P1).status, "In progress")                  # and the cache keeps it
        store.sent(P1, "In progress")                                                  # sent: it is Notion's again
        store.replace_rows(todo_notion.parse_results([page(P2, "Quiz", due=day(3))]).rows, NOON + timedelta(hours=2))
        self.assertEqual([row.title for row in store.view(TODAY).rows], ["Quiz"])

    def test_a_done_row_whose_write_went_through_stays_until_it_is_sent(self) -> None:
        store = self.filled(page(P1, "Essay draft", due=day(2)))
        store.tick(P1, True)
        store.failed_write(P1, "Done")
        store.replace_rows((), NOON + timedelta(hours=1))                             # Notion has it Done: not returned
        view = store.view(TODAY)
        self.assertEqual([(row.title, row.done, row.unsaved) for row in view.rows], [("Essay draft", True, True)])

    def test_a_row_that_is_sent_leaves_the_outbox_unless_it_changed_meanwhile(self) -> None:
        store = self.filled(page(P1, "Essay draft", due=day(2)), page(P2, "Quiz", due=day(3)))
        store.tick(P1, True)
        store.tick(P2, True)
        store.tick(P2, False)                                                         # P2 changed again
        store.sent(P1, "Done")
        store.sent(P2, "Done")                                                        # the old write took
        self.assertEqual(store.pending, {P2: "Not started"})
        self.assertEqual(store.row(P2).server, "Done")
        self.assertEqual(self.store().pending, {P2: "Not started"})                   # and the file says the same

    def test_a_refused_change_goes_and_the_row_goes_back(self) -> None:
        store = self.filled(page(P1, "Essay draft", status="In progress", due=day(2)))
        store.tick(P1, True)
        store.refused(P1, "Done")
        self.assertEqual((store.row(P1).status, store.pending), ("In progress", {}))
        store.tick(P1, True)
        store.sent(P1, "Done")
        store.tick(P1, False)
        store.refused(P1, "In progress")                                              # Notion still has it Done
        self.assertEqual(store.row(P1).status, "Done")
        self.assertEqual(store.tick(P1, False), "In progress")                        # and its old status is still known

    def test_a_failed_write_flags_the_done_row_and_a_loaded_outbox_is_flagged_too(self) -> None:
        store = self.filled(page(P1, "Essay draft", due=day(2)))
        store.tick(P1, True)
        self.assertFalse(store.view(TODAY).rows[0].unsaved)                            # on its way: plain DONE
        store.failed_write(P1, "Done")
        view = store.view(TODAY)
        self.assertTrue(view.rows[0].unsaved)
        self.assertEqual(view.note, todo_notion.NOTE_UNSAVED)
        later = self.store()                                                           # the next run
        self.assertEqual(later.pending, {P1: "Done"})
        self.assertTrue(later.view(TODAY).rows[0].unsaved)

    def test_a_hand_edited_outbox_is_checked_on_load(self) -> None:
        self.filled(page(P1, "Essay draft", due=day(2)))
        (self.dir / todo_notion.OUTBOX_FILE).write_text(json.dumps({"version": 1, "database": DATABASE, "pending": {
            P1: {"status": "Done", "at": ""}, "nope": {"status": "Done"}, P2: {"status": ""}, P3: 5}}), encoding="ascii")
        self.assertEqual(self.store().pending, {P1: "Done"})


class DatabaseTests(StoreCase):
    """The files belong to one database: another is never read from them, and nothing is written to its pages."""

    def other(self) -> todo_notion.TodoNotionStore:
        return todo_notion.TodoNotionStore(self.dir, OTHER_DATABASE, clock=lambda: NOON)

    def test_both_files_say_which_database_they_are_of(self) -> None:
        store = self.filled(page(P1, "Essay draft", due=day(2)))
        store.tick(P1, True)
        for name in (todo_notion.TODO_NOTION_FILE, todo_notion.OUTBOX_FILE):
            self.assertEqual(json.loads((self.dir / name).read_text("ascii"))["database"], DATABASE)

    def test_a_file_of_another_database_is_ignored_whole_with_one_line_and_no_id(self) -> None:
        store = self.filled(page(P1, "Essay draft", due=day(2)))
        store.tick(P1, True)
        with self.assertLogs("briefing_reader.todo_notion", level="INFO") as logs:
            changed = self.other()
        self.assertEqual((changed.rows, changed.pending, changed.has_data), ([], {}, False))
        self.assertEqual(len(logs.output), 2)                                             # one line per file
        text = "\n".join(logs.output)
        for word in (DATABASE, OTHER_DATABASE, P1, "Essay"):
            self.assertNotIn(word, text)
        self.assertEqual(self.store().pending, {P1: "Done"})                              # the right database still reads them

    def test_a_file_with_no_database_or_a_wrong_one_is_ignored(self) -> None:
        for name in (todo_notion.TODO_NOTION_FILE, todo_notion.OUTBOX_FILE):
            for bad in (None, "", "nope", 5, OTHER_DATABASE):
                for stale in self.dir.iterdir():
                    stale.unlink()
                self.filled(page(P1, "Essay draft", due=day(2))).tick(P1, True)
                path = self.dir / name
                data = json.loads(path.read_text("ascii"))
                if bad is None:
                    data.pop("database")
                else:
                    data["database"] = bad
                path.write_text(json.dumps(data), encoding="ascii")
                with self.subTest(name=name, bad=bad), self.assertLogs("briefing_reader.todo_notion", level="INFO"):
                    loaded = self.store()
                if name == todo_notion.TODO_NOTION_FILE:
                    self.assertFalse(loaded.has_data)
                else:
                    self.assertTrue(loaded.has_data)
                    self.assertEqual(loaded.pending, {})

    def test_an_outbox_entry_with_no_cache_is_dropped(self) -> None:
        self.filled(page(P1, "Essay draft", due=day(2))).tick(P1, True)
        (self.dir / todo_notion.TODO_NOTION_FILE).unlink()
        with self.assertLogs("briefing_reader.todo_notion", level="INFO") as logs:
            store = self.store()
        self.assertEqual(store.pending, {})
        self.assertEqual(len(logs.output), 1)
        self.assertEqual(json.loads((self.dir / todo_notion.OUTBOX_FILE).read_text("ascii"))["pending"], {})

    def test_an_outbox_entry_for_a_page_not_in_the_rows_is_dropped_and_the_others_kept(self) -> None:
        self.filled(page(P1, "Essay draft", due=day(2))).tick(P1, True)
        path = self.dir / todo_notion.OUTBOX_FILE
        data = json.loads(path.read_text("ascii"))
        data["pending"][P3] = {"status": "Done", "at": ""}
        path.write_text(json.dumps(data), encoding="ascii")
        with self.assertLogs("briefing_reader.todo_notion", level="INFO") as logs:
            store = self.store()
        self.assertEqual(store.pending, {P1: "Done"})
        self.assertNotIn(P3, "\n".join(logs.output))
        self.assertEqual(list(json.loads(path.read_text("ascii"))["pending"]), [P1])


# --------------------------------------------------------------------------
# the worker's part
# --------------------------------------------------------------------------

class SyncTests(unittest.TestCase):
    def test_a_sent_change_is_one_patch_of_the_status_alone(self) -> None:
        session = FakeNotion([page(P1, "Essay draft", due=day(2))])
        result = todo_notion.sync(client_for(session), DATABASE, {P1: "Done", P2: "In progress"}, query=False, known=LISTED)
        self.assertEqual(result.sent, ((P1, "Done", "ok"), (P2, "In progress", "ok")))
        self.assertEqual(session.calls, [
            ("PATCH", f"https://api.notion.com/v1/pages/{P1}", {"properties": {"Status": {"status": {"name": "Done"}}}}),
            ("PATCH", f"https://api.notion.com/v1/pages/{P2}",
             {"properties": {"Status": {"status": {"name": "In progress"}}}})])
        self.assertIsNone(result.parsed)
        self.assertFalse(result.queried)

    def test_the_sending_comes_before_the_read_and_the_read_follows(self) -> None:
        session = FakeNotion([page(P1, "Essay draft", due=day(2))])
        result = todo_notion.sync(client_for(session), DATABASE, {P1: "Done"}, query=True, known=LISTED, today=TODAY)
        self.assertEqual([call[0] for call in session.calls], ["PATCH", "POST"])
        self.assertEqual(result.parsed.rows, ())                                      # (it is Done now: not in the query)
        self.assertEqual(result.error, "")

    def test_nothing_is_written_with_nothing_pending(self) -> None:
        session = FakeNotion([page(P1, "Essay draft", due=day(2))])
        result = todo_notion.sync(client_for(session), DATABASE, {}, query=True, known=LISTED, today=TODAY)
        self.assertEqual([call[0] for call in session.calls], ["POST"])
        self.assertEqual(len(result.parsed.rows), 1)

    def test_401_403_and_404_on_a_page_are_refused_and_the_next_one_still_goes(self) -> None:
        for status in (401, 403, 404):
            session = FakeNotion()
            session.write_errors = {P1: status}
            with self.subTest(status=status):
                result = todo_notion.sync(client_for(session), DATABASE, {P1: "Done", P2: "Done"}, query=False, known=LISTED)
                self.assertEqual(result.sent, ((P1, "Done", "refused"), (P2, "Done", "ok")))
                self.assertEqual(len(session.calls), 2)                                # (never retried)

    def test_only_the_validation_errors_are_refused_besides_the_auth_ones_and_a_conflict_is_kept(self) -> None:
        for status, outcome in ((400, "refused"), (422, "refused"), (409, "failed"), (429, "failed"), (500, "failed"),
                                (503, "failed"), (408, "failed"), (410, "failed")):
            session = FakeNotion()
            session.write_error = status
            with self.subTest(status=status):
                result = todo_notion.sync(client_for(session), DATABASE, {P1: "Done"}, query=False, known=LISTED)
                self.assertEqual(result.sent, ((P1, "Done", outcome),))

    def test_a_conflict_is_kept_like_offline_and_ends_the_sending(self) -> None:
        session = FakeNotion([page(P1, "Essay draft", due=day(2))])
        session.write_error = 409
        result = todo_notion.sync(client_for(session), DATABASE, {P1: "Done", P2: "Done"}, query=True, known=LISTED,
                                  today=TODAY)
        self.assertEqual(result.sent, ((P1, "Done", "failed"),))
        self.assertEqual((result.parsed, result.error), (None, "offline"))

    def test_a_page_that_is_not_in_the_list_is_never_written(self) -> None:
        session = FakeNotion()
        result = todo_notion.sync(client_for(session), DATABASE, {P1: "Done", P2: "Done"}, query=False,
                                  known=frozenset({P2}))
        self.assertEqual(result.sent, ((P1, "Done", "refused"), (P2, "Done", "ok")))
        self.assertEqual([call[1].rsplit("/", 1)[1] for call in session.writes()], [P2])
        none = FakeNotion()
        todo_notion.sync(client_for(none), DATABASE, {P1: "Done"}, query=False, known=frozenset())
        self.assertEqual(none.calls, [])

    def test_offline_keeps_the_change_stops_the_sending_and_skips_the_read(self) -> None:
        session = FakeNotion([page(P1, "Essay draft", due=day(2))])
        session.write_error = "offline"
        result = todo_notion.sync(client_for(session), DATABASE, {P1: "Done", P2: "Done"}, query=True, known=LISTED, today=TODAY)
        self.assertEqual(result.sent, ((P1, "Done", "failed"),))                      # the second was not even tried
        self.assertEqual((result.parsed, result.error, result.queried), (None, "offline", True))
        self.assertEqual([call[0] for call in session.calls], ["PATCH", "PATCH"])     # (the first and its one retry)

    def test_a_query_refused_with_401_403_404_is_not_shared(self) -> None:
        for status in (401, 403, 404):
            session = FakeNotion()
            session.query_error = status
            with self.subTest(status=status):
                result = todo_notion.sync(client_for(session), DATABASE, {}, query=True, known=LISTED, today=TODAY)
                self.assertEqual((result.error, result.status, result.parsed), ("unshared", status, None))
                self.assertEqual(len(session.calls), 1)

    def test_a_query_that_fails_otherwise_is_offline_and_never_raises(self) -> None:
        for how in ("offline", 500, 429, 400):
            session = FakeNotion()
            session.query_error = how
            with self.subTest(how=how):
                result = todo_notion.sync(client_for(session), DATABASE, {}, query=True, known=LISTED, today=TODAY)
                self.assertEqual((result.error, result.parsed), ("offline", None))
        result = todo_notion.sync(client_for(FakeNotion()), "not an id", {}, query=True, known=LISTED)
        self.assertEqual(result.error, "offline")

    def test_a_page_id_or_status_that_is_not_one_is_dropped_never_written(self) -> None:
        session = FakeNotion()
        result = todo_notion.sync(client_for(session), DATABASE, {"../x": "Done", P1: ""}, query=False, known=LISTED)
        self.assertEqual([item[2] for item in result.sent], ["refused", "refused"])
        self.assertEqual(session.calls, [])

    def test_the_only_property_ever_written_is_the_status(self) -> None:
        self.assertEqual(todo_notion.status_properties("Done"), {"Status": {"status": {"name": "Done"}}})
        session = FakeNotion()
        todo_notion.sync(client_for(session), DATABASE, {P1: "Not started"}, query=False, known=LISTED)
        body = session.calls[0][2]
        self.assertEqual(list(body), ["properties"])
        self.assertEqual(list(body["properties"]), ["Status"])


# --------------------------------------------------------------------------
# the frame: rows, dedup, the notes, the checker
# --------------------------------------------------------------------------

def row_of(page_id: str, title: str, *, due: date | None = None, status: str = "Not started", code: str = "",
           unsaved: bool = False) -> todo_notion.NotionTodo:
    return todo_notion.NotionTodo(page_id, title, status, due, code, server=status, unsaved=unsaved)


def card(title: str, due: str = "2026-11-19") -> actions.ProposedAction:
    return actions.parse_action_line(f"Todo: title={title} | due={due} | block= | acct= | link=")


class FrameTests(unittest.TestCase):
    now = datetime(2026, 11, 17, 10, 0)

    def build(self, *rows: todo_notion.NotionTodo, cards: tuple = (), deadlines: tuple = (), note: str = "",
              statuses: dict | None = None) -> dict:
        return frames.from_todos(list(cards), list(deadlines), frame_id="t1", now=self.now, notion=rows, note=note,
                                 statuses=statuses).frame

    def test_a_notion_row_has_its_key_its_due_words_and_a_box(self) -> None:
        frame = self.build(row_of(P1, "Essay draft", due=date(2026, 11, 20), code="BIO 101"))
        self.assertEqual(frame["body"]["rows"], [{"text": "Essay draft", "meta": "3D · BIO 101", "state": "open",
                                                  "key": "nt-" + P1}])
        self.assertEqual(frame["status"], "ok")

    def test_the_frame_shows_today_first_then_the_newest_overdue_then_upcoming_and_caps_the_rest(self) -> None:
        today = [row_of("1%s" % n + "0" * 30, f"today {n}", due=date(2026, 11, 17)) for n in range(3)]
        overdue = [row_of("2%s" % n + "0" * 30, f"late {n}", due=date(2026, 11, 17 - 1 - n)) for n in range(4)]
        coming = [row_of("3%s" % n + "0" * 30, f"soon {n}", due=date(2026, 11, 18 + n)) for n in range(4)]
        undated = row_of("4" + "0" * 31, "reading", status="In progress")
        rows = self.build(undated, *reversed(coming), *reversed(overdue), *today)["body"]["rows"]
        texts = [row["text"] for row in rows if row["text"]]
        self.assertEqual(texts[:3], ["today 0", "today 1", "today 2"])
        self.assertEqual(texts[3:7], ["late 0", "late 1", "late 2", "late 3"])   # the newest overdue first
        self.assertTrue(all(text.startswith(("today", "late", "soon")) for text in texts))
        self.assertTrue(rows[-1]["meta"] and not rows[-1]["text"])                  # the rest: "+N more"

    def test_a_done_row_still_goes_last_in_the_today_first_order(self) -> None:
        rows = self.build(row_of(P1, "done today", due=date(2026, 11, 17), status="Done"),
                          row_of(P2, "next week", due=date(2026, 11, 24)))["body"]["rows"]
        self.assertEqual([(row["text"], row["state"]) for row in rows],
                         [("next week", "open"), ("done today", "done")])

    def test_overdue_says_so_and_an_undated_in_progress_row_says_that(self) -> None:
        rows = self.build(row_of(P1, "Late", due=date(2026, 11, 10)),
                          row_of(P2, "Reading", status="In progress")).get("body")["rows"]
        self.assertEqual([(row["text"], row["meta"]) for row in rows], [("Late", "OVERDUE"), ("Reading", "In progress")])

    def test_the_course_code_is_added_only_when_it_fits_the_meta_cap(self) -> None:
        long = "X" * 40
        row = self.build(row_of(P1, "Essay", due=date(2026, 11, 20), code=long))["body"]["rows"][0]
        self.assertEqual(row["meta"], "3D")
        self.assertLessEqual(protocol.units(row["meta"]), protocol.META_CAP)
        fits = self.build(row_of(P1, "Essay", due=date(2026, 11, 20), code="C" * 20))["body"]["rows"][0]
        self.assertEqual(fits["meta"], "3D · " + "C" * 20)

    def test_a_bare_number_in_the_course_code_is_never_shown(self) -> None:
        for number in ("12345", "12-345", "  1234 "):
            row = self.build(row_of(P1, "Essay", due=date(2026, 11, 20), code=number))["body"]["rows"][0]
            self.assertEqual(row["meta"], "3D", number)                              # the due words only
        named = self.build(row_of(P1, "Essay", due=date(2026, 11, 20), code="MATH 101"))["body"]["rows"][0]
        self.assertEqual(named["meta"], "3D \u00b7 MATH 101")                         # a code with letters still reads as a course
        undated = self.build(row_of(P2, "Reading", status="In progress", code="12345"))["body"]["rows"][0]
        self.assertEqual(undated["meta"], "In progress")

    def test_done_rows_go_last_and_an_unsaved_one_says_so(self) -> None:
        rows = self.build(row_of(P1, "Ticked", due=date(2026, 11, 18), status="Done", unsaved=True),
                          row_of(P2, "Open", due=date(2026, 11, 25)))["body"]["rows"]
        self.assertEqual([(row["text"], row["state"], row.get("unsaved")) for row in rows],
                         [("Open", "open", None), ("Ticked", "done", True)])

    def test_an_unsaved_flag_on_an_open_row_is_dropped(self) -> None:
        row = self.build(row_of(P1, "Open", due=date(2026, 11, 20), unsaved=True))["body"]["rows"][0]
        self.assertNotIn("unsaved", row)

    def test_the_rows_are_capped_with_a_more_row(self) -> None:
        rows = [row_of(f"{index:02x}" * 16, f"Row {index}", due=date(2026, 11, 18)) for index in range(12)]
        body = self.build(*rows)["body"]["rows"]
        self.assertEqual(len(body), protocol.ROWS_CAP)
        self.assertEqual(body[-1], {"text": "", "meta": "+5 MORE", "state": "open", "key": ""})

    def test_a_card_of_the_same_day_and_words_gives_way_to_the_notion_row(self) -> None:
        waiting = card("Essay draft", "2026-11-20")
        elsewhere = card("Essay draft", "2026-11-22")
        other = card("Book the room", "2026-11-20")
        rows = self.build(row_of(P1, "Essay draft for BIO", due=date(2026, 11, 20)),
                          cards=(waiting, elsewhere, other))["body"]["rows"]
        self.assertEqual(sorted((row["text"], row["state"]) for row in rows),
                         [("Book the room", "waits"), ("Essay draft", "waits"), ("Essay draft for BIO", "open")])
        self.assertEqual([row["key"] for row in rows if row["text"] == "Essay draft for BIO"], ["nt-" + P1])
        self.assertEqual(len(rows), 3)                       # the 11-20 card went, the 11-22 one and the other stay

    def test_without_notion_rows_nothing_is_dropped_and_nothing_changes(self) -> None:
        with_cards = frames.from_todos([card("Essay draft")], [], frame_id="t1", now=self.now).frame
        same = frames.from_todos([card("Essay draft")], [], frame_id="t1", now=self.now, notion=(), note="").frame
        self.assertEqual(with_cards, same)
        self.assertNotIn("note", with_cards["body"])

    def test_a_note_alone_makes_a_frame_and_comes_with_its_code(self) -> None:
        frame = self.build(note=todo_notion.NOTE_SHARE)
        self.assertEqual((frame["status"], frame["body"]), ("ok", {"rows": [], "note": "share"}))
        self.assertEqual(frame["meta"], "")
        self.assertEqual(self.build(note="")["status"], "empty")
        self.assertEqual(self.build(note="Share it!")["status"], "empty")                # not a code: no note at all
        both = self.build(row_of(P1, "Essay", due=date(2026, 11, 20)), note=todo_notion.NOTE_UNSAVED)
        self.assertEqual(both["body"]["note"], "unsaved")

    def test_every_frame_it_makes_passes_the_checker(self) -> None:
        for frame in (self.build(row_of(P1, "Essay", due=date(2026, 11, 20), code="BIO"),
                                 row_of(P2, "Ticked", status="Done", unsaved=True),
                                 row_of(P3, "Reading", status="In progress"), note="unsaved"),
                      self.build(note="share"), self.build(row_of(P1, "x"))):
            clean = json.loads(protocol.check_message(frame).text)
            self.assertEqual(clean["body"], frame["body"])

    def test_the_native_tile_says_not_saved_too(self) -> None:
        self.assertEqual(glance._todo_word({"state": "done", "unsaved": True}), "Not saved")      # noqa: SLF001
        self.assertEqual(glance._todo_word({"state": "done"}), "Done")                           # noqa: SLF001
        self.assertEqual(glance._todo_word({"state": "open", "unsaved": True, "meta": "3D"}), "3D")   # noqa: SLF001


class CheckerTests(unittest.TestCase):
    def refused(self, body: object) -> str:
        message = {"type": "frame", "id": "f1", "kind": "todos", "title": "To-dos", "body": body}
        with self.assertRaises(protocol.Refused) as caught:
            protocol.check_message(message)
        return caught.exception.reason

    row = {"text": "Essay", "meta": "3D", "state": "done", "key": "nt-" + P1}

    def test_the_notion_key_is_nt_and_exactly_32_lowercase_hex(self) -> None:
        self.assertTrue(protocol.is_todo_key("nt-" + P1))
        self.assertLessEqual(len("nt-" + P1), protocol.TODO_KEY_CAP)
        for bad in ("nt-" + P1[:-1], "nt-" + P1 + "0", "nt-" + P1.upper(), "nt-", "nt-" + "g" * 32, "nt-" + "a" * 36,
                    "nt-0123456789abcdef-123456789abcdef"):
            self.assertFalse(protocol.is_todo_key(bad), bad)
            self.assertEqual(self.refused({"rows": [{**self.row, "key": bad}]}), protocol.R_ID, bad)
        for good in ("a1b2c3d4e5f60718", "dl-0123456789ab", "ntx-1", "nt_" + P1, "Nt-abc"):
            self.assertTrue(protocol.is_todo_key(good), good)

    def test_a_press_with_a_notion_key_is_a_request_and_a_bad_one_is_refused(self) -> None:
        known = frozenset({"f1"})
        self.assertEqual(protocol.check_request("todo", f'{{"id":"f1","key":"nt-{P1}","done":true}}', known),
                         protocol.Request("todo", "f1", key="nt-" + P1, on=True))
        with self.assertRaises(protocol.Refused):
            protocol.check_request("todo", '{"id":"f1","key":"nt-zzz","done":true}', known)
        clean = protocol.check_message({"type": "todo_refused", "id": "f1", "key": "nt-" + P1}, known)
        self.assertEqual(json.loads(clean.text)["key"], "nt-" + P1)
        with self.assertRaises(protocol.Refused):
            protocol.check_message({"type": "todo_refused", "id": "f1", "key": "nt-12"}, known)

    def test_unsaved_is_true_on_a_done_row_with_a_key_and_nowhere_else(self) -> None:
        clean = json.loads(protocol.check_message({"type": "frame", "id": "f1", "kind": "todos", "title": "To-dos",
                                                   "body": {"rows": [{**self.row, "unsaved": True}]}}).text)
        self.assertEqual(clean["body"]["rows"], [{**self.row, "unsaved": True}])
        for row, reason in (({**self.row, "state": "open", "unsaved": True}, protocol.R_SHAPE),
                            ({**self.row, "state": "waits", "key": "", "unsaved": True}, protocol.R_SHAPE),
                            ({**self.row, "key": "", "unsaved": True}, protocol.R_SHAPE),
                            ({**self.row, "unsaved": False}, protocol.R_SHAPE),
                            ({**self.row, "unsaved": 1}, protocol.R_SHAPE),
                            ({**self.row, "unsaved": "yes"}, protocol.R_SHAPE),
                            ({**self.row, "unsaved": None}, protocol.R_SHAPE),
                            ({**self.row, "unsafe": True}, protocol.R_FIELD)):
            self.assertEqual(self.refused({"rows": [row]}), reason, row)

    def test_a_note_is_one_of_the_codes_and_never_words(self) -> None:
        self.assertEqual(protocol.TODO_NOTES, ("", "unsaved", "share"))
        for note in ("unsaved", "share"):
            clean = json.loads(protocol.check_message({"type": "frame", "id": "f1", "kind": "todos", "title": "To-dos",
                                                       "body": {"rows": [], "note": note}}).text)
            self.assertEqual(clean["body"], {"rows": [], "note": note})
        clean = json.loads(protocol.check_message({"type": "frame", "id": "f1", "kind": "todos", "title": "To-dos",
                                                   "body": {"rows": [], "note": ""}}).text)
        self.assertEqual(clean["body"], {"rows": []})
        for note in ("Notion didn't answer", "UNSAVED", " share", None, 1, True, ["share"], {"a": 1}):
            self.assertIn(self.refused({"rows": [], "note": note}), (protocol.R_FIELD,), repr(note))
        self.assertEqual(self.refused({"rows": [], "notes": "share"}), protocol.R_FIELD)


# --------------------------------------------------------------------------
# the page's own code
# --------------------------------------------------------------------------

class PageTests(unittest.TestCase):
    js = (ASSETS / "board.js").read_text(encoding="utf-8")
    css = (ASSETS / "board.css").read_text(encoding="utf-8")

    def renderer(self) -> str:
        return self.js[self.js.index("KINDS.todos = function"):self.js.index("function tickMark")]

    def test_the_page_knows_python_s_notes_and_keys(self) -> None:
        notes = re.search(r"var TODO_NOTES = \[([^\]]*)\];", self.js).group(1)
        self.assertEqual(re.findall(r"'([a-z]+)'", notes), [note for note in protocol.TODO_NOTES if note])
        words = re.search(r"var TODO_NOTE_WORDS = \{(.*?)\};", self.js, re.S).group(1)
        self.assertEqual(re.findall(r"^\s*\{?\s*(\w+):", words, re.M), ["unsaved", "share"])
        self.assertIn("Notion didn't answer, so these are kept here. Jarvis saves them at the next rescan.", words)
        self.assertIn("Share the To-do's database with Jarvis in Notion.", words)
        key = re.search(r"var NOTION_KEY = /\^nt-\[0-9a-f\]\{(\d+)\}\$/;", self.js)
        self.assertEqual(int(key.group(1)), 32)
        self.assertIn("function todoKey(value)", self.js)
        self.assertEqual(self.js.count("TODO_KEY.test("), 1)                           # only through todoKey

    def test_the_renderer_checks_the_new_fields_and_holds_no_word_of_the_data_in_an_attribute(self) -> None:
        renderer = self.renderer()
        self.assertIn("onlyKeys(data, ['rows', 'note', 'later', 'pick'])", renderer)    # (later, pick: Later and Schedule)
        self.assertIn("TODO_NOTES.indexOf(data.note) < 0", renderer)
        self.assertIn("['text', 'meta', 'state', 'key', 'unsaved', 'summary', 'go', 'host', 'acts', 'act_token',\n"
                      "                             'ref', 'slots', 'back', 'sched', 'sched_wait']", renderer)
        # (summary, go, host, acts: the Next-up plan; ref, slots, back, sched: Later and Schedule)
        self.assertIn("row.unsaved === true && row.state === 'done'", renderer)
        self.assertIn("make('p', 'td-note', TODO_NOTE_WORDS[data.note])", renderer)     # the page's own words, by code
        self.assertNotIn("innerHTML", renderer)
        self.assertNotIn("setAttribute('aria-label'", renderer)
        self.assertNotRegex(renderer, r"setAttribute\('(?:title|alt|data-[a-z-]+)'")
        self.assertIn("WORDS.notSaved", renderer)

    def test_the_badge_is_amber_and_the_note_is_a_line_under_the_list(self) -> None:
        self.assertIn("notSaved: 'Not saved'", self.js)
        self.assertIn(".td-row.done.unsaved .td-meta { color: var(--amber); }", self.css)
        self.assertRegex(self.css, r"\.td-note \{[^}]*var\(--amber-tx\)")

    def test_an_un_tick_clears_the_flag_and_a_done_row_keeps_it_through_a_press(self) -> None:
        tick = self.js[self.js.index("function tickTo"):self.js.index("function todoOrder")]
        self.assertIn("info.unsaved = false", tick)
        self.assertIn("classList.toggle('unsaved', done && info.unsaved)", tick)
        self.assertIn("(info.unsaved ? WORDS.notSaved : WORDS.done)", tick)


# --------------------------------------------------------------------------
# the app
# --------------------------------------------------------------------------

def database_config(database: str = DATABASE) -> str:
    # These cases are about reading and ticking the list: the page's to-do cards are not added to it by themselves
    # here (that is test_todo_auto's, under [autonomy] todos, on by default).
    return f'\n[todo]\nnotion_database = "{database}"\n\n[autonomy]\ntodos = false\n'


class Clock:
    """A wall clock (seconds) a test steps by hand (todo_rescan.RescanSchedule)."""

    def __init__(self, start: float = 1_000_000.0) -> None:
        self.at = start

    def __call__(self) -> float:
        return self.at

    def advance(self, seconds: float) -> None:
        self.at += seconds


class NotionAppCase(unittest.TestCase):
    """One AppController (offscreen, nothing real reached) whose Notion client is a FakeNotion."""

    configured = True

    def setUp(self) -> None:
        self.app = AppHarness(self, ask=False, config_extra=database_config() if self.configured else "")
        self.c = self.app.c
        self.clock = Clock()
        self.c._rescan = todo_rescan.RescanSchedule(3, clock=self.clock)                  # noqa: SLF001 - fake time
        self.c._request_agenda = lambda **kwargs: None                                    # noqa: SLF001 - no calendar here
        self.session = FakeNotion(*self.batches())
        self.c.client = client_for(self.session)
        for name in ("_start_fetch", "_accept_briefing", "_begin_reading", "_announce", "_arrive", "enter_reading",
                     "open_assistant", "show_prompt", "_say", "_newer_briefing", "_replace_briefing"):
            patcher = mock.patch.object(self.c, name)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(self.c.rundown, "ensure")
        patcher.start()
        self.addCleanup(patcher.stop)
        built = self.page()
        patcher = mock.patch.object(ui, "fetch_briefing", side_effect=lambda client, page_id: built)
        patcher.start()
        self.addCleanup(patcher.stop)

    def batches(self) -> list[list[dict]]:
        today = self.today()
        return [[page(P1, "Zebra quarterly report", status="In progress", due=day(2, today), code="ZOO 200"),
                 page(P2, "Quokka field notes", due=day(5, today)),
                 page(P3, "Axolotl reading", status="In progress"),
                 page(ARCHIVED_PAGE, "Hidden archive item", due=day(1, today), year=("ARCHIVE",)),
                 page(P4, "Faraway thing", due=day(40, today))]]

    def today(self) -> date:
        return self.app.clock.now().date()

    def page(self) -> object:
        from tests.test_todo_rescan import page_with

        return page_with(self.app, deadlines=(f"Old briefing deadline | {day(3, self.today())} | Canvas",))

    def rescan(self, reason: str = todo_rescan.REASON_SPOKEN) -> bool:
        began = self.c.rescan_todos(reason)
        self.assertTrue(wait_for(lambda: not self.c._rescan.running, 8.0))               # noqa: SLF001
        return began

    def settle_worker(self) -> None:
        self.assertTrue(wait_for(lambda: not self.c._tn_busy, 8.0))                      # noqa: SLF001
        wait_for(lambda: False, 0.05)

    def start_up(self) -> None:
        """The app's start: the database is read once."""
        self.assertTrue(self.c._tn_request(query=True))                                  # noqa: SLF001
        self.settle_worker()

    def texts(self, key: str = "now-todos") -> list[str]:
        return [row["text"] for row in self.frame(key)["body"]["rows"]]

    def mine(self) -> list[dict]:
        """The frame's rows that are the database's."""
        return [row for row in self.frame()["body"]["rows"] if row["key"].startswith("nt-")]

    def frame(self, key: str = "now-todos") -> dict:
        here = SimpleNamespace(host=self.c, _now=self.c._now, _hour24=lambda: False)     # noqa: SLF001
        build = canvas_now.NowController._todos(here)                                    # noqa: SLF001
        return build(key).frame if build is not None else {"body": {"rows": []}, "status": "none"}

    def key(self, page_id: str) -> str:
        return "nt-" + page_id


class OffCase(NotionAppCase):
    configured = False

    def test_unconfigured_nothing_exists_and_the_old_sources_are_the_list(self) -> None:
        self.assertIsNone(self.c._tn)                                                     # noqa: SLF001
        self.assertIsNone(self.c.todo_notion_view())
        self.assertIsNone(todo_notion.view_of(self.c))
        self.assertFalse(self.c._tn_request(query=True))                                  # noqa: SLF001
        self.assertFalse(self.c.on_todo_tick("nt-" + P1, True))
        self.rescan()
        self.assertEqual(self.session.calls, [])                                          # never a request to the database
        self.assertEqual(sorted(self.texts()), ["Old briefing deadline", "Read chapter 4"])
        self.assertNotIn(todo_rescan.SOURCE_NOTION, self.c._todo_sources())              # noqa: SLF001
        self.assertFalse((self.c.config.data_dir / todo_notion.TODO_NOTION_FILE).exists())
        self.assertFalse((self.c.config.data_dir / todo_notion.OUTBOX_FILE).exists())

    def test_a_deadline_still_ticks_as_before(self) -> None:
        self.rescan()
        item = self.c._merged_deadlines[0]                                                # noqa: SLF001
        key = agenda.deadline_key(item.title, item.due, self.c._now())                    # noqa: SLF001
        self.assertTrue(self.c.on_todo_tick(key, True))


class ReadCase(NotionAppCase):
    def test_a_rescan_reads_the_database_once_and_its_rows_are_the_list(self) -> None:
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.assertTrue(self.rescan())
        self.assertEqual([call[0] for call in self.session.calls], ["POST"])
        self.assertEqual(self.session.calls[0][1], f"https://api.notion.com/v1/databases/{DATABASE}/query")
        self.assertEqual(self.session.calls[0][2], todo_notion.query_body())
        rows = self.mine()
        self.assertEqual([row["text"] for row in rows], ["Zebra quarterly report", "Quokka field notes", "Axolotl reading"])
        self.assertEqual([row["meta"] for row in rows], ["2D · ZOO 200", "5D", "In progress"])
        self.assertEqual([row["key"] for row in rows], ["nt-" + P1, "nt-" + P2, "nt-" + P3])
        self.assertIn("Read chapter 4", self.texts())                                    # the page's card stays
        self.assertIn("To-do database read: 3 row(s) kept", "\n".join(logs.output))
        self.assertIsNotNone(todo_rescan.as_of(self.c))
        self.assertIn(todo_rescan.SOURCE_NOTION, self.c._todo_sources())                  # noqa: SLF001

    def test_the_pages_and_the_calendars_deadlines_leave_the_frame_but_not_the_other_lists(self) -> None:
        self.rescan()
        self.assertNotIn("Old briefing deadline", self.texts())
        self.assertEqual([item.title for item in self.c._merged_deadlines], ["Old briefing deadline"])   # noqa: SLF001
        self.assertEqual([item.title for item in self.c._page_deadlines], ["Old briefing deadline"])     # noqa: SLF001

    def test_an_ask_answer_s_to_do_frame_takes_the_same_rows(self) -> None:
        self.rescan()
        here = SimpleNamespace(host=self.c, feed=SimpleNamespace(holds=lambda _kind: False), _now=self.c._now,   # noqa: SLF001
                               _hour24=lambda: False)
        entries = desk_ui.DeskController._todo_entries(here, SimpleNamespace(cards=[]), "what are my to-dos")    # noqa: SLF001
        rows = [row for row in entries[0][1]("t1").frame["body"]["rows"] if row["key"].startswith("nt-")]
        self.assertEqual([row["text"] for row in rows], ["Zebra quarterly report", "Quokka field notes", "Axolotl reading"])

    def test_cards_stay_and_one_matching_a_notion_row_of_the_same_day_gives_way(self) -> None:
        today = self.today()
        self.rescan()
        self.c._actions = [card("Zebra quarterly report", day(2, today)), card("Book the room", day(4, today))]   # noqa: SLF001
        rows = self.frame()["body"]["rows"]
        self.assertEqual(sorted((row["text"], row["state"]) for row in rows),
                         [("Axolotl reading", "open"), ("Book the room", "waits"), ("Quokka field notes", "open"),
                          ("Zebra quarterly report", "open")])

    def test_the_read_happens_at_the_start_too_and_stamps_it(self) -> None:
        self.assertIsNone(todo_rescan.as_of(self.c))
        self.start_up()
        self.assertEqual(len(self.session.queries()), 1)
        self.assertEqual(self.mine()[0]["text"], "Zebra quarterly report")
        self.c._todo_stamps.stamp(todo_rescan.SOURCE_PAGE, self.app.clock.now())          # noqa: SLF001 - the page's own
        self.assertEqual(todo_rescan.as_of(self.c), self.app.clock.now())

    def test_a_cache_from_an_earlier_run_is_the_list_before_anything_is_read(self) -> None:
        self.start_up()
        later = AppHarness(self, ask=False, config_extra=database_config(),
                           prepare=lambda cfg: self.copy_cache(cfg))
        view = later.c.todo_notion_view()
        self.assertEqual([row.title for row in view.rows], ["Zebra quarterly report", "Quokka field notes", "Axolotl reading"])
        self.assertEqual(later.c._todo_stamps.as_of([todo_rescan.SOURCE_NOTION]), self.app.clock.now())   # noqa: SLF001

    def copy_cache(self, cfg: config.Config) -> None:
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        (cfg.data_dir / todo_notion.TODO_NOTION_FILE).write_bytes(
            (self.c.config.data_dir / todo_notion.TODO_NOTION_FILE).read_bytes())

    def test_offline_the_last_good_copy_and_its_time_stay(self) -> None:
        self.rescan()
        first = todo_rescan.as_of(self.c)
        shown = self.texts()
        self.assertIsNotNone(first)
        self.session.query_error = "offline"
        self.app.clock.advance(180)
        self.clock.advance(3 * 3600)
        with self.assertLogs("briefing_reader.ui", level="INFO") as logs:
            self.rescan(todo_rescan.REASON_TIMER)
        self.assertEqual(self.texts(), shown)
        self.assertEqual(todo_rescan.as_of(self.c), first)
        lines = [line for line in logs.output if "could not be read" in line]
        self.assertEqual(len(lines), 1)

    def test_a_read_that_fails_still_ends_the_rescan_and_asks_nothing_twice(self) -> None:
        self.session.query_error = 500
        self.rescan()
        self.assertEqual(len(self.session.queries()), 4)                                  # the call and its 3 retries
        self.assertFalse(self.c._rescan.running)                                          # noqa: SLF001
        self.assertEqual(sorted(self.texts()), ["Old briefing deadline", "Read chapter 4"])   # (no cache: the old sources)

    def test_no_log_line_holds_a_title_a_page_id_the_database_id_or_the_token(self) -> None:
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.rescan()
            key = self.key(P1)
            self.c.on_todo_tick(key, True)
            self.settle_worker()
            self.session.write_error = "offline"
            self.c.on_todo_tick(self.key(P2), True)
            self.settle_worker()
            self.session.query_error = 404
            self.app.clock.advance(180)
            self.clock.advance(3 * 3600)
            self.rescan(todo_rescan.REASON_TIMER)
        text = "\n".join(logs.output)
        for word in ("Zebra", "Quokka", "Axolotl", "Hidden archive", "ZOO 200", TOKEN):
            self.assertNotIn(word, text, word)
        self.assertIn("To-do database read", text)
        self.assertIn("POST databases/\u2026/query", text)                                  # (the shape, no id)
        self.assertIn("PATCH pages/\u2026", text)
        for word in (P1, P2, P3, DATABASE):                                               # no id in any line: ours, the client's
            self.assertNotIn(word, text, word)


class TickCase(NotionAppCase):
    def setUp(self) -> None:
        super().setUp()
        self.start_up()

    def test_a_tick_writes_the_status_alone_off_the_gui_thread_and_the_row_shows_done_at_once(self) -> None:
        threads: list[str] = []
        original = self.session.patch

        def patch(*args: Any, **kwargs: Any) -> FakeResponse:
            threads.append(threading.current_thread().name)
            return original(*args, **kwargs)

        self.session.patch = patch                                                        # type: ignore[method-assign]
        self.assertTrue(self.c.on_todo_tick(self.key(P2), True))
        row = next(row for row in self.frame()["body"]["rows"] if row["key"] == self.key(P2))
        self.assertEqual(row["state"], "done")                                            # optimistic: before the answer
        self.settle_worker()
        self.assertEqual(self.session.writes(), [("PATCH", f"https://api.notion.com/v1/pages/{P2}",
                                                  {"properties": {"Status": {"status": {"name": "Done"}}}})])
        self.assertTrue(threads and all(name.startswith("todo-notion-") for name in threads))
        self.assertNotEqual(threads[0], threading.current_thread().name)
        self.assertEqual(self.c._tn.pending, {})                                          # noqa: SLF001 - saved: no outbox
        self.assertFalse(self.frame()["body"].get("note"))

    def test_an_un_tick_sets_back_the_status_the_row_had(self) -> None:
        self.assertTrue(self.c.on_todo_tick(self.key(P1), True))                          # it was In progress
        self.settle_worker()
        self.assertTrue(self.c.on_todo_tick(self.key(P1), False))
        self.settle_worker()
        self.assertEqual([call[2]["properties"]["Status"]["status"]["name"] for call in self.session.writes()],
                         ["Done", "In progress"])
        self.assertEqual(self.session.status_of[P1], "In progress")
        self.assertEqual(next(row for row in self.frame()["body"]["rows"] if row["key"] == self.key(P1))["state"], "open")

    def test_only_a_page_of_the_last_read_is_written(self) -> None:
        for key in ("nt-" + P4, "nt-" + ARCHIVED_PAGE, "nt-" + "f" * 32, "nt-short", "nt-" + P1.upper(), "dl-0123456789ab",
                    "", "nt-"):
            self.assertFalse(self.c.on_todo_tick(key, True), key)
        self.assertFalse(self.c.on_todo_tick(7, True))                                    # type: ignore[arg-type]
        self.assertEqual(self.session.writes(), [])
        self.assertFalse(self.c.on_todo_tick(self.key(P2), False))                        # open already: not a change
        self.assertEqual(self.session.writes(), [])

    def test_a_write_that_cannot_be_made_stays_in_the_outbox_and_the_row_says_not_saved(self) -> None:
        self.session.write_error = "offline"
        self.assertTrue(self.c.on_todo_tick(self.key(P2), True))
        self.settle_worker()
        self.assertEqual(self.c._tn.pending, {P2: "Done"})                                # noqa: SLF001
        outbox = json.loads((self.c.config.data_dir / todo_notion.OUTBOX_FILE).read_text("ascii"))
        self.assertEqual(list(outbox["pending"]), [P2])
        frame = self.frame()
        row = next(row for row in frame["body"]["rows"] if row["key"] == self.key(P2))
        self.assertEqual((row["state"], row.get("unsaved")), ("done", True))
        self.assertEqual(frame["body"]["note"], "unsaved")
        json.loads(protocol.check_message(frame).text)                                    # (the checker takes it)

    def test_the_outbox_is_sent_first_at_the_next_rescan_and_then_the_database_is_read(self) -> None:
        self.session.write_error = 503
        self.c.on_todo_tick(self.key(P2), True)
        self.settle_worker()
        self.session.calls.clear()
        self.session.write_error = None
        self.app.clock.advance(180)
        self.clock.advance(3 * 3600)
        self.rescan(todo_rescan.REASON_TIMER)
        self.assertEqual([call[0] for call in self.session.calls], ["PATCH", "POST"])
        self.assertEqual(self.session.calls[0][2], {"properties": {"Status": {"status": {"name": "Done"}}}})
        self.assertEqual(self.c._tn.pending, {})                                          # noqa: SLF001
        self.assertNotIn("Quokka field notes", self.texts())                              # it is Done in Notion now
        self.assertFalse((self.frame()["body"]).get("note"))
        self.assertEqual(json.loads((self.c.config.data_dir / todo_notion.OUTBOX_FILE).read_text("ascii"))["pending"], {})

    def test_still_offline_at_the_next_rescan_keeps_it_and_the_row_done(self) -> None:
        self.session.write_error = "offline"
        self.session.query_error = "offline"
        self.c.on_todo_tick(self.key(P2), True)
        self.settle_worker()
        self.app.clock.advance(180)
        self.clock.advance(3 * 3600)
        self.rescan(todo_rescan.REASON_TIMER)
        self.assertEqual(self.c._tn.pending, {P2: "Done"})                                # noqa: SLF001
        row = next(row for row in self.frame()["body"]["rows"] if row["key"] == self.key(P2))
        self.assertEqual((row["state"], row.get("unsaved")), ("done", True))

    def test_the_outbox_of_an_earlier_run_is_sent_at_the_start(self) -> None:
        self.session.write_error = "offline"
        self.c.on_todo_tick(self.key(P2), True)
        self.settle_worker()
        outbox = (self.c.config.data_dir / todo_notion.OUTBOX_FILE).read_bytes()
        cache = (self.c.config.data_dir / todo_notion.TODO_NOTION_FILE).read_bytes()

        def prepare(cfg: config.Config) -> None:
            cfg.data_dir.mkdir(parents=True, exist_ok=True)
            (cfg.data_dir / todo_notion.OUTBOX_FILE).write_bytes(outbox)
            (cfg.data_dir / todo_notion.TODO_NOTION_FILE).write_bytes(cache)

        later = AppHarness(self, ask=False, config_extra=database_config(), prepare=prepare)
        session = FakeNotion(*self.batches())
        later.c.client = client_for(session)
        row = next(row for row in later.c.todo_notion_view().rows if row.page_id == P2)
        self.assertTrue(row.done and row.unsaved)                                         # shown NOT SAVED from the start
        later.c._tn_request(query=True)                                                   # noqa: SLF001
        self.assertTrue(wait_for(lambda: not later.c._tn_busy, 8.0))                      # noqa: SLF001
        self.assertEqual([call[0] for call in session.calls], ["PATCH", "POST"])
        self.assertEqual(later.c._tn.pending, {})                                         # noqa: SLF001

    def earlier_run(self) -> tuple[bytes, bytes]:
        """The outbox and the cache a run leaves behind when its write could not be made."""
        self.session.write_error = "offline"
        self.c.on_todo_tick(self.key(P2), True)
        self.settle_worker()
        self.session.write_error = None
        return ((self.c.config.data_dir / todo_notion.OUTBOX_FILE).read_bytes(),
                (self.c.config.data_dir / todo_notion.TODO_NOTION_FILE).read_bytes())

    def later_run(self, database: str, *, outbox: bytes | None, cache: bytes | None) -> tuple[AppHarness, FakeNotion]:
        def prepare(cfg: config.Config) -> None:
            cfg.data_dir.mkdir(parents=True, exist_ok=True)
            for name, content in ((todo_notion.OUTBOX_FILE, outbox), (todo_notion.TODO_NOTION_FILE, cache)):
                if content is not None:
                    (cfg.data_dir / name).write_bytes(content)

        later = AppHarness(self, ask=False, config_extra=database_config(database), prepare=prepare)
        session = FakeNotion(*self.batches())
        later.c.client = client_for(session)
        later.c._tn_request(query=True)                                                   # noqa: SLF001
        self.assertTrue(wait_for(lambda: not later.c._tn_busy, 8.0))                      # noqa: SLF001
        return later, session

    def test_another_database_with_a_change_in_the_outbox_writes_nothing(self) -> None:
        outbox, cache = self.earlier_run()
        later, session = self.later_run(OTHER_DATABASE, outbox=outbox, cache=cache)
        self.assertEqual(session.writes(), [])
        self.assertEqual([call[0] for call in session.calls], ["POST"])
        self.assertEqual(session.calls[0][1], f"https://api.notion.com/v1/databases/{OTHER_DATABASE}/query")
        self.assertEqual(later.c._tn.pending, {})                                         # noqa: SLF001

    def test_a_change_in_the_outbox_with_no_cache_writes_nothing(self) -> None:
        outbox, _cache = self.earlier_run()
        later, session = self.later_run(DATABASE, outbox=outbox, cache=None)
        self.assertEqual(session.writes(), [])
        self.assertEqual(later.c._tn.pending, {})                                         # noqa: SLF001

    def test_a_change_for_a_page_the_list_does_not_hold_writes_nothing(self) -> None:
        outbox, cache = self.earlier_run()
        data = json.loads(cache.decode("ascii"))
        data["rows"] = [row for row in data["rows"] if row["id"] != P2]
        later, session = self.later_run(DATABASE, outbox=outbox, cache=json.dumps(data).encode("ascii"))
        self.assertEqual(session.writes(), [])
        self.assertEqual(later.c._tn.pending, {})                                         # noqa: SLF001

    def test_a_page_notion_refuses_is_dropped_and_the_row_goes_back(self) -> None:
        for status in (401, 403, 404):
            with self.subTest(status=status):
                self.session.write_errors = {P2: status}
                self.assertTrue(self.c.on_todo_tick(self.key(P2), True))
                self.assertEqual(self.session.status_of.get(P2), None)
                with self.assertLogs("briefing_reader.ui", level="INFO") as logs:
                    self.settle_worker()
                self.assertEqual(self.c._tn.pending, {})                                  # noqa: SLF001
                row = next(row for row in self.frame()["body"]["rows"] if row["key"] == self.key(P2))
                self.assertEqual((row["state"], row.get("unsaved")), ("open", None))
                self.assertEqual(len([line for line in logs.output if "refused" in line]), 1)
                self.assertNotIn("Quokka", "\n".join(logs.output))
        written = [call for call in self.session.writes()]
        self.assertEqual(len(written), 3)                                                 # once each: never retried

    def test_a_tick_while_a_read_runs_is_sent_after_it(self) -> None:
        self.session.gate = threading.Event()
        self.session.entered.clear()
        self.assertTrue(self.c._tn_request(query=True))                                   # noqa: SLF001
        self.assertTrue(self.session.entered.wait(5))
        self.assertTrue(self.c.on_todo_tick(self.key(P2), True))                          # the worker is busy
        self.assertEqual(self.session.writes(), [])
        self.session.gate.set()
        self.assertTrue(wait_for(lambda: bool(self.session.writes()) and not self.c._tn_busy, 8.0))   # noqa: SLF001
        self.assertEqual(self.session.status_of[P2], "Done")
        self.assertEqual(self.c._tn.pending, {})                                          # noqa: SLF001

    def test_a_rescan_asked_while_a_tick_is_being_sent_waits_for_it_and_then_reads(self) -> None:
        gate = threading.Event()
        original = self.session.patch
        entered = threading.Event()

        def patch(*args: Any, **kwargs: Any) -> FakeResponse:
            entered.set()
            gate.wait(5)
            return original(*args, **kwargs)

        self.session.patch = patch                                                        # type: ignore[method-assign]
        self.c.on_todo_tick(self.key(P2), True)
        self.assertTrue(entered.wait(5))
        self.session.calls.clear()
        threading.Timer(0.2, gate.set).start()
        self.assertTrue(self.rescan())                                                    # waits for the worker, then reads
        self.assertEqual([call[0] for call in self.session.calls], ["PATCH", "POST"])


class NotSharedCase(NotionAppCase):
    def setUp(self) -> None:
        super().setUp()
        self.session.query_error = 404

    def test_the_old_sources_show_with_the_share_note_and_one_line_is_logged(self) -> None:
        with self.assertLogs("briefing_reader.ui", level="INFO") as logs:
            self.rescan()
        frame = self.frame()
        self.assertEqual(sorted(row["text"] for row in frame["body"]["rows"]), ["Old briefing deadline", "Read chapter 4"])
        self.assertEqual(frame["body"]["note"], "share")
        lines = [line for line in logs.output if "not shared" in line]
        self.assertEqual(len(lines), 1)
        self.assertIn("HTTP 404", lines[0])
        view = self.c.todo_notion_view()
        self.assertEqual((view.rows, view.note, view.replaces), ((), "share", False))
        self.assertNotIn(todo_rescan.SOURCE_NOTION, self.c._todo_sources())              # noqa: SLF001

    def test_it_is_never_retried_in_a_loop(self) -> None:
        self.rescan()
        self.assertEqual(len(self.session.queries()), 1)
        wait_for(lambda: False, 0.4)
        self.assertEqual(len(self.session.queries()), 1)
        self.assertFalse(self.c._tn_request(query=False))                                 # noqa: SLF001
        self.assertEqual(len(self.session.calls), 1)

    def test_401_and_403_are_the_same(self) -> None:
        for status in (401, 403):
            self.session.query_error = status
            self.session.calls.clear()
            self.c._tn.unshared = False                                                   # noqa: SLF001
            self.start_up()
            self.assertEqual(self.c.todo_notion_view().note, "share", status)
            self.assertEqual(len(self.session.calls), 1)

    def test_a_note_alone_is_a_frame_when_the_old_sources_are_empty(self) -> None:
        self.start_up()
        frame = self.frame()
        self.assertEqual((frame["body"]["rows"], frame["body"]["note"]), ([], "share"))

    def test_once_it_is_shared_the_list_is_the_database_again(self) -> None:
        self.rescan()
        self.session.query_error = None
        self.app.clock.advance(180)
        self.clock.advance(3 * 3600)
        self.rescan(todo_rescan.REASON_TIMER)
        self.assertEqual(self.mine()[0]["text"], "Zebra quarterly report")
        self.assertFalse(self.frame()["body"].get("note"))


if __name__ == "__main__":
    unittest.main()
