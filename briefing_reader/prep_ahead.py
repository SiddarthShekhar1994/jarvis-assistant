"""Chief of staff part E6: the brief for a meeting with other people is made on its own about two hours before it.

The owner's rule (2026-12-06): what only prepares, on the owner's own screen, costs nothing to make ahead - so the
"prep me" brief is waiting when he looks. Nothing here sends, invites or says anything; nothing goes to a guest. The
brief is the very run of a click on the prep offer (``ask/planner._prep_meeting`` over ``ask/prep.py``), started by
Jarvis a little earlier, in the background: no YOU entry, no tab change, nothing aloud (ui.py asks ``starting`` /
``running`` / ``take_outcome``, as it does of followup_drafts.FollowupDrafts).

    enabled(cfg)             ``[autonomy] enabled`` and ``prep`` and ``[productivity] prep_offers`` (a config without
                             the keys is the defaults: on); ``AUTO_PREP`` is the switch the tests turn off
    key_of(alias, event)     the meeting's ledger key: a hash of alias + calendar id + event id + start, never a title;
                             a meeting that moved is a new key
    PrepLedger               prep_ahead.json: the keys prepared (a hash each) and how many were started today; 7 days
    pick(day, now, ...)      the meeting due now: start - ``prep_ahead_minutes`` <= now < start - 20 min, passing every
                             gate of ask.offers.prep_offer_due but the lead window (1..max guests other guests, not
                             declined, no skip word, series not ignored 3 times, not all-day, not long), not prepared
                             before, and room under ``prep_ahead_per_day``
    ReadyStore               prep_ready.json: the finished briefs (the owner's own words on his own PC; never logged)
                             until their meeting ends
    PrepAhead                the app's side: each minute (the productivity controller's tick) it starts the next
                             meeting's prep through ``ask.submit_mode`` - never in quiet hours, on a call, while a
                             meeting records, locked, with a Google sign-in open, while another run is busy or without
                             room under the Ask caps and ``reserve_ask_runs`` - keeps the finished brief (and, in
                             memory only, the run's own outcome so one click shows it exactly as a click-made brief
                             shows) and drops it when the meeting has ended or the owner puts it away
    ready_text(...)          "Your prep for 2 PM is ready." - the 15-minute offer's words while a brief waits

Logs: counts and reason words only, never a title, a name, an address or a word of a brief.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

from .ask import offers
from .persona import clock_text, spoken_clock

logger = logging.getLogger(__name__)

AUTO_PREP = True                      # the switch tests (and nothing else) turn off: tests/ui_fakes.py
LEDGER_FILE = "prep_ahead.json"
READY_FILE = "prep_ready.json"
KEEP_DAYS = 7
MAX_KEPT = 200
MAX_READY = 8                         # briefs kept at once
DEFAULT_MINUTES = 120
MINUTES_RANGE = (60, 240)
DEFAULT_PER_DAY = 4
PER_DAY_RANGE = (0, 10)
ENDS_BEFORE_START = timedelta(minutes=20)    # prep is made up to this long before the start (the offer's own lead is 15)
DAY_READ_MAX_AGE = timedelta(hours=6)        # the schedule the pick used (the run reads the meeting again itself)
RETRY_AFTER = timedelta(minutes=15)          # a meeting whose prep could not start is tried again after this
STALE_RUN = timedelta(minutes=10)            # a run nobody reported back from is forgotten after this
CAPS_STALE_S = 300.0                         # a cached CapCheck older than this is asked for again ...
CAPS_REFRESH_EVERY = timedelta(minutes=1)    # ... at most this often
TEXT_CAP = 8000
ITEM_CAP = 300
ITEMS_CAP = 12
_ACTIVE = frozenset({"visible", "minimized"})


# --------------------------------------------------------------------------
# The switches
# --------------------------------------------------------------------------

def _clamped(value: Any, default: int, bounds: tuple[int, int]) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(bounds[0], min(bounds[1], number))


def lead_minutes(cfg: Any) -> int:
    """``[autonomy] prep_ahead_minutes`` (60..240, default 120; a config without it is the default)."""
    return _clamped(getattr(getattr(cfg, "autonomy", None), "prep_ahead_minutes", DEFAULT_MINUTES), DEFAULT_MINUTES,
                    MINUTES_RANGE)


def per_day_cap(cfg: Any) -> int:
    """``[autonomy] prep_ahead_per_day`` (0..10, default 4; 0 is none)."""
    return _clamped(getattr(getattr(cfg, "autonomy", None), "prep_ahead_per_day", DEFAULT_PER_DAY), DEFAULT_PER_DAY,
                    PER_DAY_RANGE)


def enabled(cfg: Any) -> bool:
    """The meeting prep may be made ahead: the module switch, ``[autonomy] enabled`` and ``prep``, and the prep offers
    (``[productivity] prep_offers``). A config without a table or a key is the default (on)."""
    if not AUTO_PREP:
        return False
    auto = getattr(cfg, "autonomy", None)
    if auto is not None and not (bool(getattr(auto, "enabled", True)) and bool(getattr(auto, "prep", True))):
        return False
    return bool(getattr(getattr(cfg, "productivity", None), "prep_offers", True))


# --------------------------------------------------------------------------
# The meeting's key, the words
# --------------------------------------------------------------------------

def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:32]


def key_of(alias: str, event: Any) -> str:
    """A meeting's key: a hash of alias | calendar id | event id | start (ask.offers.offer_key's text). Never a title."""
    return _hash(offers.offer_key(alias, event))


def key_of_ref(ref: Any) -> str:
    """The same key from an ``ask.modes.EventRef`` (what an offer holds): equal to key_of for the event it names."""
    start = getattr(ref, "start", None)
    stamp = start.isoformat() if isinstance(start, datetime) else ""
    return _hash(f"{ref.alias}|{ref.calendar_id}|{ref.event_id}|{stamp}")


def ready_text(title: str, start: datetime, hour24: bool = False) -> str:
    """"Your prep for 2 PM is ready." - the 15-minute offer's entry while a brief waits (the time only: ``title`` is
    accepted so a caller can hand over the offer's fields, and is never part of the sentence). 24-hour: "14:00"."""
    del title
    when = clock_text(start, True) if hour24 else spoken_clock(start)
    return f"Your prep for {when} is ready."


