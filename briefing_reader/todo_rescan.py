"""The quiet rescan of the to-do sources (PLAN-todo part 3; no Qt, standard library only).

The To-dos frame is built from three places: the Notion briefing page's "Deadlines" and "Proposed actions" sections,
the calendar events named like deadlines, and the Todo cards (ui.AppController). The page is read by the Briefing AM and
PM runs and when the reading screen opens; the calendar every 10 minutes, but only while the reading screen shows. So
between the two briefings the list went stale. While Jarvis runs, the app now reads the page and the calendar again
every ``[todo] rescan_hours`` (ui.AppController.rescan_todos, the one entry point), by the same free reads and never
anything else: nothing is said or shown, no Claude run starts, no new Task Scheduler task exists.

``RescanSchedule(hours, clock=time.time)`` decides WHEN, on the wall clock (a QTimer set for hours does not count the
time the PC sleeps, so the app's watch timer asks every WATCH_MS instead):
    ``look()``      one look from the watch timer: "" (nothing), REASON_TIMER (``hours`` since the last rescan began, or
                    a retry after a rescan that read nothing) or REASON_WAKE (two looks WAKE_GAP_S or more apart: the
                    PC slept, and the last rescan began over WAKE_MIN_AGE_S ago; the app has no unlock signal of its
                    own: a locked PC keeps it running, so its clock keeps counting)
    ``allow(reason)``  True when a rescan may begin: none is running (a stuck one counts as over after STUCK_S), and,
                    except for the owner's own words (REASON_SPOKEN, also with the setting 0), the last began
                    RESCAN_FLOOR_S ago and the setting is on
    ``began()`` / ``ended(ok)``   the rescan's two ends (``ok`` False: nothing was read; try again after RETRY_S)

``ReadStamps``: when each source was last read right (``stamp(source, moment)``); ``as_of(expected)`` is the OLDEST of
them, so the frame's "as of 2:10 PM" is never newer than its least current source, and None (no "as of" at all) while
any source in ``expected`` - the ones the rescan reads - has not been read right this session. ``as_of(host)`` asks the
host's stamps with the host's ``_todo_sources()``.

Part 2 (the Notion to-do database, todo_notion.py) sends the ticks not saved yet and reads the database in
ui.AppController._rescan_extra_sources: the rescan's one hook (the source SOURCE_NOTION, while ``[todo] notion_database``
is set).

Logs: counts and reasons only; never a title or a page id.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable, Iterable
from datetime import datetime

logger = logging.getLogger(__name__)

REASON_TIMER, REASON_WAKE, REASON_SPOKEN = "timer", "wake", "spoken"
WATCH_MS = 60_000                 # the app's watch timer looks this often
WAKE_GAP_S = 150.0                # two looks this far apart: the PC slept (a look is due every 60 s)
WAKE_MIN_AGE_S = 30 * 60.0        # a wake rescans only when the last rescan began this long ago
RESCAN_FLOOR_S = 10 * 60.0        # rescans begin at least this far apart (the owner's words aside)
RETRY_S = 30 * 60.0               # a rescan that read nothing (offline) is tried again after this long
STUCK_S = 5 * 60.0                # a rescan that never ended counts as over after this long
SOURCE_PAGE, SOURCE_CALENDAR, SOURCE_NOTION = "page", "calendar", "notion"


class RescanSchedule:
    """See the module doc."""

    def __init__(self, hours: float, *, clock: Callable[[], float] = time.time) -> None:
        try:
            hours = float(hours)
        except (TypeError, ValueError):
            hours = 0.0
        self.period = hours * 3600.0 if math.isfinite(hours) and hours > 0 else 0.0
        self._clock = clock
        now = clock()
        self._looked_at = now
        self._began_at = now                  # the app's own reads at its start count as the first
        self._due_at = now + self.period
        self._busy_at: float | None = None

    @property
    def enabled(self) -> bool:
        return self.period > 0

    @property
    def running(self) -> bool:
        return self._busy_at is not None

    def look(self) -> str:
        """The watch timer's look: why a rescan should begin now ("" none). ``allow`` still has the last word."""
        now = self._clock()
        gap, self._looked_at = now - self._looked_at, now
        if now < self._began_at:                              # the clock was set back: count from here
            self._began_at, self._due_at = now, now + self.period
        if not self.enabled:
            return ""
        if gap >= WAKE_GAP_S and now - self._began_at >= WAKE_MIN_AGE_S:
            return REASON_WAKE
        if now >= self._due_at:
            return REASON_TIMER
        return ""

    def allow(self, reason: str) -> bool:
        now = self._clock()
        if self._busy_at is not None and 0 <= now - self._busy_at < STUCK_S:
            return False
        if reason == REASON_SPOKEN:
            return True
        if not self.enabled:
            return False
        return not 0 <= now - self._began_at < RESCAN_FLOOR_S

    def began(self) -> None:
        now = self._clock()
        self._busy_at = self._began_at = now
        self._due_at = now + self.period

    def ended(self, ok: bool) -> None:
        self._busy_at = None
        if not ok and self.enabled:
            self._due_at = min(self._due_at, self._clock() + RETRY_S)


class ReadStamps:
    """When each to-do source was last read right (see the module doc)."""

    def __init__(self) -> None:
        self._at: dict[str, datetime] = {}

    def stamp(self, source: str, moment: datetime) -> None:
        self._at[source] = moment

    def as_of(self, expected: Iterable[str] | None = None) -> datetime | None:
        if not self._at or (expected is not None and any(source not in self._at for source in expected)):
            return None
        try:
            return min(self._at.values())
        except TypeError:                                     # naive and aware times mixed: the newest, then
            return max(self._at.values(), key=lambda moment: moment.timestamp())


def as_of(host: object) -> datetime | None:
    """The time ``host``'s (its ``_todo_stamps``) oldest source was read; None when it has none or it can't be read."""
    stamps = getattr(host, "_todo_stamps", None)
    try:
        sources = getattr(host, "_todo_sources", None)
        return stamps.as_of(sources() if callable(sources) else None) if stamps is not None else None
    except Exception:  # noqa: BLE001 - no time then: the frame has no "as of"
        return None


__all__ = ["REASON_SPOKEN", "REASON_TIMER", "REASON_WAKE", "RESCAN_FLOOR_S", "RETRY_S", "ReadStamps", "RescanSchedule",
           "SOURCE_CALENDAR", "SOURCE_NOTION", "SOURCE_PAGE", "STUCK_S", "WAKE_GAP_S", "WAKE_MIN_AGE_S", "WATCH_MS", "as_of"]
