"""The follow-up list as the Ask planner may see it, for a question about replies, follow-ups, waiting or owing.

    about_followups(command)            a simple word test: the command is about replies / follow-ups / waiting / owing
    followups_context(view, days, ...)  a FollowupsContext from the follow-up list (followups.FollowupView): the
                                        rows the board shows, at most MAX_ROWS, and how many days they cover
    followups_text(context)             the planner's <followups> block (header data only)
    followups_people(context)           the (name, address) of its rows

The rows are the very ones the follow-up frame lists (productivity_ui's controller: kind waiting / owed, who, the
subject, the days since the deciding message), so an answer and the board agree. Header data only: a person's name
and address, a subject (a code, a card number, a key or a password in it goes as guard.SECRET_MARK; the board's own
list keeps it), a number of days; never any email text. Every field is sanitized with context.data(). Pure:
nothing here reads mail, a file or the network, and nothing is logged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from ..actions import email_address
from ..desktop import guard

MAX_ROWS = 25
NAME_CAP = 60
SUBJECT_CAP = 120
# Follow-up phrasing only: "who haven't I replied to", "who is waiting on me", "follow-ups", "get back to", "I owe ... a
# reply" - never a lone "answer", "response" or "waiting" ("what's the answer to question 3" is not about mail).
_ABOUT_RE = re.compile(
    r"\b(?:follow[- ]?ups?|unanswered|ghost(?:ed|ing)?|"
    r"(?:get|got|gotten|getting)\s+back\s+to|(?:heard|hear)\s+back|"
    r"(?:who|did|does|do|has|have|had|will|would)(?:'s)?\s+(?:[\w']+\s+){0,3}"
    r"(?:repl(?:y|ied|ies)|respon(?:d|ded|ds)|answered|answer\s+(?:me|my|you|your))|"
    r"who(?:'s|\s+is|\s+are)?\s+waiting|"
    r"waiting\s+(?:on|for)\s+(?:me|my|anyone|anybody|someone|somebody|replies|responses|an?\s+(?:repl(?:y|ies)|response|answer))|"
    r"(?:haven'?t|hasn'?t|have\s+not|has\s+not|never|not\s+yet)\s+(?:[\w']+\s+){0,2}(?:repl(?:y|ied)|respon(?:d|ded))|"
    r"owe[sd]?\b[^.?!]{0,40}\b(?:repl(?:y|ies)|answers?|responses?|e-?mails?|messages?)|"
    r"(?:who|whom|anyone|anybody)\b[^.?!]{0,30}\b(?:need|have|ought|should)\b[^.?!]{0,20}\b"
    r"(?:reply|respond|write\s+back|email\s+back)|"
    r"(?:need|have)\s+to\s+(?:reply|respond|write\s+back)\s+to\s+(?:anyone|anybody|someone|somebody)|"
    r"(?:e-?mails?|messages?)\s+(?:do\s+)?i\s+(?:still\s+)?(?:need|have)\s+to\s+(?:reply|respond|answer|get\s+back)|"
    r"(?:need|needs|still\s+need)\s+(?:a\s+|my\s+)?repl(?:y|ies))", re.IGNORECASE)

NOT_AVAILABLE = "The follow-up list is not available now (turned off, mail not readable, or not scanned yet)."
FOLLOWUPS_NOTE = ("Jarvis's follow-up list: the same rows the board shows, header data only (no email text). "
                  "kind=waiting: they wrote last and are waiting on the owner, so the owner owes them a reply; "
                  "kind=owed: the owner wrote last and they owe the owner a reply. "
                  "days is the days since the deciding message. Use it for questions about replies, "
                  "follow-ups, who is waiting and who owes a reply, and do not contradict it.")
INCOMPLETE_NOTE = ("This list is incomplete: not all of the mail could be read (the scan was partial or failed). Say so. "
                   "Never say that nobody is waiting or that the owner owes nobody a reply.")
CUT_NOTE = ("This list is incomplete: only the newest {count} thread(s) of the mail were read, not the older ones. "
            "Say so, and give any count as \"at least\". Never say that nobody is waiting or that the owner "
            "owes nobody a reply.")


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
    alias: str = field(default="", repr=False)   # the account the row came from ("" when unknown); never shown

    def __repr__(self) -> str:   # never the person or the subject
        return f"FollowupRow({self.kind}, {self.days} d)"


@dataclass(frozen=True)
class FollowupsContext:
    rows: tuple[FollowupRow, ...] = ()
    days: int = 0             # the window the rows cover (days)
    left_out: int = 0         # rows past MAX_ROWS
    note: str = ""            # why there are no rows / a limit ("" when none)
    incomplete: bool = False  # part of the mail was not read (a partial or failed scan): never "nobody"
    cut_read: int = 0         # not 0: more mail matched than was read (the threads read): never "nobody"

    def __repr__(self) -> str:
        return f"FollowupsContext({len(self.rows)} row(s), {self.days} d, {self.left_out} left out)"


def _text(value: Any, cap: int) -> str:
    from .context import data

    return data(value, cap)


def _days_since(item: Any, now: datetime | None) -> int:
    since = getattr(item, "since", None)
    if now is not None and isinstance(since, datetime):
        moment = since if since.tzinfo else since.astimezone()    # a naive time is local, as the board reads it
        moment = moment.astimezone(now.tzinfo) if now.tzinfo else moment.astimezone().replace(tzinfo=None)
        return max(0, (now - moment).days)
    return int(getattr(item, "hours", 0) or 0) // 24


def _row(item: Any, now: datetime | None) -> FollowupRow:
    more = int(getattr(item, "who_more", 0) or 0)
    who = str(getattr(item, "who", "") or "")
    return FollowupRow(str(getattr(item, "kind", "")), f"{who} +{more} more" if who and more > 0 else who,
                       email_address(str(getattr(item, "who_address", "") or "")),
                       str(getattr(item, "subject", "") or ""), _days_since(item, now),
                       str(getattr(item, "alias", "") or ""))


def followups_context(view: Any, days: int, *, note: str = "", now: datetime | None = None) -> FollowupsContext:
    """The follow-up list ``view`` as the planner's rows: at most MAX_ROWS (waiting and owed share them: the one
    with more rows gives up the rest, each keeps up to half), oldest first as the board has them. ``days``: the
    window the rows cover. ``note``: a line to say first (a window wider than the rows ...). ``now``: the app's
    clock (the days since each row's deciding message, as the board counts them). A list that is off or has
    no scan yet has no rows and says so; one whose scan reports say partial or not scanned is ``incomplete``, and
    one whose lists were cut carries how many threads were read (``cut_read``)."""
    if view is None or getattr(view, "off", False):
        return FollowupsContext(days=days, note=NOT_AVAILABLE)
    waiting, owed = tuple(getattr(view, "waiting", ())), tuple(getattr(view, "owed", ()))
    take_waiting = min(len(waiting), MAX_ROWS - min(len(owed), MAX_ROWS // 2))
    take_owed = min(len(owed), MAX_ROWS - take_waiting)
    rows = tuple(_row(item, now) for item in waiting[:take_waiting] + owed[:take_owed])
    left_out = len(waiting) + len(owed) - len(rows)
    if getattr(view, "scanned_at", None) is None and not rows:
        note = note or NOT_AVAILABLE
    incomplete = any(getattr(report, "partial", False) or not getattr(report, "scanned", True)
                     for report in getattr(view, "reports", ()))
    return FollowupsContext(rows, days, left_out, note, incomplete, int(getattr(view, "cut_read", 0) or 0))


def readable_followups(context: FollowupsContext | None, accounts: Any) -> FollowupsContext | None:
    """``context`` without the rows of an account whose mail the planner is told it may not read (its read_mail is not
    "yes"); None when there is no account to read at all (nothing is shown, not even a "none"). A row of an unknown
    account stays. ``accounts``: ask.context.AccountInfo items."""
    if context is None:
        return None
    status = {str(getattr(account, "alias", "")): str(getattr(account, "read_mail", "")).startswith("yes")
              for account in accounts or ()}
    if not any(status.values()):
        return None
    rows = tuple(row for row in context.rows if status.get(row.alias, True))
    dropped = len(context.rows) - len(rows)
    if not dropped:
        return context
    note = (context.note + " " if context.note else "") + "Some accounts' mail can't be read now; their rows are left out."
    return replace(context, rows=rows, note=note)


def followups_text(context: FollowupsContext) -> str:
    """The <followups> block (every field sanitized: no way to open or close a block or split a row)."""
    lines = ["<followups>", FOLLOWUPS_NOTE, f"Rows from the last {max(0, int(context.days))} day(s)."]
    if context.note:
        lines.append(_text(context.note, 300))
    if context.incomplete:
        lines.append(INCOMPLETE_NOTE)
    elif context.cut_read:
        lines.append(CUT_NOTE.replace("{count}", str(int(context.cut_read))))
    for row in context.rows:
        row = replace(row, subject=guard.scrub_secrets(row.subject)[0])
        who = _text(row.who, NAME_CAP)
        lines.append(" | ".join((f"kind={row.kind}", f"who={who}" + (f" ({row.address})" if row.address else ""),
                                 f"subject={_text(row.subject, SUBJECT_CAP) or '(no subject)'}", f"days={row.days}")))
    if not context.rows and not context.note and not context.incomplete and not context.cut_read:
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
