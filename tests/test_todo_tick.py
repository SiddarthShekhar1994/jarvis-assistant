"""The to-do tick (PLAN-todo part 1): the boxes of the canvas's To-dos frame press.

Covered: the rows' keys and done state (board.frames.from_todos), the checker of a row's key and of the page's "todo"
request (board.protocol) and the bridge that carries it, the app's lookup of a pressed row (desk_ui), a Todo card's tick
and un-tick through actions.ActionStore and the app (ui.AppController.on_todo_tick; AppHarness: Qt offscreen, nothing
real reached), a deadline's tick in todo_done's list (save, load, prune), a Notion to-do the owner ticked there
(agenda.extract_deadlines), and the page's own code (board.js, board.css) holding what the mock set. Nothing here starts
the web engine (tests/board_probe.py's "todo_tick" case does, with test_board_lockdown). Every name is invented.
"""

from __future__ import annotations

import json
import re
import unittest
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from briefing_reader import actions, agenda, desk_ui, todo_done
from briefing_reader.actions import STATUS_CREATED, STATUS_DENIED, STATUS_DONE, STATUS_RUNNING, ActionStore
from briefing_reader.agenda import Deadline
from briefing_reader.board import frames, protocol, view
from briefing_reader.models import HEADING, PARAGRAPH, TO_DO, FlatLine
from tests.ui_fakes import AppHarness, fonts

ASSETS = Path(__file__).resolve().parent.parent / "briefing_reader" / "board" / "assets"
NOW = datetime(2026, 11, 17, 10, 0)
CARD_LINE = "Todo: title=Read chapter 4 | due=2026-11-20 | block=2026-11-18 19:00-21:00 | acct= | link="
KEY = "a1b2c3d4e5f60718"

_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_todo_tick", "-platform", "offscreen"])
    fonts()


def card(title: str = "Print the poster", due: str = "2026-11-19", block: str = "") -> actions.ProposedAction:
    return actions.parse_action_line(f"Todo: title={title} | due={due} | block={block} | acct= | link=")


def rows_of(built: frames.Built) -> list[dict]:
    return built.frame["body"]["rows"]


