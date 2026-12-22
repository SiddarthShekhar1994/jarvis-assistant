"""Later and Schedule for the board's NEXT UP rows (the "Next up" plan, part 3a; no Qt, standard library + Jarvis's own modules).

    ref_of(key, title)          a row's stable name: its key, else "ti-" and a hash of its words
    later_choices(now)          the Later choices today: Tonight 7 PM (not after 6 PM), Tomorrow 9 AM, This weekend (Sat 10 AM; on a
                                Saturday or Sunday the next Saturday)
    pick_days(now)              the picker's days: the next 7, each with the first half hour that may still be picked
    valid_pick(at, now)         a picked time: on the hour or half hour, 7 AM to 11 PM, within the next 7 days, still to come
    offer_slots(events, now)    up to 3 free times for a row's Schedule, from the owner's own events (ask/dayplan's free stretches)
    LaterStore                  later_store: what is put off (a row's ref -> until when) and the blocks made (ref -> the card), kept in
                                next_up_later.json in the data folder; atomic writes; a file that is not valid is an empty store
    Plan                        what board.frames.from_todos needs for one build: the store as of now, the choices, the slots

Every time is a naive wall time in the personal calendar's zone (the rest of the app's rule). Nothing here writes to Notion or to
Google: the store is a file on this PC and the slots are arithmetic on events the window already read. Logs: counts only.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

from . import atomic, go_links
from .ask import dayplan
from .board import protocol
from .gcal import EventBrief

logger = logging.getLogger(__name__)

LATER_FILE = "next_up_later.json"
VERSION = 1
TONIGHT, TOMORROW, WEEKEND = protocol.LATER_WORDS        # the words a Later press may name
TONIGHT_AT, TOMORROW_AT, WEEKEND_AT = time(19, 0), time(9, 0), time(10, 0)
TONIGHT_UNTIL_HOUR = 18          # Tonight is not offered from 6 PM on
WORDS = {TONIGHT: "Tonight", TOMORROW: "Tomorrow", WEEKEND: "This weekend"}
PICK_DAYS = protocol.PICK_DAYS
PICK_FIRST = time(7, 0)
PICK_LAST = time(23, 0)
STEP_MIN = protocol.PICK_STEP_MIN
SLOT_FIRST = time(8, 0)          # Schedule's free times are looked for between 8 AM and 11 PM ...
SLOT_LAST = time(23, 0)
SLOT_DAYS = 3                    # ... today, tomorrow and the day after
SLOTS_MAX = protocol.SLOTS_CAP
BLOCK_MIN = 60                   # a block lasts an hour, or half an hour for a form, a survey or a reply
SHORT_MIN = 30
SPREAD_MIN = 180                 # two offered times on one day are at least this far apart
START_MARGIN_MIN = 2             # a time offered is at least this long after now
BACK_HOURS = 24                  # a row back from Later says so for this long, then it is an ordinary row again
KEEP_MAX = 300                   # entries kept; the oldest go first
_SHORT_RE = re.compile(r"\b(?:forms?|surveys?|replies|reply|respond|response)\b", re.IGNORECASE)
_REF_RE = re.compile(r"[A-Za-z0-9_-]{1,%d}" % protocol.TODO_KEY_CAP)
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


# --------------------------------------------------------------------------
# A row's name
# --------------------------------------------------------------------------

def ref_of(key: Any, title: Any) -> str:
    """The stable name of a NEXT UP row: its key (a card's id, a deadline's key, a Notion row's "nt-" and 32 hex) when it has one,
    else "ti-" and 20 hex of its words (go_links.title_key: lead word, case and punctuation aside), so a row built again is the
    same row. The page is sent this and sends it back; the store is keyed by it."""
    if isinstance(key, str) and key and protocol.is_todo_key(key):
        return key
    digest = hashlib.sha256(go_links.title_key(title).encode("utf-8")).hexdigest()
    return "ti-" + digest[:20]


# --------------------------------------------------------------------------
# Words for a time
# --------------------------------------------------------------------------

def clock_words(moment: datetime | time, hour24: bool = False) -> str:
    """"7 PM", "10:30 AM" ("19:00" with ``hour24``)."""
    if hour24:
        return f"{moment.hour:02d}:{moment.minute:02d}"
    hour = moment.hour % 12 or 12
    suffix = "AM" if moment.hour < 12 else "PM"
    return f"{hour} {suffix}" if moment.minute == 0 else f"{hour}:{moment.minute:02d} {suffix}"


def day_words(day: date, today: date) -> str:
    """"Today", "Tomorrow", a weekday within the next 6 days ("Sat"), else the weekday and date ("Sat Dec 19")."""
    ahead = (day - today).days
    if ahead == 0:
        return "Today"
    if ahead == 1:
        return "Tomorrow"
    name = _WEEKDAYS[day.weekday()]
    return name if 0 < ahead < 7 else f"{name} {_MONTHS[day.month - 1]} {day.day}"


def when_words(at: datetime, now: datetime, hour24: bool = False) -> str:
    """"Sat 10 AM", "Tomorrow 9 AM", "Today 7 PM"."""
    return f"{day_words(at.date(), now.date())} {clock_words(at, hour24)}"


def range_words(start: datetime, end: datetime, now: datetime, hour24: bool = False) -> str:
    """"Fri 2-3 PM", "Sat 11 AM-12 PM", "Today 14:00-15:00" (a free time as the popover shows it)."""
    day = day_words(start.date(), now.date())
    if hour24:
        return f"{day} {clock_words(start, True)}-{clock_words(end, True)}"
    first, last = clock_words(start), clock_words(end)
    if start.date() == end.date() and (start.hour < 12) == (end.hour < 12):
        first = first.rsplit(" ", 1)[0]               # the same AM or PM: said once, at the end
    return f"{day} {first}-{last}"


# --------------------------------------------------------------------------
# Later
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Choice:
    """A Later choice: its ``word`` (protocol.LATER_WORDS), the words the popover shows and when the row comes back."""

    word: str
    text: str
    at: datetime


def later_choices(now: datetime, hour24: bool = False) -> list[Choice]:
    """The choices a Later press offers at ``now``: Tonight (7 PM today; not offered from 6 PM on), Tomorrow (9 AM) and This
    weekend (Saturday 10 AM; on a Saturday or a Sunday it is the next Saturday)."""
    today = now.date()
    found: list[Choice] = []
    if now.hour < TONIGHT_UNTIL_HOUR:
        at = datetime.combine(today, TONIGHT_AT)
        found.append(Choice(TONIGHT, f"{WORDS[TONIGHT]} {clock_words(at, hour24)}", at))
    at = datetime.combine(today + timedelta(days=1), TOMORROW_AT)
    found.append(Choice(TOMORROW, f"{WORDS[TOMORROW]} {clock_words(at, hour24)}", at))
    ahead = (5 - today.weekday()) % 7 or 7
    at = datetime.combine(today + timedelta(days=ahead), WEEKEND_AT)
    found.append(Choice(WEEKEND, f"{WORDS[WEEKEND]} {day_words(at.date(), today)} {clock_words(at, hour24)}", at))
    return found


def choice_for(word: Any, now: datetime) -> Choice | None:
    """The choice named ``word`` as it is offered now (None for a word that is not offered: Tonight after 6 PM)."""
    return next((choice for choice in later_choices(now) if choice.word == word), None)


def _next_half_hour(moment: datetime) -> datetime:
    """The first half hour (:00 or :30) strictly after ``moment``."""
    base = moment.replace(second=0, microsecond=0)
    if base.minute % STEP_MIN == 0 and base == moment:
        base += timedelta(minutes=STEP_MIN)
    else:
        base += timedelta(minutes=STEP_MIN - base.minute % STEP_MIN)
    return base


@dataclass(frozen=True)
class PickDay:
    """A day of the picker: its date, its words ("Today", "Tomorrow", "Sat Dec 19") and the first "HH:MM" that may be picked."""

    day: date
    text: str
    first: str


def pick_days(now: datetime) -> list[PickDay]:
    """The next 7 days for the picker, today first; a day with no time left (after 11 PM) is not offered. Every day starts at
    7:00, today at the first half hour after now."""
    days: list[PickDay] = []
    for ahead in range(PICK_DAYS):
        day = now.date() + timedelta(days=ahead)
        first = datetime.combine(day, PICK_FIRST)
        if ahead == 0:
            first = max(first, _next_half_hour(now))
        if first > datetime.combine(day, PICK_LAST):
            continue
        days.append(PickDay(day, day_words(day, now.date()), first.strftime("%H:%M")))
    return days


def valid_pick(at: Any, now: datetime, days: int = PICK_DAYS) -> bool:
    """A picked time the app takes: a naive time on the hour or half hour, 7:00 to 23:00, on one of the next 7 days (today
    included; ``days``: that many instead) and still to come."""
    if not isinstance(at, datetime) or at.tzinfo is not None or at.second or at.microsecond or at.minute % STEP_MIN:
        return False
    if not datetime.combine(at.date(), PICK_FIRST) <= at <= datetime.combine(at.date(), PICK_LAST):
        return False
    if not now.date() <= at.date() < now.date() + timedelta(days=days):
        return False
    return at > now


CARRY_AT = time(9, 0)            # the weekly review's Carry: the Monday coming, 9 AM
CARRY_DAYS = 8                   # (a Monday after 9 AM carries to the next one: 7 days ahead, which a picker time may not be)


def carry_monday(now: datetime) -> datetime:
    """When the weekly review's "Carry to Mon" brings a row back: the first Monday 9 AM after ``now`` (on a Sunday: tomorrow's
    9 AM, as the Later choice "Tomorrow" is; on a Monday before 9 AM: 9 AM today)."""
    at = datetime.combine(now.date() + timedelta(days=(7 - now.weekday()) % 7), CARRY_AT)
    return at if at > now else at + timedelta(days=7)


def carry_words(at: datetime, hour24: bool = False) -> str:
    """"Mon 9 AM" ("Mon 09:00"): what the Carry's toast and a carried row say."""
    return f"{_WEEKDAYS[at.weekday()]} {clock_words(at, hour24)}"


