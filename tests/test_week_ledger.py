"""The weekly review's ledgers (part 1, week_ledger.py): to-do ticks, Schedule blocks and the count-only history, and the hook
points that fill them (ui.AppController.on_todo_tick, next_up_ui.NextUp). Every name is invented; nothing real is reached
(a fake app stands in for the app in the NextUp tests; AppHarness: Qt offscreen, for the tick handler).
"""

from __future__ import annotations

import json
import logging
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import actions, agenda, next_up_ui, todo_notion, week_ledger
from briefing_reader.agenda import Deadline
from briefing_reader.executor import UNDONE
from briefing_reader.week_ledger import WeekLedger
from tests.ui_fakes import AppHarness, fonts

UTC = timezone.utc
T0 = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
PAGE = "0123456789abcdef0123456789abcdef"
SECRET = "Contoso assessment"
CARD_LINE = "Todo: title=Read chapter 4 | due=2026-11-20 | block=2026-11-18 19:00-21:00 | acct= | link="

_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_week_ledger", "-platform", "offscreen"])
    fonts()


class Clock:
    def __init__(self, start: datetime = T0) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now


class LedgerCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.clock = Clock()
        self.ledger = self.open()

    def open(self) -> WeekLedger:
        return WeekLedger(self.dir, clock=self.clock)

    @property
    def path(self) -> Path:
        return self.dir / week_ledger.LEDGER_FILE


class TickTests(LedgerCase):
    def test_a_tick_is_kept_between_runs_and_found_by_its_time(self) -> None:
        self.assertTrue(self.ledger.tick("nt-" + PAGE, "notion", SECRET))
        self.clock.now += timedelta(days=1)
        self.ledger.tick("dl-0123456789ab", "deadline", "Essay draft")
        again = self.open()
        found = again.ticks_between(T0 - timedelta(hours=1), T0 + timedelta(days=2))
        self.assertEqual([(t.ref, t.kind, t.title) for t in found],
                         [("nt-" + PAGE, "notion", SECRET), ("dl-0123456789ab", "deadline", "Essay draft")])
        self.assertEqual([t.kind for t in again.ticks_between(T0 + timedelta(hours=1), T0 + timedelta(days=2))], ["deadline"])
        self.assertEqual(again.ticks_between(T0 + timedelta(days=2), T0 + timedelta(days=3)), [])

    def test_an_un_tick_removes_it(self) -> None:
        self.ledger.tick("nt-" + PAGE, "notion", SECRET)
        self.assertTrue(self.ledger.untick("nt-" + PAGE))
        self.assertFalse(self.ledger.untick("nt-" + PAGE))                          # nothing left to remove
        self.assertEqual(self.open().ticks_between(T0 - timedelta(days=1), T0 + timedelta(days=1)), [])

    def test_a_tick_stays_when_notion_refuses_the_write_and_the_row_goes_back_to_open(self) -> None:
        store = todo_notion.TodoNotionStore(self.dir, PAGE, clock=self.clock)
        row = todo_notion.NotionTodo(PAGE, SECRET, todo_notion.STATUS_NOT_STARTED, date(2026, 12, 15), server=todo_notion.STATUS_NOT_STARTED)
        store.replace_rows([row], T0)
        target = store.tick(PAGE, True)                                              # the board's tick
        self.assertEqual(target, todo_notion.STATUS_DONE)
        self.ledger.tick(todo_notion.key_of(PAGE), "notion", row.title)
        store.refused(PAGE, todo_notion.STATUS_DONE)                                  # Notion will not take it
        self.assertFalse(store.row(PAGE).done)                                        # the row is open again ...
        found = self.open().ticks_between(T0 - timedelta(days=1), T0 + timedelta(days=1))
        self.assertEqual([t.ref for t in found], [todo_notion.key_of(PAGE)])          # ... the tick is still counted

    def test_a_tick_without_a_ref_or_with_an_unknown_kind_is_not_kept(self) -> None:
        self.assertFalse(self.ledger.tick("", "notion", "x"))
        self.assertFalse(self.ledger.tick("nt-" + PAGE, "other", "x"))
        self.assertEqual(self.ledger.counts()["ticks"], 0)

    def test_old_ticks_are_pruned_at_30_days(self) -> None:
        self.ledger.tick("nt-" + PAGE, "notion", "old")
        self.clock.now += timedelta(days=29, hours=23)
        self.ledger.tick("dl-0123456789ab", "deadline", "kept")
        self.assertEqual(self.ledger.counts()["ticks"], 2)
        self.clock.now += timedelta(hours=2)                                         # the first is now 30 days and 1 hour old
        self.ledger.tick("dl-aaaaaaaaaaaa", "deadline", "new")
        self.assertEqual(sorted(json.loads(self.path.read_text())["ticks"]), ["dl-0123456789ab", "dl-aaaaaaaaaaaa"])
        self.assertEqual(self.open().counts()["ticks"], 2)


