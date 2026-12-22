"""To-dos go onto the Notion list at once (less friction part 1: autonomy.py, todo_auto.py, ui.py's _ta_* methods).

Covered: the ``[autonomy]`` table and ``autonomy.allowed``; the ledger (file, reload, another database, undone entries,
LF line ends); ``decide`` (which card does what); ``create`` / ``archive`` against a fake Notion client (the row's
properties, 403 / offline / odd answers); and the app (AppHarness: Qt offscreen, a fake Notion session, nothing real
reached): a to-do is added at once and its card says so with Undo, the same to-do twice is added once, a title already
open in Notion is not added, Undo archives the page, a refusal or no database or ``[autonomy]`` off leaves the old card
exactly as it was, a to-do with a time block gets its row and keeps its "Add block" card. Every name is invented.
"""

from __future__ import annotations

import copy
import dataclasses
import time
import threading
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any

import requests
from PySide6.QtWidgets import QApplication

from briefing_reader import actions, autonomy, config, go_links, hud, todo_auto, todo_notion, ui
from briefing_reader.rundown import RundownItem
from briefing_reader.actions import SOURCE_ASK, SOURCE_BRIEFING, SOURCE_CAPTURE, SOURCE_STANDING, parse_action_line
from tests.test_todo_notion import DATABASE, OTHER_DATABASE, FakeResponse, client_for, failure
from tests.ui_fakes import AppHarness, fonts, settle, wait_for

NOON = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
POSTER = "Todo: title=Print the poster | due=2026-10-08 | block= | acct= | link="
REGISTRAR = "Todo: title=Email the registrar | due=2026-10-12 | block= | acct= | link="
BLOCK = "Todo: title=Read chapter 4 | due=2026-10-07 | block=2026-10-06 19:00-21:00 | acct= | link="
LOGGER = "briefing_reader.todo_auto"
UI_LOGGER = "briefing_reader.ui"

_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_todo_auto", "-platform", "offscreen"])
    fonts()


def card_of(line: str, source: str = SOURCE_BRIEFING) -> actions.ProposedAction:
    return dataclasses.replace(parse_action_line(line), source=source)


def database_config(extra: str = "") -> str:
    return f'\n[todo]\nnotion_database = "{DATABASE}"\n{extra}'


