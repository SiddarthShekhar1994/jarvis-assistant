"""The quiet rescan of the to-do sources (PLAN-todo part 3).

Covered: ``[todo] rescan_hours`` (config: default, 0 = off, the clamp, bad values), the schedule with a fake clock
(todo_rescan.RescanSchedule: the hours, the 10-minute floor, one at a time, a PC that slept, a retry after nothing was
read), the stamps behind "as of" (todo_rescan.ReadStamps, board.frames.from_todos, the Now group's frame), and the app
(AppHarness: Qt offscreen, nothing real reached): the timer is armed and fires, a rescan reads the page and the calendar
on its own threads and rebuilds the cards and deadlines, keeps what the owner ticked and decided, keeps the last list
when a read fails, starts no reading, announcement, prompt, window, voice or Claude run, and "rescan my to-dos" asks
for it through the instant answers. Every name is invented.
"""

from __future__ import annotations

import dataclasses
import tempfile
import threading
import time
import tomllib
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import actions, agenda, canvas_now, config, desk_ui, instant, sounds, todo_done, todo_rescan, ui
from briefing_reader.actions import STATUS_DENIED, STATUS_DONE
from briefing_reader.board import frames
from briefing_reader.gcal import CalendarError, CalendarEvent, CalendarNotSignedIn, CalendarSetupError
from briefing_reader.models import BULLETED, HEADING, FlatLine
from briefing_reader.notion_client import NotionError, fetch_briefing
from tests.ui_fakes import PDT, AppHarness, fonts, wait_for

_app: QApplication | None = None
NOW = datetime(2026, 11, 17, 14, 10, tzinfo=timezone.utc)
HOUR = 3600.0


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_todo_rescan", "-platform", "offscreen"])
    fonts()


class Clock:
    """A wall clock (seconds) a test steps by hand."""

    def __init__(self, start: float = 1_000_000.0) -> None:
        self.at = start

    def __call__(self) -> float:
        return self.at

    def advance(self, seconds: float) -> None:
        self.at += seconds


def load(text: str) -> config.Config:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "config.toml").write_text(text, encoding="utf-8")
        return config.load_config(root, environ={"LOCALAPPDATA": str(root / "local")})


class ConfigTests(unittest.TestCase):
    def test_the_default_is_three_hours_with_no_table(self) -> None:
        self.assertEqual(config.TodoConfig().rescan_hours, 3.0)
        self.assertEqual(load("").todo.rescan_hours, 3.0)
        self.assertEqual(load("[todo]\n").todo.rescan_hours, 3.0)
        self.assertIn("todo", config._KNOWN_TABLES)          # noqa: SLF001

    def test_a_value_is_read_whole_or_fractional(self) -> None:
        self.assertEqual(load("[todo]\nrescan_hours = 6\n").todo.rescan_hours, 6.0)
        self.assertEqual(load("[todo]\nrescan_hours = 1.5\n").todo.rescan_hours, 1.5)
        self.assertEqual(load("[todo]\nrescan_hours = 24\n").todo.rescan_hours, 24.0)

    def test_zero_turns_it_off_and_is_not_clamped_up(self) -> None:
        self.assertEqual(load("[todo]\nrescan_hours = 0\n").todo.rescan_hours, 0.0)
        self.assertEqual(load("[todo]\nrescan_hours = 0.0\n").todo.rescan_hours, 0.0)

    def test_a_value_outside_half_an_hour_to_a_day_is_brought_inside(self) -> None:
        with self.assertLogs("briefing_reader.config", level="WARNING") as logs:
            self.assertEqual(load("[todo]\nrescan_hours = 0.1\n").todo.rescan_hours, 0.5)
            self.assertEqual(load("[todo]\nrescan_hours = 100\n").todo.rescan_hours, 24.0)
        self.assertEqual(len(logs.output), 2)
        self.assertIn("todo.rescan_hours", logs.output[0])

    def test_a_bad_value_is_the_default_with_a_warning(self) -> None:
        for bad in ('"often"', "true", "-2", "nan", "inf"):
            with self.subTest(bad=bad), self.assertLogs("briefing_reader.config", level="WARNING"):
                self.assertEqual(load(f"[todo]\nrescan_hours = {bad}\n").todo.rescan_hours, 3.0)
        with self.assertLogs("briefing_reader.config", level="WARNING") as logs:
            self.assertEqual(load("[todo]\nrescan = 2\n").todo.rescan_hours, 3.0)
        self.assertIn("unknown setting todo.rescan", logs.output[0])

    def test_the_repo_s_config_toml_has_the_table_and_says_three(self) -> None:
        text = (Path(__file__).resolve().parent.parent / "config.toml").read_text(encoding="utf-8")
        doc = tomllib.loads(text)
        self.assertEqual(doc["todo"], {"rescan_hours": 3, "notion_database": ""})     # (part 2: off, no id in a public file)
        with self.assertNoLogs("briefing_reader.config", level="WARNING"):
            self.assertEqual(config._parse_todo(doc).rescan_hours, 3.0)        # noqa: SLF001


class ScheduleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.plan = todo_rescan.RescanSchedule(3, clock=self.clock)

    def watch(self, seconds: float) -> str:
        """The watch timer for ``seconds``, a look every minute: the first reason it gives ("" none)."""
        for _ in range(round(seconds / 60)):
            self.clock.advance(60)
            reason = self.plan.look()
            if reason:
                return reason
        return ""

    def test_the_timer_is_due_after_the_hours_and_not_before(self) -> None:
        self.assertEqual(self.watch(3 * HOUR - 60), "")
        self.assertEqual(self.watch(60), todo_rescan.REASON_TIMER)

    def test_it_stays_due_until_a_rescan_begins_and_then_counts_from_that(self) -> None:
        self.assertEqual(self.watch(3 * HOUR), todo_rescan.REASON_TIMER)
        self.assertEqual(self.watch(60), todo_rescan.REASON_TIMER)                # still due: nothing began
        self.assertTrue(self.plan.allow(todo_rescan.REASON_TIMER))
        self.plan.began()
        self.plan.ended(True)
        self.assertEqual(self.watch(3 * HOUR - 60), "")
        self.assertEqual(self.watch(60), todo_rescan.REASON_TIMER)

    def test_never_two_at_once_and_a_stuck_one_counts_as_over_after_a_while(self) -> None:
        self.watch(3 * HOUR)
        self.plan.began()
        self.assertTrue(self.plan.running)
        self.assertFalse(self.plan.allow(todo_rescan.REASON_TIMER))
        self.assertFalse(self.plan.allow(todo_rescan.REASON_SPOKEN))              # not even the owner's words
        self.clock.advance(todo_rescan.STUCK_S - 1)
        self.assertFalse(self.plan.allow(todo_rescan.REASON_SPOKEN))
        self.clock.advance(2)
        self.assertTrue(self.plan.allow(todo_rescan.REASON_SPOKEN))

    def test_rescans_are_ten_minutes_apart_except_for_the_owner_s_words(self) -> None:
        self.watch(3 * HOUR)
        self.plan.began()
        self.plan.ended(True)
        self.clock.advance(todo_rescan.RESCAN_FLOOR_S - 1)
        self.assertFalse(self.plan.allow(todo_rescan.REASON_TIMER))
        self.assertFalse(self.plan.allow(todo_rescan.REASON_WAKE))
        self.assertTrue(self.plan.allow(todo_rescan.REASON_SPOKEN))
        self.clock.advance(1)
        self.assertTrue(self.plan.allow(todo_rescan.REASON_TIMER))

    def test_the_app_s_own_reads_at_its_start_count_as_the_first(self) -> None:
        self.assertFalse(self.plan.allow(todo_rescan.REASON_TIMER))               # started just now
        self.clock.advance(todo_rescan.RESCAN_FLOOR_S)
        self.assertTrue(self.plan.allow(todo_rescan.REASON_TIMER))

    def test_zero_is_off_for_the_timer_and_the_wake_but_not_for_the_owner(self) -> None:
        off = todo_rescan.RescanSchedule(0, clock=self.clock)
        self.assertFalse(off.enabled)
        self.clock.advance(100 * HOUR)
        self.assertEqual(off.look(), "")
        self.assertFalse(off.allow(todo_rescan.REASON_TIMER))
        self.assertFalse(off.allow(todo_rescan.REASON_WAKE))
        self.assertTrue(off.allow(todo_rescan.REASON_SPOKEN))
        for odd in (None, "x", float("nan"), -1):
            self.assertFalse(todo_rescan.RescanSchedule(odd, clock=self.clock).enabled)   # type: ignore[arg-type]

    def test_a_pc_that_woke_after_half_an_hour_rescans_at_once(self) -> None:
        self.clock.advance(40 * 60)
        self.assertEqual(self.plan.look(), todo_rescan.REASON_WAKE)              # the looks were 40 minutes apart
        self.assertTrue(self.plan.allow(todo_rescan.REASON_WAKE))

    def test_a_wake_soon_after_a_rescan_does_not_rescan(self) -> None:
        self.watch(3 * HOUR)
        self.plan.began()
        self.plan.ended(True)
        self.clock.advance(20 * 60)                                               # the PC slept 20 minutes
        self.assertEqual(self.plan.look(), "")
        self.clock.advance(60)
        self.assertEqual(self.plan.look(), "")

    def test_ordinary_looks_a_minute_apart_are_never_a_wake(self) -> None:
        for _ in range(100):
            self.clock.advance(60)
            self.assertNotEqual(self.plan.look(), todo_rescan.REASON_WAKE)
        self.clock.advance(todo_rescan.WAKE_GAP_S - 1)
        self.assertNotEqual(self.plan.look(), todo_rescan.REASON_WAKE)

    def test_a_rescan_that_read_nothing_is_tried_again_in_half_an_hour(self) -> None:
        self.watch(3 * HOUR)
        self.plan.began()
        self.plan.ended(False)
        self.assertEqual(self.watch(todo_rescan.RETRY_S - 60), "")
        self.assertEqual(self.watch(60), todo_rescan.REASON_TIMER)

    def test_a_rescan_that_read_something_waits_the_full_hours(self) -> None:
        self.watch(3 * HOUR)
        self.plan.began()
        self.plan.ended(True)
        self.assertEqual(self.watch(todo_rescan.RETRY_S), "")

    def test_a_clock_set_back_counts_from_where_it_is(self) -> None:
        self.watch(60)
        self.clock.advance(-2 * HOUR)
        self.assertEqual(self.plan.look(), "")
        self.assertEqual(self.watch(3 * HOUR - 60), "")
        self.assertEqual(self.watch(60), todo_rescan.REASON_TIMER)


class StampTests(unittest.TestCase):
    def test_as_of_is_the_oldest_source(self) -> None:
        stamps = todo_rescan.ReadStamps()
        self.assertIsNone(stamps.as_of())
        stamps.stamp(todo_rescan.SOURCE_PAGE, NOW)
        self.assertEqual(stamps.as_of(), NOW)
        stamps.stamp(todo_rescan.SOURCE_CALENDAR, NOW + timedelta(hours=1))
        self.assertEqual(stamps.as_of(), NOW)                       # Notion is the older: "as of" never claims more
        stamps.stamp(todo_rescan.SOURCE_PAGE, NOW + timedelta(hours=2))
        self.assertEqual(stamps.as_of(), NOW + timedelta(hours=1))

    def test_no_as_of_while_a_source_the_rescan_reads_was_never_read_this_session(self) -> None:
        stamps = todo_rescan.ReadStamps()
        both = (todo_rescan.SOURCE_PAGE, todo_rescan.SOURCE_CALENDAR)
        self.assertIsNone(stamps.as_of(both))
        stamps.stamp(todo_rescan.SOURCE_PAGE, NOW)
        self.assertIsNone(stamps.as_of(both))                       # the calendar has no stamp yet: none at all
        self.assertEqual(stamps.as_of((todo_rescan.SOURCE_PAGE,)), NOW)
        stamps.stamp(todo_rescan.SOURCE_CALENDAR, NOW + timedelta(hours=1))
        self.assertEqual(stamps.as_of(both), NOW)

    def test_the_host_s_stamps_and_a_host_without_or_with_broken_ones(self) -> None:
        owner = todo_rescan.ReadStamps()
        owner.stamp(todo_rescan.SOURCE_PAGE, NOW)
        needs_calendar = SimpleNamespace(_todo_stamps=owner,
                                         _todo_sources=lambda: {todo_rescan.SOURCE_PAGE, todo_rescan.SOURCE_CALENDAR})
        self.assertIsNone(todo_rescan.as_of(needs_calendar))
        owner.stamp(todo_rescan.SOURCE_CALENDAR, NOW)
        self.assertEqual(todo_rescan.as_of(needs_calendar), NOW)
        stamps = todo_rescan.ReadStamps()
        stamps.stamp(todo_rescan.SOURCE_PAGE, NOW)
        self.assertEqual(todo_rescan.as_of(SimpleNamespace(_todo_stamps=stamps)), NOW)
        self.assertIsNone(todo_rescan.as_of(SimpleNamespace()))
        self.assertIsNone(todo_rescan.as_of(SimpleNamespace(_todo_stamps=object())))


def card(title: str = "Print the poster", due: str = "2026-11-19") -> actions.ProposedAction:
    return actions.parse_action_line(f"Todo: title={title} | due={due} | block= | acct= | link=")


