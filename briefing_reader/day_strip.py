"""The Today strip of the Now group's day frame (the "Next up" plan, part 4; no Qt, standard library + Jarvis's own modules).

``build(...)`` makes the strip's data for board.protocol's calendar body (its "strip" key) from what the window already holds - the
calendar events it read, the NEXT UP rows as they are drawn now, the blocks Schedule asked for - and nothing else: no calendar call,
no Claude run, no file written.

    window(now)         the hours it shows: from now (rounded down to the hour) to 11 PM; after 10 PM, tomorrow 8 AM to 11 PM
                        (labelled TOMORROW)
    layout(...)         the owner's events (solid, one name each, overlapping ones stacked in lanes; all-day ones only as labels)
                        and the blocks he already asked for (solid when added, dashed while they wait on his OK)
    suggest(...)        up to two SUGGESTED blocks (dashed): the top open NEXT UP rows with no mark, not put off to Later, due
                        within 2 days or overdue, each in the earliest free time of its length (an hour; half an hour for a form,
                        a survey or a reply: next_up_time.offer_slots, the very free times Schedule offers), never over an
                        event, a block or another suggestion

A suggestion is only a picture until the owner presses Keep: the press goes through NextUp.schedule exactly like a pick of an offered
slot. Logs: none (the caller counts).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from . import next_up_time, pictures
from .ask import dayplan
from .board import frames, protocol
from .gcal import EventBrief

LAST_MIN = 23 * 60              # the strip ends at 11 PM
TOMORROW_FIRST_MIN = 8 * 60     # ... and tomorrow's starts at 8 AM
LATE_AFTER = time(22, 0)        # after 10 PM the strip shows tomorrow
SUGGEST_MAX = protocol.STRIP_KEEP_CAP
DUE_DAYS = 2                    # a row is suggested when it is due within this many days (or overdue)
LANES = protocol.STRIP_LANES
BLOCK_FALLBACK = "Block"        # the title of a block whose row is not in the list any more
LABEL_TOMORROW = "TOMORROW"


@dataclass(frozen=True)
class Window:
    """The day and the hours the strip shows (minutes after midnight)."""

    day: date
    first: int
    last: int
    tomorrow: bool


@dataclass(frozen=True)
class Candidate:
    """An open NEXT UP row that may be suggested: its ref, its words, its Go link ("" none), the day its due words name (None: no
    day) and whether it is overdue. The caller gives them most pressing first (the list's own order)."""

    ref: str
    title: str
    summary: str = ""
    link: str = ""
    day: date | None = None
    late: bool = False


@dataclass(frozen=True)
class Suggestion:
    """A block the strip suggests: the row (``ref``, ``title``, ``link``), when it would start and how long it lasts."""

    ref: str
    title: str
    link: str
    start: datetime
    minutes: int

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=self.minutes)


@dataclass
class Result:
    """The strip's data (board.protocol's "strip"), and the suggested blocks the app keeps the links and the lengths of."""

    strip: dict[str, Any]
    suggestions: list[Suggestion] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.suggestions)

    @property
    def empty(self) -> bool:
        """Nothing in the hours it shows: no event, no all-day label, no block, no suggestion."""
        strip = self.strip
        return not (strip["events"] or strip["allday"] or strip["blocks"])


def window(now: datetime) -> Window:
    """The hours the strip shows at ``now`` (a naive wall time): from the hour ``now`` is in to 11 PM; after 10 PM tomorrow 8 AM to
    11 PM."""
    if now.time() > LATE_AFTER:
        return Window(now.date() + timedelta(days=1), TOMORROW_FIRST_MIN, LAST_MIN, True)
    return Window(now.date(), now.hour * 60, LAST_MIN, False)


def _minute(moment: datetime, day: date) -> int:
    """``moment``'s minute of ``day`` (before it: 0; after it: a whole day)."""
    if moment.date() < day:
        return 0
    if moment.date() > day:
        return protocol.DAY_MINUTES
    return moment.hour * 60 + moment.minute


@dataclass
class _Item:
    start: int
    end: int
    title: str
    time: str
    state: str = ""
    go: str = ""
    ref: str = ""
    at: str = ""
    kind: str = ""              # "" an event, else the block's state (STRIP_BLOCK_STATES)
    lane: int = 0


