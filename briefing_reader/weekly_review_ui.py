"""When the weekly review shows, and how it is made (weekly review part 4, "When and asking"; the numbers are weekly_review.py, the frame
part 3, the ledger part 1).

``WeeklyReviewController`` is the controller the app holds as ``app.weekly_review`` (``ui.BriefingApp``). The app's 30-second digest timer
calls ``tick()``; the Ask bar's words ("weekly review", review_say.py) call ``ask()``.

    tick()      Auto: on ``[review] day`` at or after ``time`` (Sunday 18:00), once a week, the review is made and put on the board
                (``app.show_weekly_review``). Not again after the owner closed it (week_ledger.review_closed) or once it was shown
                (weekly_review.json keeps the week, so a restart does not bring it back); if Jarvis was closed at that time it comes at
                the next open that day or the next, once. It goes away at Monday 04:00 (a catch-up on a Monday: the next 04:00).
                One short spoken line (weekly_review.say_line) once, with the daily career line's holds (locked, a recording,
                focus, a call, quiet hours, the briefing playing, Jarvis speaking, no audio device); a line held is not said
                later (the frame is enough). ``[review] speak`` off: never said. ``[review] enabled`` off: nothing comes up on its own.
    ask(...)    "weekly review", on any day: the same frame (the week that just ended on a Sunday or Monday, else the week so far;
                "last week": the one before) and the one line, which ``done(review, line)`` gets.
    shutdown()  Jarvis is closing.

What is read: last week's and next week's events of the PRIMARY calendar (``list_event_briefs``, one worker thread, never signs in,
read only); everything else is read on the GUI thread when the calendar answers - the week ledger, the Notion rows view, the page's
deadlines (not cut to the coming days: the past ones are the slips), the cards' decisions (ActionStore.entries), the autonomy log, the
standing agents' runs, the board's Go links. A read that fails or has no sign-in does not stop the review: ``weekly_review.build`` flags
the section it could not read. The week's counts go to the ledger's history when the week is over (counts only, never a title).
Logs: counts, kinds and statuses only; never a title.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from . import agenda, atomic, gcal, week_ledger, weekly_review
from . import config as cfg

logger = logging.getLogger(__name__)

MARKS_FILE = "weekly_review.json"
CALENDARS = ("primary",)                      # only the primary calendar (the plan: no second account's calendar)
READ_WAIT = timedelta(minutes=10)             # the first To-do read is waited for at most this long
RETRY_AFTER = timedelta(minutes=5)            # a review that could not be made is tried again after this
EXPIRE_AT = time(4, 0)                        # the frame goes away at Monday 04:00
CATCH_UP_DAYS = 2                             # the scheduled day and the day after it
MONDAY = 0


def day_index(word: str) -> int:
    """The weekday number (Monday 0) of a ``[review] day`` word; Sunday for one that is not a day."""
    try:
        return cfg.REVIEW_DAYS.index(str(word or "").strip().casefold()[:3])
    except ValueError:
        return 6


def clock_of(text: str) -> time:
    """The ``[review] time`` ("HH:MM"); 18:00 for one that is not a time."""
    try:
        return cfg.parse_time_of_day(text)
    except (ValueError, TypeError, AttributeError):
        return time(18, 0)


def scheduled_at(now: datetime, day: int, clock: time) -> datetime:
    """The latest time at or before ``now`` (a wall time) that is weekday ``day`` at ``clock``."""
    back = (now.weekday() - day) % 7
    moment = datetime.combine(now.date() - timedelta(days=back), clock)
    return moment - timedelta(days=7) if moment > now else moment


def expiry(shown: datetime) -> datetime:
    """When a review shown at ``shown`` goes away: the next Monday 04:00; one shown on a Monday after 04:00 (a catch-up, or asked
    for then) stays until 04:00 the next morning."""
    if shown.weekday() == MONDAY and shown.time() >= EXPIRE_AT:
        return datetime.combine(shown.date() + timedelta(days=1), EXPIRE_AT)
    moment = datetime.combine(shown.date() + timedelta(days=(7 - shown.weekday()) % 7), EXPIRE_AT)
    return moment if moment > shown else moment + timedelta(days=7)


class Marks:
    """weekly_review.json: ``{"version": 1, "shown": "YYYY-MM-DD", "said": "YYYY-MM-DD"}`` - the Monday of the last week whose review
    came up on its own, and of the last whose line was dealt with (said or held). Memory only when ``path`` is None; an unreadable file
    is empty (a review may come once more)."""

    VERSION = 1

    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path is not None else None
        self.shown = ""
        self.said = ""
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError, UnicodeError) as exc:
            logger.warning("%s could not be read (%s); it is ignored", MARKS_FILE, type(exc).__name__)
            return
        if isinstance(data, dict) and data.get("version") == self.VERSION:
            self.shown = data["shown"] if isinstance(data.get("shown"), str) else ""
            self.said = data["said"] if isinstance(data.get("said"), str) else ""

    def was_shown(self, week_start: date) -> bool:
        return self.shown == week_start.isoformat()

    def was_said(self, week_start: date) -> bool:
        return self.said == week_start.isoformat()

    def mark_shown(self, week_start: date) -> None:
        self.shown = week_start.isoformat()
        self._save()

    def mark_said(self, week_start: date) -> None:
        self.said = week_start.isoformat()
        self._save()

    def _save(self) -> None:
        if self.path is None:
            return
        part: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, part = tempfile.mkstemp(prefix=f"{self.path.name}.", suffix=".tmp", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="ascii", newline="\n") as fh:
                fh.write(json.dumps({"version": self.VERSION, "shown": self.shown, "said": self.said}) + "\n")
            atomic.replace(part, self.path)
            part = None
        except Exception as exc:  # noqa: BLE001 - memory still knows; a restart may show it once more
            logger.warning("%s could not be written (%s)", MARKS_FILE, type(exc).__name__)
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass


@dataclass(frozen=True)
class _Request:
    auto: bool
    done: Callable[[Any, str], None] | None = None
    last: bool = False                      # "review last week"


class _Delivery(QObject):
    """A worker's result, emitted there and delivered (queued) on the GUI thread."""

    delivered = Signal(object, object)


