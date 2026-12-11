"""Career actions first: the owner's open Career to-dos are never dropped from the rundown, and are reminded of.

The owner (2026-12-08): time-sensitive career mail (an assessment with a 3-business-day window, two Workday tasks) was
put in the Notion To-do's database by the cloud routine, yet Jarvis never said it: in finals week school deadlines filled
every spoken slot, and once a career task was past due it fell out of every list. No Qt here; standard library only.

A CAREER ACTION is a row of the owner's Notion To-do's database (todo_notion.NotionTodo) whose Type is "Career", that is
not Done, and that has a real Due date (``do_date_only`` False: a row with only a To Do Date is a plan block such as
"LinkedIn check-in", not a deadline). ``actions(rows, today)`` keeps those due from OVERDUE_DAYS ago (the To-dos frame's
own window, todo_notion.PAST_DAYS, so every overdue one said can be ticked off on the screen) to AHEAD_DAYS ahead.

RANK    ``pick(actions, today, slots)``: (the upcoming ones that get a card each, the overdue ones). Both lists go by
        ``weight`` first - an assessment, a Workday/ATS task, an interview or call, an application's next step (0); an
        application, form or profile (1); a reply (2); anything marked optional (3) - then upcoming by due date,
        overdue by the newest due date. Two or more overdue ones share ONE card ("13 career tasks overdue", the best
        GROUP_LINES listed, GROUP_SAID said by ``short_name``: "Fabrikam assessment, 5 days"), so the owner's backlog of
        stale ones (11 to 13 at a time in December 2026) never pushes out a deadline he can still meet.
SAY     ``when_words(row, today)`` "due today" / "due tomorrow" / "due Thursday" / "overdue 3 days";
        ``spoken_title(title)`` the title fit to be said ("Northwind, complete the Applicant Nationality Questionnaire
        in Workday").
NUDGE   ``due_nudges(actions, today, sent)``: a reminder the day before and on the due day of each upcoming career
        action, once each (``NudgeLedger``: <data dir>\\career_nudges.json, keys of page id, due date and phase);
        ``nudge_line(nudges)`` the toast's words. The app posts it on its own toast and holds it in the quiet hours,
        focus mode, a call, a recording or a locked session (ui._career_tick).

Logs: counts only; never a title or a page id.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from . import atomic

logger = logging.getLogger(__name__)

CAREER_TYPE = "career"            # the Type select's name, casefolded
STATUS_DONE = "Done"
OVERDUE_DAYS = 7                  # = todo_notion.PAST_DAYS: the To-dos frame shows the same overdue rows
AHEAD_DAYS = 2                    # upcoming: due today, tomorrow or the day after
SLOTS = 4                         # rundown items career actions may take (of rundown.MAX_ITEMS; rundown.ensure_career)
SPOKEN_WORDS = 9                  # a spoken title's words at most
GROUP_LINES = 4                   # overdue ones listed on the "Overdue career tasks" card (rundown.MAX_LINES)
GROUP_SAID = 3                    # ... and named aloud
GROUP_PREFIX = "career:"          # that card's key: "career:overdue" (never matched against saved answers)
NUDGE_FILE = "career_nudges.json"
NUDGE_KEEP_DAYS = 30
PHASE_EVE, PHASE_DAY = "eve", "day"   # the day before, the due day

_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_NUMBER_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")

# weight 0: the steps that expire or are the process itself; 1: an application's paperwork; 2: a reply; 3: optional.
_WEIGHTS = (
    (3, re.compile(r"\boptional\b", re.IGNORECASE)),
    (0, re.compile(r"\b(?:assessments?|tests?|questionnaires?|workday|codesignal|hackerrank|online assessment|"
                   r"interviews?|calls?|offers?|onboarding|background check|next[- ]step|demo|i-9|"
                   r"acknowledge|verify)\b", re.IGNORECASE)),
    (2, re.compile(r"^\s*(?:reply|respond|answer)\b|\b(?:reply|respond) to\b", re.IGNORECASE)),
    (1, re.compile(r"\b(?:apply|application|resubmit|submit|form|profile|sign|register|rsvp)\b", re.IGNORECASE)),
)


def is_action(row: Any) -> bool:
    """An open Career row with a real Due date (see the module docs), that no mail shows done (``looks_done``:
    career_done; such a row is never nagged)."""
    kind = getattr(row, "kind", "")
    return (isinstance(kind, str) and kind.strip().casefold() == CAREER_TYPE
            and getattr(row, "status", "") != STATUS_DONE and not getattr(row, "looks_done", "")
            and getattr(row, "due", None) is not None and not getattr(row, "do_date_only", False)
            and bool(str(getattr(row, "title", "") or "").strip()))


def actions(rows: Iterable[Any], today: date) -> tuple[Any, ...]:
    """The career actions due from OVERDUE_DAYS ago to AHEAD_DAYS ahead (a row a second time by its page id: once)."""
    low, high = today - timedelta(days=OVERDUE_DAYS), today + timedelta(days=AHEAD_DAYS)
    seen: set[str] = set()
    kept = []
    for row in rows or ():
        if not is_action(row) or not low <= row.due <= high:
            continue
        page_id = getattr(row, "page_id", "") or row.title
        if page_id in seen:
            continue
        seen.add(page_id)
        kept.append(row)
    return tuple(kept)


ASK_AHEAD_DAYS = 7                # Ask's career lines: due up to a week ahead (a question may be about "this week")


def ask_lines(rows: Iterable[Any], today: date, ahead: int = ASK_AHEAD_DAYS) -> tuple[str, ...]:
    """The career actions as lines for Ask's <briefing> (the bug hunt of 2026-12-08: "what's due this week?" left out
    every career deadline): the open Career rows due from OVERDUE_DAYS ago to ``ahead`` days ahead, the coming ones
    soonest first ("due 2026-12-09 (Wednesday, tomorrow) | <title>"), then the overdue ones best first ("OVERDUE 5
    days (was due 2026-12-03) | <title>")."""
    low, high = today - timedelta(days=OVERDUE_DAYS), today + timedelta(days=max(0, ahead))
    seen: set[str] = set()
    found = []
    for row in rows or ():
        if not is_action(row) or not low <= row.due <= high:
            continue
        page_id = getattr(row, "page_id", "") or row.title
        if page_id not in seen:
            seen.add(page_id)
            found.append(row)
    lines = []
    for row in sorted((row for row in found if not overdue(row, today)),
                      key=lambda row: (row.due, weight(row.title), row.title.casefold())):
        weekday = _WEEKDAYS[row.due.weekday()]
        day = ("today" if row.due == today else f"{weekday}, tomorrow" if row.due == today + timedelta(days=1)
               else weekday)
        lines.append(f"due {row.due.isoformat()} ({day}) | {row.title}")
    for row in late(found, today):
        lines.append(f"OVERDUE {late_words(row, today)} (was due {row.due.isoformat()}) | {row.title}")
    return tuple(lines)


def weight(title: str) -> int:
    """0 an assessment, ATS task, interview or next step; 1 an application, form or profile; 2 a reply; 3 optional
    (the first rule that matches, optional first; else 1)."""
    for value, pattern in _WEIGHTS:
        if pattern.search(title or ""):
            return value
    return 1


def days_late(row: Any, today: date) -> int:
    return max(0, (today - row.due).days)


def overdue(row: Any, today: date) -> bool:
    return row.due < today


def upcoming(rows: Sequence[Any], today: date) -> list[Any]:
    """The ones not yet past due, best first: by ``weight``, then the soonest."""
    return sorted((row for row in rows if not overdue(row, today)),
                  key=lambda row: (weight(row.title), row.due, row.title.casefold()))


def late(rows: Sequence[Any], today: date) -> list[Any]:
    """The overdue ones, best first: by ``weight``, then the newest due date (the least stale)."""
    return sorted((row for row in rows if overdue(row, today)),
                  key=lambda row: (weight(row.title), -row.due.toordinal(), row.title.casefold()))


def pick(rows: Sequence[Any], today: date, slots: int = SLOTS) -> tuple[list[Any], list[Any]]:
    """(the upcoming career actions that get a card each, the overdue ones), for ``slots`` rundown items: the overdue
    ones share ONE card ("Overdue career tasks", GROUP_LINES of them named) when there are two or more, so a backlog of
    stale ones never pushes out a deadline that can still be met; a single overdue one is a card of its own."""
    ahead, behind = upcoming(rows, today), late(rows, today)
    if slots <= 0:
        return [], []
    if not behind:
        return ahead[:slots], []
    room = slots - 1
    return ahead[:room], (behind if len(behind) > 1 else behind[:1])


def _number(count: int) -> str:
    return _NUMBER_WORDS[count] if 0 <= count < len(_NUMBER_WORDS) else str(count)


def when_words(row: Any, today: date) -> str:
    """"due today", "due tomorrow", "due Thursday", "overdue 1 day", "overdue 3 days"."""
    late = days_late(row, today)
    if late:
        return f"overdue {late} day{'' if late == 1 else 's'}"
    if row.due == today:
        return "due today"
    if row.due == today + timedelta(days=1):
        return "due tomorrow"
    return f"due {_WEEKDAYS[row.due.weekday()]}"


def when_label(row: Any, today: date) -> str:
    """The card's chip: "Overdue 3 days", else "" (the caller's own "Today" / "Tomorrow" / "Thu Dec 10")."""
    late = days_late(row, today)
    return f"Overdue {late} day{'' if late == 1 else 's'}" if late else ""


_ASIDE_RE = re.compile(r"\s*\([^()]*\)?\s*$")
_PAREN_RE = re.compile(r"\s*\([^()]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_CUT_RE = re.compile(r"\s+(?:and|or|then|before|after|by|via|on|for)\s+", re.IGNORECASE)


def display_title(title: str) -> str:
    """The title without its closing aside ("(2027 Summer ...)", cut off or not), one line."""
    text = " ".join(str(title or "").split())
    bare = _ASIDE_RE.sub("", text).rstrip(" ,;:-")
    return bare if len(bare.split()) >= 2 else text


def spoken_title(title: str) -> str:
    """The title fit to be said: no aside, "Org: task" as "Org, task", at most SPOKEN_WORDS words, cut before an "and"
    or "or" that would go past them."""
    text = _MD_LINK_RE.sub(r"\1", display_title(title))
    text = " ".join(_PAREN_RE.sub(" ", text).split()).replace(": ", ", ")
    words = text.split()
    if len(words) <= SPOKEN_WORDS:
        return text.rstrip(" .,;:")
    head = " ".join(words[:SPOKEN_WORDS + 1])
    cut = None
    for match in _CUT_RE.finditer(head):
        if len(head[:match.start()].split()) >= 4:
            cut = match.start()
            break
    if cut is None:
        head = " ".join(words[:SPOKEN_WORDS])
    else:
        head = head[:cut]
    return head.rstrip(" .,;:-")


_NOUNS = ("assessment", "questionnaire", "interview", "offer", "demo", "survey", "application", "form", "profile",
          "call", "registration", "rsvp")
_NOUN_RE = re.compile(r"\b(" + "|".join(_NOUNS) + r")s?\b", re.IGNORECASE)


def short_name(title: str) -> str:
    """A two- or three-word name to say in a list: the organisation before the colon and the thing ("Fabrikam
    assessment", "Northwind questionnaire", "Contoso Workday task"); spoken_title when the title has no such parts."""
    head, colon, rest = display_title(title).partition(":")
    org = head.strip()
    if not colon or not 0 < len(org.split()) <= 3:
        return spoken_title(title)
    match = _NOUN_RE.search(rest)
    if match is not None:
        return f"{org} {match.group(1).casefold()}"
    if re.search(r"\bworkday\b", rest, re.IGNORECASE):
        return f"{org} Workday task"
    return spoken_title(title)


def late_words(row: Any, today: date) -> str:
    """"1 day" / "4 days" (how late)."""
    days = days_late(row, today)
    return f"{days} day{'' if days == 1 else 's'}"


def overdue_list(rows: Sequence[Any], today: date, count: int = GROUP_SAID) -> str:
    """"Contoso Workday task, 4 days; Northwind questionnaire, 4 days; and Fabrikam assessment, 5 days" (the first
    ``count``, then "and N more")."""
    parts = [f"{short_name(row.title)}, {late_words(row, today)}" for row in rows[:count]]
    more = len(rows) - count
    if more > 0:
        parts.append(f"{_number(more)} more")
    if len(parts) > 1:
        parts[-1] = f"and {parts[-1]}"
    return "; ".join(parts)


# --------------------------------------------------------------------------
# Nudges: the day before and the due day
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Nudge:
    key: str          # page id | due date | phase (never logged)
    row: Any
    phase: str


def nudge_key(row: Any, phase: str) -> str:
    return f"{getattr(row, 'page_id', '') or row.title}|{row.due.isoformat()}|{phase}"


def due_nudges(rows: Iterable[Any], today: date, sent: Any) -> list[Nudge]:
    """The reminders due now: each career action due tomorrow (PHASE_EVE) or today (PHASE_DAY) whose reminder of that
    phase was not given (``sent``: a container of keys). A due-day reminder makes the day-before one moot."""
    found: list[Nudge] = []
    for row in rows or ():
        if not is_action(row):
            continue
        if row.due == today:
            phase = PHASE_DAY
        elif row.due == today + timedelta(days=1):
            phase = PHASE_EVE
        else:
            continue
        key = nudge_key(row, phase)
        if key not in sent:
            found.append(Nudge(key, row, phase))
    found.sort(key=lambda nudge: (nudge.phase != PHASE_DAY, weight(nudge.row.title), nudge.row.title.casefold()))
    return found


def nudge_line(nudges: Sequence[Nudge], address: str = "sir") -> str:
    """The toast's words: one career action by name, more by count and the first two names."""
    if not nudges:
        return ""
    who = f", {address}" if address else ""
    today = [nudge for nudge in nudges if nudge.phase == PHASE_DAY]
    group, when = (today, "today") if today else (list(nudges), "tomorrow")
    names = [spoken_title(nudge.row.title) for nudge in group]
    if len(names) == 1:
        return f"Career: {names[0]} is due {when}{who}."
    more = len(names) - 2
    listed = " and ".join(names[:2]) if more <= 0 else f"{names[0]}, {names[1]} and {_number(more)} more"
    return f"{_number(len(names)).capitalize()} career tasks are due {when}{who}: {listed}."


class NudgeLedger:
    """career_nudges.json: ``{"version": 1, "sent": {key: "YYYY-MM-DD", ...}}`` - the reminders given and the day each
    was given (kept NUDGE_KEEP_DAYS). Memory only when ``path`` is None; an unreadable file is empty."""

    VERSION = 1

    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path is not None else None
        self.sent: dict[str, str] = {}
        self._load()

    def __contains__(self, key: object) -> bool:
        return key in self.sent

    def mark(self, keys: Iterable[str], today: date) -> None:
        for key in keys:
            self.sent[key] = today.isoformat()
        low = (today - timedelta(days=NUDGE_KEEP_DAYS)).isoformat()
        self.sent = {key: day for key, day in self.sent.items() if day >= low}
        self._save()

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError, UnicodeError) as exc:
            logger.warning("%s could not be read (%s); it is ignored", NUDGE_FILE, type(exc).__name__)
            return
        sent = data.get("sent") if isinstance(data, dict) and data.get("version") == self.VERSION else None
        if isinstance(sent, dict):
            self.sent = {key: day for key, day in sent.items() if isinstance(key, str) and isinstance(day, str)}

    def _save(self) -> None:
        if self.path is None:
            return
        text = json.dumps({"version": self.VERSION, "sent": self.sent}, ensure_ascii=True, indent=1,
                          sort_keys=True) + "\n"
        part: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, part = tempfile.mkstemp(prefix=f"{self.path.name}.", suffix=".tmp", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="ascii", newline="\n") as fh:
                fh.write(text)
            atomic.replace(part, self.path)
            part = None
        except OSError as exc:
            logger.warning("Could not save %s (%s)", NUDGE_FILE, exc.strerror or type(exc).__name__)
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass
