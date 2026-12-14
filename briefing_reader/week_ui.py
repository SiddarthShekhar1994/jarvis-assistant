"""The app's side of the CALENDAR screen (the "Next up" plan, part 5): a week from today, drawn in the board's page like MEETING and CODE.

``WeekController`` is the controller the app holds as ``app.week_ui`` (``ui.BriefingApp``). The canvas's CALENDAR button (``go`` word
"calendar", canvas_ui.CanvasController.on_go) calls ``go_calendar``: the screen goes up (a "week" frame sent straight to the board,
as the MEETING and CODE screens are) and comes down again on the button once more or on its Close.

    go_calendar()       the screen up (or, pressed again, away); one read of Google Calendar for the 7 days, off the GUI thread,
                        cached CACHE_S seconds; nothing is written. ``go_calendar(start_day=<a day to come>)`` (the weekly review's
                        "Open next week"): the week from that day instead of today, and the screen stays up when it was up already
    forget_calendar()   the calendar changed (a card's event was made, moved, cancelled or undone: ui.BriefingApp's card results): the
                        cache goes and, while the screen is up, the week is read again and drawn from that fresh read
    keep(refs)          Keep / Keep all suggested: each block the screen last suggested is asked for through NextUp.schedule exactly
                        like the Today strip's Keep (a free time checked again against the week as read and against the window's
                        calendar, the app's own cards, rules and 10-minute Undo, the row's mark); returns the outcomes.
                        ``keep(refs, suggestions=[...])`` (the weekly review's Keep N blocks): the blocks the review suggested instead
    shows(token)        a Go token the screen shows (an event's page, a due chip's link): what a go_item press may name
    close()             the screen away

What the screen holds is the calendar read, the NEXT UP rows as the board draws them (canvas_now) and the blocks Schedule asked for
(week_view.build). The page never sends a time, a title or a link: Keep names refs, Go names a token. Logs: counts and kinds only.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import time
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

from . import gcal, week_view

logger = logging.getLogger(__name__)

CACHE_S = 300.0                   # one read of the calendar is used this long (5 minutes)
TICK_MS = 60_000                  # the now-line moves, and a calendar read that is old is read again, this often while the screen is up
READ_BACK_DAYS = 1                # the read reaches from a day before today (the calendar's zone may be behind this PC's) ...
READ_AHEAD_DAYS = week_view.DAYS + 1      # ... to a day past the week's end
NOTE_NOT_SET_UP = "Google Calendar is not set up yet, so no events show."
NOTE_SIGNED_OUT = "Google Calendar is not signed in, so no events show."
NOTE_FAILED = "Your calendar could not be read just now."


class _Delivery(QObject):
    """A worker's result, emitted there and delivered (queued) on the GUI thread."""

    delivered = Signal(object, object)