def _naive(moment: datetime) -> datetime:
    return moment.replace(tzinfo=None) if moment.tzinfo is not None else moment


def _same_kind(moment: datetime, like: datetime) -> datetime:
    """``moment`` comparable with ``like`` (an aware one against a naive one is taken as the same wall time)."""
    if (moment.tzinfo is None) == (like.tzinfo is None):
        return moment
    return moment.replace(tzinfo=None) if like.tzinfo is None else moment.replace(tzinfo=like.tzinfo)


# --------------------------------------------------------------------------
# Files (atomic, LF, ascii)
# --------------------------------------------------------------------------

def _write(path: Path | None, payload: Mapping[str, Any]) -> None:
    if path is None:
        return
    data = json.dumps(payload, ensure_ascii=True, indent=1, sort_keys=True) + "\n"
    part: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, part = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
        with os.fdopen(fd, "w", encoding="ascii", newline="\n") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(part, path)
        part = None
    except OSError as exc:
        logger.warning("Could not save %s (%s); kept for this run only", path.name, type(exc).__name__)
    finally:
        if part is not None:
            try:
                os.unlink(part)
            except OSError:
                pass


def _read(path: Path | None) -> Any:
    if path is None:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError, ValueError, RecursionError, MemoryError) as exc:
        logger.warning("Could not read %s (%s); starting empty", path.name, type(exc).__name__)
        return None