class FakeNotion:
    """A requests-like session: ``post`` to /pages creates a row (and records it), any other post answers an empty query;
    ``patch`` archives a page. ``create_error`` / ``archive_error``: None, an HTTP status or "offline"."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.create_error: int | str | None = None
        self.archive_error: int | str | None = None
        self.created: list[dict] = []
        self.archived: list[str] = []
        self._lock = threading.Lock()

    def _fail(self, how: int | str | None, url: str) -> FakeResponse | None:
        if how is None:
            return None
        if how == "offline":
            raise requests.ConnectionError("Max retries exceeded")
        return failure(int(how), "x")

    def post(self, url: str, json: Any = None, headers: dict | None = None, timeout: float | None = None) -> FakeResponse:
        with self._lock:
            self.calls.append(("POST", url, copy.deepcopy(json)))
            if not url.endswith("/pages"):
                return FakeResponse(200, {"object": "list", "results": [], "has_more": False, "next_cursor": None})
            bad = self._fail(self.create_error, url)
            if bad is not None:
                return bad
            page_id = f"{len(self.created) + 1:032x}"
            self.created.append({"id": page_id, "body": copy.deepcopy(json)})
            return FakeResponse(200, {"object": "page", "id": page_id})

    def patch(self, url: str, json: Any = None, headers: dict | None = None, timeout: float | None = None) -> FakeResponse:
        with self._lock:
            self.calls.append(("PATCH", url, copy.deepcopy(json)))
            bad = self._fail(self.archive_error, url)
            if bad is not None:
                return bad
            page_id = url.rsplit("/", 1)[1]
            self.archived.append(page_id)
            return FakeResponse(200, {"object": "page", "id": page_id, "archived": True})

    def get(self, url: str, params: dict | None = None, headers: dict | None = None, timeout: float | None = None):
        return FakeResponse(200, {"results": [], "has_more": False})

    def posts(self) -> list[tuple[str, str, Any]]:
        return [call for call in self.calls if call[0] == "POST" and call[1].endswith("/pages")]


# --------------------------------------------------------------------------
class ConfigTests(unittest.TestCase):
    def load(self, text: str) -> config.Config:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.toml").write_text(text, encoding="utf-8")
            return config.load_config(root, environ={"LOCALAPPDATA": str(root / "local")})

    def test_the_defaults_are_on_and_an_absent_table_holds_them(self) -> None:
        self.assertEqual(config.AutonomyConfig(), config.AutonomyConfig(enabled=True, todos=True))
        self.assertEqual(self.load("").autonomy, config.AutonomyConfig())
        self.assertEqual(self.load("[autonomy]\n").autonomy, config.AutonomyConfig())
        self.assertIn("autonomy", config._KNOWN_TABLES)       # noqa: SLF001

    def test_each_switch_is_read(self) -> None:
        self.assertEqual(self.load("[autonomy]\nenabled = false\n").autonomy, config.AutonomyConfig(enabled=False))
        self.assertEqual(self.load("[autonomy]\ntodos = false\n").autonomy, config.AutonomyConfig(todos=False))

    def test_a_bad_value_is_the_default_with_a_warning(self) -> None:
        with self.assertLogs("briefing_reader.config", level="WARNING") as logged:
            cfg = self.load('[autonomy]\ntodos = "no"\nspeed = 1\n')
        self.assertEqual(cfg.autonomy, config.AutonomyConfig())
        text = "\n".join(logged.output)
        self.assertIn("autonomy.todos", text)
        self.assertIn("unknown setting autonomy.speed", text)

    def test_allowed_needs_the_master_switch_and_the_kinds_own(self) -> None:
        on = self.load("")
        self.assertTrue(autonomy.allowed(on, "todos"))
        self.assertFalse(autonomy.allowed(self.load("[autonomy]\nenabled = false\n"), "todos"))
        self.assertFalse(autonomy.allowed(self.load("[autonomy]\ntodos = false\n"), "todos"))
        self.assertFalse(autonomy.allowed(on, "unknown-kind"))
        self.assertTrue(autonomy.allowed(object(), "todos"))     # a config without the table: the defaults


# --------------------------------------------------------------------------
class LedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_a_record_survives_a_reload_and_the_file_is_ascii_with_lf(self) -> None:
        ledger = todo_auto.Ledger(self.dir, DATABASE)
        ledger.record("k1", "a1" * 16, "Print the poster!", NOON)
        again = todo_auto.Ledger(self.dir, DATABASE)
        entry = again.get("k1")
        self.assertEqual((entry.page_id, entry.title, entry.undone), ("a1" * 16, "print the poster", False))
        raw = (self.dir / todo_auto.LEDGER_FILE).read_bytes()
        self.assertNotIn(b"\r", raw)
        raw.decode("ascii")

    def test_a_file_of_another_database_is_ignored_whole(self) -> None:
        todo_auto.Ledger(self.dir, DATABASE).record("k1", "a1" * 16, "x", NOON)
        self.assertIsNone(todo_auto.Ledger(self.dir, OTHER_DATABASE).get("k1"))

    def test_undone_entries_stay_but_hold_no_title(self) -> None:
        ledger = todo_auto.Ledger(self.dir, DATABASE)
        ledger.record("k1", "a1" * 16, "Print the poster", NOON)
        self.assertIn("print the poster", ledger.titles())
        ledger.mark_undone("k1")
        self.assertTrue(todo_auto.Ledger(self.dir, DATABASE).get("k1").undone)
        self.assertEqual(ledger.titles(), frozenset())

    def test_the_undo_window_is_24_hours(self) -> None:
        entry = todo_auto.Ledger(self.dir, DATABASE).record("k1", "a1" * 16, "x", NOON)
        self.assertTrue(entry.live(NOON + timedelta(hours=23, minutes=59)))
        self.assertFalse(entry.live(NOON + timedelta(hours=24, minutes=1)))
        self.assertAlmostEqual(entry.remaining(NOON + timedelta(hours=1)), 23 * 3600, delta=1)

    def test_a_broken_file_is_ignored(self) -> None:
        (self.dir / todo_auto.LEDGER_FILE).write_text("{not json", encoding="utf-8")
        with self.assertLogs(LOGGER, level="WARNING"):
            ledger = todo_auto.Ledger(self.dir, DATABASE)
        self.assertEqual(ledger.entries, {})

    def test_the_title_key_ignores_case_punctuation_and_a_lead_word(self) -> None:
        self.assertEqual(todo_auto.title_key("DUE: Print   the poster!"), todo_auto.title_key("print the poster"))
        self.assertEqual(todo_auto.title_key(""), "")


class DecideTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = todo_auto.Ledger(Path(tmp.name), DATABASE)

    def decide(self, line: str = POSTER, **kwargs: Any) -> str:
        args: dict[str, Any] = dict(ledger=self.ledger, open_titles=frozenset(), now=NOON, in_flight=frozenset(),
                                    failed=frozenset(), decided=False, edited=False)
        args.update(kwargs)
        return todo_auto.decide(card_of(line), **args)

    def test_a_new_to_do_is_created_and_one_with_a_block_keeps_its_card(self) -> None:
        self.assertEqual(self.decide(), todo_auto.CREATE)
        self.assertEqual(self.decide(BLOCK), todo_auto.CREATE_KEEP)

    def test_only_a_plain_todo_card_takes_part(self) -> None:
        self.assertEqual(self.decide("Calendar: Club meeting | 2026-10-06 17:00-18:00 | | Room 2 |"), todo_auto.SHOW)
        self.assertEqual(self.decide("Todo: Print the poster"), todo_auto.SHOW)                  # not a key=value line
        web = "Todo: title=Read the page | due= | block= | acct= | link=https://example.org/a"
        self.assertEqual(todo_auto.decide(dataclasses.replace(card_of(web), web=True), ledger=self.ledger,
                                          open_titles=frozenset(), now=NOON, in_flight=frozenset(), failed=frozenset(),
                                          decided=False, edited=False), todo_auto.SHOW)

    def test_in_flight_hides_the_card_and_failed_decided_or_edited_show_it(self) -> None:
        key = card_of(POSTER).id
        self.assertEqual(self.decide(in_flight={key}), todo_auto.WAIT)
        self.assertEqual(self.decide(failed={key}), todo_auto.SHOW)
        self.assertEqual(self.decide(decided=True), todo_auto.SHOW)
        self.assertEqual(self.decide(edited=True), todo_auto.SHOW)

    def test_an_open_title_or_a_row_jarvis_added_is_not_added_again(self) -> None:
        self.assertEqual(self.decide(open_titles={"print the poster"}), todo_auto.HIDE)
        self.assertEqual(self.decide(BLOCK, open_titles={"read chapter 4"}), todo_auto.SHOW)    # (its Add block stays)
        self.ledger.record("some-other-key", "a1" * 16, "Print the poster", NOON)
        self.assertEqual(self.decide(), todo_auto.HIDE)

    def test_a_ledger_entry_is_a_line_for_24_hours_then_nothing_and_an_undone_one_a_card(self) -> None:
        key = card_of(POSTER).id
        self.ledger.record(key, "a1" * 16, "Print the poster", NOON)
        self.assertEqual(self.decide(now=NOON + timedelta(hours=2)), todo_auto.ADDED)
        self.assertEqual(self.decide(now=NOON + timedelta(hours=30)), todo_auto.HIDE)
        self.ledger.mark_undone(key)
        self.assertEqual(self.decide(now=NOON + timedelta(hours=2)), todo_auto.SHOW)
        block_key = card_of(BLOCK).id
        self.ledger.record(block_key, "b2" * 16, "Read chapter 4", NOON)
        self.assertEqual(self.decide(BLOCK, now=NOON), todo_auto.SHOW)


class WorkerTests(unittest.TestCase):
    def client(self, session: FakeNotion):
        return client_for(session)

    def test_the_row_has_name_status_and_a_due_date_only_when_there_is_one(self) -> None:
        session = FakeNotion()
        dated = todo_auto.create(self.client(session), DATABASE, "Print the poster", date(2026, 10, 8))
        undated = todo_auto.create(self.client(session), DATABASE, "Email the registrar", None)
        self.assertEqual((dated.outcome, undated.outcome), (todo_auto.CREATED, todo_auto.CREATED))
        first, second = (item["body"] for item in session.created)
        self.assertEqual(first["parent"], {"database_id": DATABASE})
        self.assertEqual(first["properties"]["Name"]["title"][0]["text"]["content"], "Print the poster")
        self.assertEqual(first["properties"]["Status"], {"status": {"name": "Not started"}})
        self.assertEqual(first["properties"]["Due date"], {"date": {"start": "2026-10-08"}})
        self.assertEqual(set(first["properties"]), {"Name", "Status", "Due date"})
        self.assertEqual(set(second["properties"]), {"Name", "Status"})

    def test_refusals_and_failures_are_told_apart_and_nothing_raises(self) -> None:
        for status in (401, 403, 404):
            session = FakeNotion()
            session.create_error = status
            result = todo_auto.create(self.client(session), DATABASE, "x", None)
            self.assertEqual((result.outcome, result.status), (todo_auto.REFUSED, status), status)
        session = FakeNotion()
        session.create_error = "offline"
        self.assertEqual(todo_auto.create(self.client(session), DATABASE, "x", None).outcome, todo_auto.FAILED)
        session.create_error = 500
        failed = todo_auto.create(self.client(session), DATABASE, "x", None)
        self.assertEqual((failed.outcome, failed.status), (todo_auto.FAILED, 500))

    def test_archive_sends_exactly_archived_true(self) -> None:
        session = FakeNotion()
        result = todo_auto.archive(self.client(session), "a1" * 16)
        self.assertEqual(result.outcome, todo_auto.ARCHIVED)
        self.assertEqual(session.calls[-1][2], {"archived": True})
        session.archive_error = 403
        self.assertEqual(todo_auto.archive(self.client(session), "a1" * 16).outcome, todo_auto.REFUSED)
        session.archive_error = "offline"
        self.assertEqual(todo_auto.archive(self.client(session), "a1" * 16).outcome, todo_auto.FAILED)

    def test_the_fallback_line_has_only_the_kind_and_the_status(self) -> None:
        with self.assertLogs(LOGGER, level="INFO") as logged:
            todo_auto.log_fallback(todo_auto.Result(todo_auto.REFUSED, kind="NotionCapabilityError", status=403,
                                                    title="Secret title"))
        self.assertEqual(len(logged.output), 1)
        self.assertIn("NotionCapabilityError", logged.output[0])
        self.assertIn("403", logged.output[0])
        self.assertNotIn("Secret", logged.output[0])


# --------------------------------------------------------------------------
class AppCase(unittest.TestCase):
    """One AppController whose Notion client is a FakeNotion; the page has no cards of its own."""

    extra = database_config()
    read_first = True

    def setUp(self) -> None:
        self.app = AppHarness(self, ask=False, lines=(), config_extra=self.extra)
        self.c = self.app.c
        self.session = FakeNotion()
        self.c.client = client_for(self.session)
        self.app.reading(autoplay=False)
        self.reading = self.c.window.reading
        self.reading.set_tab(ui.SCREEN_APPROVALS)
        if self.read_first and self.c._tn is not None:      # noqa: SLF001 - the list was read once (an empty one)
            self.c._tn_request(query=True)                 # noqa: SLF001
            wait_for(lambda: not self.c._tn_busy, 5)       # noqa: SLF001
        self.session.calls.clear()
        settle()

    def propose(self, *lines: str, source: str = SOURCE_BRIEFING) -> list[actions.ProposedAction]:
        cards = [card_of(line, source) for line in lines]
        self.c._set_source(source, cards)                   # noqa: SLF001 - what every source ends in
        return cards

    def settled(self) -> None:
        self.assertTrue(wait_for(lambda: not self.c._ta_busy and not self.c._ta_flight, 8), "the worker")  # noqa: SLF001
        settle()

    def shown(self) -> list[str]:
        return [action.id for action in self.c._actions]    # noqa: SLF001

    def card(self, action: actions.ProposedAction) -> hud.ActionCard:
        card = self.reading.action_card(action.id)
        self.assertIsNotNone(card)
        return card

    def click_undo(self, action: actions.ProposedAction) -> None:
        offer = self.c._undos.get(action.id)               # noqa: SLF001
        if offer is not None:
            offer.shown -= 5                               # past the double-click guard
        self.card(action).undo_button.click()
        settle()
        self.assertTrue(wait_for(lambda: action.id not in self.c._jobs, 8))   # noqa: SLF001
        settle()


class CreateTests(AppCase):
    def test_a_new_todo_is_added_at_once_and_its_card_is_the_line_with_undo(self) -> None:
        poster, registrar = self.propose(POSTER, REGISTRAR)
        self.settled()
        bodies = [item["body"] for item in self.session.created]
        self.assertEqual(sorted(b["properties"]["Name"]["title"][0]["text"]["content"] for b in bodies),
                         ["Email the registrar", "Print the poster"])
        for card in (poster, registrar):
            view = self.card(card)
            self.assertEqual(view.status(), hud.CARD_ADDED)
            self.assertTrue(view.result_text().startswith("ADDED") or view.result_text().startswith(
                actions.TODO_ADDED_TEXT.upper()) or "ADDED" in view.result_text().upper())
            self.assertEqual(view.undo_text(), "Undo")
        self.assertEqual(self.app.store.get(poster.id)["status"], actions.STATUS_CREATED)
        self.assertEqual(self.app.store.get(poster.id)["message"], actions.TODO_ADDED_TEXT)
        self.assertEqual(self.c._pending_actions(), [])      # noqa: SLF001 - nothing waits on the owner

    def test_the_ledger_and_the_to_do_frame_have_the_row_at_once(self) -> None:
        poster, = self.propose(POSTER)
        self.settled()
        ledger = todo_auto.Ledger(self.c.config.data_dir, DATABASE)
        entry = ledger.get(poster.id)
        self.assertEqual(entry.page_id, self.session.created[0]["id"])
        self.assertTrue(self.c._tn.knows(entry.page_id))     # noqa: SLF001 - the frame shows it, its box ticks
        self.assertEqual((self.c.config.data_dir / todo_auto.LEDGER_FILE).name, "todo_auto.json")

    def test_every_source_goes_the_same_way(self) -> None:
        self.propose(POSTER, source=SOURCE_ASK)
        self.settled()
        self.propose(REGISTRAR, source=SOURCE_CAPTURE)
        self.settled()
        self.assertEqual(len(self.session.created), 2)
        standing = [card_of("Todo: title=Pay the lab fee | due=2026-10-14 | block= | acct= | link=", SOURCE_STANDING)]
        self.c._source_lists[SOURCE_STANDING] = standing     # noqa: SLF001
        self.c._set_source(SOURCE_STANDING, standing)        # noqa: SLF001
        self.settled()
        self.assertEqual(len(self.session.created), 3)

    def test_the_same_todo_proposed_again_is_added_once(self) -> None:
        self.propose(POSTER)
        self.settled()
        self.propose(POSTER)
        self.propose(POSTER, REGISTRAR)
        self.settled()
        titles = [item["body"]["properties"]["Name"]["title"][0]["text"]["content"] for item in self.session.created]
        self.assertEqual(sorted(titles), ["Email the registrar", "Print the poster"])

    def test_a_title_open_in_notion_is_not_added_and_has_no_card(self) -> None:
        row = todo_notion.NotionTodo("c3" * 16, "print the POSTER", "Not started", date(2026, 10, 8))
        self.c._tn.rows = [row]                              # noqa: SLF001 - the cached list holds it
        poster, registrar = self.propose(POSTER, REGISTRAR)
        self.settled()
        self.assertEqual(len(self.session.created), 1)
        self.assertNotIn(poster.id, self.shown())
        self.assertIn(registrar.id, self.shown())

    def test_a_dup_with_another_key_but_the_title_of_a_row_jarvis_added_is_not_added(self) -> None:
        self.propose(POSTER)
        self.settled()
        other = "Todo: title=Print the poster | due=2026-10-09 | block= | acct= | link="    # (another id, the same words)
        self.propose(POSTER, other)
        self.settled()
        self.assertEqual(len(self.session.created), 1)

    def test_a_todo_with_a_block_gets_its_row_and_keeps_its_add_block_card(self) -> None:
        block, = self.propose(BLOCK)
        self.settled()
        self.assertEqual(len(self.session.created), 1)
        view = self.card(block)
        self.assertEqual(view.status(), hud.CARD_PENDING)
        self.assertEqual(view.approve_button.text(), "Add block")
        self.assertIsNone(self.app.store.get(block.id))
        self.assertNotIn(block.id, self.c._undos)            # noqa: SLF001
        self.propose(BLOCK)                                   # proposed again: no second row
        self.settled()
        self.assertEqual(len(self.session.created), 1)

    def test_the_row_carries_the_due_date(self) -> None:
        self.propose(REGISTRAR)
        self.settled()
        self.assertEqual(self.session.created[0]["body"]["properties"]["Due date"]["date"]["start"], "2026-10-12")

    def test_the_logs_never_hold_a_title_or_the_token(self) -> None:
        with self.assertLogs(level="DEBUG") as logged:
            self.propose(POSTER)
            self.settled()
        text = "\n".join(logged.output)
        self.assertNotIn("Print the poster", text)
        self.assertNotIn("secret_", text)
        self.assertNotIn(DATABASE, text)


class LinkKeptTests(AppCase):
    """Next up part 1b: a row made from a card that has a link keeps that link on this PC, for the row's Go."""

    LINKED = ("Todo: title=Fill the Harbor Lights survey | due=2026-10-09 | block= | acct= | "
              "link=https://mail.google.com/mail/u/0/#all/18c0ffee12345678")

    def test_a_card_with_a_link_leaves_it_with_the_new_row_and_notion_is_never_sent_it(self) -> None:
        linked, plain = self.propose(self.LINKED, POSTER)
        self.settled()
        pages = {item["body"]["properties"]["Name"]["title"][0]["text"]["content"]: item["id"]
                 for item in self.session.created}
        self.assertEqual(self.c._tl.get(pages["Fill the Harbor Lights survey"]),            # noqa: SLF001
                         "https://mail.google.com/mail/u/0/#all/18c0ffee12345678")
        self.assertEqual(self.c._tl.get(pages["Print the poster"]), "")                      # no link: nothing kept
        self.assertEqual(len(self.c._tl), 1)                                                 # noqa: SLF001
        kept = go_links.NotionLinkStore(self.c.config.data_dir)                              # and it is on disk
        self.assertEqual(kept.get(pages["Fill the Harbor Lights survey"]),
                         "https://mail.google.com/mail/u/0/#all/18c0ffee12345678")
        for _method, _url, body in self.session.calls:                                       # Notion is told no link
            self.assertNotIn("mail.google.com", repr(body))
        self.assertEqual([call[0] for call in self.session.calls if call[0] != "POST"], [])  # (never a PATCH)
        self.assertEqual(sorted(call[1].rsplit("/", 1)[-1] for call in self.session.calls), ["pages", "pages"])

    def test_a_card_with_no_link_takes_the_link_of_the_briefing_item_of_the_same_title(self) -> None:
        item = RundownItem(key="k1", title="Print the poster", why="From the print shop mail.",
                           link="https://mail.google.com/mail/u/0/#all/18c0ffee87654321")
        self.c.rundown = SimpleNamespace(current=lambda _briefing: SimpleNamespace(items=(item,)))
        self.propose(POSTER)
        self.settled()
        self.assertEqual(self.c._tl.get(self.session.created[0]["id"]),                      # noqa: SLF001
                         "https://mail.google.com/mail/u/0/#all/18c0ffee87654321")

    def test_the_kept_link_is_the_rows_go(self) -> None:
        self.propose(self.LINKED)
        self.settled()
        page_id = self.session.created[0]["id"]
        row = todo_notion.NotionTodo(page_id, "Fill the Harbor Lights survey", "Not started", date(2026, 10, 9))
        links = go_links.GoLinks()
        target = go_links.todo_go(self.c, links).notion(row)
        self.assertEqual(links.resolve(target.token), "https://mail.google.com/mail/u/0/#all/18c0ffee12345678")


class UndoTests(AppCase):
    def test_undo_archives_the_page_and_the_card_ends_and_is_never_re_added(self) -> None:
        # The fixes of 2026-12-03: an Undo of a to-do Jarvis added by itself means "I didn't want it" - the card ends as
        # a decline stamped UNDONE (part 1 left it waiting for a click).
        poster, = self.propose(POSTER)
        self.settled()
        page_id = self.session.created[0]["id"]
        self.click_undo(poster)
        self.assertEqual(self.session.archived, [page_id])
        self.assertEqual(self.session.calls[-1][2], {"archived": True})
        view = self.card(poster)
        self.assertEqual((view.status(), view.result_text(), view.undo_text()), (hud.CARD_DENIED, "UNDONE", ""))
        self.assertEqual(self.app.store.get(poster.id)["status"], actions.STATUS_DENIED)
        self.assertNotIn(poster.id, self.c._undos)           # noqa: SLF001
        self.assertFalse(self.c._tn.knows(page_id))          # noqa: SLF001 - the row left the frame
        self.assertTrue(todo_auto.Ledger(self.c.config.data_dir, DATABASE).get(poster.id).undone)
        self.propose(POSTER)                                  # the briefing proposes it again
        self.settled()
        self.assertEqual(len(self.session.created), 1)       # (not behind the owner's back)
        self.assertEqual(self.card(poster).status(), hud.CARD_DENIED)

    def test_an_undo_that_cannot_reach_notion_reads_retry_and_changes_nothing(self) -> None:
        poster, = self.propose(POSTER)
        self.settled()
        self.session.archive_error = "offline"
        self.click_undo(poster)
        view = self.card(poster)
        self.assertEqual((view.status(), view.undo_text()), (hud.CARD_ADDED, "Retry"))
        self.assertFalse(todo_auto.Ledger(self.c.config.data_dir, DATABASE).get(poster.id).undone)
        self.session.archive_error = None
        self.click_undo(poster)
        self.assertEqual(len(self.session.archived), 1)
        self.assertEqual(self.card(poster).status(), hud.CARD_DENIED)   # (the fixes of 2026-12-03: it ends)

    def test_the_undo_works_for_24_hours_and_a_line_older_than_that_goes(self) -> None:
        poster, = self.propose(POSTER)
        self.settled()
        offer = self.c._undos[poster.id]                      # noqa: SLF001
        self.assertGreater(offer.until - offer.shown, 23 * 3600)
        self.app.clock.advance(minutes=25 * 60)
        self.propose(POSTER)                                  # shown again past the window: no card, no row
        self.settled()
        self.assertNotIn(poster.id, self.shown())
        self.assertEqual(len(self.session.created), 1)

    def test_a_line_comes_back_with_its_undo_after_a_restart(self) -> None:
        poster, = self.propose(POSTER)
        self.settled()
        page_id = self.session.created[0]["id"]
        self.c._undos.clear()                                 # noqa: SLF001 - a new run: memory only
        self.c._store.forget(poster.id, (actions.STATUS_CREATED,))   # noqa: SLF001
        self.propose(POSTER)
        self.settled()
        view = self.card(poster)
        self.assertEqual((view.status(), view.undo_text()), (hud.CARD_ADDED, "Undo"))
        self.assertEqual(self.c._undos[poster.id].record.page_id, page_id)    # noqa: SLF001
        self.assertEqual(len(self.session.created), 1)

    def test_a_standing_undo_never_holds_the_rescan_back(self) -> None:
        self.propose(POSTER)
        self.settled()
        now = time.monotonic()
        self.assertTrue(any(now < offer.until for offer in self.c._undos.values()))   # noqa: SLF001
        self.assertTrue(all(isinstance(offer.record, todo_auto.UndoRecord) for offer in self.c._undos.values()))  # noqa: SLF001