def parse_moment(text: Any) -> datetime | None:
    """"YYYY-MM-DDTHH:MM" as a naive time; None for anything else."""
    if not isinstance(text, str) or len(text) != 16:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M")
    except ValueError:
        return None


# --------------------------------------------------------------------------
# Schedule: free times from the owner's own calendar
# --------------------------------------------------------------------------

def block_minutes(title: Any = "", summary: Any = "") -> int:
    """How long a block for this row is: 30 minutes when its words say form, survey or reply, else 60."""
    return SHORT_MIN if _SHORT_RE.search(f"{title or ''} {summary or ''}") else BLOCK_MIN


def brief_of(event: Any) -> EventBrief:
    """A window event (gcal.CalendarEvent: title, times, declined, free) as the brief dayplan's free-time rules read. The window's
    read has no guest list, so no buffer is kept around a meeting; a declined or "show as free" event leaves its time free."""
    return EventBrief(event_id="", calendar_id=str(getattr(event, "calendar_id", "") or "primary"),
                      title=str(getattr(event, "title", "") or ""), start=getattr(event, "start", None),
                      end=getattr(event, "end", None), all_day_start=getattr(event, "all_day_start", None),
                      all_day_end=getattr(event, "all_day_end", None), transparent=bool(getattr(event, "free", False)),
                      self_response="declined" if getattr(event, "declined", False) else "")