class BlockTests(LedgerCase):
    START = datetime(2026, 12, 15, 10, 0)
    END = START + timedelta(minutes=60)

    def make(self, card: str = "c1") -> None:
        self.assertTrue(self.ledger.block_made(card, "nt-" + PAGE, SECRET, self.START, self.END))

    def window(self, ledger: WeekLedger | None = None, **kw):
        return (ledger or self.ledger).blocks_between(datetime(2026, 12, 14), datetime(2026, 12, 21), **kw)

    def test_a_block_made_is_counted_and_survives_a_restart(self) -> None:
        self.make()
        self.ledger.block_status("c1", week_ledger.STATUS_ADDED)
        block = self.window(self.open())[0]
        self.assertEqual((block.card, block.ref, block.title, block.start, block.end, block.status),
                         ("c1", "nt-" + PAGE, SECRET, self.START, self.END, "added"))
        self.assertEqual(self.window(self.open(), counted=True)[0].made_at, T0)
        self.assertEqual(self.ledger.blocks_between(datetime(2026, 12, 16), datetime(2026, 12, 21)), [])   # starts before: out

    def test_a_block_that_was_undone_is_not_counted(self) -> None:
        self.make()
        self.assertTrue(self.ledger.block_status("c1", week_ledger.STATUS_UNDONE))
        self.assertEqual(self.window(), [])
        self.assertEqual([b.status for b in self.window(counted=False)], ["undone"])
        self.assertEqual(self.window(self.open()), [])                                 # nor after a restart
        self.assertFalse(self.ledger.block_status("c1", week_ledger.STATUS_DROPPED))   # the first word stays
        self.assertEqual([b.status for b in self.window(counted=False)], ["undone"])

    def test_a_failed_card_is_not_counted_and_a_card_asked_again_starts_over(self) -> None:
        self.make()
        self.ledger.block_status("c1", week_ledger.STATUS_FAILED)
        self.assertEqual(self.window(), [])
        self.make()                                                                   # the same card asked for again
        self.assertEqual([b.status for b in self.window()], ["made"])

    def test_an_undone_block_that_is_accepted_again_counts_again(self) -> None:
        self.make()
        self.ledger.block_status("c1", week_ledger.STATUS_UNDONE)
        self.assertTrue(self.ledger.block_status("c1", week_ledger.STATUS_ADDED))
        self.assertEqual([b.status for b in self.window()], ["added"])

    def test_an_unknown_card_or_word_changes_nothing(self) -> None:
        self.make()
        self.assertFalse(self.ledger.block_status("nope", week_ledger.STATUS_ADDED))
        self.assertFalse(self.ledger.block_status("c1", "bogus"))
        self.assertFalse(self.ledger.block_made("c2", "r", "x", self.END, self.START))   # ends before it starts
        self.assertEqual(self.ledger.counts()["blocks"], 1)

    def test_a_block_is_found_by_its_row(self) -> None:
        self.make("c1")
        self.clock.now += timedelta(hours=1)
        self.make("c2")
        self.assertEqual(self.ledger.block_of_ref("nt-" + PAGE), ["c2", "c1"])

    def test_old_blocks_are_pruned_at_30_days(self) -> None:
        self.make("c1")
        self.clock.now += timedelta(days=31)
        self.ledger.block_made("c2", "nt-" + PAGE, "new", self.START + timedelta(days=31), self.END + timedelta(days=31))
        self.assertEqual(sorted(json.loads(self.path.read_text())["blocks"]), ["c2"])


class HistoryTests(LedgerCase):
    def test_counts_are_kept_per_week_and_only_as_numbers(self) -> None:
        self.assertTrue(self.ledger.record_week(date(2026, 12, 7), {"done": 12, "slipped": 3, "booked_hours": 29,
                                                                    "Bad Name": 5, "title": "Contoso", "flag": True, "neg": -1}))
        self.assertEqual(self.open().history(), {date(2026, 12, 7): {"done": 12, "slipped": 3, "booked_hours": 29}})
        self.ledger.record_week(date(2026, 12, 7), {"done": 13})                       # the same week again: replaced
        self.assertEqual(self.ledger.history()[date(2026, 12, 7)], {"done": 13})
        self.assertNotIn("Contoso", self.path.read_text())

    def test_only_the_newest_8_weeks_stay(self) -> None:
        first = date(2026, 10, 5)
        for n in range(11):
            self.ledger.record_week(first + timedelta(weeks=n), {"done": n})
        kept = list(self.open().history())
        self.assertEqual(len(kept), week_ledger.HISTORY_WEEKS)
        self.assertEqual((kept[0], kept[-1]), (first + timedelta(weeks=3), first + timedelta(weeks=10)))

    def test_a_bad_week_is_refused(self) -> None:
        self.assertFalse(self.ledger.record_week("2026-12-07", {"done": 1}))          # type: ignore[arg-type]
        self.assertEqual(self.ledger.history(), {})


class FileTests(LedgerCase):
    def test_first_seen_is_the_day_the_ledger_started_and_stays(self) -> None:
        self.assertEqual(self.ledger.first_seen(), T0)
        self.assertTrue(self.path.exists())
        self.clock.now += timedelta(days=5)
        self.assertEqual(self.open().first_seen(), T0)

    def test_a_corrupt_file_starts_empty(self) -> None:
        for body in (b"{not json", b"[]", b'{"version": 9}', b"\xff\xfe\x00", b""):
            self.path.write_bytes(body)
            with self.assertLogs("briefing_reader.week_ledger", level="WARNING"):
                ledger = self.open()
            self.assertEqual(ledger.counts(), {"ticks": 0, "blocks": 0, "weeks": 0})
            self.assertEqual(ledger.first_seen(), T0)
            ledger.tick("nt-" + PAGE, "notion", "x")                                  # and it works again
            self.assertEqual(self.open().counts()["ticks"], 1)

    def test_bad_entries_are_skipped_and_good_ones_kept(self) -> None:
        good = {"kind": "notion", "title": "ok", "at": T0.isoformat()}
        self.path.write_text(json.dumps({"version": 1, "first": T0.isoformat(), "ticks": {
            "a": good, "b": {"kind": "x", "at": T0.isoformat()}, "c": {"kind": "notion", "at": "yesterday"}, "d": 5},
            "blocks": {"k": {"ref": "r", "title": "t", "start": "bad", "end": "bad", "made_at": T0.isoformat(), "status": "made"}},
            "history": {"2026-12-07": {"done": 2, "x y": 3}, "nonsense": {"done": 1}}}), encoding="ascii")
        ledger = self.open()
        self.assertEqual(ledger.counts(), {"ticks": 1, "blocks": 0, "weeks": 1})
        self.assertEqual(ledger.history(), {date(2026, 12, 7): {"done": 2}})

    def test_the_file_is_ascii_with_lf_and_leaves_no_temporary_file(self) -> None:
        self.ledger.tick("nt-" + PAGE, "notion", "Café – résumé")
        raw = self.path.read_bytes()
        raw.decode("ascii")
        self.assertNotIn(b"\r", raw)
        self.assertTrue(raw.endswith(b"\n"))
        self.assertEqual([p.name for p in self.dir.iterdir()], [week_ledger.LEDGER_FILE])
        self.assertEqual(self.open().ticks_between(T0 - timedelta(days=1), T0 + timedelta(days=1))[0].title,
                         "Café – résumé")

    def test_clear_wipes_everything_and_starts_again_from_now(self) -> None:
        self.ledger.tick("nt-" + PAGE, "notion", SECRET)
        self.ledger.block_made("c1", "nt-" + PAGE, SECRET, datetime(2026, 12, 15, 10), datetime(2026, 12, 15, 11))
        self.ledger.record_week(date(2026, 12, 7), {"done": 1})
        self.clock.now += timedelta(days=3)
        self.assertTrue(self.ledger.clear())
        self.assertEqual(self.ledger.counts(), {"ticks": 0, "blocks": 0, "weeks": 0})
        again = self.open()
        self.assertEqual(again.counts(), {"ticks": 0, "blocks": 0, "weeks": 0})
        self.assertEqual(again.first_seen(), T0 + timedelta(days=3))
        self.assertNotIn(SECRET, self.path.read_text())

    def test_no_title_or_ref_reaches_the_log(self) -> None:
        logger = logging.getLogger("briefing_reader.week_ledger")
        with self.assertLogs(logger, level="DEBUG") as logs:
            logger.debug("start")                                                      # (assertLogs needs one line)
            ledger = self.open()
            ledger.tick("nt-" + PAGE, "notion", SECRET)
            ledger.block_made("c1", "nt-" + PAGE, SECRET, datetime(2026, 12, 15, 10), datetime(2026, 12, 15, 11))
            ledger.block_status("c1", week_ledger.STATUS_UNDONE)
            ledger.untick("nt-" + PAGE)
            ledger.clear()
            self.path.write_text("{broken " + SECRET, encoding="ascii")                # a corrupt file warns, with no content
            self.open()
            with mock.patch.object(week_ledger.atomic, "replace", side_effect=OSError(13, "denied")):
                ledger.tick("nt-" + PAGE, "notion", SECRET)                            # a save that fails warns, with no content
            week_ledger.note(SimpleNamespace(tick=lambda *a: 1 / 0), "tick", "nt-" + PAGE, "notion", SECRET)
        text = "\n".join(logs.output)
        self.assertNotIn("Contoso", text)
        self.assertNotIn(PAGE, text)
        self.assertIn("ZeroDivisionError", text)

    def test_note_never_raises_and_does_nothing_without_a_ledger(self) -> None:
        self.assertFalse(week_ledger.note(None, "tick", "a", "notion", "t"))
        with self.assertLogs("briefing_reader.week_ledger", level="WARNING"):
            self.assertFalse(week_ledger.note(self.ledger, "no_such_method"))
        self.assertTrue(week_ledger.note(self.ledger, "tick", "nt-" + PAGE, "notion", "t"))


