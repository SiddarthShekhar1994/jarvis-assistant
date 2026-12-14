"""The CALENDAR screen's data (the "Next up" plan, part 5; no Qt, standard library + Jarvis's own modules).

``build(...)`` makes the body of the "week" frame (board.protocol's ``_week_body``) from what the app already holds - the events
one read of Google Calendar brought, the NEXT UP rows as they are drawn now, the blocks Schedule asked for - and nothing else: no
calendar call, no Claude run, no file written.

    days(now)            today and the next 6 days (the screen starts today: no days before it)
    lanes(...)           one day's events (and its blocks already asked for): overlapping ones share lanes (the width they get is
                         their group's, so no two collide), one name each; one that needs more lanes than there are is counted
                         ("+N" in the day's head), never drawn over another
    chips(...)           what is due in the week - the open NEXT UP rows - as chips at the top of their day (an overdue row on today)
    suggest(...)         up to SUGGEST_MAX dashed blocks: the open rows due within the week with no mark (the caller leaves out
                         what Later hides), each in the earliest free time of its length before its due day (an hour, half an
                         hour for a form, a survey or a reply; 8 AM to 11 PM; never over an event, a block or another
                         suggestion); a row due today or overdue gets a time today; at most one per row

A suggestion is only a picture until the owner presses Keep (or Keep all suggested): the press goes through NextUp.schedule exactly
like the Today strip's Keep. Logs: none (the caller counts).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from . import day_strip, next_up_time, pictures
from .ask import dayplan
from .board import frames, protocol
from .gcal import EventBrief

FRAME_ID = "week"
TITLE = "Week of {day}"
FIRST_MIN = protocol.WEEK_FIRST_MIN          # the rows: 7 AM ...
LAST_MIN = protocol.WEEK_LAST_MIN            # ... to 11 PM
SUGGEST_FIRST = time(8, 0)                   # a suggestion starts at 8 AM at the earliest and ends by 11 PM
SUGGEST_LAST = time(23, 0)
SUGGEST_MAX = protocol.WEEK_KEEP_CAP
DAYS = protocol.WEEK_DAYS
LANES = protocol.WEEK_LANES
NOTE_READING = "Reading your calendar"
_WEEKDAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


@dataclass(frozen=True)
class Due:
    """An open NEXT UP row as the week sees it: its ref, words, summary, Go ``link`` (the app's, "" none) and ``go`` token ("" none),
    the day its due words name (None: no day), whether it is overdue and whether a block was already asked for it (its ✓ mark).
    The caller gives them most pressing first (the list's own order)."""

    ref: str
    title: str
    summary: str = ""
    link: str = ""
    go: str = ""
    day: date | None = None
    late: bool = False
    marked: bool = False


@dataclass
class Result:
    """The week's body (board.protocol's ``_week_body``), the suggested blocks the app keeps the links and lengths of, and the
    frame's own words."""

    body: dict[str, Any]
    suggestions: list[day_strip.Suggestion] = field(default_factory=list)
    title: str = ""
    meta: str = ""

    @property
    def count(self) -> int:
        return len(self.suggestions)

    def frame(self) -> dict[str, Any]:
        """The frame message for BoardView.apply."""
        return frames._frame(FRAME_ID, "week", self.title, meta=self.meta, body=self.body)  # noqa: SLF001 - the builders' own shape

    def tokens(self) -> set[str]:
        """The Go tokens this week shows (an event's, a chip's): what a go_item press may name."""
        found: set[str] = set()
        for day in self.body["days"]:
            found.update(item["go"] for item in (*day["events"], *day["chips"]) if "go" in item)
        return found


def days(now: datetime, start: date | None = None) -> list[date]:
    """The 7 days the screen shows: ``now``'s date and the 6 after it; ``start`` (the weekly review's "Open next week": a Monday
    to come) the 7 days from that day instead (a day before today is never the first: the screen is a week from today at the
    earliest)."""
    first = start if start is not None and start > now.date() else now.date()
    return [first + timedelta(days=index) for index in range(DAYS)]


@dataclass
class _Cell:
    start: int
    end: int
    title: str
    time: str
    state: str = ""
    go: str = ""
    ref: str = ""
    at: str = ""
    kind: str = ""              # "" an event, else the block's state (kept / waits)
    lane: int = 0
    lanes: int = 1


def _minute(moment: datetime, day: date) -> int:
    if moment.date() < day:
        return 0
    if moment.date() > day:
        return protocol.DAY_MINUTES
    return moment.hour * 60 + moment.minute


def _day_events(events: Iterable[Any], day: date, zone: str, now_min: int, hour24: bool, token: Callable[[str], str],
                title_cap: int) -> tuple[list[_Cell], list[str]]:
    """One day's events: (the timed ones inside the rows' hours, the all-day titles). A declined or "show as free" event is not
    drawn (it takes no time). The time words are the event's own times, not the part inside the rows."""
    cells: list[_Cell] = []
    allday: list[str] = []
    for event in events or ():
        brief = next_up_time.brief_of(event)
        title = frames.clean(getattr(event, "title", "") or pictures.NO_TITLE, title_cap) or pictures.NO_TITLE
        if brief.all_day:
            if brief.self_response != "declined" and not brief.transparent and brief.all_day_start is not None:
                last = brief.all_day_end or brief.all_day_start
                if brief.all_day_start <= day <= last and title not in allday:
                    allday.append(title)
            continue
        if not dayplan.busy_event(brief):
            continue
        span = dayplan.event_span(brief, zone)
        if span is None or span[1] <= span[0]:
            continue
        whole_start, whole_end = _minute(span[0], day), _minute(span[1], day)
        start, end = max(whole_start, FIRST_MIN), min(whole_end, LAST_MIN)
        if end <= start:
            continue
        link = str(getattr(event, "link", "") or "")
        state = "past" if end <= now_min else "now" if start <= now_min < end else ""
        cells.append(_Cell(start, end, title, frames._range(whole_start, whole_end, hour24),  # noqa: SLF001 - the builders' own words
                           state, token(link) if link else ""))
    return cells, allday


def lanes(cells: list[_Cell]) -> tuple[list[_Cell], int]:
    """Lanes for one day's cells: the overlapping ones are laid side by side - each in the first lane whose last cell is over before it
    starts - and every cell of an overlapping group shares the group's lane count, so they are all the same width and no two touch.
    A cell that would need a lane past LANES is left out: (the cells kept, how many were left out)."""
    cells.sort(key=lambda cell: (cell.start, -cell.end, cell.title))
    kept: list[_Cell] = []
    group: list[_Cell] = []
    ends: list[int] = []
    group_end = -1
    left_out = 0

    def close() -> None:
        width = max((cell.lane for cell in group), default=0) + 1
        for cell in group:
            cell.lanes = width
        kept.extend(group)

    for cell in cells:
        if group and cell.start >= group_end:
            close()
            group, ends, group_end = [], [], -1
        lane = next((index for index, end in enumerate(ends) if end <= cell.start), len(ends))
        if lane >= LANES:
            left_out += 1
            continue
        if lane == len(ends):
            ends.append(cell.end)
        else:
            ends[lane] = cell.end
        cell.lane = lane
        group.append(cell)
        group_end = max(group_end, cell.end)
    close()
    return kept, left_out


def _blocks_of(plan: Any, day: date, now: datetime, titles: dict[str, str], cells: list[_Cell], hour24: bool,
               title_cap: int) -> list[_Cell]:
    """The blocks the owner already asked for that are on ``day`` and still to come: solid once the event was made, dashed while the
    card waits on his OK (the Today strip's own reading: day_strip._blocks). One that is already an event of the day (the calendar was
    read since) is not drawn twice."""
    window = day_strip.Window(day, FIRST_MIN, LAST_MIN, False)
    shown = [day_strip._Item(cell.start, cell.end, cell.title, cell.time) for cell in cells]  # noqa: SLF001
    found = day_strip._blocks(plan, window, now, titles, shown, hour24)  # noqa: SLF001
    return [_Cell(item.start, item.end, frames.clean(item.title, title_cap), item.time, ref=item.ref, at=item.at, kind=item.kind)
            for item in found]


def _ceil_half(moment: datetime) -> datetime:
    base = moment.replace(second=0, microsecond=0)
    if base.minute % next_up_time.STEP_MIN or base != moment:
        base += timedelta(minutes=next_up_time.STEP_MIN - base.minute % next_up_time.STEP_MIN)
    return base


def _first_free(busy: Sequence[Any], day: date, from_when: datetime, zone: str, minutes: int) -> datetime | None:
    """The earliest half-hour start on ``day`` (8 AM to 11 PM, not before ``from_when``) with ``minutes`` free of every busy time."""
    length = timedelta(minutes=minutes)
    start = max(datetime.combine(day, SUGGEST_FIRST), from_when)
    end = datetime.combine(day, SUGGEST_LAST)
    if end - start < length:
        return None
    window = dayplan.PlanWindow(day, start, end, zone, "today")
    for stretch in dayplan.free_slots({"": list(busy)}, window):
        first = _ceil_half(stretch.start)
        if first + length <= stretch.end:
            return first
    return None


def suggest(rows: Iterable[Due], events: Sequence[Any] | None, now: datetime, *, zone: str = "",
            taken: Sequence[tuple[datetime, datetime]] = ()) -> list[day_strip.Suggestion]:
    """Up to SUGGEST_MAX blocks for the first rows that qualify (see the module doc), in the order of the rows. ``events``: the week's
    calendar events as the free times read them (None: the calendar was not read: nothing is suggested); ``taken``: blocks already
    asked for (naive wall times), which count as busy; ``now``: a naive wall time in ``zone``."""
    if events is None:
        return []
    last = now.date() + timedelta(days=DAYS - 1)
    busy: list[Any] = [event if isinstance(event, EventBrief) else next_up_time.brief_of(event) for event in events]
    busy.extend(day_strip._brief(start, end) for start, end in taken)  # noqa: SLF001
    earliest = _ceil_half(now + timedelta(minutes=next_up_time.START_MARGIN_MIN))
    chosen: list[day_strip.Suggestion] = []
    for row in rows:
        if len(chosen) >= SUGGEST_MAX:
            break
        if row.marked or not row.ref:
            continue
        due = now.date() if row.late else row.day
        if due is None or due > last:
            continue
        search = [now.date()] if due <= now.date() else [now.date() + timedelta(days=index)
                                                         for index in range((due - now.date()).days)]
        minutes = next_up_time.block_minutes(row.title, row.summary)
        for day in search:
            slot = _first_free(busy, day, earliest if day == now.date() else datetime.combine(day, time(0, 0)), zone, minutes)
            if slot is None:
                continue
            chosen.append(day_strip.Suggestion(row.ref, row.title, row.link, slot, minutes))
            busy.append(day_strip._brief(slot, slot + timedelta(minutes=minutes)))  # noqa: SLF001
            break
    return chosen


def _ticks(hour24: bool) -> list[dict[str, Any]]:
    return [{"at": minute, "text": next_up_time.clock_words(time(minute // 60, 0), hour24)}
            for minute in range(FIRST_MIN, LAST_MIN + 1, 60)]


def _fits(body: dict[str, Any]) -> bool:
    return len(json.dumps({"type": "frame", "body": body}, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
               ) <= protocol.MESSAGE_CAP - 2048


# What a body is cut to while it would be over the message cap: (events a day, title letters): the first is the whole thing.
_FITS = ((protocol.WEEK_EVENTS_CAP, protocol.TITLE_CAP), (10, 40), (7, 30), (5, 24), (3, 16))


def build(events: Iterable[Any] | None, now: datetime, *, zone: str = "", hour24: bool = False, plan: Any = None,
          rows: Iterable[Due] = (), titles: dict[str, str] | None = None, token: Callable[[str], str] = lambda _link: "",
          note: str = "", start: date | None = None) -> Result:
    """The week from ``now`` (a naive wall time in ``zone``, the calendar's): ``events`` the calendar's events (gcal.CalendarEvent;
    None: not read, so no event and no suggestion), ``plan`` the NEXT UP frame's next_up_time.Plan (the blocks already asked for),
    ``rows`` the open NEXT UP rows (see Due), ``titles`` ref -> a row's words (for the blocks it asked for), ``token`` link -> the Go
    token ("" none) of an event's Google Calendar page, ``note`` what the screen says when the week could not be shown whole
    ("" none). ``start``: a day to come the week starts on instead of today (the weekly review's "Open next week"; no day is
    "today" then). Pure: nothing is read or written."""
    listed = list(events) if events is not None else None
    wanted = list(rows)
    for per_day, cap in _FITS:
        made = _build(listed, now, zone, hour24, plan, wanted, titles or {}, token, note, per_day, cap, start)
        if _fits(made.body):
            break
    return made


def _build(events: list[Any] | None, now: datetime, zone: str, hour24: bool, plan: Any, rows: list[Due], titles: dict[str, str],
          token: Callable[[str], str], note: str, per_day: int, cap: int, start: date | None = None) -> Result:
    week = days(now, start)
    today = now.date()
    ahead = week[0] > today                      # the week starts on a day to come: no today, no now-line, suggestions from its first day
    if ahead:
        now = datetime.combine(week[0], time(0, 0))
    now_min = -1 if ahead else now.hour * 60 + now.minute
    per: dict[date, tuple[list[_Cell], list[str], int]] = {}
    solid: dict[date, list[_Cell]] = {}
    for day in week:
        cells, allday = _day_events(events or (), day, zone, now_min if day == today else -1, hour24, token, cap)
        blocks = _blocks_of(plan, day, now, titles, cells, hour24, cap) if plan is not None else []
        solid[day] = blocks
        kept, left_out = lanes(cells + blocks)
        per[day] = (kept, allday, left_out)
    taken = [(datetime.combine(day, time()) + timedelta(minutes=cell.start),
              datetime.combine(day, time()) + timedelta(minutes=cell.end)) for day in week for cell in solid[day]]
    asked = {cell.ref for day in solid for cell in solid[day]}                  # (a row that has its block already is not suggested again)
    wanted = suggest([row for row in rows if row.ref not in asked], events, now, zone=zone, taken=taken)
    chips: dict[date, list[dict[str, Any]]] = {day: [] for day in week}
    for row in rows:
        due = now.date() if row.late else row.day
        if due is None or due not in chips:
            continue
        chip = {"title": frames.clean(row.title or pictures.NO_TITLE, cap) or pictures.NO_TITLE}
        if row.go and protocol.GO_TOKEN_RE.fullmatch(row.go):
            chip["go"] = row.go
        chips[due].append(chip)
    out: list[dict[str, Any]] = []
    for day in week:
        kept, allday, left_out = per[day]
        events_out = [_event_row(cell) for cell in kept if not cell.kind]
        blocks_out = [_block_row(cell) for cell in kept if cell.kind]
        extra = max(0, len(events_out) - per_day)
        events_out = events_out[:per_day]
        for suggestion in wanted:
            if suggestion.start.date() == day:
                first = suggestion.start.hour * 60 + suggestion.start.minute
                blocks_out.append({"ref": suggestion.ref, "at": suggestion.start.isoformat(timespec="minutes"), "start": first,
                                   "end": first + suggestion.minutes,
                                   "title": frames.clean(suggestion.title or pictures.NO_TITLE, cap) or pictures.NO_TITLE,
                                   "time": frames._range(first, first + suggestion.minutes, hour24),  # noqa: SLF001
                                   "lane": 0, "lanes": 1, "state": "suggest"})
        shown_chips = chips[day][:protocol.WEEK_CHIPS_CAP]
        out.append({
            "date": day.isoformat(), "name": _WEEKDAYS[day.weekday()], "num": day.day, "today": day == today,
            "allday": allday[:protocol.WEEK_ALLDAY_CAP], "more": min(protocol.WEEK_MORE_MAX, left_out + extra),
            "chips": shown_chips, "chips_more": min(protocol.WEEK_MORE_MAX, len(chips[day]) - len(shown_chips)),
            "events": events_out, "blocks": blocks_out[:protocol.WEEK_BLOCKS_CAP]})
    kept_refs = {block["ref"] for day in out for block in day["blocks"]}
    body = {"first": FIRST_MIN, "last": LAST_MIN, "now_min": now_min if FIRST_MIN <= now_min <= LAST_MIN else -1,
            "ticks": _ticks(hour24), "note": frames.cut(note, protocol.WORDS_CAP) if note else "", "days": out}
    suggestions = [item for item in wanted if item.ref in kept_refs]
    first_day = week[0]
    title = TITLE.format(day=f"{_MONTHS[first_day.month - 1]} {first_day.day}")
    meta = f"{len(suggestions)} suggested" if suggestions else ""
    return Result(body, suggestions, title, meta)


def _event_row(cell: _Cell) -> dict[str, Any]:
    row = {"start": cell.start, "end": cell.end, "title": cell.title, "time": cell.time, "lane": cell.lane, "lanes": cell.lanes,
           "state": cell.state}
    if cell.go and protocol.GO_TOKEN_RE.fullmatch(cell.go):
        row["go"] = cell.go
    return row


def _block_row(cell: _Cell) -> dict[str, Any]:
    return {"ref": cell.ref, "at": cell.at, "start": cell.start, "end": cell.end, "title": cell.title, "time": cell.time,
            "lane": cell.lane, "lanes": cell.lanes, "state": cell.kind}


__all__ = ["Due", "FRAME_ID", "Result", "SUGGEST_MAX", "build", "days", "lanes", "suggest"]