class WeeklyReviewController(QObject):
    """See the module doc. ``host``: the application; ``inline``: the calendar read runs at once on this thread (tests)."""

    def __init__(self, host: Any, *, marks: Marks | None = None, inline: bool = False, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.host = host
        self.inline = bool(inline)
        self.marks = marks if marks is not None else Marks(None)
        self._closed = False
        self._gen = 0
        self._loading_gen: int | None = None
        self._held: Any = None                        # the review this controller put up (the one Monday 04:00 takes away)
        self._expires: datetime | None = None
        self._wait_since: datetime | None = None      # the first tick that wanted the first To-do read
        self._retry_at: datetime | None = None
        self._pool: concurrent.futures.ThreadPoolExecutor | None = None
        self.counts: dict[str, int] = {}
        self._delivery = _Delivery(self)
        self._delivery.delivered.connect(self._deliver)

    # ---- the settings -------------------------------------------------------------------------------------------------------

    def _settings(self) -> cfg.ReviewConfig:
        found = getattr(getattr(self.host, "config", None), "review", None)
        return found if isinstance(found, cfg.ReviewConfig) else cfg.ReviewConfig()

    def _count(self, word: str) -> None:
        self.counts[word] = self.counts.get(word, 0) + 1

    def _zone(self) -> str:
        try:
            zone = self.host._plan_zone()  # noqa: SLF001 - the app's own: the personal calendar's zone, no Google call
        except Exception:  # noqa: BLE001 - this PC's zone
            return ""
        return zone if isinstance(zone, str) else ""

    def _wall(self) -> datetime:
        return self.host._plan_now_wall()  # noqa: SLF001 - now as a wall time in the calendar's zone

    # ---- the tick -----------------------------------------------------------------------------------------------------------

    def tick(self) -> None:
        """Every 30 seconds: the frame goes away when its time has come; on the day and time asked for the review is made. Never raises."""
        if self._closed:
            return
        try:
            now = self._wall()
            self._expire(now)
            if self._loading() or not self._due(now):
                return
            if self._retry_at is not None and now < self._retry_at:
                return
            if not self._first_read_done(now):
                return
            self._begin(_Request(auto=True), now)
        except Exception as exc:  # noqa: BLE001 - the review never stops the app
            logger.warning("Weekly review: the check failed (%s)", type(exc).__name__)

    def _expire(self, now: datetime) -> None:
        """Monday 04:00: the review this controller put up is taken away (the ledger notes its week as closed)."""
        shown = getattr(self.host, "weekly_review_shown", None)
        if self._held is None:
            return
        if shown is not self._held:                   # closed by the owner (or replaced): nothing to take away
            self._held, self._expires = None, None
            return
        if self._expires is not None and now >= self._expires:
            self._held, self._expires = None, None
            self._count("expired")
            logger.info("Weekly review: taken away (its time is over)")
            self.host.close_weekly_review()

    def _due(self, now: datetime) -> bool:
        """The review should come up on its own now: on, on or after the day and time, within the day and the day after, and not shown
        or closed for that week before."""
        settings = self._settings()
        if not settings.enabled:
            return False
        moment = scheduled_at(now, day_index(settings.day), clock_of(settings.time))
        if now < moment or now.date() >= moment.date() + timedelta(days=CATCH_UP_DAYS):
            return False
        zone = self._zone()
        first = weekly_review.week_bounds(now, zone)[0]
        if first != weekly_review.week_bounds(moment, zone)[0]:       # (the week reviewed now is not the scheduled day's)
            return False
        if self.marks.was_shown(first):
            return False
        ledger = getattr(self.host, "week_ledger", None)
        try:
            return not (ledger is not None and ledger.review_closed(first))
        except Exception:  # noqa: BLE001 - unknown: not closed
            return True

    def _first_read_done(self, now: datetime) -> bool:
        """The Notion to-do database (when there is one) was read at least once, for at most READ_WAIT: the slipped rows come from it."""
        wants = bool(getattr(getattr(getattr(self.host, "config", None), "todo", None), "notion_database", ""))
        if not wants or self._notion() is not None:
            return True
        if self._wait_since is None:
            self._wait_since = now
        return now - self._wait_since >= READ_WAIT

    def _notion(self) -> Any:
        try:
            return self.host.todo_notion_view()
        except Exception:  # noqa: BLE001 - not read: the review says so
            return None

    # ---- asking -------------------------------------------------------------------------------------------------------------

    def ask(self, done: Callable[[Any, str], None] | None = None, *, last: bool = False) -> bool:
        """"weekly review" (review_say): the review is made now, on any day, and put on the board; ``done(review, line)`` is called on
        the GUI thread with it and its one spoken line ("Week so far: ..." while the week is not over). ``last``: "review last week" - the
        week before the one in progress. False when the app is closing. A review on its way is replaced."""
        if self._closed:
            return False
        try:
            self._count("ask")
            self._begin(_Request(auto=False, done=done, last=last), self._wall())
            return True
        except Exception as exc:  # noqa: BLE001 - the words then go on to the planner as before
            logger.warning("Weekly review: the answer could not be started (%s)", type(exc).__name__)
            return False

    # ---- reading ------------------------------------------------------------------------------------------------------------

    def _loading(self) -> bool:
        return self._loading_gen is not None and self._loading_gen == self._gen

    def _week_of(self, now: datetime, zone: str, last: bool) -> date | None:
        first, _last, partial = weekly_review.week_bounds(now, zone)
        return first - timedelta(days=7) if last and partial else None

    def _begin(self, request: _Request, now: datetime) -> None:
        zone = self._zone()
        week_of = self._week_of(now, zone, request.last)
        first, last, _partial = weekly_review.week_bounds(now, zone)
        if week_of is not None:
            first, last = week_of, week_of + timedelta(days=6)
        spans = ((first, last + timedelta(days=1)), (last + timedelta(days=1), last + timedelta(days=8)))
        self._gen += 1
        gen = self._gen
        self._loading_gen = gen
        calendar = getattr(self.host, "calendar", None)
        self._count("read")

        def work() -> tuple[Any, Any, str]:
            return _read_weeks(calendar, spans, zone)

        self._submit(work, lambda result: self._read_done(gen, request, week_of, result))

    def _read_done(self, gen: int, request: _Request, week_of: date | None, result: Any) -> None:
        if self._loading_gen == gen:
            self._loading_gen = None
        if self._closed or gen != self._gen:           # (another review was started since: that read is not taken)
            return
        if isinstance(result, BaseException):
            result = (None, None, weekly_review.NOTE_FAILED)
        previous, upcoming, note = result
        now = self._wall()
        try:
            review = self._build(now, week_of, previous, upcoming, note)
        except Exception as exc:  # noqa: BLE001 - tried again a little later (on its own), or the words go unanswered
            self._retry_at = now + RETRY_AFTER
            self._count("failed")
            logger.warning("Weekly review: it could not be made (%s)", type(exc).__name__)
            if request.done is not None:
                request.done(None, "")
            return
        self._retry_at = None
        self._show(request, review, upcoming, now)

    def _build(self, now: datetime, week_of: date | None, previous: Any, upcoming: Any, note: str) -> weekly_review.Review:
        host = self.host
        zone = self._zone()
        first = weekly_review.week_bounds(now, zone)[0] if week_of is None else week_of
        return weekly_review.build(
            now=now, zone=zone, last_week=previous, next_week=upcoming, ledger=getattr(host, "week_ledger", None),
            notion=self._notion(), deadlines=self._deadlines(first), cards=_cards(host), autonomy=_autonomy(host),
            standing_runs=_standing_runs(host, first), done_keys=_done_keys(host), links=_links(host), own=_own(host),
            calendar_note=note, week_of=week_of)

    def _deadlines(self, first: date) -> list[agenda.Deadline]:
        """The page's and the calendar's deadlines from the week's Monday on (merge_deadlines would drop the past ones: the slips)."""
        host = self.host
        found: list[agenda.Deadline] = []
        try:
            settings = host.config.agenda
            since = datetime.combine(first, time())
            days = max(1, (self._wall().date() - first).days + int(settings.deadline_days))
            events = list(getattr(host, "_agenda_events", None) or ())
            page = agenda.calendar_wins(list(getattr(host, "_page_deadlines", None) or ()), events, since)
            found = [*page, *agenda.deadlines_from_events(events, since, days, settings.deadline_keywords)]
        except Exception as exc:  # noqa: BLE001 - the Notion rows (or none) still count
            logger.debug("Weekly review: the deadlines were not read (%s)", type(exc).__name__)
        return found

    # ---- showing ------------------------------------------------------------------------------------------------------------

    def _show(self, request: _Request, review: weekly_review.Review, upcoming: Any, now: datetime) -> None:
        host = self.host
        host.show_weekly_review(review, upcoming)
        self._held, self._expires = review, expiry(now)
        line = weekly_review.say_line(review)
        if not review.partial:
            _note(getattr(host, "week_ledger", None), "record_week", review.week_start, weekly_review.counts(review))
        self._count("shown:auto" if request.auto else "shown:asked")
        logger.info("Weekly review: shown (%s%s): %d done, %d slipped, %d min booked, calendar %s, to-dos %s", "auto" if request.auto
                    else "asked", ", week so far" if review.partial else "", review.done, len(review.slipped), review.total_min,
                    "read" if review.time_read else review.time_note, "read" if review.todos_read else review.todos_note)
        if request.auto:
            self.marks.mark_shown(review.week_start)
            self._say_once(review, line)
        if request.done is not None:
            request.done(review, line)

    def _say_once(self, review: weekly_review.Review, line: str) -> None:
        """The spoken line, once for the week, when nothing holds it; a held line is let go (the frame is enough)."""
        if self.marks.was_said(review.week_start) or not self._settings().speak:
            return
        self.marks.mark_said(review.week_start)
        host = self.host
        try:
            hold = host._career_daily_holds(host._now())  # noqa: SLF001 - the daily career line's own holds
        except Exception:  # noqa: BLE001 - unknown: as if nothing holds it
            hold = ""
        if hold:
            self._count("held")
            logger.info("Weekly review: the line is held (%s) and not said later", hold)
            return
        try:
            spoken = bool(host._say_review(line, f"weekly-review:{review.week_start:%Y%m%d}"))  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001 - the frame is there
            logger.warning("Weekly review: the line was not said (%s)", type(exc).__name__)
            return
        self._count("said")
        logger.info("Weekly review: the line was told (%s)", "spoken" if spoken else "text only")

    # ---- the worker ---------------------------------------------------------------------------------------------------------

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
            self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="weekly-review")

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
                logger.warning("Weekly review: a result was not taken (%s)", type(exc).__name__)

    def shutdown(self) -> None:
        """Jarvis is closing: nothing is shown or said any more."""
        if self._closed:
            return
        self._closed = True
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)


