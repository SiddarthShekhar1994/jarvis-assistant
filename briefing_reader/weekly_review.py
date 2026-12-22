"""The weekly review's numbers (weekly review part 2, "The numbers"; no Qt, no I/O, standard library + Jarvis's own modules).

``build(...)`` makes a :class:`Review` from inputs the caller has already read - last week's calendar events, next week's, the
week ledger (week_ledger.py), the to-do rows, the deadlines, the cards' decisions and the autonomy log - so it is arithmetic only:
no calendar call, no Notion call, no file read or written, nothing logged (titles are only ever in the rows it returns).

    week_bounds(now, zone)   (Monday, Sunday, partial): on a Sunday or a Monday the week that just ended, any other day this week
                             so far (``partial``)
    build(...)               the Review (see its fields)
    counts(review)           {name: whole number} for week_ledger.record_week: counts only, never a title or a ref
    say_line(review)         the one spoken line

How each number is made (the plan, "What the review shows"):

  Time        booked calendar time of the PRIMARY calendar, split by structure only. Each minute is counted once, under the first
              kind that matches: Meetings (another guest) > Jarvis blocks (a block in the ledger) > Classes (repeating, nobody else
              on it) > Other. All-day, declined, "show as free" and working-location events take no time (dayplan.busy_event).
              Minutes are real elapsed time (an hour lost or gained at a daylight saving change counts as it was lived).
  Done        a tick in the ledger (also one Notion refused) + a card carried out (sent, created, exists; a Todo card's block, a
              Schedule block and a card Jarvis did on its own are not counted twice) + what Jarvis did on its own and the owner
              did not undo + the standing agent runs the caller counted.
  Slipped     open to-dos and deadlines due Monday to Sunday and still open (only before today while the week is partial), career
              first; plus a ledger block that passed while its to-do is still open.
  Next week   the week after the one reviewed: busy events, what is due, the busiest day, free hours, suggested blocks.

A section that could not be read is flagged (``time_read``, ``next_read``, ``todos_read`` and their notes) and its numbers are left
out of ``counts`` and ``say_line``: the screen says so instead of showing a made-up zero.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from . import agenda, career, day_strip, todo_notion, week_view
from .ask import dayplan
from .gcal import EventBrief, zone_offset

KIND_MEETINGS, KIND_BLOCKS, KIND_CLASSES, KIND_OTHER = "meetings", "blocks", "classes", "other"
KINDS = (KIND_MEETINGS, KIND_BLOCKS, KIND_CLASSES, KIND_OTHER)       # first match wins, in this order
ROW_TODO, ROW_DEADLINE, ROW_BLOCK = "todo", "deadline", "block"       # SlippedRow.kind
NOTE_SIGNED_OUT, NOTE_FAILED = "signed_out", "failed"                 # why a calendar section is missing
NOTE_SHARE, NOTE_UNREAD = "share", "unread"                           # why the to-dos could not be read
DONE_STATUSES = frozenset({"sent", "created", "exists"})              # actions.STATUS_SENT / CREATED / EXISTS
DONE_KINDS = frozenset({"reply", "email", "rsvp", "move", "cancel", "share", "slack", "unsubscribe", "calendar"})
DAY_START, DAY_END = "08:00", "22:00"                                 # the free hours' day (config's productivity default)
TICK_LOOKBACK_DAYS = 31                                               # (the ledger keeps 30)
_WIDE = (datetime(2000, 1, 1), datetime(2100, 1, 1))


@dataclass(frozen=True)
class SlippedRow:
    """One thing that slipped. ``ref``: the NEXT UP row key (a Notion row "nt-...", a deadline "dl-..."); ``kind``: ROW_TODO,
    ROW_DEADLINE or ROW_BLOCK (a booked block passed and its to-do is still open); ``due``: the due day (None: no day);
    ``go``: the link Go opens ("" none); ``missed``: when the block that did not happen was to start (wall time; None: no block
    was booked)."""

    ref: str
    title: str
    due: date | None
    kind: str
    career: bool = False
    go: str = ""
    missed: datetime | None = None


@dataclass(frozen=True)
class Review:
    """The review. ``week_start`` is the Monday and ``week_end`` the Sunday (both inclusive dates in the calendar's zone);
    ``partial``: the week is not over (the screen says "so far"). Minutes are whole minutes of booked time."""

    week_start: date
    week_end: date
    partial: bool
    # time booked (last week's calendar)
    time_read: bool = True
    time_note: str = ""                    # "" | NOTE_SIGNED_OUT | NOTE_FAILED when ``time_read`` is False
    meetings_min: int = 0
    blocks_min: int = 0
    classes_min: int = 0
    other_min: int = 0
    # done
    done_ticks: int = 0
    done_cards: int = 0
    done_own: int = 0
    done_runs: int = 0
    done_since: datetime | None = None     # the ledger began inside the week: "counted since ..." (wall time in the zone)
    # slipped
    todos_read: bool = True
    todos_note: str = ""                   # "" | NOTE_SHARE | NOTE_UNREAD when ``todos_read`` is False
    slipped: tuple[SlippedRow, ...] = ()
    # next week
    next_start: date | None = None
    next_read: bool = True
    next_note: str = ""
    next_events: int = 0
    next_due: int = 0
    busiest_day: date | None = None
    busiest_min: int = 0
    free_min: int = 0
    suggested: tuple[day_strip.Suggestion, ...] = ()

    @property
    def total_min(self) -> int:
        return self.meetings_min + self.blocks_min + self.classes_min + self.other_min

    @property
    def done(self) -> int:
        return self.done_ticks + self.done_cards + self.done_own + self.done_runs

    @property
    def slipped_career(self) -> int:
        return sum(1 for row in self.slipped if row.career)


# --------------------------------------------------------------------------
# The week
# --------------------------------------------------------------------------

def week_bounds(now: datetime, zone: str) -> tuple[date, date, bool]:
    """(Monday, Sunday, partial) of the week to review at ``now`` (aware, or a naive wall time in ``zone``). On a Sunday it is the
    week ending today, on a Monday the one before; any other day this week so far (``partial``)."""
    today = dayplan.to_wall(now, zone).date()
    if today.weekday() == 6:
        first, partial = today - timedelta(days=6), False
    elif today.weekday() == 0:
        first, partial = today - timedelta(days=7), False
    else:
        first, partial = today - timedelta(days=today.weekday()), True
    return first, first + timedelta(days=6), partial


def instant(wall: datetime, zone: str) -> datetime:
    """The moment a wall time in ``zone`` is (aware, UTC); a time with a zone already is itself. The offset is the one the zone has
    at that wall time, so a week that holds a daylight saving change keeps its real length. A zone that can't be known: this PC's."""
    if wall.utcoffset() is not None:
        return wall
    first = zone_offset(zone, wall.replace(tzinfo=timezone.utc))
    if first is None:
        return wall.astimezone(timezone.utc)
    moment = (wall - first).replace(tzinfo=timezone.utc)
    second = zone_offset(zone, moment)
    if second is not None and second != first:
        moment = (wall - second).replace(tzinfo=timezone.utc)
    return moment


def _midnight(day: date, zone: str) -> datetime:
    return instant(datetime.combine(day, time()), zone)


def _stamp(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value) if isinstance(value, str) else None
    except (ValueError, OverflowError):
        return None
    if moment is None:
        return None
    return moment if moment.utcoffset() is not None else moment.astimezone()


# --------------------------------------------------------------------------
# Time
# --------------------------------------------------------------------------

_Span = tuple[datetime, datetime, int]       # (start, end, index into KINDS)


def _event_spans(briefs: Iterable[EventBrief], zone: str, own: Collection[str]) -> list[_Span]:
    spans: list[_Span] = []
    for brief in briefs or ():
        if not dayplan.busy_event(brief) or brief.end is None:
            continue
        start, end = instant(brief.start, zone), instant(brief.end, zone)
        if end <= start:
            continue
        if dayplan.other_guest(brief, own):
            kind = KINDS.index(KIND_MEETINGS)
        elif brief.recurring:
            kind = KINDS.index(KIND_CLASSES)
        else:
            kind = KINDS.index(KIND_OTHER)
        spans.append((start, end, kind))
    return spans


def _split(spans: Sequence[_Span], low: datetime, high: datetime) -> dict[int, float]:
    """Seconds of ``low`` to ``high`` each kind keeps when a stretch is counted once, under the lowest kind that covers it."""
    clipped = [(max(start, low), min(end, high), kind) for start, end, kind in spans if min(end, high) > max(start, low)]
    points = sorted({moment for start, end, _kind in clipped for moment in (start, end)})
    seconds: dict[int, float] = {}
    for a, b in zip(points, points[1:]):
        best = min((kind for start, end, kind in clipped if start <= a and b <= end), default=None)
        if best is not None:
            seconds[best] = seconds.get(best, 0.0) + (b - a).total_seconds()
    return seconds


def _minutes(seconds: float) -> int:
    return int(seconds / 60 + 0.5)


# --------------------------------------------------------------------------
# Open to-dos
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class _Open:
    ref: str
    title: str
    due: date | None
    kind: str
    career: bool
    go: str


def _due_day(due: datetime | date, zone: str) -> date:
    if isinstance(due, datetime):
        return dayplan.to_wall(due, zone).date()
    return due


def _open_rows(notion: todo_notion.NotionView | None, deadlines: Iterable[agenda.Deadline], ticked: Collection[str],
               now: datetime, zone: str, links: Mapping[str, str]) -> list[_Open]:
    """The to-dos and deadlines not done: a Notion row that is not Done, shows no mail that finished it and was not ticked here;
    a deadline not ticked (the database's rows replace the page's and the calendar's deadlines, as the NEXT UP frame has it)."""
    found: list[_Open] = []
    seen: set[str] = set()
    if notion is not None:
        for row in notion.rows:
            if row.done or row.looks_done or row.key in ticked or row.key in seen:
                continue
            seen.add(row.key)
            is_career = str(row.kind or "").strip().casefold() == career.CAREER_TYPE
            found.append(_Open(row.key, row.title, row.due, ROW_TODO, is_career, links.get(row.key, "")))
    if notion is None or not notion.replaces:
        for deadline in deadlines or ():
            key = agenda.deadline_key(deadline.title, deadline.due, now)
            if key in ticked or key in seen:
                continue
            seen.add(key)
            found.append(_Open(key, deadline.title, _due_day(deadline.due, zone), ROW_DEADLINE, False,
                               links.get(key, "") or str(deadline.link or "")))
    return found


def _slip_order(row: SlippedRow) -> tuple[Any, ...]:
    return (0 if row.career else 1, row.due or date.max, career.weight(row.title) if row.career else 0,
            row.title.casefold(), row.ref)


# --------------------------------------------------------------------------
# The review
# --------------------------------------------------------------------------

def build(*, now: datetime, zone: str, last_week: Sequence[EventBrief] | None, next_week: Sequence[EventBrief] | None,
          ledger: Any = None, notion: todo_notion.NotionView | None = None, deadlines: Iterable[agenda.Deadline] = (),
          cards: Mapping[str, Mapping[str, str]] | None = None, autonomy: Iterable[Any] = (), standing_runs: int = 0,
          done_keys: Collection[str] = (), links: Mapping[str, str] | None = None, own: Collection[str] = (),
          calendar_note: str = "", day_start: str = DAY_START, day_end: str = DAY_END, week_of: date | None = None) -> Review:
    """The review at ``now`` (aware, or a naive wall time in ``zone``, the personal calendar's).

    ``last_week`` / ``next_week``: the calendar's event briefs (gcal.EventBrief) of the week reviewed and of the week after it;
    None: not read (``calendar_note``: NOTE_SIGNED_OUT or NOTE_FAILED says why). ``ledger``: a week_ledger.WeekLedger (None: none).
    ``notion``: the to-do database's view (todo_notion.NotionView; None: not read yet or off; its ``note`` "share": not shared).
    ``deadlines``: the page's and the calendar's deadlines as they were found - NOT cut to the coming days (agenda.merge_deadlines
    drops what is past, which is what slipped). ``cards``: the stored decisions {card id: {status, at, kind}} (actions.ActionStore's
    entries). ``autonomy``: autonomy_log.Done entries. ``standing_runs``: standing agent runs in the week. ``done_keys``: deadline
    keys ticked (todo_done). ``links``: row ref -> the link Go opens. ``own``: the owner's own addresses. ``week_of``: a date in
    a week that is already over ("review last week" asked in the middle of this one): that week, whole, instead of week_bounds'."""
    links = links or {}
    first, last, partial = week_bounds(now, zone)
    if week_of is not None:
        first = week_of - timedelta(days=week_of.weekday())
        if first + timedelta(days=7) <= dayplan.to_wall(now, zone).date():
            last, partial = first + timedelta(days=6), False
        else:
            first, last, partial = week_bounds(now, zone)       # (not over: the week so far, as asked without it)
    now_at = instant(now, zone)
    now_wall = dayplan.to_wall(now, zone)
    today = now_wall.date()
    low, week_end = _midnight(first, zone), _midnight(last + timedelta(days=1), zone)
    high = min(week_end, now_at) if partial else week_end
    low_wall, end_wall = datetime.combine(first, time()), datetime.combine(last + timedelta(days=1), time())

    # ---- the ledger's blocks (a block is an event Jarvis made: it is counted as a block, not as "other")
    blocks = list(ledger.blocks_between(low_wall, end_wall)) if ledger is not None else []
    every_block = {block.card for block in ledger.blocks_between(*_WIDE, counted=False)} if ledger is not None else set()

    # ---- time
    time_read = last_week is not None
    minutes = {kind: 0 for kind in KINDS}
    if time_read:
        spans = _event_spans(last_week or (), zone, own)
        spans += [(instant(block.start, zone), instant(block.end, zone), KINDS.index(KIND_BLOCKS)) for block in blocks]
        for kind, seconds in _split(spans, low, high).items():
            minutes[KINDS[kind]] = _minutes(seconds)

    # ---- done
    ticks = ledger.ticks_between(low, high) if ledger is not None else []
    own_done = [entry for entry in autonomy or ()
                if low <= instant(entry.at, zone) < high and not entry.undone and not entry.failed
                and entry.key not in every_block]
    elsewhere = {entry.key for entry in autonomy or ()} | every_block        # (counted as its own, or a block: not twice)
    carried = 0
    for card_id, entry in (cards or {}).items():
        when = _stamp(entry.get("at"))
        if (card_id not in elsewhere and entry.get("status") in DONE_STATUSES and entry.get("kind") in DONE_KINDS
                and when is not None and low <= when < high):
            carried += 1
    since = None
    if ledger is not None:
        began = dayplan.to_wall(ledger.first_seen(), zone)
        if began > low_wall:
            since = began

    # ---- slipped
    todos_read = notion is not None and notion.note != todo_notion.NOTE_SHARE
    todos_note = "" if todos_read else (NOTE_SHARE if notion is not None else NOTE_UNREAD)
    ticked = {tick.ref for tick in ledger.ticks_between(now_at - timedelta(days=TICK_LOOKBACK_DAYS),
                                                        now_at + timedelta(days=1))} if ledger is not None else set()
    ticked |= set(done_keys or ())
    opened = _open_rows(notion, deadlines, ticked, now, zone, links)
    final = today if partial else last + timedelta(days=1)                   # due before this day (and from the Monday)
    rows: dict[str, SlippedRow] = {}
    for item in opened:
        if item.due is not None and first <= item.due < final:
            rows[item.ref] = SlippedRow(item.ref, item.title, item.due, item.kind, item.career, item.go)
    by_ref = {item.ref: item for item in opened}
    for block in blocks:
        item = by_ref.get(block.ref)
        if item is None or block.end > now_wall:
            continue
        old = rows.get(item.ref)
        if old is not None and old.missed is not None and old.missed >= block.start:
            continue                                    # (the latest block that did not happen is the one said)
        rows[item.ref] = SlippedRow(item.ref, item.title, item.due, old.kind if old else ROW_BLOCK, item.career, item.go,
                                    block.start)
    slipped = tuple(sorted(rows.values(), key=_slip_order))

    # ---- next week
    next_first = last + timedelta(days=1)
    next_read = next_week is not None
    next_note = "" if next_read else (calendar_note or NOTE_FAILED)
    next_end = next_first + timedelta(days=7)
    coming = [item for item in opened if item.due is not None and next_first <= item.due < next_end]
    coming.sort(key=lambda item: (0 if item.career else 1, item.due, career.weight(item.title) if item.career else 0,
                                  item.title.casefold(), item.ref))
    event_count = busiest_min = free_min = 0
    busiest_day: date | None = None
    suggested: tuple[day_strip.Suggestion, ...] = ()
    if next_read:
        briefs = list(next_week or ())
        spans = _event_spans(briefs, zone, own)
        event_count = len(spans)
        start_clock, end_clock = dayplan._clock_time(day_start), dayplan._clock_time(day_end)   # noqa: SLF001 - the plan's own reading
        for index in range(7):
            day = next_first + timedelta(days=index)
            booked = _minutes(sum(_split(spans, _midnight(day, zone), _midnight(day + timedelta(days=1), zone)).values()))
            if booked > busiest_min:
                busiest_day, busiest_min = day, booked
            window = dayplan.PlanWindow(day, datetime.combine(day, start_clock), datetime.combine(day, end_clock), zone, "day")
            free_min += dayplan.free_minutes(dayplan.free_slots({"": briefs}, window, own=own))
        planned = ledger.blocks_between(datetime.combine(next_first, time()), datetime.combine(next_end, time())) \
            if ledger is not None else []
        asked = {block.ref for block in planned}
        due_rows = [week_view.Due(item.ref, item.title, link=item.go, day=item.due, marked=item.ref in asked)
                    for item in coming]
        suggested = tuple(week_view.suggest(due_rows, briefs, max(now_wall, datetime.combine(next_first, time())), zone=zone,
                                            taken=[(block.start, block.end) for block in planned]))

    return Review(
        first, last, partial, time_read=time_read, time_note="" if time_read else (calendar_note or NOTE_FAILED),
        meetings_min=minutes[KIND_MEETINGS], blocks_min=minutes[KIND_BLOCKS], classes_min=minutes[KIND_CLASSES],
        other_min=minutes[KIND_OTHER], done_ticks=len(ticks), done_cards=carried, done_own=len(own_done),
        done_runs=max(0, int(standing_runs or 0)), done_since=since, todos_read=todos_read, todos_note=todos_note,
        slipped=slipped, next_start=next_first, next_read=next_read, next_note=next_note, next_events=event_count,
        next_due=len(coming), busiest_day=busiest_day, busiest_min=busiest_min, free_min=free_min, suggested=suggested)


# --------------------------------------------------------------------------
# What leaves the module
# --------------------------------------------------------------------------

def counts(review: Review) -> dict[str, int]:
    """The review's numbers for week_ledger.record_week: names and whole numbers only (no title, no ref). A section that could
    not be read is left out, not recorded as zero."""
    found: dict[str, int] = {"done": review.done, "done_ticks": review.done_ticks, "done_cards": review.done_cards,
                             "done_own": review.done_own, "done_runs": review.done_runs}
    if review.time_read:
        found.update(booked_min=review.total_min, meetings_min=review.meetings_min, blocks_min=review.blocks_min,
                     classes_min=review.classes_min, other_min=review.other_min)
    if review.todos_read:
        found.update(slipped=len(review.slipped), slipped_career=review.slipped_career, next_due=review.next_due)
    if review.next_read:
        found.update(next_events=review.next_events, next_free_min=review.free_min, next_suggested=len(review.suggested))
    return found


def _many(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def say_line(review: Review) -> str:
    """The spoken line: "Week in review: 29 hours booked, 12 things done, 3 slipped, 2 of them career. It's on your board."
    (nothing slipped: "..., 12 things done, and nothing slipped."; "Week so far" while the week is not over). A section that could
    not be read is not mentioned."""
    parts: list[str] = []
    if review.time_read:
        total = review.total_min
        if total <= 0:
            parts.append("no time booked")
        elif total < 60:
            parts.append(f"{_many(total, 'minute', 'minutes')} booked")
        else:
            parts.append(f"{_many(int(total / 60 + 0.5), 'hour', 'hours')} booked")
    parts.append(f"{_many(review.done, 'thing', 'things')} done" if review.done else "nothing done")
    if review.todos_read:
        if review.slipped:
            parts.append(f"{len(review.slipped)} slipped")
            if review.slipped_career:
                parts.append(f"{review.slipped_career} of them career")
        else:
            parts.append("and nothing slipped")
    head = "Week so far" if review.partial else "Week in review"
    return f"{head}: {', '.join(parts)}. It's on your board."


__all__ = ["KINDS", "Review", "SlippedRow", "build", "counts", "instant", "say_line", "week_bounds"]
