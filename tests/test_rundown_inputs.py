"""Bug hunt 2026-12-08 item 4 (T-B2 / E-B1): the rundown was made before the window's first calendar read and
follow-up scan landed, and the cache key held neither, so the blind rundown was "kept" all slot. Now the key holds the
calendar's next two days and who waits on a reply (never the hours), the request says what was not read yet, a page's
rundown waits a few seconds (once) for the first calendar read, and a rundown made before a read landed is made again
once (the cache first). Offscreen; fake makers only; every name is made up."""

from __future__ import annotations

import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PySide6.QtWidgets import QApplication

from briefing_reader import rundown, rundown_ui
from briefing_reader.rundown import BLIND_CALENDAR, BLIND_FOLLOWUPS, ORIGIN_CLAUDE, CalendarEntry, Rundown
from tests import test_rundown as page_fixture
from tests.ui_fakes import wait_for

NOW = page_fixture.NOW
EVENT = CalendarEntry(datetime(2026, 11, 29, 14, 0), "Call with Dana at Fabrikam", datetime(2026, 11, 29, 14, 30))
_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_rundown_inputs", "-platform", "offscreen"])


def followup(who: str = "Dana", subject: str = "Contoso offer", kind: str = "owed", hours: int = 5) -> Any:
    return SimpleNamespace(kind=kind, who=who, subject=subject, hours=hours)


class KeyTests(unittest.TestCase):
    def test_events_and_followups_change_the_key(self) -> None:
        bare = page_fixture.request()
        with_event = page_fixture.request(events=(EVENT,))
        with_followup = page_fixture.request(followups=(followup(),))
        self.assertEqual(len({bare.cache_key, with_event.cache_key, with_followup.cache_key}), 3)

    def test_followup_hours_do_not_change_the_key(self) -> None:
        self.assertEqual(page_fixture.request(followups=(followup(hours=5),)).cache_key,
                         page_fixture.request(followups=(followup(hours=9),)).cache_key)

    def test_a_scan_not_landed_is_blind_and_has_no_followup_part(self) -> None:
        blind = page_fixture.request(followups_read=False)
        self.assertEqual(blind.blind, frozenset({BLIND_FOLLOWUPS}))
        self.assertNotIn("|fu:", blind.cache_key)
        read = page_fixture.request()
        self.assertEqual(read.blind, frozenset())
        self.assertTrue(read.cache_key.startswith(blind.cache_key + "|fu:"))
        self.assertEqual(page_fixture.request(calendar_read=False).blind, frozenset({BLIND_CALENDAR}))

    def test_deadline_times_are_in_the_key(self) -> None:
        briefing, deadlines, actions = page_fixture.page()
        timed = [d for d in deadlines if isinstance(d.due, datetime)]
        self.assertTrue(timed)
        moved = [replace(d, due=d.due.replace(hour=(d.due.hour + 2) % 24)) if d is timed[0] else d for d in deadlines]
        first = rundown.build_request(briefing, deadlines=deadlines, actions=actions, now=NOW)
        second = rundown.build_request(briefing, deadlines=moved, actions=actions, now=NOW)
        self.assertNotEqual(first.cache_key, second.cache_key)


class CacheTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.cache = rundown.RundownCache(rundown.cache_path(Path(tmp.name)))

    def made(self, request: rundown.RundownRequest, say: str) -> Rundown:
        made = rundown.parse_answer(page_fixture.good_answer(), request)
        return replace(made, say=say, cache_key=request.cache_key)

    def test_a_blind_request_takes_the_rundown_made_with_the_followups(self) -> None:
        read = page_fixture.request(followups=(followup(),))
        blind = page_fixture.request(followups_read=False)
        self.cache.put(self.made(blind, "Made blind."))
        self.cache.put(self.made(read, "Made with the follow-ups."))
        kept = rundown.cached_rundown(blind, self.cache, answers=False)
        self.assertEqual(kept.say, "Made with the follow-ups.")
        self.assertEqual(kept.cache_key, read.cache_key)

    def test_a_read_request_never_takes_the_blind_one(self) -> None:
        blind = page_fixture.request(followups_read=False)
        self.cache.put(self.made(blind, "Made blind."))
        self.assertIsNone(rundown.cached_rundown(page_fixture.request(followups=(followup(),)), self.cache))
        self.assertEqual(rundown.cached_rundown(blind, self.cache, answers=False).say, "Made blind.")