# --------------------------------------------------------------------------
# What is read (module level: no state)
# --------------------------------------------------------------------------

def _read_weeks(calendar: Any, spans: tuple[tuple[date, date], ...], zone: str) -> tuple[Any, Any, str]:
    """(last week's briefs, next week's briefs, note) of the primary calendar; a span that could not be read is None and ``note`` says why
    (signed out or not set up: NOTE_SIGNED_OUT, anything else NOTE_FAILED). Read only; never signs in. On the worker thread."""
    found: list[Any] = []
    note = ""
    for low, high in spans:
        if calendar is None:
            found.append(None)
            note = weekly_review.NOTE_SIGNED_OUT
            continue
        try:
            found.append(list(calendar.list_event_briefs(weekly_review.instant(datetime.combine(low, time()), zone),
                                                         weekly_review.instant(datetime.combine(high, time()), zone), CALENDARS)))
        except (gcal.CalendarAuthError, gcal.CalendarSetupError):
            found.append(None)
            note = weekly_review.NOTE_SIGNED_OUT
        except Exception as exc:  # noqa: BLE001 - this section says it could not be read
            logger.info("Weekly review: the calendar was not read (%s)", type(exc).__name__)
            found.append(None)
            note = note or weekly_review.NOTE_FAILED
    return found[0], found[1], note