class FallbackTests(AppCase):
    def test_a_403_leaves_the_card_exactly_as_it_was_and_logs_one_line(self) -> None:
        self.session.create_error = 403
        with self.assertLogs(LOGGER, level="INFO") as logged:
            poster, registrar = self.propose(POSTER, REGISTRAR)
            self.settled()
        lines = [line for line in logged.output if "not added automatically" in line]
        self.assertEqual(len(lines), 1)                       # one line, though two were refused
        self.assertIn("403", lines[0])
        self.assertNotIn("Print", "\n".join(logged.output))
        for card in (poster, registrar):
            view = self.card(card)
            self.assertEqual((view.status(), view.undo_text()), (hud.CARD_PENDING, ""))
            self.assertEqual(view.approve_button.text(), "Done")
        self.assertEqual(len(self.session.posts()), 1)        # the second was not even asked
        self.assertEqual(len(self.c._pending_actions()), 2)   # noqa: SLF001 - both wait on a click, as before
        self.assertIsNone(todo_auto.Ledger(self.c.config.data_dir, DATABASE).get(poster.id))
        self.propose(POSTER, REGISTRAR)                        # nothing more is tried this run
        self.settled()
        self.assertEqual(len(self.session.posts()), 1)

    def told(self) -> int:
        rows = [" ".join(entry) for entry in self.reading.activity.entries()]
        return sum(ui.TODO_AUTO_REFUSED_TEXT[0] in row for row in rows)

    def test_a_refusal_is_said_once_plainly_with_the_insert_content_step(self) -> None:
        self.session.create_error = 403
        self.propose(POSTER, REGISTRAR)
        self.settled()
        self.assertEqual(self.told(), 1)
        rows = " ".join(" ".join(entry) for entry in self.reading.activity.entries())
        self.assertIn("Insert content", rows)
        self.propose(POSTER)
        self.settled()
        self.assertEqual(self.told(), 1)                       # once a run

    def test_offline_shows_the_card_and_tries_again_later(self) -> None:
        self.session.create_error = "offline"
        poster, = self.propose(POSTER)
        self.settled()
        self.assertEqual(self.card(poster).status(), hud.CARD_PENDING)
        self.session.create_error = None
        self.c._ta_failed[poster.id] = 0.0                    # noqa: SLF001 - its pause is over
        self.propose(POSTER)
        self.settled()
        self.assertEqual(len(self.session.created), 1)
        self.assertEqual(self.card(poster).status(), hud.CARD_ADDED)

    def test_a_card_the_owner_already_answered_is_left_alone(self) -> None:
        card = card_of(POSTER)
        self.app.store.set(card.id, actions.STATUS_DONE, kind="todo")
        self.c._set_source(SOURCE_BRIEFING, [card])           # noqa: SLF001
        self.settled()
        self.assertEqual(self.session.created, [])
        self.assertEqual(self.card(card).status(), hud.CARD_DONE)