class AsOfFrameTests(unittest.TestCase):
    now = datetime(2026, 11, 17, 10, 0)

    def meta(self, **kwargs: object) -> str:
        built = frames.from_todos([card()], [], frame_id="t1", now=self.now, statuses={card().id: STATUS_DONE},
                                  **kwargs)
        return built.frame["meta"]

    def test_the_meta_ends_with_the_time_the_sources_were_read(self) -> None:
        self.assertEqual(self.meta(), "1")                                          # no time: as before
        self.assertEqual(self.meta(as_of=datetime(2026, 11, 17, 14, 10)), "1 · as of 2:10 PM")
        self.assertEqual(self.meta(as_of=datetime(2026, 11, 17, 14, 10), hour24=True), "1 · as of 14:10")
        self.assertEqual(self.meta(as_of=datetime(2026, 11, 17, 9, 5, tzinfo=timezone.utc)), "1 · as of 9:05 AM")

    def test_it_follows_the_waits_count_and_fits_the_meta_cap(self) -> None:
        waiting = card("Email the tutor")
        built = frames.from_todos([waiting, card()], [], frame_id="t1", now=self.now,
                                  statuses={card().id: STATUS_DONE}, as_of=datetime(2026, 11, 17, 14, 10))
        self.assertEqual(built.frame["meta"], "2 · 1 waits · as of 2:10 PM")
        self.assertLessEqual(len(built.frame["meta"]), 40)

    def test_an_empty_list_has_no_time(self) -> None:
        built = frames.from_todos([], [], frame_id="t1", now=self.now, as_of=datetime(2026, 11, 17, 14, 10))
        self.assertEqual(built.frame["status"], "empty")
        self.assertEqual(built.frame["meta"], "")

    def test_an_ask_answer_s_to_do_frame_shows_it_too(self) -> None:
        stamps = todo_rescan.ReadStamps()
        host = SimpleNamespace(_actions=[card()], _merged_deadlines=[], _store=None, _todo_done=None,
                               _todo_stamps=stamps)
        here = SimpleNamespace(host=host, feed=SimpleNamespace(holds=lambda _kind: False),
                               _now=lambda: self.now, _hour24=lambda: False)
        outcome = SimpleNamespace(cards=[card()])

        def meta() -> str:
            entries = desk_ui.DeskController._todo_entries(here, outcome, "what are my to-dos")   # noqa: SLF001
            return entries[0][1]("t1").frame["meta"]

        self.assertEqual(meta(), "1 · 1 waits")                                      # nothing read yet: no "as of"
        stamps.stamp(todo_rescan.SOURCE_PAGE, datetime(2026, 11, 17, 14, 10))
        self.assertEqual(meta(), "1 · 1 waits · as of 2:10 PM")
        here._hour24 = lambda: True
        self.assertEqual(meta(), "1 · 1 waits · as of 14:10")

    def test_the_now_group_s_frame_shows_the_host_s_time(self) -> None:
        stamps = todo_rescan.ReadStamps()
        host = SimpleNamespace(_actions=[], _merged_deadlines=[agenda.Deadline("Final exam", self.now.date())],
                               _store=None, _todo_done=None, _todo_stamps=stamps)
        here = SimpleNamespace(host=host, _now=lambda: self.now, _hour24=lambda: False)
        build = canvas_now.NowController._todos(here)                               # noqa: SLF001
        self.assertEqual(build("now-todos").frame["meta"], "1")                     # nothing read yet: no "as of"
        stamps.stamp(todo_rescan.SOURCE_PAGE, datetime(2026, 11, 17, 14, 10))
        build = canvas_now.NowController._todos(here)                               # noqa: SLF001
        self.assertEqual(build("now-todos").frame["meta"], "1 · as of 2:10 PM")
        here = SimpleNamespace(host=host, _now=lambda: self.now, _hour24=lambda: True)
        self.assertEqual(canvas_now.NowController._todos(here)("now-todos").frame["meta"],   # noqa: SLF001
                         "1 · as of 14:10")


class InstantWordsTests(unittest.TestCase):
    now = datetime(2026, 11, 17, 14, 10).astimezone()

    def test_the_words_are_read_only_while_the_app_can_rescan(self) -> None:
        on, off = instant.InstantFlags(todos=True), instant.InstantFlags()
        for words in ("rescan my to-dos", "Rescan my todos", "refresh my to-do list", "refresh my to do list",
                      "reload the to-do list", "Hey Jarvis, refresh the to-do list please",
                      "re-read my to do list", "reload my to-dos", "rescan to-dos"):
            with self.subTest(words=words):
                self.assertIsInstance(instant.understand(words, now=self.now, flags=on), instant.RescanAsk)
                self.assertIsNone(instant.understand(words, now=self.now, flags=off))

    def test_the_cleaning_keeps_the_hyphen_in_to_dos(self) -> None:
        self.assertEqual(instant.clean("Rescan my to-dos"), "rescan my to-dos")
        self.assertEqual(instant.clean("refresh my to do list."), "refresh my to do list")

    def test_other_words_about_to_dos_are_left_to_claude(self) -> None:
        on = instant.InstantFlags(todos=True)
        for words in ("add a to-do", "what are my to-dos", "refresh my calendar", "rescan my to-dos and email them",
                      "delete my to-do list", "mark my to-do done"):
            with self.subTest(words=words):
                self.assertNotIsInstance(instant.understand(words, now=self.now, flags=on), instant.RescanAsk)


# ---- the app ----------------------------------------------------------------------------------------------------------


def page_with(app: AppHarness, *, deadlines: tuple[str, ...] = (), cards: tuple[str, ...] = ()) -> object:
    """The fixture page as the harness reads it, with a "Deadlines" section (``deadlines``: lines) before its "Proposed
    actions" and ``cards`` (Todo lines) after them: what a later fetch of a changed page would hand over."""
    briefing = fetch_briefing(app.client, app.config.page_id)
    lines = list(briefing.lines)
    at = next(index for index, line in enumerate(lines) if line.kind == HEADING and line.text == "Proposed actions")
    if deadlines:
        lines[at:at] = [FlatLine(HEADING, "Deadlines", level=2)] + [FlatLine(BULLETED, text) for text in deadlines]
    lines += [FlatLine(BULLETED, text) for text in cards]
    return dataclasses.replace(briefing, lines=tuple(lines))