class WeekController(QObject):
    """See the module doc. ``host``: the application (its clock, calendar, next_up controller, board and canvas); ``board_getter``:
    the page's board (default: the desk's); ``inline``: the read runs at once on this thread (tests)."""

    def __init__(self, host: Any, *, board_getter: Callable[[], Any] | None = None, clock: Callable[[], float] = time.monotonic,
                 inline: bool = False, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.host = host
        self._clock = clock
        self.inline = bool(inline)
        self._board_getter = board_getter
        self.rows_getter: Callable[[], list[Any]] | None = None       # the open NEXT UP rows (default: the desk's: canvas_now.week_rows)
        self.token_for: Callable[[str], str] | None = None            # link -> Go token (default: the desk's table of links)
        self._visible = False                           # the screen is wanted on the canvas
        self._start: date | None = None                 # the day the week starts on when it is not today (the review's next week)
        self._sent = False
        self._sig = ""
        self._closed = False
        self._events: list[Any] | None = None           # the last read (None: not read, or it failed)
        self._events_at: float | None = None            # when it was read (None: it must be read again)
        self._problem = ""                              # the note for a read that could not be made ("" none)
        self._loading_gen: int | None = None            # the generation of the read on its way (None: none)
        self._gen = 0                                   # bumped whenever the calendar changes: an older read is not taken
        self._suggested: dict[str, Any] = {}            # the blocks the screen last suggested (ref -> day_strip.Suggestion)
        self._tokens: set[str] = set()                  # the Go tokens it last showed
        self._pool: concurrent.futures.ThreadPoolExecutor | None = None
        self.counts: dict[str, int] = {}
        self._delivery = _Delivery(self)
        self._delivery.delivered.connect(self._deliver)
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)

    # ---- the screen ----------------------------------------------------------------------------------------------------

    def _count(self, word: str) -> None:
        self.counts[word] = self.counts.get(word, 0) + 1

    def go_calendar(self, start_day: date | None = None) -> bool:
        """The canvas's CALENDAR button: the screen up, or - pressed again while it is up - away. Reads the week once if the last read
        is older than CACHE_S; the screen is up at once (with what it has, and says it is reading). ``start_day`` (a day after today:
        the weekly review's Open next week): the week starts on that day; the screen is then put up (never taken away) and its
        calendar read is for that week."""
        if self._closed:
            return False
        self._count("go")
        start = start_day if isinstance(start_day, date) and not isinstance(start_day, datetime) else None
        if start is not None and start <= self.host._plan_now_wall().date():  # noqa: SLF001
            start = None                                # (today or past: this week, as always)
        if start is None and start_day is None and self._visible and self._sent:
            self.close()
            return True
        if start != self._start:                        # another week: the old read is not this one's
            self._start = start
            self._gen += 1
            self._events, self._events_at = None, None
        self._visible = True
        self._timer.start()
        self._load(force=False)
        if not self.push(force=True):
            self._visible = False                       # (the board took none: nothing is up)
            self._timer.stop()
            return False
        return True

    def close(self) -> None:
        """The screen away (its Close, the button again, or the page dropped it for the MEETING or CODE screen)."""
        self._visible = False
        if self._start is not None:                     # (a week from a day to come was read: the next opening reads this week)
            self._start = None
            self._gen += 1
            self._events, self._events_at = None, None
        self._timer.stop()
        self._remove()

    def _board(self) -> Any:
        try:
            if self._board_getter is not None:
                return self._board_getter()
            desk = getattr(getattr(self.host, "look", None), "desk", None)
            return desk.ensure_board() if desk is not None else None
        except Exception as exc:  # noqa: BLE001 - no board: the screen can't show
            logger.info("Week: no board (%s)", type(exc).__name__)
            return None

    def _cover(self, on: bool) -> None:
        """The screen is up (``on``) or away: the offer's tile at the canvas's left, a native widget over the page, hides while it is up."""
        try:
            self.host.window.reading.set_week_on(on)
        except Exception as exc:  # noqa: BLE001 - a tile in the way is no reason to lose the screen
            logger.debug("Week: the side tile was not told (%s)", type(exc).__name__)

    def _remove(self) -> None:
        if not self._sent:
            return
        self._sent, self._sig = False, ""
        self._cover(False)
        board = self._board()
        if board is None:
            return
        try:
            board.apply({"type": "remove", "id": week_view.FRAME_ID})
        except Exception as exc:  # noqa: BLE001
            logger.info("Week: the screen was not taken away (%s)", type(exc).__name__)

    def view(self) -> week_view.Result:
        """The week as the screen shows it now (pure: no read, nothing sent)."""
        host = self.host
        wall = host._plan_now_wall()  # noqa: SLF001 - the app's own: now as a wall time in the calendar's zone
        zone = ""
        try:
            zone = host._plan_zone()  # noqa: SLF001
        except Exception:  # noqa: BLE001 - this PC's zone
            zone = ""
        try:
            hour24 = bool(host.config.display.hour24)
        except Exception:  # noqa: BLE001
            hour24 = False
        desk = getattr(getattr(host, "look", None), "desk", None)
        if self.rows_getter is not None:
            rows = list(self.rows_getter())
        else:
            rows = desk.week_rows() if desk is not None and hasattr(desk, "week_rows") else []
        plan = None
        controller = getattr(host, "next_up", None)
        if controller is not None:
            try:
                plan = controller.plan(hour24)
            except Exception as exc:  # noqa: BLE001 - the week without the blocks already asked for
                logger.debug("Week: the blocks asked for were not read (%s)", type(exc).__name__)
        titles = dict(getattr(plan, "titles", None) or {})
        titles.update({row.ref: row.title for row in rows})
        links = getattr(desk, "go_links", None)
        token = self.token_for or (links.token_for if links is not None else (lambda _link: ""))
        note = self._problem if self._events is None else ""
        if self._loading() and self._events is None and not note:
            note = week_view.NOTE_READING
        return week_view.build(self._events, wall, zone=zone, hour24=hour24, plan=plan, rows=rows, titles=titles,
                               token=token, note=note, start=self._start)

    def push(self, force: bool = False) -> bool:
        """The screen sent to the board when it changed (or ``force``). Nothing is sent while the screen is not wanted."""
        if self._closed or not self._visible:
            return False
        try:
            made = self.view()
            message = made.frame()
        except Exception as exc:  # noqa: BLE001 - the screen never stops the app
            logger.warning("Week: the screen was not built (%s)", type(exc).__name__)
            return False
        signature = json.dumps(message, sort_keys=True)
        if signature == self._sig and not force and self._sent:
            return False
        board = self._board()
        if board is None:
            return False
        try:
            taken = bool(board.apply(message))
        except Exception as exc:  # noqa: BLE001 - the board never stops the app
            logger.info("Week: the screen was not sent (%s)", type(exc).__name__)
            taken = False
        if taken:
            self._sig, self._sent = signature, True
            self._cover(True)
            self._suggested = {item.ref: item for item in made.suggestions}
            self._tokens = made.tokens()
            self._count("sent")
        else:
            self._count("refused")
        return taken

    def _tick(self) -> None:
        """Every minute while the screen is up: an old read is read again; the now-line and the suggestions follow the clock."""
        if not self._visible:
            self._timer.stop()
            return
        self._load(force=False)
        self.push()

    # ---- the calendar ------------------------------------------------------------------------------------------------------

    def _loading(self) -> bool:
        """A read of the calendar as it is now is on its way."""
        return self._loading_gen == self._gen

    def _fresh(self) -> bool:
        return self._events is not None and self._events_at is not None and self._clock() - self._events_at < CACHE_S

    def forget_calendar(self) -> None:
        """The calendar changed (a card's event was made, moved, cancelled or undone): the cache goes, a read on its way is not taken,
        and while the screen is up the week is read again and drawn from that fresh read."""
        self._gen += 1
        self._events_at = None
        if self._visible and not self._closed:
            self._load(force=True)
            self.push()

    def _calendar(self) -> Any:
        return getattr(self.host, "calendar", None)           # the personal Google calendar (the agenda's and Calendar cards')

    def _load(self, force: bool) -> None:
        """One read of the week, off the GUI thread, unless one is on its way or the last one is still fresh (``force``: whatever the cache
        holds). Never signs in; nothing is written."""
        if self._closed or self._loading() or (not force and self._fresh()):
            return
        calendar = self._calendar()
        if calendar is None:
            self._events, self._events_at = None, None
            self._problem = NOTE_NOT_SET_UP
            return
        wall = self.host._plan_now_wall()  # noqa: SLF001
        first_day = self._start or wall.date()
        start = datetime.combine(first_day - timedelta(days=READ_BACK_DAYS), datetime.min.time())
        end = datetime.combine(first_day + timedelta(days=READ_AHEAD_DAYS), datetime.min.time())
        try:
            ids = tuple(self.host.config.agenda.calendars) or ("primary",)
        except Exception:  # noqa: BLE001
            ids = ("primary",)
        gen = self._gen
        self._loading_gen = gen
        self._count("read")

        def work() -> Any:
            reader = getattr(calendar, "list_events_checked", None)
            if callable(reader):
                return list(reader(start, end, ids)[0])
            return list(calendar.list_events(start, end, ids))

        self._submit(work, lambda result: self._read_done(gen, result))

    def _read_done(self, gen: int, result: Any) -> None:
        if self._loading_gen == gen:
            self._loading_gen = None
        if self._closed or gen != self._gen:             # (the calendar changed since: that read is not taken; the fresh one is on its way
            return                                       # or is made when the screen is next opened)
        if isinstance(result, BaseException):
            self._events, self._events_at = None, None
            if isinstance(result, gcal.CalendarSetupError):
                self._problem = NOTE_NOT_SET_UP
            elif isinstance(result, gcal.CalendarAuthError):
                self._problem = NOTE_SIGNED_OUT
            else:
                self._problem = NOTE_FAILED
            logger.info("Week: the calendar was not read (%s)", type(result).__name__)
        else:
            self._events, self._events_at, self._problem = list(result), self._clock(), ""
            logger.debug("Week: %d event(s) read", len(self._events))
        self.push()

    def _submit(self, work: Callable[[], Any], done: Callable[[Any], None]) -> None:
        """``work()`` on a worker thread; ``done(result)`` on the GUI thread (an exception comes back as itself)."""
        def run() -> Any:
            try:
                return work()
            except Exception as exc:  # noqa: BLE001 - handed to the GUI thread, which decides what it means
                return exc

        if self.inline:
            done(run())
            return
        if self._pool is None:
            self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="week-ui")

        def finish(future: concurrent.futures.Future[Any]) -> None:
            try:
                result = future.result()
            except Exception as exc:  # noqa: BLE001
                result = exc
            if not self._closed:
                try:
                    self._delivery.delivered.emit(done, result)
                except RuntimeError:
                    pass                                 # the signal's object is gone (shutdown)

        self._pool.submit(run).add_done_callback(finish)

    def _deliver(self, done: Callable[[Any], None], result: Any) -> None:
        if not self._closed:
            try:
                done(result)
            except Exception as exc:  # noqa: BLE001 - one result never breaks the next
                logger.warning("Week: a result was not taken (%s)", type(exc).__name__)

    # ---- the screen's presses ----------------------------------------------------------------------------------------------

    def keep(self, refs: list[str], suggestions: Sequence[Any] | None = None) -> list[Any]:
        """Keep (or Keep all suggested): each ref the screen last suggested goes through NextUp.schedule exactly as a Keep on the Today
        strip does (``offered``: its time must still be free on the calendar the window read, and to come). The time must also be free
        on the week as this screen read it. Returns the outcomes (next_up_ui.Outcome), one per block taken up; a ref the screen did not
        suggest, or one whose time was taken since, is left out (counted). ``suggestions`` (day_strip.Suggestion, the weekly review's
        blocks for next week): these are the blocks a ref may name instead of the screen's own; the screen's read is used for the
        free check only while it covers the block's day."""
        controller = getattr(self.host, "next_up", None)
        found: list[Any] = []
        offered = {item.ref: item for item in suggestions} if suggestions is not None else self._suggested
        for ref in refs:
            made = offered.get(ref)
            if controller is None or made is None:
                self._count("keep:refused")
                continue
            if self._events is not None and self._covers(made.start) and not self._free_here(made.start, made.minutes):
                self._count("keep:taken_time")
                continue
            found.append(controller.schedule(ref, made.title, made.link, made.start, made.minutes, offered=True))
        if found:
            self._count("keep:asked")
            self.push()                                  # the blocks as asked for (a dashed one waits on the owner), no new read
        return found

    def _covers(self, moment: datetime) -> bool:
        """The week as this screen read it reaches the day of ``moment`` (a week asked for from a day to come, or a block past the read's end,
        is not checked against a read that does not hold its day)."""
        first = (self._start or self.host._plan_now_wall().date()) - timedelta(days=READ_BACK_DAYS)  # noqa: SLF001
        return first <= moment.date() <= first + timedelta(days=READ_BACK_DAYS + READ_AHEAD_DAYS - 1)

    def _free_here(self, start: datetime, minutes: int) -> bool:
        from . import next_up_time

        zone = ""
        try:
            zone = self.host._plan_zone()  # noqa: SLF001
        except Exception:  # noqa: BLE001
            zone = ""
        return next_up_time.span_is_free(self._events or (), start, minutes, zone=zone)

    def shows(self, token: str) -> bool:
        return isinstance(token, str) and token in self._tokens

    def suggestion(self, ref: str) -> Any:
        """The block the screen last suggested for the row ``ref``, or None."""
        return self._suggested.get(ref)

    def shutdown(self) -> None:
        """Jarvis is closing: the screen is not sent again."""
        if self._closed:
            return
        self._closed = True
        self._visible = False
        self._timer.stop()
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)


__all__ = ["CACHE_S", "WeekController"]