@dataclass(frozen=True)
class SlotOffer:
    """A free time offered to a row's Schedule: when it starts and ends and the words the popover shows."""

    at: datetime
    end: datetime
    text: str


def _ceil_half_hour(moment: datetime) -> datetime:
    base = moment.replace(second=0, microsecond=0)
    if base.minute % STEP_MIN or base != moment:
        base += timedelta(minutes=STEP_MIN - base.minute % STEP_MIN)
    return base


def offer_slots(events: Iterable[Any], now: datetime, *, zone: str = "", minutes: int = BLOCK_MIN, hour24: bool = False,
                own: Iterable[str] = (), limit: int = SLOTS_MAX, start_day: date | None = None,
                days: int = SLOT_DAYS) -> list[SlotOffer]:
    """Up to ``limit`` free times of ``minutes`` for a block, from now to the end of the day after tomorrow, between 8 AM and
    11 PM, on the half hours, never over an event (ask/dayplan.free_slots: the free stretches of the owner's calendar). The
    earliest of each day first, then later ones (3 hours apart on one day); in time order. ``events``: gcal.CalendarEvent or
    EventBrief; ``now``: a naive wall time in ``zone``. [] when nothing is free. ``start_day`` and ``days`` (the weekly review's
    Schedule: next Monday, 5 days) look at ``days`` days from ``start_day`` instead of today's ``SLOT_DAYS``; a day before now
    is never offered, and the words are said from ``now`` ("Mon 4-4:30 PM"). The defaults are the old behaviour."""
    briefs = [event if isinstance(event, EventBrief) else brief_of(event) for event in events or ()]
    by_account = {"": briefs}
    earliest = _ceil_half_hour(now + timedelta(minutes=START_MARGIN_MIN))
    length = timedelta(minutes=max(STEP_MIN, int(minutes)))
    spread = timedelta(minutes=SPREAD_MIN)
    pool: list[tuple[datetime, datetime]] = []
    first_day = start_day if start_day is not None else now.date()
    for ahead in range(max(0, int(days))):
        day = first_day + timedelta(days=ahead)
        start = max(datetime.combine(day, SLOT_FIRST), earliest)
        end = datetime.combine(day, SLOT_LAST)
        if end - start < length:
            continue
        window = dayplan.PlanWindow(day, start, end, zone, "today" if day == now.date() else "tomorrow")
        for stretch in dayplan.free_slots(by_account, window, own=tuple(own)):
            first = _ceil_half_hour(stretch.start)
            while first + length <= stretch.end:
                pool.append((first, first + length))
                first += spread
    pool.sort()
    chosen: list[tuple[datetime, datetime]] = []
    days: set[date] = set()
    for start, end in pool:                      # the earliest time of each day first ...
        if len(chosen) >= limit:
            break
        if start.date() not in days:
            days.add(start.date())
            chosen.append((start, end))
    for start, end in pool:                      # ... then later ones, apart from those taken and not over each other
        if len(chosen) >= limit:
            break
        if (start, end) in chosen or any(abs(start - other) < spread and start.date() == other.date()
                                         for other, _end in chosen):
            continue
        chosen.append((start, end))
    chosen.sort()
    return [SlotOffer(start, end, range_words(start, end, now, hour24)) for start, end in chosen[:limit]]


