"""An Ask answer's list or timeline, read against what the owner already has (the "Next up" plan, part 7; Qt-free and pure: no file,
no log, no clock but the ``today`` it is given, no network; nothing here raises for odd data).

Two jobs, both by the exact-title rules of the NEXT UP list (go_links.title_key: lead word, case and punctuation aside, never fuzzy;
go_links.matchable: a title with words of its own; a short or generic title needs the same due day on both sides too):

    drop_repeats(frames)           an answer that gives two frames of mostly the same items (a timeline and a list of the same tasks)
                                   keeps one: the list (a table) over the timeline; of two of a kind, the first. "Mostly": at least
                                   half of the smaller frame's items are in the other.
    marks(kind, body, rows, today) the items of a table row or a timeline node that are an open NEXT UP row, each with that row's own
                                   Go token and its Later / Schedule ref and free times (the app's table: the row's), never a link
                                   or a word taken from the answer's text. An item with no match gets nothing and stays as it is.
    mostly_listed(kind, body, rows, today)   a table or timeline whose items are mostly tasks another frame (the answer's to-do list) lists
    attach(message, found)         ``marks`` put into a built table or timeline message (its body gets "marks", and "later" and "pick"
                                   for the rows that have a ref)

An item's title is a table's cell (any cell that is words: not a number, not a day) or a timeline node's words. Its day, for a short
title, is read from its other words (a table's other cells; a timeline node's "when"): an ISO date, "Dec 12", "12/12", "today",
"tomorrow" or a weekday's name; none readable means no day, so no match for a short title.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import Any

from .. import go_links

KINDS = ("table", "timeline")
HALF = 0.5

_MONTHS = {name: number for number, names in enumerate(
    ("jan january", "feb february", "mar march", "apr april", "may", "jun june", "jul july", "aug august",
     "sep sept september", "oct october", "nov november", "dec december"), 1) for name in names.split()}
_WEEKDAYS = {name: number for number, names in enumerate(
    ("mon monday", "tue tues tuesday", "wed wednesday", "thu thur thurs thursday", "fri friday", "sat saturday",
     "sun sunday")) for name in names.split()}
_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_SLASH = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?![\d/])")
_MONTH_DAY = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b(?!:)")
_DAY_MONTH = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\b")
_WORD = re.compile(r"[A-Za-z]+")
_NUMBERISH = re.compile(r"[\W\d_]*")


def day_of(text: Any) -> tuple[Any, ...] | None:
    """The day ``text`` names, as a value two readings can be compared by (("iso", y, m, d), ("md", m, d), ("wd", 0-6) or ("rel", 0
    or 1)); None when it names none. The first one found, dates before words."""
    text = str(text or "")
    found = _ISO.search(text)
    if found:
        try:
            date(int(found.group(1)), int(found.group(2)), int(found.group(3)))
            return ("iso", int(found.group(1)), int(found.group(2)), int(found.group(3)))
        except ValueError:
            pass
    for match in _MONTH_DAY.finditer(text):
        month = _MONTHS.get(match.group(1).casefold())
        if month and 1 <= int(match.group(2)) <= 31:
            return ("md", month, int(match.group(2)))
    for match in _DAY_MONTH.finditer(text):
        month = _MONTHS.get(match.group(2).casefold())
        if month and 1 <= int(match.group(1)) <= 31:
            return ("md", month, int(match.group(1)))
    found = _SLASH.search(text)
    if found and 1 <= int(found.group(1)) <= 12 and 1 <= int(found.group(2)) <= 31:
        return ("md", int(found.group(1)), int(found.group(2)))
    for word in _WORD.findall(text):
        key = word.casefold()
        if key == "today" or key == "tonight":
            return ("rel", 0)
        if key == "tomorrow":
            return ("rel", 1)
        if key in _WEEKDAYS:
            return ("wd", _WEEKDAYS[key])
    return None


def read_day(text: Any, today: date) -> date | None:
    """The calendar day ``text`` names, as of ``today``: a weekday's name is its next one (today's own included), a month and day the
    next one not more than half a year back; None for none (or a day that is not on the calendar)."""
    named = day_of(text)
    if named is None:
        return None
    try:
        if named[0] == "iso":
            return date(named[1], named[2], named[3])
        if named[0] == "rel":
            return today + timedelta(days=named[1])
        if named[0] == "wd":
            return today + timedelta(days=(named[1] - today.weekday()) % 7)
        year = today.year
        found = date(year, named[1], named[2])
        if (today - found).days > 183:
            found = date(year + 1, named[1], named[2])
        return found
    except ValueError:
        return None


def _titleish(cell: str) -> bool:
    """A cell that may be a task's name: words (a letter in it), not only a day ("Fri", "Dec 12", "due tomorrow")."""
    return bool(cell) and _NUMBERISH.fullmatch(cell) is None and (day_of(cell) is None or len(cell.split()) > 3)


Item = tuple[tuple[str, str], ...]          # an item's (title, its other words) for each cell that may be its title


