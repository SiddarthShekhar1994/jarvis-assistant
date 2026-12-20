"""The follow-up list as the Ask planner may see it, for a question about replies, follow-ups, waiting or owing.

    about_followups(command)            a simple word test: the command is about replies / follow-ups / waiting / owing
    followups_context(view, days, ...)  a FollowupsContext from the follow-up list (followups.FollowupView): the
                                        rows the board shows, at most MAX_ROWS, and how many days they cover
    followups_text(context)             the planner's <followups> block (header data only)
    followups_people(context)           the (name, address) of its rows

The rows are the very ones the follow-up frame lists (productivity_ui's controller: kind waiting / owed, who, the
subject, the days since the deciding message), so an answer and the board agree. Header data only: a person's name
and address, a subject, a number of days; never any email text. Every field is sanitized with context.data(). Pure:
nothing here reads mail, a file or the network, and nothing is logged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ..actions import email_address

MAX_ROWS = 25
NAME_CAP = 60
SUBJECT_CAP = 120
_ABOUT_RE = re.compile(
    r"\b(?:follow[- ]?ups?|waiting|owe[sd]?|owing|repl(?:y|ies|ied|ying)|respon(?:d|ds|ded|se|ses)|answer(?:ed|s)?|"
    r"unanswered|(?:get|got|gotten|getting)\s+back|heard\s+back|hear\s+back|ghost(?:ed|ing)?)\b", re.IGNORECASE)

NOT_AVAILABLE = "The follow-up list is not available now (turned off, mail not readable, or not scanned yet)."
FOLLOWUPS_NOTE = ("Jarvis's follow-up list: the same rows the board shows, header data only (no email text). "
                  "kind=waiting: they wrote last and the owner is waiting on them; kind=owed: the owner owes them a "
                  "reply. days is the days since the deciding message. Use it for questions about replies, "
                  "follow-ups, who is waiting and who owes a reply, and do not contradict it.")


def about_followups(command: str) -> bool:
    """The command's words are about replies, follow-ups, waiting or owing (a simple word test; a false yes only adds
    a block of the list)."""
    return bool(_ABOUT_RE.search(str(command or "")))


@dataclass(frozen=True)
class FollowupRow:
    kind: str                 # "waiting" | "owed"
    who: str = field(repr=False)
    address: str = field(default="", repr=False)
    subject: str = field(default="", repr=False)
    days: int = 0

    def __repr__(self) -> str:   # never the person or the subject
        return f"FollowupRow({self.kind}, {self.days} d)"


@dataclass(frozen=True)
class FollowupsContext:
    rows: tuple[FollowupRow, ...] = ()
    days: int = 0             # the window the rows cover (days)
    left_out: int = 0         # rows past MAX_ROWS
    note: str = ""            # why there are no rows / a limit ("" when none)

    def __repr__(self) -> str:
        return f"FollowupsContext({len(self.rows)} row(s), {self.days} d, {self.left_out} left out)"


def _text(value: Any, cap: int) -> str:
    from .context import data

    return data(value, cap)


def _days_since(item: Any, now: datetime | None) -> int:
    since = getattr(item, "since", None)
    if now is not None and isinstance(since, datetime):
        return max(0, (now - since.astimezone(now.tzinfo)).days if now.tzinfo else (now - since).days)
    return int(getattr(item, "hours", 0) or 0) // 24


def _row(item: Any, now: datetime | None) -> FollowupRow:
    more = int(getattr(item, "who_more", 0) or 0)
    who = str(getattr(item, "who", "") or "")
    return FollowupRow(str(getattr(item, "kind", "")), f"{who} +{more} more" if who and more > 0 else who,
                       email_address(str(getattr(item, "who_address", "") or "")),
                       str(getattr(item, "subject", "") or ""), _days_since(item, now))


def followups_context(view: Any, days: int, *, note: str = "", now: datetime | None = None) -> FollowupsContext:
    """The follow-up list ``view`` as the planner's rows: at most MAX_ROWS (waiting and owed share them: the one
    with more rows gives up the rest, each keeps up to half), oldest first as the board has them. ``days``: the
    window the rows cover. ``note``: a line to say first (a window wider than the rows ...). ``now``: the app's
    clock (the days since each row's deciding message, as the board counts them). A list that is off or has
    no scan yet has no rows and says so."""
    if view is None or getattr(view, "off", False):
        return FollowupsContext(days=days, note=NOT_AVAILABLE)
    waiting, owed = tuple(getattr(view, "waiting", ())), tuple(getattr(view, "owed", ()))
    take_waiting = min(len(waiting), MAX_ROWS - min(len(owed), MAX_ROWS // 2))
    take_owed = min(len(owed), MAX_ROWS - take_waiting)
    rows = tuple(_row(item, now) for item in waiting[:take_waiting] + owed[:take_owed])
    left_out = len(waiting) + len(owed) - len(rows)
    if getattr(view, "scanned_at", None) is None and not rows:
        note = note or NOT_AVAILABLE
    return FollowupsContext(rows, days, left_out, note)


def followups_text(context: FollowupsContext) -> str:
    """The <followups> block (every field sanitized: no way to open or close a block or split a row)."""
    lines = ["<followups>", FOLLOWUPS_NOTE, f"Rows from the last {max(0, int(context.days))} day(s)."]
    if context.note:
        lines.append(_text(context.note, 300))
    for row in context.rows:
        who = _text(row.who, NAME_CAP)
        lines.append(" | ".join((f"kind={row.kind}", f"who={who}" + (f" ({row.address})" if row.address else ""),
                                 f"subject={_text(row.subject, SUBJECT_CAP) or '(no subject)'}", f"days={row.days}")))
    if not context.rows and not context.note:
        lines.append("none: nobody is waiting and the owner owes nobody a reply in that time.")
    if context.left_out > 0:
        lines.append(f"[{context.left_out} more row(s) left out]")
    lines.append("</followups>")
    return "\n".join(lines)


def followups_people(context: FollowupsContext | None) -> list[tuple[str, str]]:
    """(name, address) of each row that has an address (the header people the list shows)."""
    if context is None:
        return []
    return [(row.who, row.address) for row in context.rows if row.address]