class PrepLedger:
    """prep_ahead.json: ``{"version": 1, "day": "YYYY-MM-DD", "count": n, "made": {"<key>": "<iso time>"}}``. Keys are
    key_of's hashes. Memory only when ``path`` is None; a missing or unreadable file is empty (a brief may then be made
    again: harmless, it only prepares)."""

    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path is not None else None
        self._day = ""
        self._count = 0
        self._made: dict[str, str] = {}
        self._load()

    def __repr__(self) -> str:
        return f"PrepLedger({len(self._made)} kept, {self._count} today)"

    def made_today(self, today: date) -> int:
        return self._count if self._day == today.isoformat() else 0

    def has(self, key: str) -> bool:
        return key in self._made

    def record(self, key: str, now: datetime) -> None:
        today = now.date().isoformat()
        if self._day != today:
            self._day, self._count = today, 0
        self._count += 1
        self._made[key] = now.isoformat(timespec="seconds")
        self._prune(now)
        self._save()

    def _prune(self, now: datetime) -> None:
        cutoff = _naive(now) - timedelta(days=KEEP_DAYS)
        for key in list(self._made):
            try:
                old = _naive(datetime.fromisoformat(self._made[key])) < cutoff
            except (TypeError, ValueError):
                old = True
            if old:
                self._made.pop(key)
        while len(self._made) > MAX_KEPT:
            self._made.pop(min(self._made, key=lambda item: (self._made[item], item)))

    def _load(self) -> None:
        data = _read(self.path)
        if not isinstance(data, dict):
            return
        day, count, made = data.get("day"), data.get("count"), data.get("made")
        if isinstance(day, str) and isinstance(count, int) and not isinstance(count, bool) and count >= 0:
            self._day, self._count = day, min(count, 1000)
        if isinstance(made, dict):
            self._made = {key: at for key, at in made.items() if isinstance(key, str) and isinstance(at, str)}

    def _save(self) -> None:
        _write(self.path, {"version": 1, "day": self._day, "count": self._count, "made": self._made})


# --------------------------------------------------------------------------
# The finished brief
# --------------------------------------------------------------------------

def _items(values: Any) -> tuple[str, ...]:
    kept: list[str] = []
    for value in values or ():
        text = " ".join(str(value or "").split())
        if text:
            kept.append(text[:ITEM_CAP])
        if len(kept) >= ITEMS_CAP:
            break
    return tuple(kept)