class UnconfiguredTests(AppCase):
    extra = ""

    def test_without_a_database_nothing_is_added_and_the_card_is_as_before(self) -> None:
        self.assertIsNone(self.c._ta)                          # noqa: SLF001
        poster, = self.propose(POSTER)
        settle()
        self.assertEqual(self.session.calls, [])
        view = self.card(poster)
        self.assertEqual((view.status(), view.undo_text(), view.approve_button.text()),
                         (hud.CARD_PENDING, "", "Done"))
        rows = [" ".join(entry) for entry in self.reading.activity.entries()]
        self.assertEqual(sum(ui.TODO_AUTO_UNSET_TEXT[1] in row for row in rows), 1)   # said once, plainly
        self.propose(POSTER)
        settle()
        rows = [" ".join(entry) for entry in self.reading.activity.entries()]
        self.assertEqual(sum(ui.TODO_AUTO_UNSET_TEXT[1] in row for row in rows), 1)


class _SwitchedOff(AppCase):
    """Not run by itself: the two ways of switching it off, each with its own config."""

    def check(self) -> None:
        self.assertFalse(autonomy.allowed(self.c.config, "todos"))
        poster, = self.propose(POSTER)
        settle()
        self.assertEqual(self.session.calls, [])
        view = self.card(poster)
        self.assertEqual((view.status(), view.undo_text(), view.approve_button.text()), (hud.CARD_PENDING, "", "Done"))
        self.assertEqual(len(self.c._pending_actions()), 1)    # noqa: SLF001 - it waits on a click, as before


class MasterSwitchOffTests(_SwitchedOff):
    extra = database_config("[autonomy]\nenabled = false\n")

    def test_the_master_switch_off_is_the_old_behaviour(self) -> None:
        self.check()


class TodosSwitchOffTests(_SwitchedOff):
    extra = database_config("[autonomy]\ntodos = false\n")

    def test_the_todos_switch_off_is_the_old_behaviour(self) -> None:
        self.check()


if __name__ == "__main__":
    unittest.main()