class AppCase(unittest.TestCase):
    def setUp(self) -> None:
        self.app = AppHarness(self)
        self.c = self.app.c
        self.clock = Clock()
        self.c._rescan = todo_rescan.RescanSchedule(3, clock=self.clock)             # noqa: SLF001 - fake time
        self.calendar_calls: list[dict] = []
        self.c._request_agenda = lambda **kwargs: self.calendar_calls.append(kwargs)  # noqa: SLF001 - no calendar here
        self.reached: dict[str, mock.Mock] = {}
        for name in ("_start_fetch", "_accept_briefing", "_begin_reading", "_announce", "_arrive", "enter_reading",
                     "open_assistant", "show_prompt", "_say", "_newer_briefing", "_replace_briefing"):
            patcher = mock.patch.object(self.c, name)
            self.reached[name] = patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(self.c.rundown, "ensure")
        self.reached["rundown.ensure"] = patcher.start()
        self.addCleanup(patcher.stop)

    def first_page(self) -> list[actions.ProposedAction]:
        """The page as an earlier fetch left it: its cards are taken (the app's own step), the shown page is not."""
        self.c._take_actions(fetch_briefing(self.app.client, self.app.config.page_id))   # noqa: SLF001
        return list(self.c._actions)                                                 # noqa: SLF001

    def watch(self, seconds: float) -> str:
        """The app's watch timer for ``seconds`` on the fake clock, a look every minute: the first reason ("" none)."""
        for _ in range(round(seconds / 60)):
            self.clock.advance(60)
            reason = self.c._rescan.look()                                           # noqa: SLF001
            if reason:
                return reason
        return ""

    def finish(self, timeout: float = 5.0) -> None:
        self.assertTrue(wait_for(lambda: not self.c._rescan.running, timeout))       # noqa: SLF001

    def rescan(self, page: object, reason: str = todo_rescan.REASON_SPOKEN) -> bool:
        """One rescan over ``page`` (what the page read gives), waited for."""
        with mock.patch.object(ui, "fetch_briefing", return_value=page):
            began = self.c.rescan_todos(reason)
            self.finish()
        return began

    def assert_quiet(self) -> None:
        for name, fake in self.reached.items():
            self.assertFalse(fake.called, name)
        self.assertEqual(self.app.voice.texts(), [])
        self.assertFalse(self.c.window.isVisible())
        self.assertEqual(self.c.state, ui.STATE_IDLE)
        self.assertFalse(self.c.fetching)
        self.assertIsNone(self.c._briefing)                                          # noqa: SLF001 - the shown page
        self.assertEqual(self.app.factory.runner.started if self.app.factory.runner else [], [])   # no Claude run
        self.assertFalse(self.c.ask.busy)