@dataclass(frozen=True)
class ReadyBrief:
    """A finished brief as the Now frame and the offer need it. ``start`` / ``end`` are the meeting's wall times (what
    ``ask.prep.PrepBrief`` has); ``text`` is the whole brief as the JARVIS tab shows it (ask.prep.brief_text). The
    owner's own words on his own PC: repr names counts only."""

    key: str
    alias: str = ""
    title: str = field(default="", repr=False)
    start: datetime | None = field(default=None, repr=False)
    end: datetime | None = field(default=None, repr=False)
    who: tuple[str, ...] = field(default=(), repr=False)
    open: tuple[str, ...] = field(default=(), repr=False)
    threads: tuple[str, ...] = field(default=(), repr=False)
    points: tuple[str, ...] = field(default=(), repr=False)
    note: str = field(default="", repr=False)
    text: str = field(default="", repr=False)
    made_at: datetime | None = field(default=None, repr=False)

    def __repr__(self) -> str:
        return f"ReadyBrief({len(self.who)} guest(s), {len(self.open)} open, {len(self.threads)} thread(s))"

    def ends_at(self) -> datetime | None:
        """When the meeting is over: its end, else an hour after its start; None when neither is known."""
        if self.end is not None:
            return self.end
        return self.start + timedelta(hours=1) if self.start is not None else None

    def over(self, wall_now: datetime) -> bool:
        ends = self.ends_at()
        return ends is not None and _naive(wall_now) >= _naive(ends)

    @classmethod
    def from_brief(cls, key: str, brief: Any, hour24: bool, made_at: datetime) -> ReadyBrief:
        """The brief a run made (ask.prep.PrepBrief)."""
        from .ask.prep import WAITING_WORDS, brief_text

        threads: list[str] = []
        for who, label, summary, waiting in tuple(getattr(brief, "threads", ()) or ()):
            line = f"{who} - {label}" if who else str(label)
            if summary:
                line += f": {str(summary).rstrip('.')}."
                tail = WAITING_WORDS.get(waiting, "")
                if tail:
                    line += f" {tail}"
            threads.append(line)
        return cls(key=key, alias=str(getattr(brief, "alias", "") or ""), title=str(getattr(brief, "title", "") or ""),
                   start=getattr(brief, "start", None), end=getattr(brief, "end", None),
                   who=_items(name for name, _words in tuple(getattr(brief, "who", ()) or ())),
                   open=_items(getattr(brief, "open", ())), threads=_items(threads),
                   points=_items(getattr(brief, "points", ())), note=str(getattr(brief, "note", "") or "")[:ITEM_CAP],
                   text=brief_text(brief, hour24)[:TEXT_CAP], made_at=made_at)

    def to_json(self) -> dict[str, Any]:
        return {"alias": self.alias, "title": self.title, "start": _iso(self.start), "end": _iso(self.end),
                "who": list(self.who), "open": list(self.open), "threads": list(self.threads),
                "points": list(self.points), "note": self.note, "text": self.text, "made_at": _iso(self.made_at)}

    @classmethod
    def from_json(cls, key: str, data: Any) -> ReadyBrief | None:
        if not isinstance(data, dict) or not isinstance(key, str):
            return None

        def text(name: str, cap: int = ITEM_CAP) -> str:
            value = data.get(name)
            return value[:cap] if isinstance(value, str) else ""

        def many(name: str) -> tuple[str, ...]:
            value = data.get(name)
            return _items(item for item in value if isinstance(item, str)) if isinstance(value, list) else ()

        return cls(key=key, alias=text("alias", 40), title=text("title"), start=_moment(data.get("start")),
                   end=_moment(data.get("end")), who=many("who"), open=many("open"), threads=many("threads"),
                   points=many("points"), note=text("note"), text=text("text", TEXT_CAP),
                   made_at=_moment(data.get("made_at")))


def _iso(moment: datetime | None) -> str:
    return moment.isoformat(timespec="seconds") if isinstance(moment, datetime) else ""