class RowKeyTests(unittest.TestCase):
    def test_a_card_row_is_keyed_by_its_id_and_a_waits_row_has_none(self) -> None:
        waiting, finished = card("Send the budget notes"), card("Print the poster")
        opened = card("Lab write-up", block="2026-11-18 19:00-21:00")
        statuses = {finished.id: STATUS_DONE, opened.id: STATUS_CREATED}
        rows = rows_of(frames.from_todos([waiting, finished, opened], [], frame_id="t1", now=NOW, statuses=statuses))
        by_text = {row["text"]: row for row in rows}
        self.assertEqual(by_text["Send the budget notes"]["key"], "")
        self.assertEqual(by_text["Send the budget notes"]["state"], "waits")
        self.assertEqual((by_text["Print the poster"]["key"], by_text["Print the poster"]["state"]),
                         (finished.id, "done"))
        self.assertEqual((by_text["Lab write-up"]["key"], by_text["Lab write-up"]["state"]), (opened.id, "open"))
        self.assertEqual(by_text["Print the poster"]["meta"], "2D")          # a done row keeps its due words

    def test_a_deadline_row_is_keyed_by_its_day_and_title_and_ticked_ones_are_done_and_last(self) -> None:
        essay = Deadline("Essay draft for the seminar", date(2026, 11, 19))
        exam = Deadline("Final exam", date(2026, 11, 18))
        key = agenda.deadline_key(essay.title, essay.due, NOW)
        self.assertRegex(key, r"^dl-[0-9a-f]{12}$")
        opened = rows_of(frames.from_todos([], [essay, exam], frame_id="t2", now=NOW))
        self.assertEqual([(row["text"], row["state"]) for row in opened],
                         [("Final exam", "open"), ("Essay draft for the seminar", "open")])
        self.assertEqual(opened[1]["key"], key)
        ticked = rows_of(frames.from_todos([], [essay, exam], frame_id="t2", now=NOW, done_keys={key}))
        self.assertEqual([(row["text"], row["state"]) for row in ticked],
                         [("Final exam", "open"), ("Essay draft for the seminar", "done")])
        both = rows_of(frames.from_todos([], [essay, exam], frame_id="t2", now=NOW,
                                         done_keys={key, agenda.deadline_key(exam.title, exam.due, NOW)}))
        self.assertEqual([row["state"] for row in both], ["done", "done"])
        sooner = Deadline("Quiz prep", date(2026, 11, 21))
        mixed = rows_of(frames.from_todos([], [exam, essay, sooner], frame_id="t2", now=NOW, done_keys={
            agenda.deadline_key(exam.title, exam.due, NOW)}))
        self.assertEqual([row["state"] for row in mixed], ["open", "open", "done"])      # done rows last

    def test_the_key_ignores_a_lead_word_case_and_punctuation_but_not_the_day(self) -> None:
        one = agenda.deadline_key("DUE: Essay draft!", date(2026, 11, 19), NOW)
        self.assertEqual(one, agenda.deadline_key("essay draft", date(2026, 11, 19), NOW))
        self.assertEqual(one, agenda.deadline_key("Essay draft", datetime(2026, 11, 19, 23, 59), NOW))
        self.assertNotEqual(one, agenda.deadline_key("Essay draft", date(2026, 11, 20), NOW))
        self.assertNotEqual(one, agenda.deadline_key("Essay final", date(2026, 11, 19), NOW))

    def test_the_more_row_and_every_row_pass_the_checker_with_their_keys(self) -> None:
        many = [Deadline(f"Task {n}", date(2026, 11, 18) + timedelta(days=n)) for n in range(11)]
        built = frames.from_todos([], many, frame_id="t3", now=NOW)
        checked = json.loads(protocol.check_message(built.frame).text)["body"]["rows"]
        self.assertEqual(checked, rows_of(built))
        self.assertEqual(checked[-1], {"text": "", "meta": "+4 MORE", "state": "open", "key": ""})
        self.assertEqual(len({row["key"] for row in checked[:-1]}), 7)


class CheckerTests(unittest.TestCase):
    def refused(self, row: object) -> str:
        message = {"type": "frame", "id": "f1", "kind": "todos", "title": "To-dos", "body": {"rows": [row]}}
        with self.assertRaises(protocol.Refused) as caught:
            protocol.check_message(message)
        return caught.exception.reason

    def test_a_row_without_a_key_gets_an_empty_one(self) -> None:
        message = {"type": "frame", "id": "f1", "kind": "todos", "title": "To-dos",
                   "body": {"rows": [{"text": "Call Sam", "meta": "5D", "state": "open"}]}}
        rows = json.loads(protocol.check_message(message).text)["body"]["rows"]
        self.assertEqual(rows, [{"text": "Call Sam", "meta": "5D", "state": "open", "key": ""}])

    def test_a_bad_key_is_refused(self) -> None:
        row = {"text": "Call Sam", "meta": "", "state": "open"}
        self.assertEqual(self.refused({**row, "key": "x" * 41}), protocol.R_ID)
        self.assertEqual(self.refused({**row, "key": "a b"}), protocol.R_ID)
        self.assertEqual(self.refused({**row, "key": "<b>"}), protocol.R_ID)
        self.assertEqual(self.refused({**row, "key": 7}), protocol.R_SHAPE)
        self.assertEqual(self.refused({**row, "key": None}), protocol.R_SHAPE)
        self.assertEqual(self.refused({**row, "key": KEY, "state": "waits"}), protocol.R_SHAPE)   # WAITS: no box
        self.assertEqual(self.refused({"text": "", "meta": "+2 MORE", "state": "open", "key": KEY}), protocol.R_SHAPE)
        self.assertEqual(self.refused({**row, "key": KEY, "link": "https://example.org"}), protocol.R_FIELD)