class RescanTests(AppCase):
    def test_a_rescan_reads_the_page_and_builds_the_cards_and_deadlines_quietly(self) -> None:
        page = page_with(self.app, deadlines=("Essay draft | 2026-10-10 | Canvas",))
        self.assertEqual(self.c._actions, [])                                        # noqa: SLF001
        with self.assertLogs("briefing_reader.ui", level="INFO") as logs:
            self.assertTrue(self.rescan(page))
        self.assertEqual([item.title for item in self.c._page_deadlines], ["Essay draft"])   # noqa: SLF001
        self.assertEqual([item.title for item in self.c._merged_deadlines], ["Essay draft"])  # noqa: SLF001
        self.assertEqual([action.kind for action in self.c._actions], [actions.CALENDAR, actions.TODO])   # noqa: SLF001
        self.assertIsNotNone(todo_rescan.as_of(self.c))
        self.assertEqual(self.calendar_calls, [{"quiet": True}])                     # the calendar's read, quiet too
        self.assert_quiet()
        text = "\n".join(logs.output)
        self.assertIn("To-do rescan (spoken) finished: read", text)
        self.assertNotIn("Essay", text)                                              # counts and reasons only

    def test_a_rescan_does_not_duplicate_cards_or_undo_what_the_owner_decided(self) -> None:
        first = self.first_page()
        todo = next(action for action in first if action.kind == actions.TODO)
        self.app.store.set(todo.id, STATUS_DONE, kind="todo")                        # ticked
        calendar_card = next(action for action in first if action.kind == actions.CALENDAR)
        self.app.store.set(calendar_card.id, STATUS_DENIED, kind=calendar_card.kind)  # dismissed
        later = page_with(self.app, cards=("Todo: title=Book the room | due=2026-10-09 | block= | acct= | link=",))
        self.rescan(later)
        ids = [action.id for action in self.c._actions]                              # noqa: SLF001
        self.assertEqual(len(ids), len(set(ids)))                                    # nothing twice
        self.assertEqual(set(action.id for action in first) - set(ids), set())       # nothing lost
        self.assertEqual(len(ids), len(first) + 1)                                   # the new card is there
        self.assertEqual(self.app.store.get(todo.id)["status"], STATUS_DONE)
        self.assertEqual(self.app.store.get(calendar_card.id)["status"], STATUS_DENIED)
        self.assertTrue(self.c._store.is_decided(todo.id))                           # noqa: SLF001
        shown = frames.from_todos(self.c._actions, [], frame_id="t", now=self.c._now(),     # noqa: SLF001
                                  statuses={todo.id: STATUS_DONE})
        self.assertIn(("Read chapter 4", "done"), [(row["text"], row["state"]) for row in shown.frame["body"]["rows"]])
        self.assert_quiet()

    def test_a_ticked_deadline_stays_ticked_through_a_rescan(self) -> None:
        line = "Essay draft | 2026-10-10 | Canvas"
        self.rescan(page_with(self.app, deadlines=(line,)))
        item = self.c._merged_deadlines[0]                                           # noqa: SLF001
        key = agenda.deadline_key(item.title, item.due, self.c._now())               # noqa: SLF001
        self.assertTrue(self.c.on_todo_tick(key, True))
        self.clock.advance(3 * HOUR)
        self.rescan(page_with(self.app, deadlines=(line, "Quiz prep | 2026-10-12 | Canvas")), todo_rescan.REASON_TIMER)
        self.assertEqual(todo_done.done_keys(self.c), frozenset({key}))
        titles = [row["state"] for row in frames.from_todos(
            [], self.c._merged_deadlines, frame_id="t", now=self.c._now(),           # noqa: SLF001
            done_keys=todo_done.done_keys(self.c)).frame["body"]["rows"]]
        self.assertEqual(sorted(titles), ["done", "open"])
        self.assert_quiet()

    def test_a_failed_read_keeps_the_last_list_and_logs_one_line(self) -> None:
        self.rescan(page_with(self.app, deadlines=("Essay draft | 2026-10-10 | Canvas",)))
        kept = (list(self.c._actions), list(self.c._merged_deadlines), todo_rescan.as_of(self.c))   # noqa: SLF001
        self.clock.advance(3 * HOUR)
        with mock.patch.object(ui, "fetch_briefing", side_effect=NotionError("Notion is down")), \
                self.assertLogs("briefing_reader.ui", level="INFO") as logs:
            self.assertTrue(self.c.rescan_todos(todo_rescan.REASON_TIMER))
            self.finish()
        self.assertEqual((list(self.c._actions), list(self.c._merged_deadlines), todo_rescan.as_of(self.c)),  # noqa: SLF001
                         kept)
        lines = [line for line in logs.output if "was not read" in line]
        self.assertEqual(len(lines), 1)
        self.assertNotIn("down", lines[0])                                           # the kind of error, not its words
        self.assertTrue(any("nothing could be read" in line for line in logs.output))
        self.assert_quiet()

    def test_a_read_that_fails_in_a_strange_way_is_the_same(self) -> None:
        self.rescan(page_with(self.app, deadlines=("Essay draft | 2026-10-10 | Canvas",)))
        self.clock.advance(3 * HOUR)
        with mock.patch.object(ui, "fetch_briefing", side_effect=ValueError("odd")):
            self.assertTrue(self.c.rescan_todos(todo_rescan.REASON_TIMER))
            self.finish()
        self.assertEqual([item.title for item in self.c._merged_deadlines], ["Essay draft"])   # noqa: SLF001
        self.assertFalse(self.c._rescan.running)                                     # noqa: SLF001

    def test_nothing_read_means_a_retry_in_half_an_hour_not_three_hours(self) -> None:
        with mock.patch.object(ui, "fetch_briefing", side_effect=NotionError("down")):
            self.assertEqual(self.watch(3 * HOUR), todo_rescan.REASON_TIMER)
            self.c.rescan_todos(todo_rescan.REASON_TIMER)
            self.finish()
        self.assertEqual(self.watch(todo_rescan.RETRY_S - 60), "")
        self.assertEqual(self.watch(60), todo_rescan.REASON_TIMER)

    def test_never_two_at_once_and_ten_minutes_apart(self) -> None:
        gate = threading.Event()

        def slow(*_args: object, **_kwargs: object) -> object:
            gate.wait(5)
            return page_with(self.app)

        with mock.patch.object(ui, "fetch_briefing", side_effect=slow) as read:
            self.clock.advance(3 * HOUR)
            self.assertTrue(self.c.rescan_todos(todo_rescan.REASON_TIMER))
            self.assertFalse(self.c.rescan_todos(todo_rescan.REASON_TIMER))          # one is on its way
            self.assertFalse(self.c.rescan_todos(todo_rescan.REASON_SPOKEN))
            gate.set()
            self.finish()
            self.assertEqual(read.call_count, 1)
            self.clock.advance(60)
            self.assertFalse(self.c.rescan_todos(todo_rescan.REASON_WAKE))           # under ten minutes
            self.assertTrue(self.c.rescan_todos(todo_rescan.REASON_SPOKEN))          # the owner's words go through
            self.finish()
        self.assertEqual(read.call_count, 2)

    def test_a_page_read_that_answers_late_is_dropped_when_another_rescan_began(self) -> None:
        self.c._rescan_id = 5                                                        # noqa: SLF001
        self.c._on_todo_rescan_page(4, page_with(self.app, deadlines=("Old | 2026-10-10 | Canvas",)), None)   # noqa: SLF001
        self.assertEqual(self.c._merged_deadlines, [])                               # noqa: SLF001

    def test_the_page_is_read_by_a_thread_of_its_own_and_with_a_get_only_client(self) -> None:
        names: list[str] = []

        def read(*_args: object, **_kwargs: object) -> object:
            names.append(threading.current_thread().name)
            return page_with(self.app)

        with mock.patch.object(ui, "fetch_briefing", side_effect=read):
            self.c.rescan_todos(todo_rescan.REASON_SPOKEN)
            self.finish()
        self.assertEqual(len(names), 1)
        self.assertTrue(names[0].startswith("todo-rescan-"))
        self.assertNotEqual(names[0], threading.current_thread().name)

    def test_a_page_fetch_already_on_its_way_hands_the_page_over_itself(self) -> None:
        self.c._fetch_stop = threading.Event()                                       # noqa: SLF001 - a fetch is running
        with mock.patch.object(ui, "fetch_briefing") as read:
            self.assertTrue(self.c.rescan_todos(todo_rescan.REASON_SPOKEN))
            self.finish()
        read.assert_not_called()
        self.c._fetch_stop = None                                                    # noqa: SLF001

    def test_no_page_set_up_reads_no_page(self) -> None:
        self.c.startup_error = "NOTION_TOKEN is missing"
        with mock.patch.object(ui, "fetch_briefing") as read:
            self.assertTrue(self.c.rescan_todos(todo_rescan.REASON_SPOKEN))
            self.finish()
        read.assert_not_called()

    def test_a_reading_on_screen_keeps_its_cards_but_the_deadlines_follow(self) -> None:
        before = self.first_page()
        self.c._script = object()                                                    # noqa: SLF001 - a reading is on screen
        try:
            self.rescan(page_with(self.app, deadlines=("Essay draft | 2026-10-10 | Canvas",),
                                  cards=("Todo: title=Book the room | due=2026-10-09 | block= | acct= | link=",)))
            self.assertEqual(self.c._actions, before)                                # noqa: SLF001
            self.assertEqual([item.title for item in self.c._page_deadlines], ["Essay draft"])   # noqa: SLF001
        finally:
            self.c._script = None                                                    # noqa: SLF001

    def test_an_open_edit_or_a_send_keeps_the_cards_as_they_are(self) -> None:
        before = self.first_page()
        self.c._jobs["x"] = ui._STAGE_WORKING                                        # noqa: SLF001
        try:
            self.rescan(page_with(self.app, cards=("Todo: title=Book the room | due=2026-10-09 | block= | acct= | link=",)))
        finally:
            del self.c._jobs["x"]                                                    # noqa: SLF001
        self.assertEqual(self.c._actions, before)                                    # noqa: SLF001

    def test_a_rescan_s_new_cards_make_no_sound_but_the_next_ordinary_rise_does(self) -> None:
        played: list[object] = []
        self.c.look.sounds.play = lambda sound, *args, **kwargs: played.append(sound)
        self.c.look.on_pending(0)                                                    # the baseline
        self.rescan(page_with(self.app, cards=("Todo: title=Book the room | due=2026-10-09 | block= | acct= | link=",)))
        waiting = len(self.c._pending_actions())                                     # noqa: SLF001
        self.assertGreater(waiting, 0)
        self.assertEqual(played, [])                                                 # not a sound for the rescan's cards
        self.assertEqual(self.c.look._pending, waiting)                              # noqa: SLF001 - the baseline moved
        self.assertFalse(self.c._rescan_quiet)                                       # noqa: SLF001 - only for the rescan
        self.c._take_actions(page_with(self.app, cards=(                             # noqa: SLF001 - an ordinary fetch
            "Todo: title=Book the room | due=2026-10-09 | block= | acct= | link=",
            "Todo: title=Print the notes | due=2026-10-09 | block= | acct= | link=")))
        self.assertEqual(played, [sounds.WAITS])

    def test_a_page_taken_after_the_rescan_began_is_never_overwritten_by_its_late_read(self) -> None:
        later_line = "Todo: title=Print the notes | due=2026-10-09 | block= | acct= | link="
        old = page_with(self.app, deadlines=("Old essay | 2026-10-10 | Canvas",))
        newer = page_with(self.app, deadlines=("New essay | 2026-10-11 | Canvas",), cards=(later_line,))
        triggers = {
            "a normal fetch": lambda: self.c._on_fetch_attempt(self.c._fetch_id, newer, None, 1),   # noqa: SLF001
            "an accepted briefing": lambda: ui.AppController._accept_briefing(self.c, newer),        # noqa: SLF001
        }
        for name, trigger in triggers.items():
            with self.subTest(trigger=name):
                self.reached["_accept_briefing"].side_effect = lambda b: ui.AppController._accept_briefing(self.c, b)
                self.c._actions_key, self.c._page_deadlines = "", []                 # noqa: SLF001
                self.c._set_source(ui.SOURCE_BRIEFING, [])                           # noqa: SLF001
                self.c._rescan = todo_rescan.RescanSchedule(3, clock=self.clock)     # noqa: SLF001
                self.watch(3 * HOUR)
                gate = threading.Event()

                def slow(*_args: object, **_kwargs: object) -> object:
                    gate.wait(5)
                    return old

                with mock.patch.object(ui, "fetch_briefing", side_effect=slow):
                    self.assertTrue(self.c.rescan_todos(todo_rescan.REASON_TIMER))
                    self.c._fetch_id += 1                                            # noqa: SLF001
                    trigger()                                                        # the newer page is taken meanwhile
                    key, cards = self.c._actions_key, list(self.c._actions)          # noqa: SLF001
                    self.assertEqual([item.title for item in self.c._page_deadlines], ["New essay"])   # noqa: SLF001
                    with self.assertLogs("briefing_reader.ui", level="INFO") as logs:
                        gate.set()
                        self.finish()
                self.assertEqual(self.c._actions_key, key)                           # noqa: SLF001 - the key was not reset
                self.assertEqual(self.c._actions, cards)                             # noqa: SLF001
                self.assertEqual([item.title for item in self.c._page_deadlines], ["New essay"])   # noqa: SLF001
                self.assertTrue(any("was dropped" in line for line in logs.output))
                self.reached["_accept_briefing"].side_effect = None

    def test_a_fetch_a_waiting_briefing_or_a_live_undo_keeps_the_cards_but_not_the_deadlines(self) -> None:
        first = self.first_page()
        todo = next(action for action in first if action.kind == actions.TODO)
        base = page_with(self.app, deadlines=("Essay draft | 2026-10-10 | Canvas",))
        without = dataclasses.replace(base, lines=tuple(line for line in base.lines if not line.text.startswith("Todo:")))
        cases = {
            "a fetch": (lambda: setattr(self.c, "_fetch_stop", threading.Event()),
                        lambda: setattr(self.c, "_fetch_stop", None)),
            "a waiting briefing": (lambda: setattr(self.c, "_pending_briefing", object()),
                                   lambda: setattr(self.c, "_pending_briefing", None)),
            "a live undo": (lambda: self.c._undos.update({todo.id: SimpleNamespace(until=time.monotonic() + 600)}),   # noqa: SLF001
                            lambda: self.c._undos.clear()),                          # noqa: SLF001
        }
        for name, (start, stop) in cases.items():
            with self.subTest(case=name):
                self.c._actions_key, self.c._page_deadlines = "", []                 # noqa: SLF001
                self.c._set_source(ui.SOURCE_BRIEFING, [a for a in first if a.source == ui.SOURCE_BRIEFING])   # noqa: SLF001
                self.c._rescan = todo_rescan.RescanSchedule(3, clock=self.clock)     # noqa: SLF001
                self.watch(3 * HOUR)
                try:
                    kept = list(self.c._actions)                                     # noqa: SLF001
                    with mock.patch.object(ui, "fetch_briefing", return_value=without):
                        self.assertTrue(self.c.rescan_todos(todo_rescan.REASON_TIMER))
                        start()                                                      # busy when the page comes back
                        self.finish()
                    self.assertEqual(self.c._actions, kept)                          # noqa: SLF001
                    self.assertEqual([item.title for item in self.c._page_deadlines], ["Essay draft"])   # noqa: SLF001
                    if name == "a live undo":
                        self.assertIn(todo.id, self.c._undos)                        # noqa: SLF001
                finally:
                    stop()
        # the control: with nothing busy the same page does take the card away
        self.c._set_source(ui.SOURCE_BRIEFING, [a for a in first if a.source == ui.SOURCE_BRIEFING])   # noqa: SLF001
        self.c._actions_key = ""                                                     # noqa: SLF001
        self.watch(3 * HOUR)
        self.rescan(without, todo_rescan.REASON_TIMER)
        self.assertNotIn(todo.id, [action.id for action in self.c._actions])         # noqa: SLF001

    def test_a_rescan_started_while_the_app_is_closing_does_nothing(self) -> None:
        self.c._closing.set()                                                        # noqa: SLF001
        with mock.patch.object(ui, "fetch_briefing") as read:
            self.assertFalse(self.c.rescan_todos(todo_rescan.REASON_SPOKEN))
        read.assert_not_called()
        self.c._closing.clear()                                                      # noqa: SLF001

    def test_the_hook_for_part_two_is_the_one_place_that_may_add_a_source(self) -> None:
        seen: list[str] = []

        def extra(reason: str) -> None:
            seen.append(reason)
            self.c._rescan_open.add("database")                                      # noqa: SLF001 - a slower source

        self.c._rescan_extra_sources = extra                                         # noqa: SLF001
        with mock.patch.object(ui, "fetch_briefing", return_value=page_with(self.app)):
            self.c.rescan_todos(todo_rescan.REASON_SPOKEN)
            self.assertTrue(wait_for(lambda: self.c._rescan_open == {"database"}))   # noqa: SLF001
            self.assertTrue(self.c._rescan.running)                                  # noqa: SLF001 - waits for it
            self.c._rescan_answered("database", ok=True)                             # noqa: SLF001
        self.assertFalse(self.c._rescan.running)                                     # noqa: SLF001
        self.assertEqual(seen, [todo_rescan.REASON_SPOKEN])