def items_of(kind: str, body: Any) -> list[Item]:
    """The items of a table (a row each) or a timeline (a node each): [] for anything else, or a body that is not one."""
    if not isinstance(body, Mapping):
        return []
    found: list[Item] = []
    if kind == "table":
        for row in body.get("rows") or ():
            cells = [str(cell) for cell in row] if isinstance(row, (list, tuple)) else []
            found.append(tuple((cell, " ".join(other for position, other in enumerate(cells) if position != index and other))
                               for index, cell in enumerate(cells) if _titleish(cell)))
    elif kind == "timeline":
        for node in body.get("nodes") or ():
            if isinstance(node, Mapping):
                words = str(node.get("words") or "")
                found.append(((words, str(node.get("when") or "")),) if words else ())
    return found


def _alike(first: Item, second: Item) -> bool:
    """Two items name the same thing: a title of each is the same words, and (when those words are short or generic) the same day."""
    for one, one_context in first:
        name = go_links.title_key(one)
        if not name:
            continue
        for other, other_context in second:
            if go_links.title_key(other) != name:
                continue
            if go_links.matchable(name):
                return True
            day = day_of(one_context)
            if day is not None and day == day_of(other_context):
                return True
    return False


def _mostly_same(first: Sequence[Item], second: Sequence[Item]) -> bool:
    smaller, larger = (first, second) if len(first) <= len(second) else (second, first)
    items = [item for item in smaller if item]
    if not items:
        return False
    shared = sum(1 for item in items if any(_alike(item, other) for other in larger))
    return shared >= 1 and shared >= len(items) * HALF


def drop_repeats(frames: Sequence[Any]) -> tuple[list[Any], int]:
    """``frames`` (checked ask_frames.AskFrame: kind, body) without the ones that repeat another's items, and how many went. Only
    tables and timelines have items. Of two that repeat each other the timeline goes (the list is the one to keep); of two of a kind,
    the later one. Each frame keeps its own title."""
    items = [items_of(frame.kind, frame.body) if frame.kind in KINDS else [] for frame in frames]
    gone: set[int] = set()
    for first in range(len(frames)):
        for second in range(first + 1, len(frames)):
            if first in gone or second in gone or not items[first] or not items[second]:
                continue
            if not _mostly_same(items[first], items[second]):
                continue
            if frames[first].kind != frames[second].kind:
                gone.add(first if frames[first].kind == "timeline" else second)
            else:
                gone.add(second)
    return [frame for index, frame in enumerate(frames) if index not in gone], len(gone)


def marks(kind: str, body: Any, rows: Sequence[Mapping[str, Any]], today: date) -> list[dict[str, Any]]:
    """The marks of a table's or timeline's items that are an open NEXT UP row. ``rows``: the open rows, each {"text", "day" (a date
    or None), and its buttons' own fields: "ref", "go", "host", "slots", "sched", "sched_wait"} as the app's NEXT UP frame has them.
    An item is a row when one of its titles is the row's exact words and, for a short or generic title, the item names the row's own
    due day. A row is taken once. Each mark is {"at": the item's place} and the row's fields."""
    found: list[dict[str, Any]] = []
    taken: set[int] = set()
    for at, item in enumerate(items_of(kind, body)):
        hit = None
        for title, context in item:
            name = go_links.title_key(title)
            if not name:
                continue
            for index, row in enumerate(rows):
                if index in taken or go_links.title_key(row.get("text", "")) != name:
                    continue
                if not go_links.matchable(name):
                    day = read_day(context, today)
                    if day is None or day != row.get("day"):
                        continue
                hit = index
                break
            if hit is not None:
                break
        if hit is None:
            continue
        taken.add(hit)
        row = rows[hit]
        mark: dict[str, Any] = {"at": at}
        for key in ("ref", "go", "host", "slots", "sched", "sched_wait"):
            if row.get(key):
                mark[key] = row[key]
        if "ref" in mark or "go" in mark:
            found.append(mark)
    return found


def mostly_listed(kind: str, body: Any, rows: Sequence[Mapping[str, Any]], today: date) -> bool:
    """A table's or timeline's items are mostly in ``rows`` ({"text", "day"}: the open tasks another frame lists, e.g. the to-do list the
    answer shows): at least half of its items are one of them by the same exact-title rules as ``marks``."""
    items = [item for item in items_of(kind, body) if item]
    if not items:
        return False
    found = marks(kind, body, [dict(row, ref="x") for row in rows], today)
    return bool(found) and len(found) >= len(items) * HALF


def attach(message: dict[str, Any], rows: Sequence[Mapping[str, Any]], today: date, later: Any, pick: Any) -> bool:
    """Put the marks of the built table or timeline ``message`` into its body ("marks", and for rows with a ref the Later popover's
    "later" and "pick": the NEXT UP frame's own). True when any went in. A ref without those words (no Later to offer) is left out."""
    body = message.get("body") if isinstance(message, dict) else None
    kind = message.get("kind") if isinstance(message, dict) else None
    if kind not in KINDS or not isinstance(body, dict):
        return False
    found = marks(kind, body, rows, today)
    if not (later and pick):
        found = [{key: value for key, value in mark.items() if key not in ("ref", "slots", "sched", "sched_wait")} for mark in found]
        found = [mark for mark in found if "go" in mark]
    if not found:
        return False
    body["marks"] = found
    if any("ref" in mark for mark in found):
        body["later"], body["pick"] = [dict(item) for item in later], {"days": [dict(day) for day in pick["days"]],
                                                                    "h24": pick["h24"]}
    return True


__all__ = ["KINDS", "attach", "day_of", "drop_repeats", "items_of", "marks", "mostly_listed", "read_day"]