class RefusedMessageTests(unittest.TestCase):
    """The app's own "todo_refused" (a box's press it did not take): its frame and the row's key, nothing else."""

    known = frozenset({"f1"})

    def test_a_known_frame_and_a_key_pass(self) -> None:
        clean = protocol.check_message({"type": "todo_refused", "id": "f1", "key": KEY}, self.known)
        self.assertEqual(json.loads(clean.text), {"type": "todo_refused", "id": "f1", "key": KEY})
        self.assertIn("todo_refused", protocol.MESSAGE_TYPES)

    def test_anything_else_is_refused(self) -> None:
        for message, reason in (({"type": "todo_refused", "id": "f9", "key": KEY}, protocol.R_ID),
                                ({"type": "todo_refused", "id": "f1", "key": "a b"}, protocol.R_ID),
                                ({"type": "todo_refused", "id": "f1", "key": ""}, protocol.R_ID),
                                ({"type": "todo_refused", "id": "f1", "key": 7}, protocol.R_SHAPE),
                                ({"type": "todo_refused", "id": "f1"}, protocol.R_FIELD),
                                ({"type": "todo_refused", "id": "f1", "key": KEY, "text": "x"}, protocol.R_FIELD)):
            with self.assertRaises(protocol.Refused) as caught:
                protocol.check_message(message, self.known)
            self.assertEqual(caught.exception.reason, reason, message)


class RequestTests(unittest.TestCase):
    known = frozenset({"f1", "f2"})

    def refused(self, payload: str) -> str:
        with self.assertRaises(protocol.Refused) as caught:
            protocol.check_request("todo", payload, self.known)
        return caught.exception.reason

    def test_a_press_is_its_frame_its_key_and_ticked_or_not(self) -> None:
        self.assertEqual(protocol.check_request("todo", f'{{"id":"f1","key":"{KEY}","done":true}}', self.known),
                         protocol.Request("todo", "f1", key=KEY, on=True))
        self.assertEqual(protocol.check_request("todo", '{"id":"f2","key":"dl-0123456789ab","done":false}',
                                                self.known),
                         protocol.Request("todo", "f2", key="dl-0123456789ab", on=False))

    def test_anything_else_is_refused(self) -> None:
        good = f'"key":"{KEY}","done":true'
        self.assertEqual(self.refused('{"id":"f9",%s}' % good), protocol.R_ID)                    # not a frame it sent
        self.assertEqual(self.refused('{"id":"","key":"%s","done":true}' % KEY), protocol.R_ID)
        self.assertEqual(self.refused('{"id":"f1","done":true}'), protocol.R_FIELD)               # no key
        self.assertEqual(self.refused('{"id":"f1","key":"%s"}' % KEY), protocol.R_FIELD)          # no done
        self.assertEqual(self.refused('{"id":"f1","key":"","done":true}'), protocol.R_ID)
        self.assertEqual(self.refused('{"id":"f1","key":"%s","done":1}' % KEY), protocol.R_SHAPE)
        self.assertEqual(self.refused('{"id":"f1","key":"%s","done":"yes"}' % KEY), protocol.R_SHAPE)
        self.assertEqual(self.refused('{"id":"f1","key":7,"done":true}'), protocol.R_SHAPE)
        self.assertEqual(self.refused('{"id":"f1","key":"a/b","done":true}'), protocol.R_ID)
        self.assertEqual(self.refused('{"id":"f1","key":"%s","done":true,"text":"Send it"}' % KEY), protocol.R_FIELD)
        self.assertEqual(self.refused('[1]'), protocol.R_SHAPE)

    def test_the_bridge_delivers_it_and_drops_the_rest(self) -> None:
        delivered: list[protocol.Request] = []
        counts: Counter[str] = Counter()
        bridge = view.BoardBridge(known=lambda: self.known, deliver=delivered.append, counts=counts)
        try:
            bridge.post("todo", f'{{"id":"f1","key":"{KEY}","done":true}}')
            bridge.post("todo", f'{{"id":"f1","key":"{KEY}","done":"true"}}')
            bridge.post("todo", f'{{"id":"zz","key":"{KEY}","done":true}}')
            bridge.post("todo", '{"id":"f1","key":"' + "k" * 5000 + '","done":true}')
        finally:
            bridge.release()
            bridge.deleteLater()
        self.assertEqual(delivered, [protocol.Request("todo", "f1", key=KEY, on=True)])
        self.assertEqual(counts["accepted:todo"], 1)
        self.assertEqual(counts["dropped:todo"], 3)