class CalendarRescanTests(AppCase):
    def setUp(self) -> None:
        super().setUp()
        del self.c._request_agenda                                                   # the real read, on the real worker
        start = datetime(2026, 10, 8, 9, 0, tzinfo=PDT)
        self.reads = 0
        self.fails = False

        def list_events(_start: object, _end: object, _ids: object = ("primary",)) -> list[CalendarEvent]:
            self.reads += 1
            if self.fails:
                raise self.fails if isinstance(self.fails, Exception) else CalendarError("offline")
            return [CalendarEvent("Final exam", start, start + timedelta(hours=2))]

        self.app.calendars["personal"].list_events = list_events

    def test_the_calendar_is_read_with_the_window_hidden_and_its_deadlines_join_the_list(self) -> None:
        self.assertEqual(self.c.state, ui.STATE_IDLE)
        self.assertTrue(self.c.rescan_todos(todo_rescan.REASON_SPOKEN))
        self.assertTrue(wait_for(lambda: not self.c._rescan.running, 10))            # noqa: SLF001
        self.assertEqual([item.title for item in self.c._merged_deadlines], ["Final exam"])   # noqa: SLF001
        self.assertIsNotNone(self.c._agenda_events)                                  # noqa: SLF001
        self.assertIn(todo_rescan.SOURCE_CALENDAR, self.c._todo_stamps._at)          # noqa: SLF001
        self.assertEqual(self.reads, 1)
        self.assert_quiet()

    def test_a_signed_out_or_not_set_up_read_keeps_the_events_and_is_not_stamped(self) -> None:
        self.c.rescan_todos(todo_rescan.REASON_SPOKEN)
        self.assertTrue(wait_for(lambda: not self.c._rescan.running, 10))            # noqa: SLF001
        stamp = self.c._todo_stamps._at[todo_rescan.SOURCE_CALENDAR]                 # noqa: SLF001
        self.assertTrue(self.c._calendar_signed_in)                                  # noqa: SLF001
        events = list(self.c._agenda_events)                                         # noqa: SLF001
        for error in (CalendarNotSignedIn("not signed in"), CalendarSetupError("not set up")):
            with self.subTest(error=type(error).__name__):
                self.fails = error
                self.clock.advance(3 * HOUR)
                self.clock.advance(60)
                with mock.patch.object(self.c, "_set_signed_in") as chip, \
                        self.assertLogs("briefing_reader.ui", level="INFO") as logs:
                    self.assertTrue(self.c.rescan_todos(todo_rescan.REASON_SPOKEN))
                    self.assertTrue(wait_for(lambda: not self.c._rescan.running, 10))   # noqa: SLF001
                chip.assert_not_called()                                             # no new "signed out" chip
                self.assertEqual(self.c._agenda_events, events)                      # noqa: SLF001
                self.assertEqual(self.c._agenda_status, ui._AGENDA_OK)               # noqa: SLF001
                self.assertTrue(self.c._calendar_signed_in)                          # noqa: SLF001
                self.assertEqual([item.title for item in self.c._merged_deadlines], ["Final exam"])   # noqa: SLF001
                self.assertEqual(self.c._todo_stamps._at[todo_rescan.SOURCE_CALENDAR], stamp)
                self.assertEqual(len([line for line in logs.output if "calendar was not read" in line]), 1)

    def test_the_visible_screen_still_shows_a_signed_out_calendar_as_before(self) -> None:
        self.c.state = ui.STATE_READING
        self.c._request_agenda()                                                     # noqa: SLF001 - the screen's own read
        self.assertTrue(wait_for(lambda: self.c._agenda_job is None, 10))            # noqa: SLF001
        self.assertIsNotNone(self.c._agenda_events)                                  # noqa: SLF001
        self.fails = CalendarNotSignedIn("not signed in")
        self.c._request_agenda()                                                     # noqa: SLF001
        self.assertTrue(wait_for(lambda: self.c._agenda_job is None, 10))            # noqa: SLF001
        self.assertEqual(self.c._agenda_status, ui._AGENDA_SIGNED_OUT)               # noqa: SLF001
        self.assertIsNone(self.c._agenda_events)                                     # noqa: SLF001
        self.c.state = ui.STATE_IDLE

    def test_a_read_already_on_its_way_from_the_screen_is_not_the_rescan_s(self) -> None:
        gate = threading.Event()
        plain = self.app.calendars["personal"].list_events

        def held(start: object, end: object, ids: object = ("primary",)) -> list[CalendarEvent]:
            if self.reads == 0:
                self.reads += 1
                gate.wait(5)                                                         # the screen's read, held up
                return []
            return plain(start, end, ids)

        self.app.calendars["personal"].list_events = held
        self.c._request_agenda(quiet=True)                                           # noqa: SLF001 - already on its way
        self.assertTrue(wait_for(lambda: self.reads == 1))
        with mock.patch.object(ui, "fetch_briefing", return_value=page_with(self.app)):
            self.assertTrue(self.c.rescan_todos(todo_rescan.REASON_SPOKEN))
            self.assertTrue(wait_for(lambda: todo_rescan.SOURCE_PAGE not in self.c._rescan_open))   # noqa: SLF001
            self.assertTrue(self.c._rescan.running)                                  # noqa: SLF001 - the calendar is open
            gate.set()                                                               # the screen's read answers: not ours
            self.assertTrue(wait_for(lambda: not self.c._rescan.running, 10))        # noqa: SLF001
        self.assertEqual(self.reads, 2)                                              # a read of the rescan's own followed
        self.assertEqual([item.title for item in self.c._merged_deadlines], ["Final exam"])   # noqa: SLF001
        self.assertIsNone(self.c._rescan_agenda_id)                                  # noqa: SLF001

    def test_the_as_of_needs_the_calendar_too_once_it_is_a_source(self) -> None:
        self.assertEqual(self.c._todo_sources(), {todo_rescan.SOURCE_PAGE})          # noqa: SLF001 - not signed in yet
        with mock.patch.object(ui, "fetch_briefing", side_effect=NotionError("down")):   # only the calendar is read
            self.c.rescan_todos(todo_rescan.REASON_SPOKEN)
            self.assertTrue(wait_for(lambda: not self.c._rescan.running, 10))        # noqa: SLF001
        self.assertEqual(self.c._todo_sources(), {todo_rescan.SOURCE_PAGE, todo_rescan.SOURCE_CALENDAR})   # noqa: SLF001
        self.assertIsNone(todo_rescan.as_of(self.c))                                 # the page was never read: none
        with mock.patch.object(ui, "fetch_briefing", return_value=page_with(self.app)):
            self.c.rescan_todos(todo_rescan.REASON_SPOKEN)
            self.assertTrue(wait_for(lambda: not self.c._rescan.running, 10))        # noqa: SLF001
        self.assertIsNotNone(todo_rescan.as_of(self.c))

    def test_a_read_that_fails_keeps_the_events_it_had(self) -> None:
        self.c.rescan_todos(todo_rescan.REASON_SPOKEN)
        self.assertTrue(wait_for(lambda: not self.c._rescan.running, 10))            # noqa: SLF001
        self.fails = True
        self.clock.advance(3 * HOUR)
        self.c.rescan_todos(todo_rescan.REASON_TIMER)
        self.assertTrue(wait_for(lambda: not self.c._rescan.running, 10))            # noqa: SLF001
        self.assertEqual(self.reads, 2)                                              # it did try
        self.assertEqual([item.title for item in self.c._merged_deadlines], ["Final exam"])   # noqa: SLF001
        self.assertFalse(self.c._rescan.running)                                     # noqa: SLF001