def _moment(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


class ReadyStore:
    """prep_ready.json: ``{"version": 1, "briefs": {"<key>": {...}}}`` - the finished briefs until their meeting ends
    (at most MAX_READY; the oldest go). Memory only when ``path`` is None; an unreadable file is empty."""

    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path is not None else None
        self._briefs: dict[str, ReadyBrief] = {}
        data = _read(self.path)
        briefs = data.get("briefs") if isinstance(data, dict) else None
        if isinstance(briefs, dict):
            for key, value in briefs.items():
                one = ReadyBrief.from_json(key, value)
                if one is not None:
                    self._briefs[key] = one

    def __repr__(self) -> str:
        return f"ReadyStore({len(self._briefs)} kept)"

    def get(self, key: str) -> ReadyBrief | None:
        return self._briefs.get(key)

    def all(self) -> list[ReadyBrief]:
        return list(self._briefs.values())

    def put(self, brief: ReadyBrief) -> None:
        self._briefs[brief.key] = brief
        while len(self._briefs) > MAX_READY:
            oldest = min(self._briefs, key=lambda item: (_iso(self._briefs[item].made_at), item))
            self._briefs.pop(oldest)
        self._save()

    def drop(self, key: str) -> bool:
        if self._briefs.pop(key, None) is None:
            return False
        self._save()
        return True

    def prune(self, wall_now: datetime) -> list[str]:
        """The briefs whose meeting is over are forgotten; their keys."""
        gone = [key for key, brief in self._briefs.items() if brief.over(wall_now)]
        for key in gone:
            self._briefs.pop(key)
        if gone:
            self._save()
        return gone

    def _save(self) -> None:
        _write(self.path, {"version": 1, "briefs": {key: brief.to_json() for key, brief in self._briefs.items()}})


# --------------------------------------------------------------------------
# Which meeting
# --------------------------------------------------------------------------

class Due(NamedTuple):
    """The meeting to prepare now (memory only): its ledger key, account and event."""

    key: str
    alias: str
    event: Any


def pick(day: Mapping[str, Sequence[Any]], now: datetime, *, settings: Any, own: Any = (),
         ignored: Callable[[str], int] | int = 0, prepared: Callable[[str], bool] = lambda key: False,
         lead: int = DEFAULT_MINUTES, made_today: int = 0, per_day: int = DEFAULT_PER_DAY) -> Due | None:
    """The next meeting that is due, from ``day`` (account -> its EventBriefs): ``start - lead`` minutes <= ``now`` <
    ``start - 20`` minutes; it passes every gate of ask.offers.prep_offer_due except its lead window (the offers' own
    ``[productivity]`` ``settings``: prep offers on, 1..prep_max_offer_guests other guests, not declined, no skip word,
    the series not ignored 3 times in a row, not all-day, not longer than 4 hours); ``prepared(key)`` is False; and
    fewer than ``per_day`` were started today. The earliest start wins. None when nothing is due."""
    if per_day <= 0 or made_today >= per_day:
        return None
    ahead, found = timedelta(minutes=lead), None
    for alias, briefs in day.items():
        for event in briefs or ():
            span = offers.event_span(event, now)
            if span is None:
                continue
            start = span[0]
            if not start - ahead <= now < start - ENDS_BEFORE_START:
                continue
            key = key_of(alias, event)
            if prepared(key):
                continue
            if offers.prep_offer_due(alias, event, now=now, settings=settings, own=own, offered=(), offered_today=0,
                                     last_group_at=None, ready=True, caps_ok=True, ignored=ignored,
                                     in_lead_window=False):
                continue
            rank = (start, alias, str(event.event_id))
            if found is None or rank < found[0]:
                found = (rank, Due(key, alias, event))
    return found[1] if found is not None else None


@dataclass
class _Run:
    """The background brief that is on its way (memory only)."""

    key: str
    at: datetime
    task_id: int = 0


@dataclass
class _Held:
    """The run's own outcome, kept in memory only, so a click shows the brief as a click-made one is shown."""

    outcome: Any
    task_id: int = 0


# --------------------------------------------------------------------------
# The app's side
# --------------------------------------------------------------------------

def make(app: Any, controller: Any) -> PrepAhead:
    """The app's PrepAhead with its two files in the data folder (ui.AppController makes one with the productivity
    controller)."""
    folder = Path(app.config.data_dir)
    return PrepAhead(app, controller, PrepLedger(folder / LEDGER_FILE), ReadyStore(folder / READY_FILE))


class PrepAhead:
    """See the module docstring. ``app`` is the ui.AppController, ``controller`` its productivity controller."""

    def __init__(self, app: Any, controller: Any, ledger: PrepLedger, store: ReadyStore) -> None:
        self._app = app
        self._controller = controller
        self._ledger = ledger
        self._store = store
        self._held: dict[str, _Held] = {}
        self._run: _Run | None = None
        self._retry: dict[str, datetime] = {}
        self._caps_asked: datetime | None = None
        self._starting = False
        self._inside = False
        controller.ticked.connect(self.tick)
        ask = getattr(app, "ask", None)
        if ask is not None and hasattr(ask, "askCancelled"):
            ask.askCancelled.connect(self._on_cancelled)

    # ---- what ui.py asks ------------------------------------------------------------------------

    @property
    def starting(self) -> bool:
        """True only while a background brief is being handed to Ask (ui._on_ask_started: no YOU entry, no tab)."""
        return self._starting

    @property
    def running(self) -> bool:
        """A background brief is on its way (ui._on_ask_busy: nothing pauses and nothing is said for it)."""
        return self._run is not None

    def take_outcome(self, outcome: Any = None) -> bool:
        """The prep outcome that just arrived: True (once) when it is the background brief's - ui then shows
        nothing and puts no card up. Given the ``outcome``, a finished brief with a planner run is kept (a brief
        without a run - mail off, caps, no thread - is not: it would only list the guests)."""
        run, self._run = self._run, None
        if run is None:
            return False
        if outcome is not None:
            self._finish(run, outcome)
        return True

    def ready(self, event: Any) -> ReadyBrief | None:
        """The stored brief for the meeting an offer holds (an ``ask.modes.EventRef``), or None - also when its
        meeting is over."""
        try:
            key = key_of_ref(event)
        except (AttributeError, TypeError):
            return None
        return self.ready_key(key)

    def ready_key(self, key: str) -> ReadyBrief | None:
        brief = self._store.get(key)
        if brief is None or brief.over(self._wall(self._app._now())):
            return None
        return brief

    def ready_list(self) -> list[ReadyBrief]:
        """Every stored brief whose meeting is still ahead or under way, the soonest first (the Now group's frame)."""
        wall = self._wall(self._app._now())
        found = [brief for brief in self._store.all() if not brief.over(wall)]
        found.sort(key=lambda brief: (_naive(brief.start) if brief.start is not None else datetime.max, brief.key))
        return found

    def outcome_of(self, key: str) -> Any:
        """The run's own outcome (memory only: gone after a restart), or None - then ``ReadyBrief.text`` is shown."""
        held = self._held.get(key)
        return held.outcome if held is not None else None

    def task_id_of(self, key: str) -> int:
        """The Ask task of that run (its "See every step" link), 0 when not known."""
        held = self._held.get(key)
        return held.task_id if held is not None else 0

    def drop(self, key: str) -> bool:
        """The owner opened it or put it away (the frame's Close): it is not kept."""
        self._held.pop(key, None)
        return self._store.drop(key)

    def expire(self, now: datetime | None = None) -> None:
        """Briefs of meetings that are over are forgotten."""
        for key in self._store.prune(self._wall(now or self._app._now())):
            self._held.pop(key, None)
        for key in [key for key in self._held if self._store.get(key) is None]:
            self._held.pop(key)

    # ---- preparing ------------------------------------------------------------------------------

    def _wall(self, now: datetime) -> datetime:
        try:
            return _naive(self._app._offer_wall(now))
        except Exception:  # noqa: BLE001 - unknown zone: the clock's own wall time
            return _naive(now)

    def _on_cancelled(self, _seq: int) -> None:
        self._run = None

    def tick(self) -> None:
        """Every minute (the productivity controller's tick): forget finished meetings, then start the next brief when
        everything allows it. Never raises."""
        if self._inside:
            return
        self._inside = True
        try:
            self._tick()
        except Exception as exc:  # noqa: BLE001 - a background nicety never stops the app
            logger.warning("Prep ahead: the check failed (%s)", type(exc).__name__)
        finally:
            self._inside = False

    def _tick(self) -> None:
        app, controller = self._app, self._controller
        if controller.closed or getattr(app, "_shut_down", False):
            return
        now = app._now()
        self.expire(now)
        cfg = app.config
        if not enabled(cfg):
            return
        run = self._run
        if run is not None:
            ask = getattr(app, "ask", None)
            if ask is not None and not ask.busy and now - _same_kind(run.at, now) > STALE_RUN:
                self._run = None            # nobody reported back (a run that ended some other way)
            return
        cap = per_day_cap(cfg)
        made = self._ledger.made_today(now.date())
        if made >= cap or not self._may_prepare(now):
            return
        day = controller.day_briefs()
        if not day or not self._schedule_fresh(now):
            return
        own = getattr(controller, "_own", None)
        due = pick(day, now, settings=getattr(cfg, "productivity", None), own=own() if callable(own) else (),
                   ignored=getattr(controller, "_ignored", 0), prepared=self._ledger.has, lead=lead_minutes(cfg),
                   made_today=made, per_day=cap)
        if due is None or self._retry.get(due.key, now) > now:
            return
        if not self._caps_allow(now):
            return
        self._start(due, now)

    def _schedule_fresh(self, now: datetime) -> bool:
        read_at = self._controller.day_read_at()
        if read_at is None:
            return False
        try:
            return now - _same_kind(read_at, now) <= DAY_READ_MAX_AGE
        except TypeError:
            return True

    def _may_prepare(self, now: datetime) -> bool:
        """Everything the owner's own click does not need: the window up, a quiet moment, Ask free."""
        app = self._app
        ask = getattr(app, "ask", None)
        if ask is None or ask.busy:
            return False
        if app._prod_activity() not in _ACTIVE:
            return False
        if app._locked_now() or getattr(app, "_connect_alias", None) is not None or app._meeting_recording():
            return False
        call_quiet = getattr(app, "_call_quiet", None)
        if callable(call_quiet) and call_quiet():
            return False
        settings = app.config.productivity
        return not offers.in_quiet_hours(app._offer_wall(now), getattr(settings, "quiet_from", "22:00"),
                                         getattr(settings, "quiet_until", "08:00"))

    def _caps_allow(self, now: datetime) -> bool:
        """Claude Code is ready and the Ask caps leave room (the reserve the offers keep too); an old cached check
        is asked for again, at most once a minute."""
        ready, caps_ok, age = self._app._prod_ask_state()
        if not ready:
            return False
        if not caps_ok:
            asked = self._caps_asked
            if age > CAPS_STALE_S and (asked is None or now - asked >= CAPS_REFRESH_EVERY):
                self._caps_asked = now
                self._app._prod_refresh_caps()
            return False
        return True

    def _start(self, due: Due, now: datetime) -> None:
        from .ask.modes import MODE_PREP, ORIGIN_OFFER, EventRef, ModeRequest

        app, event = self._app, due.event
        ref = EventRef(due.alias, event.calendar_id, event.event_id, event.start)
        title = " ".join(str(getattr(event, "title", "") or "").split()) or "(No title)"
        at = clock_text(_naive(event.start), bool(getattr(app.config.display, "hour24", False)))
        words = f"Prepare brief: {title} at {at} ({due.alias})"
        self._starting = True
        try:
            started = bool(app.ask.submit_mode(ModeRequest(MODE_PREP, ORIGIN_OFFER, event=ref), words))
        finally:
            self._starting = False
        if not started:                    # Ask refused it: tried again later
            self._retry[due.key] = now + RETRY_AFTER
            return
        self._run = _Run(due.key, now, int(getattr(app.ask, "task_id", 0) or 0))
        self._ledger.record(due.key, now)
        logger.info("Prep ahead: a brief started in the background (%d today)", self._ledger.made_today(now.date()))

    def _finish(self, run: _Run, outcome: Any) -> None:
        brief = getattr(outcome, "brief", None)
        if not getattr(outcome, "ok", False) or brief is None or getattr(outcome, "note_kind", ""):
            logger.info("Prep ahead: no brief kept (%s)", "no run" if brief is not None else "none")
            return
        try:
            hour24 = bool(getattr(self._app.config.display, "hour24", False))
            ready = ReadyBrief.from_brief(run.key, brief, hour24, self._app._now())
        except Exception as exc:  # noqa: BLE001 - a brief that cannot be kept is only not kept
            logger.warning("Prep ahead: a brief could not be kept (%s)", type(exc).__name__)
            return
        self._store.put(ready)
        self._held[run.key] = _Held(outcome, run.task_id)
        logger.info("Prep ahead: a brief is ready (%d thread(s), %d open)", len(ready.threads), len(ready.open))