class DeskTests(unittest.TestCase):
    """desk_ui's own check before the app is told: the frame is a to-do frame the app sent and the key one of its
    open or done rows."""

    def setUp(self) -> None:
        self.told: list[tuple[str, bool]] = []
        self.sent: list[dict] = []
        self.answer: object = None                 # what the host says to a press (None: nothing, as a host that has none)
        built = frames.from_todos([card("Send the budget notes"), card("Lab write-up", block="2026-11-18 19:00-21:00")],
                                  [Deadline("Final exam", date(2026, 11, 18))], frame_id="f1", now=NOW,
                                  statuses={})
        self.rows = built.frame["body"]["rows"]
        messages = {"f1": built.frame, "f2": {"kind": "text", "body": {"text": "x"}}}
        self.desk = SimpleNamespace(
            feed=SimpleNamespace(frame_message=messages.get), counts=Counter(),
            host=SimpleNamespace(on_todo_tick=self.host_tick), _send=self.sent.extend)
        self.desk._todo_refused = lambda frame_id, key: desk_ui.DeskController._todo_refused(  # noqa: SLF001
            self.desk, frame_id, key)

    def host_tick(self, key: str, done: bool) -> object:
        self.told.append((key, done))
        return self.answer

    def press(self, frame_id: str, key: str, done: bool = True) -> None:
        desk_ui.DeskController._on_todo_tick(self.desk, frame_id, key, done)  # noqa: SLF001

    def test_an_open_row_of_a_todo_frame_goes_to_the_app(self) -> None:
        deadline = next(row for row in self.rows if row["text"] == "Final exam")
        self.press("f1", deadline["key"])
        self.press("f1", deadline["key"], False)
        self.assertEqual(self.told, [(deadline["key"], True), (deadline["key"], False)])
        self.assertEqual((self.desk.counts["todo:ticked"], self.desk.counts["todo:unticked"]), (1, 1))

    def test_a_waits_row_a_key_the_frame_does_not_have_and_a_frame_that_is_not_todos_never_do(self) -> None:
        waiting = next(row for row in self.rows if row["state"] == "waits")
        self.press("f1", waiting["key"] or "x")
        self.press("f1", "0123456789abcdef")
        self.press("f1", "")
        self.press("f2", "0123456789abcdef")
        self.press("f9", "0123456789abcdef")
        self.assertEqual(self.told, [])
        self.assertEqual(self.desk.counts["todo:refused"], 5)

    def test_a_refused_press_tells_the_page_to_put_the_row_back(self) -> None:
        deadline = next(row for row in self.rows if row["text"] == "Final exam")
        self.press("f1", "0123456789abcdef")                                       # a row the frame does not have
        self.press("f1", "a b")                                                    # (no message for a bad key)
        self.assertEqual(self.sent, [{"type": "todo_refused", "id": "f1", "key": "0123456789abcdef"}])
        self.press("f9", deadline["key"])                                          # a frame it never sent: nothing
        self.assertEqual(len(self.sent), 1)
        self.answer = False                                                        # the app turned it down
        self.press("f1", deadline["key"])
        self.assertEqual(self.sent[-1], {"type": "todo_refused", "id": "f1", "key": deadline["key"]})
        self.assertEqual((self.desk.counts["todo:refused"], self.desk.counts["todo:ticked"]), (4, 0))
        for message in self.sent:                                                  # each one passes the checker
            protocol.check_message(message, frozenset({"f1"}))

    def test_a_press_the_app_takes_sends_nothing_back(self) -> None:
        deadline = next(row for row in self.rows if row["text"] == "Final exam")
        for answer in (True, None):
            self.answer = answer
            self.press("f1", deadline["key"])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.desk.counts["todo:ticked"], 2)


class TodoDoneStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "local" / todo_done.TODO_DONE_FILE
        self.now = datetime(2026, 11, 17, 9, 0).astimezone()
        self.key = agenda.deadline_key("Essay draft", date(2026, 11, 19), NOW)

    def store(self) -> todo_done.TodoDoneStore:
        return todo_done.TodoDoneStore(self.path, clock=lambda: self.now)

    def test_a_tick_is_saved_and_loaded_and_an_un_tick_forgets_it(self) -> None:
        first = self.store()
        self.assertFalse(first.is_done(self.key))
        self.assertTrue(first.set(self.key, True))
        self.assertTrue(first.is_done(self.key))
        self.assertEqual(first.keys(), frozenset({self.key}))
        self.assertTrue(self.store().is_done(self.key))                    # a new run reads it
        data = json.loads(self.path.read_text(encoding="ascii"))
        self.assertEqual(data["version"], 1)
        self.assertEqual(list(data["done"]), [self.key])
        self.assertNotIn(b"\r", self.path.read_bytes())                    # LF only
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])         # no temporary file left
        self.assertTrue(self.store().set(self.key, False))
        self.assertFalse(self.store().is_done(self.key))
        self.assertEqual(len(self.store()), 0)

    def test_an_entry_is_pruned_after_thirty_days(self) -> None:
        other = agenda.deadline_key("Quiz prep", date(2026, 11, 21), NOW)
        self.store().set(self.key, True)
        self.now += timedelta(days=29, hours=23)
        self.assertTrue(self.store().is_done(self.key))
        self.now += timedelta(hours=2)
        late = self.store()
        self.assertFalse(late.is_done(self.key))                           # older than 30 days: not done any more
        self.assertTrue(late.set(other, True))                             # and gone from the file at the next write
        self.assertEqual(list(json.loads(self.path.read_text(encoding="ascii"))["done"]), [other])

    def test_only_a_deadline_key_is_taken_and_a_bad_file_counts_as_empty(self) -> None:
        store = self.store()
        for bad in ("", "a1b2c3d4e5f60718", "dl-XYZ", "dl-0123456789abc", None, 7):
            self.assertFalse(store.set(bad, True), bad)                       # type: ignore[arg-type]
        self.assertFalse(self.path.exists())
        odd = '{"done": {"dl-0123456789ab": {"at": "no"}, "x": {"at": "2026-11-17T09:00:00"}}}'
        for text in ("not json", "[]", '{"done": []}', odd):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(text, encoding="utf-8")
            self.assertEqual(self.store().keys(), frozenset(), text)

    def test_memory_is_the_truth_when_a_write_fails(self) -> None:
        store = self.store()
        self.assertTrue(store.set(self.key, True))
        with mock.patch.object(todo_done, "_write", return_value=False):          # the file can't be written
            self.assertFalse(store.set(self.key, False))
        self.assertFalse(store.is_done(self.key))                                 # the un-tick holds in memory
        other = agenda.deadline_key("Quiz prep", date(2026, 11, 21), NOW)
        self.assertTrue(store.set(other, True))                                   # and the next write has no ghost
        self.assertEqual(list(json.loads(self.path.read_text(encoding="ascii"))["done"]), [other])
        self.assertEqual(store.keys(), frozenset({other}))

    def test_a_year_one_stamp_is_dropped_and_never_raises(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"version": 1, "done": {
            self.key: {"at": "0001-01-01T00:00:00"}}}), encoding="utf-8")
        store = self.store()
        self.assertEqual(store.keys(), frozenset())                               # dropped, no raise
        other = agenda.deadline_key("Quiz prep", date(2026, 11, 21), NOW)
        self.assertTrue(store.set(other, True))                                   # the write prunes it too
        self.assertEqual(list(json.loads(self.path.read_text(encoding="ascii"))["done"]), [other])
        cutoff = datetime(2026, 10, 1).astimezone()
        for stamp in ("0001-01-01T00:00:00", "0001-01-01T00:00:00+00:00", "9999-12-31T23:59:59+23:59", "x", None):
            self.assertIsInstance(todo_done._newer(stamp, cutoff), bool, stamp)   # noqa: SLF001  (never a raise)

    def test_done_keys_reads_a_host_and_never_raises(self) -> None:
        self.store().set(self.key, True)
        self.assertEqual(todo_done.done_keys(SimpleNamespace(_todo_done=self.store())), frozenset({self.key}))
        self.assertEqual(todo_done.done_keys(SimpleNamespace()), frozenset())
        broken = SimpleNamespace(keys=lambda: 1 / 0)
        self.assertEqual(todo_done.done_keys(SimpleNamespace(_todo_done=broken)), frozenset())


class ActionStoreTickTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "actions.json"
        self.store = ActionStore(self.path)

    def test_a_card_with_its_block_ticks_and_un_ticks_back_to_the_status_it_had(self) -> None:
        self.store.set("c1", STATUS_CREATED, link="https://calendar.example.org/e1", message="Added", kind="todo",
                       account="work")
        self.assertTrue(self.store.tick_done("c1", kind="todo", account="work"))
        entry = self.store.get("c1")
        self.assertEqual((entry["status"], entry["was"], entry["link"]), (STATUS_DONE, STATUS_CREATED,
                                                                          "https://calendar.example.org/e1"))
        self.assertEqual(ActionStore(self.path).get("c1")["was"], STATUS_CREATED)        # it survives a restart
        self.assertTrue(self.store.reopen_done("c1"))
        self.assertEqual(ActionStore(self.path).get("c1")["status"], STATUS_CREATED)     # saved too
        back = self.store.get("c1")
        self.assertEqual((back["status"], back["link"], back["message"], back.get("was")),
                         (STATUS_CREATED, "https://calendar.example.org/e1", "Added", None))
        self.assertFalse(self.store.reopen_done("c1"))                                    # not done now: nothing

    def test_a_tick_and_an_un_tick_keep_the_entry_s_undo_and_its_other_fields(self) -> None:
        self.store.set("c4", STATUS_CREATED, link="https://calendar.example.org/e4", message="Added", kind="todo",
                       account="work", undo=STATUS_CREATED)
        self.assertTrue(self.store.tick_done("c4"))
        ticked = self.store.get("c4")
        self.assertEqual((ticked["status"], ticked["undo"], ticked["kind"], ticked["account"]),
                         (STATUS_DONE, STATUS_CREATED, "todo", "work"))
        self.assertEqual(ActionStore(self.path).get("c4")["undo"], STATUS_CREATED)           # saved with it
        self.assertTrue(self.store.reopen_done("c4"))
        back = self.store.get("c4")
        self.assertEqual((back["status"], back["undo"], back["kind"], back["account"], back["message"], back.get("was")),
                         (STATUS_CREATED, STATUS_CREATED, "todo", "work", "Added", None))

    def test_a_card_done_from_approvals_goes_back_to_waiting(self) -> None:
        self.store.set("c2", STATUS_DONE, kind="todo")                                    # the Approvals Done
        self.assertFalse(self.store.tick_done("c2"))                                      # already done: no change
        self.assertTrue(self.store.reopen_done("c2"))
        self.assertIsNone(self.store.get("c2"))                                           # it waits for a decision again

    def test_only_a_card_whose_block_was_added_ticks(self) -> None:
        self.assertFalse(self.store.tick_done("missing"))                                 # waiting: no entry
        for status in (STATUS_DENIED, STATUS_RUNNING, actions.STATUS_FAILED, actions.STATUS_HELD):
            self.store.set("c3", status)
            self.assertFalse(self.store.tick_done("c3"), status)
            self.assertEqual(self.store.get("c3")["status"], status)
            self.assertFalse(self.store.reopen_done("c3"))