# --------------------------------------------------------------------------
# The hook points
# --------------------------------------------------------------------------

class AppTickHookTests(unittest.TestCase):
    """ui.AppController.on_todo_tick: a Notion row, a deadline and a Todo card each tick and un-tick the ledger."""

    def setUp(self) -> None:
        self.app = AppHarness(self, ask=False, lines=(CARD_LINE,))
        self.app.reading(autoplay=False)
        self.c = self.app.c
        self.ledger = self.c.week_ledger
        self.card = next(action for action in self.c._actions if action.kind == actions.TODO)   # noqa: SLF001

    def ticks(self) -> dict[str, tuple[str, str]]:
        now = datetime.now().astimezone()                                              # (the ledger's own clock is real time)
        found = self.ledger.ticks_between(now - timedelta(days=1), now + timedelta(days=1))
        return {t.ref: (t.kind, t.title) for t in found}

    def test_the_app_holds_a_ledger_in_its_data_folder(self) -> None:
        self.assertIsInstance(self.ledger, WeekLedger)
        self.assertEqual(self.ledger.path, Path(self.c.config.data_dir) / week_ledger.LEDGER_FILE)

    def test_a_notion_row_s_tick_and_un_tick(self) -> None:
        store = todo_notion.TodoNotionStore(Path(self.c.config.data_dir), PAGE, clock=lambda: self.c._now())   # noqa: SLF001
        store.replace_rows([todo_notion.NotionTodo(PAGE, SECRET, todo_notion.STATUS_NOT_STARTED, date(2026, 12, 15),
                                                   server=todo_notion.STATUS_NOT_STARTED)], self.c._now())      # noqa: SLF001
        self.c._tn = store                                                             # noqa: SLF001
        with mock.patch.object(self.c, "_tn_request"):
            self.assertTrue(self.c.on_todo_tick(todo_notion.key_of(PAGE), True))
            self.assertEqual(self.ticks(), {todo_notion.key_of(PAGE): ("notion", SECRET)})
            store.refused(PAGE, todo_notion.STATUS_DONE)                                # Notion refuses: the row is open again
            self.assertFalse(store.row(PAGE).done)
            self.assertEqual(list(self.ticks()), [todo_notion.key_of(PAGE)])           # the tick is still counted
            self.assertTrue(self.c.on_todo_tick(todo_notion.key_of(PAGE), True))        # the owner ticks it again: still one
            self.assertEqual(len(self.ticks()), 1)
            self.assertTrue(self.c.on_todo_tick(todo_notion.key_of(PAGE), False))
            self.assertEqual(self.ticks(), {})

    def test_a_notion_press_that_is_not_taken_is_not_counted(self) -> None:
        with mock.patch.object(self.c, "_tn_request"):
            self.assertFalse(self.c.on_todo_tick(todo_notion.key_of(PAGE), True))      # no such row
        self.assertEqual(self.ticks(), {})

    def test_a_deadline_s_tick_and_un_tick(self) -> None:
        now = self.c._now()                                                            # noqa: SLF001
        item = Deadline("Essay draft for the seminar", now.date() + timedelta(days=2))
        self.c._merged_deadlines = [item]                                              # noqa: SLF001
        key = agenda.deadline_key(item.title, item.due, now)
        self.assertTrue(self.c.on_todo_tick(key, True))
        self.assertEqual(self.ticks(), {key: ("deadline", item.title)})
        self.assertTrue(self.c.on_todo_tick(key, False))
        self.assertEqual(self.ticks(), {})

    def test_a_card_s_tick_and_un_tick(self) -> None:
        self.app.store.set(self.card.id, actions.STATUS_CREATED, link="https://calendar.example.org/e1", kind="todo")
        self.assertTrue(self.c.on_todo_tick(self.card.id, True))
        self.assertEqual([(ref, kind) for ref, (kind, _title) in self.ticks().items()], [(self.card.id, "card")])
        self.assertTrue(self.c.on_todo_tick(self.card.id, False))
        self.assertEqual(self.ticks(), {})

    def test_a_card_press_that_is_not_taken_is_not_counted(self) -> None:
        self.assertFalse(self.c.on_todo_tick(self.card.id, True))                      # the card waits on the owner's OK
        self.assertEqual(self.ticks(), {})

    def test_a_broken_ledger_never_breaks_the_tick(self) -> None:
        now = self.c._now()                                                            # noqa: SLF001
        item = Deadline("Essay draft for the seminar", now.date() + timedelta(days=2))
        self.c._merged_deadlines = [item]                                              # noqa: SLF001
        key = agenda.deadline_key(item.title, item.due, now)
        self.c.week_ledger = SimpleNamespace(tick=lambda *a: 1 / 0, untick=lambda *a: 1 / 0)
        with self.assertLogs("briefing_reader.week_ledger", level="WARNING") as logs:
            self.assertTrue(self.c.on_todo_tick(key, True))
            self.assertTrue(self.c.on_todo_tick(key, False))
        self.assertNotIn("Essay", "\n".join(logs.output))
        self.assertEqual(self.c._todo_done.keys(), frozenset())                        # noqa: SLF001 (the tick itself went through)

    def test_an_undo_that_went_through_tells_next_up(self) -> None:
        with mock.patch.object(self.c.next_up, "on_card_undone") as told:
            self.c._on_undo_result(self.card.id, SimpleNamespace(status=UNDONE))      # noqa: SLF001
        told.assert_called_once_with(self.card.id)
        with mock.patch.object(self.c.next_up, "on_card_undone") as told:
            self.c._on_undo_result(self.card.id, SimpleNamespace(status="refused"))   # noqa: SLF001
        told.assert_not_called()