def _events(events: Iterable[Any], win: Window, zone: str, now_min: int, hour24: bool, token: Callable[[str], str]
            ) -> tuple[list[_Item], list[str]]:
    """The owner's events on the window's day: (the timed ones inside the hours it shows, the all-day titles). A declined or "show
    as free" event is not drawn (it takes no time: the free times count it free too)."""
    items: list[_Item] = []
    allday: list[str] = []
    for event in events or ():
        brief = next_up_time.brief_of(event)
        title = frames.clean(getattr(event, "title", "") or pictures.NO_TITLE, protocol.TITLE_CAP) or pictures.NO_TITLE
        if brief.all_day:
            if brief.self_response != "declined" and not brief.transparent and brief.all_day_start is not None:
                last = brief.all_day_end or brief.all_day_start
                if brief.all_day_start <= win.day <= last and title not in allday:
                    allday.append(title)
            continue
        if not dayplan.busy_event(brief):
            continue
        span = dayplan.event_span(brief, zone)
        if span is None or span[1] <= span[0]:
            continue
        start, end = _minute(span[0], win.day), _minute(span[1], win.day)
        start, end = max(start, win.first), min(end, win.last)
        if end <= start:
            continue
        link = str(getattr(event, "link", "") or "")
        state = "" if win.tomorrow else "past" if end <= now_min else "now" if start <= now_min < end else ""
        items.append(_Item(start, end, title, frames._range(start, end, hour24), state,  # noqa: SLF001 - the builders' own words
                           token(link) if link else ""))
    return items, allday


def _stack(items: list[_Item]) -> list[_Item]:
    """Lanes for ``items`` (solid ones): each in the first lane whose last item is over before it starts, so no two overlap in a
    lane; an item that would need more than the lanes there are is left out (the frame's rows still list it)."""
    items.sort(key=lambda item: (item.start, -item.end, item.title))
    ends: list[int] = []
    kept: list[_Item] = []
    for item in items:
        lane = next((index for index, end in enumerate(ends) if end <= item.start), len(ends))
        if lane >= LANES:
            continue
        if lane == len(ends):
            ends.append(item.end)
        else:
            ends[lane] = item.end
        item.lane = lane
        kept.append(item)
    return kept


def _naive(value: datetime) -> datetime:
    return value.replace(tzinfo=None)


def _blocks(plan: Any, win: Window, now: datetime, titles: dict[str, str], events: list[_Item], hour24: bool
            ) -> list[_Item]:
    """The blocks the owner already asked for that are on the window's day and still to come: solid when the event was made,
    dashed (waits) while the card waits on his OK. One that is already an event of the window (the calendar was read since) is
    not drawn twice."""
    store = getattr(plan, "store", None)
    state_of = getattr(plan, "card_state", None)
    if store is None or state_of is None:
        return []
    found: list[_Item] = []
    for ref, entry in store.live_blocks(now):
        start, end = next_up_time.parse_moment(entry.get("start")), next_up_time.parse_moment(entry.get("end"))
        if start is None or end is None or start.date() != win.day or end <= start or not protocol.is_todo_key(ref):
            continue
        if start.minute % protocol.PICK_STEP_MIN or not protocol.PICK_FIRST_MIN <= _minute(start, win.day) <= protocol.PICK_LAST_MIN:
            continue                       # (a time the page's checker takes: Schedule only ever makes these)
        state = state_of(entry.get("card", ""))
        if state not in (next_up_time.STATE_ADDED, next_up_time.STATE_WAITS):
            continue
        first, last = max(_minute(start, win.day), win.first), min(_minute(end, win.day), win.last)
        if last <= first:
            continue
        title = frames.clean(titles.get(ref) or BLOCK_FALLBACK, protocol.TITLE_CAP)
        if any(item.start == first and item.title.casefold() == title.casefold() for item in events):
            continue
        found.append(_Item(first, last, title, frames._range(first, last, hour24),  # noqa: SLF001
                           ref=ref, at=start.isoformat(timespec="minutes"),
                           kind="kept" if state == next_up_time.STATE_ADDED else "waits"))
    return found


def _brief(start: datetime, end: datetime) -> EventBrief:
    return EventBrief(event_id="", calendar_id="primary", title="", start=start, end=end)


def qualifies(candidate: Candidate, today: date) -> bool:
    """A row is suggested only while it is overdue or due within DUE_DAYS days (an undated one is not)."""
    if candidate.late:
        return True
    return candidate.day is not None and candidate.day <= today + timedelta(days=DUE_DAYS)


def suggest(candidates: Iterable[Candidate], events: Sequence[Any] | None, win: Window, now: datetime, *, zone: str = "",
            taken: Sequence[tuple[datetime, datetime]] = (), hour24: bool = False) -> list[Suggestion]:
    """Up to SUGGEST_MAX blocks for the first candidates that qualify (see the module doc). ``events``: the window's calendar
    events as Schedule's free times read them (None: the calendar was not read far enough: nothing is suggested, as Schedule offers
    no free time then); ``taken``: blocks already asked for (naive wall times), which count as busy; ``now``: a naive wall time in
    ``zone``. A suggestion starts on a half hour, after now, on the window's day."""
    if events is None:
        return []
    busy: list[Any] = [*events, *(_brief(start, end) for start, end in taken)]
    from_when = now if not win.tomorrow else datetime.combine(win.day, time(0, 0))      # (tomorrow: from its own morning)
    chosen: list[Suggestion] = []
    for candidate in candidates:
        if len(chosen) >= SUGGEST_MAX:
            break
        if not qualifies(candidate, now.date()):
            continue
        minutes = next_up_time.block_minutes(candidate.title, candidate.summary)
        slots = next_up_time.offer_slots(busy, from_when, zone=zone, minutes=minutes, hour24=hour24, limit=1)
        slot = slots[0] if slots else None
        if slot is None or slot.at.date() != win.day or _minute(slot.at, win.day) < win.first or _minute(slot.end, win.day) > win.last:
            continue
        chosen.append(Suggestion(candidate.ref, candidate.title, candidate.link, slot.at, minutes))
        busy.append(_brief(slot.at, slot.end))
    return chosen