class AppTickTests(unittest.TestCase):
    """The app's own lookup: a Todo card's tick goes through its store, a deadline's through todo_done."""

    def setUp(self) -> None:
        self.app = AppHarness(self, ask=False, lines=(CARD_LINE,))
        self.app.reading(autoplay=False)
        self.c = self.app.c
        self.card = next(action for action in self.c._actions if action.kind == actions.TODO)   # noqa: SLF001

    def test_a_card_whose_block_was_added_ticks_and_un_ticks(self) -> None:
        self.app.store.set(self.card.id, STATUS_CREATED, link="https://calendar.example.org/e1", kind="todo")
        self.c.on_todo_tick(self.card.id, True)
        self.assertEqual(self.app.store.get(self.card.id)["status"], STATUS_DONE)
        self.c.on_todo_tick(self.card.id, False)
        self.assertEqual(self.app.store.get(self.card.id)["status"], STATUS_CREATED)

    def test_the_app_says_whether_it_took_the_press(self) -> None:
        self.app.store.set(self.card.id, STATUS_CREATED, link="https://calendar.example.org/e1", kind="todo")
        self.assertTrue(self.c.on_todo_tick(self.card.id, True))
        self.assertTrue(self.c.on_todo_tick(self.card.id, False))
        self.assertFalse(self.c.on_todo_tick(self.card.id, False))                        # not done now: not taken
        self.assertFalse(self.c.on_todo_tick("0123456789abcdef", True))                   # no such card
        self.assertFalse(self.c.on_todo_tick("dl-0123456789ab", True))                    # not a deadline shown now
        self.assertFalse(self.c.on_todo_tick(7, True))                                    # type: ignore[arg-type]

    def test_a_card_with_its_undo_on_offer_is_not_ticked_until_the_offer_is_gone(self) -> None:
        self.app.store.set(self.card.id, STATUS_CREATED, link="https://calendar.example.org/e1", kind="todo")
        self.c._undos[self.card.id] = SimpleNamespace(until=1e18)                         # noqa: SLF001
        self.assertFalse(self.c.on_todo_tick(self.card.id, True))
        self.assertEqual(self.app.store.get(self.card.id)["status"], STATUS_CREATED)
        del self.c._undos[self.card.id]                                                   # noqa: SLF001
        self.assertTrue(self.c.on_todo_tick(self.card.id, True))
        self.assertEqual(self.app.store.get(self.card.id)["status"], STATUS_DONE)

    def test_a_card_in_a_job_is_not_ticked(self) -> None:
        self.app.store.set(self.card.id, STATUS_CREATED, kind="todo")
        self.c._jobs[self.card.id] = object()                                             # noqa: SLF001
        try:
            self.assertFalse(self.c.on_todo_tick(self.card.id, True))
        finally:
            del self.c._jobs[self.card.id]                                                # noqa: SLF001
        self.assertEqual(self.app.store.get(self.card.id)["status"], STATUS_CREATED)

    def test_a_card_that_waits_is_never_ticked_and_an_unknown_key_does_nothing(self) -> None:
        self.c.on_todo_tick(self.card.id, True)                                           # waits on the owner's OK
        self.assertIsNone(self.app.store.get(self.card.id))
        self.c.on_todo_tick("0123456789abcdef", True)
        self.c.on_todo_tick("dl-0123456789ab", True)                                      # not a deadline shown now
        self.assertEqual(self.c._todo_done.keys(), frozenset())                           # noqa: SLF001

    def test_a_deadline_is_kept_in_the_done_list_and_shows_done_in_the_frame(self) -> None:
        now = self.c._now()                                                               # noqa: SLF001
        item = Deadline("Essay draft for the seminar", now.date() + timedelta(days=2))
        self.c._merged_deadlines = [item]                                                 # noqa: SLF001
        key = agenda.deadline_key(item.title, item.due, now)
        self.c.on_todo_tick(key, True)
        self.assertEqual(self.c._todo_done.keys(), frozenset({key}))                      # noqa: SLF001
        shown = rows_of(frames.from_todos([], [item], frame_id="t1", now=now, done_keys=todo_done.done_keys(self.c)))
        self.assertEqual([(row["key"], row["state"]) for row in shown], [(key, "done")])
        self.c.on_todo_tick(key, False)
        self.assertEqual(self.c._todo_done.keys(), frozenset())                           # noqa: SLF001