class FakeStore:
    def __init__(self) -> None:
        self.status = ""

    def get(self, card_id: str) -> dict:
        return {"status": self.status} if self.status else {}

    def is_decided(self, card_id: str) -> bool:
        return False


class FakeApp:
    """What NextUp reads of the app, nothing more (the real app's ways are tested in test_next_up_later)."""

    def __init__(self, directory: Path, ledger: object) -> None:
        self.week_ledger = ledger
        self.wall = datetime(2026, 12, 14, 9, 0)
        self._store = FakeStore()
        self._jobs: dict = {}
        self._actions: list = []
        self._undos: dict = {}
        self._board_cards: set = set()
        self._agenda_events = None
        self.config = SimpleNamespace(display=SimpleNamespace(hour24=False))
        self.taken: list = []
        self.waits = False

    def _plan_now_wall(self) -> datetime:
        return self.wall

    def _plan_zone(self) -> str:
        return ""

    def _take_ask_cards(self, cards) -> None:
        self.taken += cards
        self._actions += cards

    def _ca_kind(self, card):
        return None if self.waits else "calendar"


class NextUpHookTests(unittest.TestCase):
    REF = "nt-" + PAGE

    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.ledger = WeekLedger(self.dir, clock=Clock())
        self.app = FakeApp(self.dir, self.ledger)
        self.next_up = next_up_ui.NextUp(self.app, self.dir)
        self.start = datetime(2026, 12, 15, 10, 0)

    def schedule(self, ref: str | None = None, **kw):
        return self.next_up.schedule(ref or self.REF, SECRET, "", self.start, 60, offered=False, **kw)

    def blocks(self, counted: bool = True):
        return self.ledger.blocks_between(datetime(2026, 12, 14), datetime(2026, 12, 21), counted=counted)

    def test_a_block_asked_for_is_in_the_ledger_with_its_row_and_its_times(self) -> None:
        self.assertTrue(self.schedule().ok)
        card = self.app.taken[0]
        (block,) = self.blocks()
        self.assertEqual((block.card, block.ref, block.title, block.start, block.end, block.status),
                         (card.id, self.REF, SECRET, self.start, self.start + timedelta(minutes=60), "made"))

    def test_a_block_that_waits_for_a_click_is_in_the_ledger_too(self) -> None:
        self.app.waits = True
        outcome = self.schedule()
        self.assertTrue(outcome.waits)
        self.assertEqual([b.status for b in self.blocks()], ["made"])

    def test_a_press_that_made_no_card_is_not_in_the_ledger(self) -> None:
        self.start = datetime(2026, 12, 14, 7, 0)                                      # before now: "that time has passed"
        self.assertFalse(self.schedule().ok)
        self.start = datetime(2026, 12, 15, 10, 15)                                    # not on the half hour
        self.assertFalse(self.schedule().ok)
        self.assertEqual(self.blocks(counted=False), [])
        self.assertEqual(self.app.taken, [])

    def test_the_card_s_result_says_added_or_failed(self) -> None:
        self.schedule()
        card = self.app.taken[0]
        self.assertTrue(self.next_up.on_card_result(card.id, True).ok)
        self.assertEqual([b.status for b in self.blocks()], ["added"])
        self.assertFalse(self.next_up.on_card_result(card.id, False).ok)
        self.assertEqual(self.blocks(), [])                                            # a failed card is not a block made
        self.assertEqual([b.status for b in self.blocks(counted=False)], ["failed"])

    def test_a_block_undone_is_not_counted(self) -> None:
        self.schedule()
        card = self.app.taken[0]
        self.next_up.on_card_result(card.id, True)
        self.next_up.on_card_undone(card.id)
        self.assertEqual(self.blocks(), [])
        self.assertEqual([b.status for b in self.blocks(counted=False)], ["undone"])

    def test_a_card_the_owner_refused_is_dropped_when_the_frame_is_built(self) -> None:
        self.schedule()
        self.app._actions.clear()                                                      # the card is gone ...
        self.app._store.status = actions.STATUS_DENIED                                  # ... refused in Approvals
        self.next_up.plan()
        self.assertEqual(self.blocks(), [])
        self.assertEqual([b.status for b in self.blocks(counted=False)], ["dropped"])
        self.assertIsNone(self.next_up.store.block_of(self.REF, self.app.wall))        # (the row's own mark went as before)

    def test_a_block_whose_card_still_stands_stays_counted_through_a_frame_build(self) -> None:
        self.schedule()
        self.next_up.plan()
        self.assertEqual([b.status for b in self.blocks()], ["made"])

    def test_an_undo_of_a_card_that_is_not_a_block_changes_nothing(self) -> None:
        # (ui._on_undo_result -> NextUp.on_card_undone is covered in AppTickHookTests)
        self.next_up.on_card_undone("0000000000000000")
        self.assertEqual(self.blocks(counted=False), [])

    def test_a_broken_ledger_never_breaks_the_schedule(self) -> None:
        self.app.week_ledger = SimpleNamespace(block_made=lambda *a: 1 / 0, block_status=lambda *a: 1 / 0)
        with self.assertLogs("briefing_reader.week_ledger", level="WARNING") as logs:
            outcome = self.schedule()
            card = self.app.taken[0]
            self.assertTrue(self.next_up.on_card_result(card.id, True).ok)
            self.next_up.on_card_undone(card.id)
            self.next_up.plan()
        self.assertTrue(outcome.ok)
        self.assertEqual(self.next_up.store.block_of(self.REF, self.app.wall)["card"], card.id)    # the row's mark was made
        self.assertNotIn("Contoso", "\n".join(logs.output))

    def test_an_app_without_a_ledger_still_schedules(self) -> None:
        self.app.week_ledger = None
        self.assertTrue(self.schedule().ok)


class SourceTests(unittest.TestCase):
    def test_the_module_keeps_to_the_rules(self) -> None:
        text = Path(week_ledger.__file__).read_bytes()
        self.assertNotIn(b"\r", text)                                                  # LF only
        text.decode("ascii")                                                            # ascii only
        self.assertNotIn(b"PySide6", text)                                              # no Qt


if __name__ == "__main__":
    unittest.main()