class WatchTests(AppCase):
    def setUp(self) -> None:
        super().setUp()
        self.began: list[str] = []
        patcher = mock.patch.object(self.c, "rescan_todos", side_effect=lambda reason="timer": self.began.append(reason))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_watch_timer_is_armed_every_minute_and_fires_the_rescan_when_it_is_due(self) -> None:
        self.assertEqual(self.c._rescan_timer.interval(), todo_rescan.WATCH_MS)      # noqa: SLF001
        self.assertFalse(self.c._rescan_timer.isSingleShot())                        # noqa: SLF001
        self.c._on_rescan_watch()                                                    # noqa: SLF001
        self.assertEqual(self.began, [])
        for _ in range(180):
            self.clock.advance(60)
            self.c._on_rescan_watch()                                                # noqa: SLF001
        self.assertEqual(self.began, [todo_rescan.REASON_TIMER])

    def test_the_timer_runs_only_while_the_setting_is_on(self) -> None:
        self.c._start_rescan_watch()                                                 # noqa: SLF001
        self.assertTrue(self.c._rescan_timer.isActive())                             # noqa: SLF001
        self.c._rescan_timer.stop()                                                  # noqa: SLF001
        self.c._rescan = todo_rescan.RescanSchedule(0, clock=self.clock)             # noqa: SLF001
        self.c._start_rescan_watch()                                                 # noqa: SLF001
        self.assertFalse(self.c._rescan_timer.isActive())                            # noqa: SLF001

    def test_the_setting_sets_the_schedule(self) -> None:
        self.assertEqual(self.c.config.todo.rescan_hours, 3.0)
        off = AppHarness(self, config_extra="\n[todo]\nrescan_hours = 0\n")
        self.assertFalse(off.c._rescan.enabled)                                      # noqa: SLF001
        six = AppHarness(self, config_extra="\n[todo]\nrescan_hours = 6\n")
        self.assertEqual(six.c._rescan.period, 6 * HOUR)                             # noqa: SLF001

    def test_a_pc_that_woke_rescans_when_the_last_one_was_long_ago(self) -> None:
        self.clock.advance(45 * 60)                                                  # the clock jumped: the PC slept
        self.c._on_rescan_watch()                                                    # noqa: SLF001
        self.assertEqual(self.began, [todo_rescan.REASON_WAKE])

    def test_a_pc_that_woke_soon_after_a_rescan_does_not(self) -> None:
        self.clock.advance(3 * HOUR)
        self.c._rescan.began()                                                       # noqa: SLF001
        self.c._rescan.ended(True)                                                   # noqa: SLF001
        self.clock.advance(20 * 60)
        self.c._on_rescan_watch()                                                    # noqa: SLF001
        self.assertEqual(self.began, [])

    def test_the_watch_does_nothing_once_the_app_is_closing(self) -> None:
        self.clock.advance(5 * HOUR)
        self.c.state = ui.STATE_QUITTING
        self.c._on_rescan_watch()                                                    # noqa: SLF001
        self.assertEqual(self.began, [])
        self.c.state = ui.STATE_IDLE