class NotionTickTests(unittest.TestCase):
    def lines(self) -> list[FlatLine]:
        return [FlatLine(HEADING, "Deadlines", level=2),
                FlatLine(TO_DO, "Essay draft | 2026-11-19 | Canvas", checked=True),
                FlatLine(TO_DO, "Lab report | 2026-11-20 | Canvas", checked=False),
                FlatLine(PARAGRAPH, "Quiz prep | 2026-11-21 | Canvas")]

    def test_a_ticked_notion_to_do_is_done_so_not_a_deadline(self) -> None:
        found, kept = agenda.extract_deadlines(self.lines())
        self.assertEqual([item.title for item in found], ["Lab report", "Quiz prep"])
        self.assertEqual(kept, [])

    def test_the_log_counts_the_ticked_ones_and_never_a_title(self) -> None:
        with self.assertLogs("briefing_reader.agenda", level="INFO") as logs:
            agenda.extract_deadlines(self.lines())
        text = "\n".join(logs.output)
        self.assertIn("1 ticked in Notion", text)
        self.assertNotIn("Essay", text)


class PageTests(unittest.TestCase):
    js = (ASSETS / "board.js").read_text(encoding="utf-8")
    css = (ASSETS / "board.css").read_text(encoding="utf-8")

    def test_the_page_s_key_and_timings_are_python_s_and_the_mock_s(self) -> None:
        key = re.search(r"var TODO_KEY = /\^\[A-Za-z0-9_-\]\{1,(\d+)\}\$/;", self.js)
        self.assertEqual(int(key.group(1)), protocol.TODO_KEY_CAP)
        timings = dict(re.findall(r"(\w+): (\d+)", re.search(r"var TICK = \{([^}]*)\};", self.js).group(1)))
        self.assertEqual({name: int(value) for name, value in timings.items() if name in ("beat", "undo", "slide")},
                         {"beat": 900, "undo": 250, "slide": 340})
        for ms in ("200ms", "300ms", "180ms", "140ms", "280ms"):                      # the mock's CSS durations
            self.assertIn(f"calc({ms} * var(--k))", self.css)

    def test_a_press_posts_the_frame_the_key_and_the_state_only(self) -> None:
        self.assertIn("post('todo', {id: info.frame, key: info.key, done: done});", self.js)
        renderer = self.js[self.js.index("KINDS.todos = function"):self.js.index("function tickMark")]
        self.assertNotIn("innerHTML", renderer)
        self.assertNotIn("post(", renderer)                                 # only through tickRow
        self.assertIn("role', 'checkbox'", renderer)
        self.assertIn("aria-labelledby", renderer)                          # named by reference: no word in an attribute
        self.assertNotIn("setAttribute('aria-label'", renderer)

    def test_motion_off_moves_nothing_and_a_hit_area_is_32_px(self) -> None:
        slide = self.js[self.js.index("function slideRows"):self.js.index("function todoTops")]
        self.assertIn("if (!(K > 0))", slide)                               # the app's one motion source (--k, K)
        self.assertIn("inset: -11px", self.css)                             # the padding box (11 to 12 px) + 2 x 11
        self.assertNotIn("prefers-reduced-motion", self.css)


if __name__ == "__main__":
    unittest.main()