def _ticks(win: Window, hour24: bool) -> list[dict[str, Any]]:
    """Hour marks every hour (every two when the strip shows more than nine hours), counted back from the end so 11 PM is marked."""
    step = 60 if (win.last - win.first) <= 9 * 60 else 120
    marks = list(range(win.last, win.first - 1, -step))[::-1]
    return [{"at": minute, "text": next_up_time.clock_words(time(minute // 60 % 24, 0), hour24)} for minute in marks
            ][:protocol.STRIP_TICKS_CAP]


def build(events: Iterable[Any] | None, now: datetime, *, zone: str = "", hour24: bool = False, plan: Any = None,
          candidates: Iterable[Candidate] = (), titles: dict[str, str] | None = None,
          token: Callable[[str], str] = lambda _link: "", plan_events: Sequence[Any] | None = None) -> Result:
    """The Today strip at ``now`` (a naive wall time in ``zone``, the calendar's): ``events`` the window's calendar events
    (gcal.CalendarEvent), ``plan`` the NEXT UP frame's next_up_time.Plan (the blocks already asked for, and the free times'
    events ``plan_events``: None when the calendar was not read far enough), ``candidates`` the open rows (see Candidate),
    ``titles`` ref -> a row's words (for the blocks it asked for), ``token`` link -> the Go token ("" none) of an event's Google
    Calendar page. Pure: nothing is read or written."""
    win = window(now)
    now_min = -1 if win.tomorrow else now.hour * 60 + now.minute
    items, allday = _events(events or (), win, zone, now_min, bool(hour24), token)
    solid = _blocks(plan, win, now, titles or {}, items, bool(hour24)) if plan is not None else []
    stacked = _stack(items + solid)
    taken = [(datetime.combine(win.day, time()) + timedelta(minutes=item.start),
              datetime.combine(win.day, time()) + timedelta(minutes=item.end)) for item in stacked if item.kind]
    wanted = suggest(candidates, plan_events, win, now, zone=zone, taken=taken, hour24=bool(hour24))
    drawn = [item for item in stacked if not item.kind]
    blocks = [item for item in stacked if item.kind]
    strip: dict[str, Any] = {
        "day": win.day.isoformat(), "first": win.first, "last": win.last, "label": LABEL_TOMORROW if win.tomorrow else "",
        "now_min": now_min if win.first <= now_min <= win.last else -1, "ticks": _ticks(win, bool(hour24)),
        "events": [_event_row(item) for item in drawn][:protocol.STRIP_EVENTS_CAP],
        "allday": allday[:protocol.STRIP_ALLDAY_CAP],
        "blocks": [], }
    rows = [_block_row(item) for item in blocks]
    for suggestion in wanted:
        first = _minute(suggestion.start, win.day)
        rows.append({"ref": suggestion.ref, "at": suggestion.start.isoformat(timespec="minutes"), "start": first,
                     "end": first + suggestion.minutes,
                     "title": frames.clean(suggestion.title or pictures.NO_TITLE, protocol.TITLE_CAP),
                     "time": frames._range(first, first + suggestion.minutes, bool(hour24)),  # noqa: SLF001
                     "lane": 0, "state": "suggest"})
    strip["blocks"] = rows[:protocol.STRIP_BLOCKS_CAP]
    kept = {row["ref"] for row in strip["blocks"]}
    return Result(strip, [item for item in wanted if item.ref in kept])


def _event_row(item: _Item) -> dict[str, Any]:
    row = {"start": item.start, "end": item.end, "title": item.title, "time": item.time, "lane": item.lane, "state": item.state}
    if item.go and protocol.GO_TOKEN_RE.fullmatch(item.go):
        row["go"] = item.go
    return row


def _block_row(item: _Item) -> dict[str, Any]:
    return {"ref": item.ref, "at": item.at, "start": item.start, "end": item.end, "title": item.title, "time": item.time,
            "lane": item.lane, "state": item.kind}


__all__ = ["Candidate", "DUE_DAYS", "Result", "SUGGEST_MAX", "Suggestion", "Window", "build", "qualifies", "suggest", "window"]