def span_is_free(events: Iterable[Any], start: datetime, minutes: int, *, zone: str = "", own: Iterable[str] = ()) -> bool:
    """The whole span [start, start + minutes) is free of every event (ask/dayplan's rules: declined, "show as free" and all-day
    events leave their time free)."""
    briefs = [event if isinstance(event, EventBrief) else brief_of(event) for event in events or ()]
    end = start + timedelta(minutes=minutes)
    window = dayplan.PlanWindow(start.date(), start, end, zone, "today")
    found = dayplan.free_slots({"": briefs}, window, own=tuple(own))
    return len(found) == 1 and found[0].start == start and found[0].end == end


# --------------------------------------------------------------------------
# The store
# --------------------------------------------------------------------------

def _moment_of(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is None else None


def _label_of(value: Any) -> str:
    return " ".join(value.split())[:protocol.META_CAP] if isinstance(value, str) else ""


class LaterStore:
    """What the owner put off to later and the blocks Schedule made, on this PC only (next_up_later.json in the data folder).

        later   ref -> {"until", "label", "set"}   the row is hidden until ``until``; for BACK_HOURS after it the row is "back from
                                                   later" (first in its bucket, marked); then the entry is dropped
        blocks  ref -> {"card", "start", "end", "label"}   the calendar block Schedule asked for (its card's id): the row shows
                                                   it until the block ends

    Nothing here goes to Notion or Google. Keyed by a row's ref (ref_of), never by a word of its title. A file that is missing,
    not valid JSON or not of this version is an empty store (never an error); entries whose time is past are dropped when it is
    read and on every ``purge``; a save is atomic (a temporary file, then a replace). Used on the app's thread only."""

    def __init__(self, directory: Path | str, *, now: Callable[[], datetime] | None = None) -> None:
        self.path = Path(directory) / LATER_FILE
        self._later: dict[str, dict[str, str]] = {}
        self._blocks: dict[str, dict[str, str]] = {}
        self._load()
        if now is not None:
            self.purge(now())

    # ---- later ----

    def hide(self, ref: str, until: datetime, label: str, now: datetime) -> bool:
        """Put ``ref`` off until ``until`` (a naive wall time in the future). False when it can't be (a bad ref or a time that is past)."""
        if not _REF_RE.fullmatch(ref or "") or until <= now:
            return False
        self._later.pop(ref, None)
        self._later[ref] = {"until": until.isoformat(timespec="minutes"), "label": _label_of(label),
                            "set": now.isoformat(timespec="minutes")}
        self._trim()
        return self._save()

    def release(self, ref: str) -> bool:
        """Bring ``ref`` back at once (the Undo). True when it was put off."""
        if self._later.pop(ref, None) is None:
            return False
        self._save()
        return True

    def hidden(self, ref: str, now: datetime) -> bool:
        entry = self._later.get(ref)
        until = _moment_of(entry.get("until")) if entry else None
        return until is not None and now < until

    def back(self, ref: str, now: datetime) -> bool:
        """The row's time came: it is back from later (for BACK_HOURS)."""
        entry = self._later.get(ref)
        until = _moment_of(entry.get("until")) if entry else None
        return until is not None and until <= now < until + timedelta(hours=BACK_HOURS)

    def label(self, ref: str) -> str:
        entry = self._later.get(ref)
        return entry.get("label", "") if entry else ""

    def count_hidden(self, now: datetime) -> int:
        return sum(1 for ref in self._later if self.hidden(ref, now))

    # ---- blocks ----

    def block(self, ref: str, card: str, start: datetime, end: datetime, label: str) -> bool:
        """Remember that ``ref`` has a calendar block asked for (``card``: the Approvals card's id)."""
        if not _REF_RE.fullmatch(ref or "") or not _REF_RE.fullmatch(card or "") or end <= start:
            return False
        self._blocks.pop(ref, None)
        self._blocks[ref] = {"card": card, "start": start.isoformat(timespec="minutes"),
                             "end": end.isoformat(timespec="minutes"), "label": _label_of(label)}
        self._trim()
        return self._save()

    def unblock(self, ref: str) -> bool:
        """The block's mark goes (the Undo; a card that failed). True when there was one."""
        if self._blocks.pop(ref, None) is None:
            return False
        self._save()
        return True

    def block_of(self, ref: str, now: datetime) -> dict[str, str] | None:
        """The block asked for ``ref`` while it has not ended: {"card", "start", "end", "label"}; None otherwise."""
        entry = self._blocks.get(ref)
        end = _moment_of(entry.get("end")) if entry else None
        return dict(entry) if entry and end is not None and now < end else None

    def live_blocks(self, now: datetime) -> list[tuple[str, dict[str, str]]]:
        """The blocks asked for that have not ended, by start: [(ref, {"card", "start", "end", "label"})] (the Today strip's solid
        blocks of the owner's own)."""
        found = [(ref, dict(entry)) for ref, entry in self._blocks.items()
                 if (end := _moment_of(entry.get("end"))) is not None and now < end]
        found.sort(key=lambda item: item[1].get("start", ""))
        return found

    def ref_of_card(self, card: str) -> str:
        return next((ref for ref, entry in self._blocks.items() if entry.get("card") == card), "")

    # ---- housekeeping ----

    def purge(self, now: datetime) -> bool:
        """Drop what is past: a put-off entry BACK_HOURS after its time, a block when it ends. True when something went."""
        late = [ref for ref, entry in self._later.items()
                if (until := _moment_of(entry.get("until"))) is None or now >= until + timedelta(hours=BACK_HOURS)]
        done = [ref for ref, entry in self._blocks.items()
                if (end := _moment_of(entry.get("end"))) is None or now >= end]
        for ref in late:
            del self._later[ref]
        for ref in done:
            del self._blocks[ref]
        if late or done:
            self._save()
        return bool(late or done)

    def __len__(self) -> int:
        return len(self._later) + len(self._blocks)

    def _trim(self) -> None:
        for kept in (self._later, self._blocks):
            while len(kept) > KEEP_MAX:
                del kept[next(iter(kept))]

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return
        except (OSError, UnicodeError, ValueError, RecursionError, MemoryError) as exc:
            logger.warning("Could not read %s (%s); it is ignored", LATER_FILE, type(exc).__name__)
            return
        if not isinstance(data, dict) or data.get("version") != VERSION:
            logger.warning("%s is not a file of this version; it is ignored", LATER_FILE)
            return
        for name, kept, names in (("later", self._later, ("until", "label", "set")),
                                  ("blocks", self._blocks, ("card", "start", "end", "label"))):
            entries = data.get(name)
            if not isinstance(entries, dict):
                continue
            for ref, entry in entries.items():
                if not (isinstance(ref, str) and _REF_RE.fullmatch(ref) and isinstance(entry, dict)):
                    continue
                clean = {field: entry[field] for field in names if isinstance(entry.get(field), str)}
                if name == "later" and _moment_of(clean.get("until")) is None:
                    continue
                if name == "blocks" and (_moment_of(clean.get("start")) is None or _moment_of(clean.get("end")) is None
                                         or not _REF_RE.fullmatch(clean.get("card", ""))):
                    continue
                kept[ref] = clean
        self._trim()

    def _save(self) -> bool:
        text = json.dumps({"version": VERSION, "later": self._later, "blocks": self._blocks}, ensure_ascii=True,
                          indent=1) + "\n"
        part: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, part = tempfile.mkstemp(prefix=f"{self.path.name}.", suffix=".tmp", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="ascii", newline="\n") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            atomic.replace(part, self.path)
            part = None
            return True
        except OSError as exc:
            logger.warning("Could not save %s (%s); it is kept for this run only", LATER_FILE,
                           exc.strerror or type(exc).__name__)
            return False
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass


# --------------------------------------------------------------------------
# What one build of the frame needs
# --------------------------------------------------------------------------

STATE_ADDED, STATE_WAITS = "added", "waits"     # a block's card as the app knows it (``card_state``); anything else: no mark


class Plan:
    """What board.frames.from_todos needs from Later and Schedule for one build of the NEXT UP frame (``now``: a naive wall time in
    the calendar's zone). ``events``: the window's own events (None: not read - no free times are offered, Pick a time still is);
    ``card_state(card id)``: STATE_ADDED, STATE_WAITS or "" (nothing: the block never happened). Pure reads: it changes nothing."""

    def __init__(self, store: LaterStore | None, now: datetime, *, hour24: bool = False, events: Sequence[Any] | None = None,
                 zone: str = "", own: Iterable[str] = (), card_state: Callable[[str], str] | None = None) -> None:
        self.store = store
        self.now = now
        self.hour24 = bool(hour24)
        self.events = events
        self.zone = zone
        self.own = tuple(own)
        self.card_state = card_state
        self.hidden_titles: set[str] = set()         # the words (go_links.title_key) of the rows left out: from_todos fills it
        self.titles: dict[str, str] = {}             # ref -> the row's whole title (from_todos fills it: the block's title)
        self.due: dict[str, tuple[date | None, bool]] = {}   # ref -> (the day its due words name, overdue): from_todos fills it
        self._slots: dict[int, list[SlotOffer]] = {}

    def hidden(self, ref: str) -> bool:
        return self.store is not None and self.store.hidden(ref, self.now)

    def back(self, ref: str) -> bool:
        return self.store is not None and self.store.back(ref, self.now)

    def mark(self, ref: str) -> tuple[str, bool] | None:
        """The words of the block already asked for this row ("✓ Sat 10 AM", "✓ 7 PM" for today; waiting: "Sat 10 AM · waits") and whether it still
        waits for the owner's OK; None when there is none (or its card failed, was refused or is gone)."""
        entry = self.store.block_of(ref, self.now) if self.store is not None else None
        if entry is None or self.card_state is None:
            return None
        state = self.card_state(entry["card"])
        label = entry.get("label", "")
        if label.startswith("Today "):
            label = label[len("Today "):]              # today's block is just its time ("✓ 7 PM"); another day keeps its word
        if state == STATE_ADDED:
            return f"✓ {label}", False
        if state == STATE_WAITS:
            return f"{label} · waits", True
        return None

    def choices(self) -> list[Choice]:
        return later_choices(self.now, self.hour24)

    def pick_days(self) -> list[PickDay]:
        return pick_days(self.now)

    def slots(self, title: Any = "", summary: Any = "") -> list[SlotOffer]:
        """The free times offered for a row of these words (cached by block length)."""
        if self.events is None:
            return []
        minutes = block_minutes(title, summary)
        if minutes not in self._slots:
            self._slots[minutes] = offer_slots(self.events, self.now, zone=self.zone, minutes=minutes,
                                               hour24=self.hour24, own=self.own)
        return self._slots[minutes]


__all__ = ["BACK_HOURS", "span_is_free", "Choice", "LATER_FILE", "LaterStore", "PickDay", "Plan", "SlotOffer", "STATE_ADDED", "STATE_WAITS",
           "block_minutes", "brief_of", "choice_for", "carry_monday", "carry_words", "clock_words", "day_words", "later_choices", "offer_slots", "parse_moment",
           "pick_days", "range_words", "ref_of", "valid_pick", "when_words"]