class FakeApp:
    """What RundownController reads of the app: the page, its deadlines and actions, the calendar's events and state,
    the follow-up view."""

    def __init__(self, data_dir: Path) -> None:
        self.config = SimpleNamespace(briefing=SimpleNamespace(rundown=True, max_items=5, max_questions=1, timeout_s=30),
                                      data_dir=data_dir, sections=SimpleNamespace(ignore=()), ask=SimpleNamespace(
                                          enabled=False))
        self._briefing, self._page_deadlines, self._actions = page_fixture.page()
        self._agenda_events: list[Any] | None = None
        self.calendar_out = True
        self.asked: list[bool] = []
        self.view = SimpleNamespace(waiting=(), owed=(), scanned_at=None, off=False)
        self._memory_all = ()
        self._tn = None
        self.ask = None

    def _now(self) -> datetime:
        return NOW

    def _pending_page_actions(self) -> tuple[Any, ...]:
        return tuple(self._actions)

    def _prod_call(self, name: str) -> Any:
        return self.view if name == "followups" else None

    def rundown_calendar_pending(self, *, ask: bool) -> bool:
        self.asked.append(ask)
        return self.calendar_out

    def land_calendar(self) -> None:
        self._agenda_events = [SimpleNamespace(start=EVENT.start, end=EVENT.end, title=EVENT.title, all_day=False)]
        self.calendar_out = False

    def land_followups(self, *items: Any, cut_read: int = 0) -> None:
        self.view = SimpleNamespace(waiting=(), owed=tuple(items), scanned_at=NOW, off=False, cut_read=cut_read)


class ControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.app = FakeApp(Path(tmp.name))
        self.requests: list[rundown.RundownRequest] = []
        self.lock = threading.Lock()
        self.ctl = rundown_ui.RundownController(self.app, maker=self.maker)
        self.addCleanup(self.ctl.shutdown)
        self.ready: list[str] = []
        self.ctl.readyChanged.connect(self.ready.append)

    def maker(self, request: rundown.RundownRequest, _cancel: threading.Event) -> Rundown:
        with self.lock:
            self.requests.append(request)
        made = replace(rundown.fallback_rundown(request), origin=ORIGIN_CLAUDE, cache_key=request.cache_key)
        self.ctl.cache.put(made)
        return made

    def test_it_waits_for_the_first_calendar_read_then_makes_it_with_the_events(self) -> None:
        events = rundown.calendar_entries
        self.assertIsNone(self.ctl.ensure(self.app._briefing))
        self.assertTrue(self.ctl.pending(self.app._briefing))      # the reading screen / announcement wait
        self.assertEqual(self.app.asked[:1], [True])                 # the read was asked for
        self.assertEqual(self.requests, [])
        self.app.land_calendar()
        self.assertTrue(self.ctl.inputs_landed())
        self.assertTrue(wait_for(lambda: self.ctl.current(self.app._briefing) is not None, 5))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(self.requests[0].events), 1)
        self.assertNotIn(BLIND_CALENDAR, self.requests[0].blind)
        self.assertIs(events, rundown.calendar_entries)

    def test_the_wait_is_bounded(self) -> None:
        clock = [0.0]
        self.ctl.clock = lambda: clock[0]
        self.assertIsNone(self.ctl.ensure(self.app._briefing))
        clock[0] = rundown_ui.CALENDAR_WAIT_S + 0.1                  # the read never lands
        self.assertTrue(self.ctl.inputs_landed())                    # the hold's timer
        self.assertTrue(wait_for(lambda: self.ctl.current(self.app._briefing) is not None, 5))
        self.assertIn(BLIND_CALENDAR, self.requests[0].blind)
        self.assertEqual(self.requests[0].events, ())
        # and never a second wait for the same page
        self.ctl._made.clear()
        self.assertIsNotNone(self.ctl.ensure(self.app._briefing))    # the kept one, at once
        self.assertEqual(self.ctl._holding, "")

    def test_no_wait_when_the_calendar_has_answered(self) -> None:
        self.app.land_calendar()
        self.ctl.ensure(self.app._briefing)
        self.assertTrue(wait_for(lambda: self.ctl.current(self.app._briefing) is not None, 5))
        self.assertEqual(len(self.requests), 1)

    def test_made_again_once_when_the_followups_land(self) -> None:
        self.app.land_calendar()
        self.ctl.ensure(self.app._briefing)
        self.assertTrue(wait_for(lambda: self.ctl.current(self.app._briefing) is not None, 5))
        self.assertEqual(self.requests[0].blind, frozenset({BLIND_FOLLOWUPS}))
        self.app.land_followups(followup())
        self.assertTrue(self.ctl.inputs_landed())
        self.assertTrue(wait_for(lambda: len(self.requests) == 2 and not self.ctl._running, 5))
        self.assertEqual(self.requests[1].blind, frozenset())
        self.assertIn("Dana", self.requests[1].prompt)
        self.assertTrue(wait_for(lambda: self.ctl.current(self.app._briefing).cache_key == self.requests[1].cache_key,
                                 5))
        # a later scan in the same window: no third run
        self.app.land_followups(followup(), followup(who="Riley", subject="Lab notes"))
        self.assertFalse(self.ctl.inputs_landed())
        self.assertEqual(len(self.requests), 2)

    def test_an_empty_scan_makes_nothing_again(self) -> None:
        self.app.land_calendar()
        self.ctl.ensure(self.app._briefing)
        self.assertTrue(wait_for(lambda: self.ctl.current(self.app._briefing) is not None, 5))
        self.app.land_followups()
        self.assertFalse(self.ctl.inputs_landed())     # nobody waits on a reply: the prompt would be the same
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.ctl._made[self.ctl.key_of(self.app._briefing)].request.blind, frozenset())

    def test_an_empty_scan_that_was_cut_is_made_again(self) -> None:
        self.app.land_calendar()
        self.ctl.ensure(self.app._briefing)
        self.assertTrue(wait_for(lambda: self.ctl.current(self.app._briefing) is not None, 5))
        self.app.land_followups(cut_read=147)
        self.assertTrue(self.ctl.inputs_landed())     # nobody listed is not nobody waiting: the run is told
        self.assertTrue(wait_for(lambda: len(self.requests) == 2 and not self.ctl._running, 5))
        self.assertIn("never say that nobody is waiting", self.requests[1].prompt)

    def test_a_kept_rundown_of_a_whole_list_is_made_again_when_the_scan_lands_cut(self) -> None:
        self.app.land_calendar()
        self.app.land_followups(followup())
        self.ctl.ensure(self.app._briefing)
        self.assertTrue(wait_for(lambda: self.ctl.current(self.app._briefing) is not None, 5))
        again = rundown_ui.RundownController(self.app, maker=self.maker)
        self.addCleanup(again.shutdown)
        self.app.view = SimpleNamespace(waiting=(), owed=(), scanned_at=None, off=False)
        self.assertIsNotNone(again.ensure(self.app._briefing))        # the kept one while the scan is out
        self.app.land_followups(followup(), cut_read=147)             # the same rows, of a cut list
        self.assertTrue(again.inputs_landed())
        self.assertTrue(wait_for(lambda: len(self.requests) == 2 and not again._running, 5))

    def test_the_next_window_takes_the_rundown_made_with_the_followups(self) -> None:
        self.app.land_calendar()
        self.app.land_followups(followup())
        self.ctl.ensure(self.app._briefing)
        self.assertTrue(wait_for(lambda: self.ctl.current(self.app._briefing) is not None, 5))
        self.assertEqual(len(self.requests), 1)
        # a new window (same page, same day): the scan is out again, the calendar answered
        again = rundown_ui.RundownController(self.app, maker=self.maker)
        self.addCleanup(again.shutdown)
        self.app.view = SimpleNamespace(waiting=(), owed=(), scanned_at=None, off=False)
        shown = again.ensure(self.app._briefing)
        self.assertIsNotNone(shown)                                   # in at once from the cache, no run
        self.assertEqual(len(self.requests), 1)
        self.app.land_followups(followup())                           # the same follow-ups: nothing made again
        self.assertFalse(again.inputs_landed())
        self.assertEqual(len(self.requests), 1)


if __name__ == "__main__":
    unittest.main()