class StampWiringTests(AppCase):
    def test_a_normal_fetch_stamps_the_page(self) -> None:
        self.assertIsNone(todo_rescan.as_of(self.c))
        self.c._fetch_id = 3                                                         # noqa: SLF001
        self.c._on_fetch_attempt(3, page_with(self.app), None, 1)                    # noqa: SLF001
        self.assertIn(todo_rescan.SOURCE_PAGE, self.c._todo_stamps._at)              # noqa: SLF001
        self.assertIsNotNone(todo_rescan.as_of(self.c))

    def test_a_failed_fetch_stamps_nothing(self) -> None:
        self.c._fetch_id = 3                                                         # noqa: SLF001
        self.c._on_fetch_attempt(3, None, NotionError("down"), 1)                    # noqa: SLF001
        self.assertIsNone(todo_rescan.as_of(self.c))


class SpokenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = AppHarness(self)
        self.c = self.app.c
        self.clock = Clock()
        self.c._rescan = todo_rescan.RescanSchedule(3, clock=self.clock)             # noqa: SLF001
        self.began = mock.patch.object(self.c, "rescan_todos", wraps=self.c.rescan_todos)
        self.rescan = self.began.start()
        self.addCleanup(self.began.stop)
        self.c._request_agenda = lambda **kwargs: None                               # noqa: SLF001 - no calendar here
        self.c._start_fetch = mock.Mock()                                            # noqa: SLF001

    def test_the_words_are_wired_through_the_instant_answers_with_no_claude_run(self) -> None:
        self.assertIsNotNone(self.c.instant)
        self.assertTrue(self.c.instant.flags().todos)
        with mock.patch.object(ui, "fetch_briefing", return_value=page_with(self.app)):
            self.assertTrue(self.c.instant.take("rescan my to-dos"))
            self.assertTrue(wait_for(lambda: not self.c._rescan.running))            # noqa: SLF001
        self.rescan.assert_called_once_with(todo_rescan.REASON_SPOKEN)
        self.assertFalse(self.c.ask.busy)
        self.assertEqual(self.app.factory.runner.started if self.app.factory.runner else [], [])

    def test_a_second_ask_while_one_runs_says_so(self) -> None:
        gate = threading.Event()

        def slow(*_args: object, **_kwargs: object) -> object:
            gate.wait(5)
            return page_with(self.app)

        answers: list[tuple[str, str]] = []
        self.c.instant.answered.connect(lambda reply, _words, _spoken, _ms: answers.append((reply.kind, reply.text)))
        with mock.patch.object(ui, "fetch_briefing", side_effect=slow):
            self.assertTrue(self.c.instant.take("rescan my to-dos"))
            self.assertTrue(self.c.instant.take("refresh my to-do list"))
            gate.set()
            self.assertTrue(wait_for(lambda: not self.c._rescan.running))            # noqa: SLF001
        self.assertEqual([text for _kind, text in answers],
                         ["Reading your to-do sources again.", "A to-do rescan is already running."])
        self.assertEqual({kind for kind, _text in answers}, {instant.KIND_TODOS})

    def test_while_the_app_is_closing_nothing_is_said_and_nothing_goes_to_claude(self) -> None:
        answers: list[str] = []
        self.c.instant.answered.connect(lambda reply, _words, _spoken, _ms: answers.append(reply.text))
        self.c.state = ui.STATE_QUITTING
        try:
            self.assertIsNone(self.c._instant_rescan())                              # noqa: SLF001
            self.assertTrue(self.c.instant.take("rescan my to-dos"))                 # taken: not Claude's
        finally:
            self.c.state = ui.STATE_IDLE
        self.assertEqual(answers, [])
        self.assertFalse(self.c._rescan.running)                                     # noqa: SLF001
        self.c._closing.set()                                                        # noqa: SLF001
        try:
            self.assertIsNone(self.c._instant_rescan())                              # noqa: SLF001
        finally:
            self.c._closing.clear()                                                  # noqa: SLF001

    def test_with_the_setting_at_zero_the_owner_s_words_still_work(self) -> None:
        self.c._rescan = todo_rescan.RescanSchedule(0, clock=self.clock)             # noqa: SLF001
        with mock.patch.object(ui, "fetch_briefing", return_value=page_with(self.app)) as read:
            self.assertTrue(self.c.instant.take("refresh my to-do list"))
            self.assertTrue(wait_for(lambda: not self.c._rescan.running))            # noqa: SLF001
        self.assertEqual(read.call_count, 1)


if __name__ == "__main__":
    unittest.main()