def _cards(host: Any) -> dict[str, dict[str, str]]:
    try:
        return host._store.entries()  # noqa: SLF001 - actions.ActionStore (a read-only copy)
    except Exception:  # noqa: BLE001
        return {}


def _autonomy(host: Any) -> list[Any]:
    try:
        return list(host._al.done.values())  # noqa: SLF001 - autonomy_log.Log (the app's thread only: this is it)
    except Exception:  # noqa: BLE001
        return []


def _done_keys(host: Any) -> frozenset[str]:
    try:
        return frozenset(host._todo_done.keys())  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return frozenset()


def _own(host: Any) -> tuple[str, ...]:
    try:
        return tuple(host._coder_owner_emails())  # noqa: SLF001 - the owner's own addresses the app knows
    except Exception:  # noqa: BLE001
        return ()


def _links(host: Any) -> dict[str, str]:
    """row ref -> the link Go opens, from the rows the board shows now (none while the Now group is not up)."""
    try:
        desk = host.look.desk
        return {str(item["ref"]): str(item["link"]) for item in desk.next_up_rows() if item.get("ref") and item.get("link")}
    except Exception:  # noqa: BLE001
        return {}


def _standing_runs(host: Any, first: date) -> int:
    """Standing agent runs of the week that made something (a receipt or a card); a run that found nothing or failed is not a thing done."""
    try:
        low = datetime.combine(first, time())
        high = low + timedelta(days=7)
        total = 0
        for run in host.standing.runs:
            started = run.started.astimezone().replace(tzinfo=None) if run.started is not None and run.started.utcoffset() is not None \
                else run.started
            if (started is not None and low <= started < high and run.status not in ("failed", "signed_out", "held", "nothing")
                    and (run.receipts or run.cards)):
                total += 1
        return total
    except Exception:  # noqa: BLE001
        return 0


def _note(ledger: Any, method: str, *args: Any) -> bool:
    return week_ledger.note(ledger, method, *args)


__all__ = ["MARKS_FILE", "Marks", "WeeklyReviewController", "day_index", "expiry", "scheduled_at"]
