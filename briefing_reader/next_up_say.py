"""Typed or spoken Later and Schedule for the NEXT UP rows (the "Next up" plan, part 3b; no Qt, no I/O).

The Ask bar takes these words before any planner run (ask_ui's next-up gate; voice goes through the same text). Only a clear form
is read, and only when it names one open NEXT UP row; anything else is an ordinary Ask.

    SCHEDULE   "I'll do the Fabrikam survey tonight at 8", "do the lab write-up Saturday at 10", "schedule the Contoso demo for
               tomorrow afternoon" ("I'll / I will / I'm going to / I need to / let me ..." then do, finish, work on, start, tackle,
               knock out, complete, handle; or schedule, block, book, calendar). A day or a time must be said.
    LATER      "postpone the survey to tomorrow", "push the lab write-up to the weekend", "later the Contoso demo", "remind me about
               the survey tonight" (postpone, defer, delay, snooze, push (back / off), put off, later; the time is optional except
               after "remind me about / to"; none: tonight, or tomorrow 9 AM once tonight is not offered).
    UNDO       "undo", "undo that", "undo it", "take that back" - the last of these, within ``UNDO_S``.

Parts here: ``parse`` (the form and the words of its thing and its time), ``match_rows`` (the thing against the open rows' own
words), ``resolve_when`` (the time, on the same rules as the board's picker: on the hour or half hour, 7 AM to 11 PM, within the
next 7 days, still to come). The clock words are read by the instant answers' own reader (instant._CLOCK / _clock_of /
_with_part: "8", "8 pm", "8:30", "noon", "half past 3"); the days and parts of the day are read here. A bare hour is the next
one to come when it is today ("at 8" at 3 PM is 8 PM), and on a later day 7-11 is AM, 12 is noon and 1-6 is PM; "tonight" is PM;
"morning" is 9 AM, "afternoon" 2 PM, "evening" 7 PM and "night" 8 PM when no hour is said.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from . import go_links, next_up_time
from .instant import _CLOCK, _Clock, _clock_of, _with_part  # noqa: PLC2701 - the instant answers' own clock reader

KIND_SCHEDULE, KIND_LATER, KIND_UNDO = "schedule", "later", "undo"
UNDO_S = 600.0                                   # the card's own Undo lasts 10 minutes
DEFAULT_HOUR = {"morning": 9, "afternoon": 14, "evening": 19, "night": 20}
WEEKEND_AT = next_up_time.WEEKEND_AT

# ---- what is said -----------------------------------------------------------------------------------------------------------

_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_SHORT = {"mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}
_NAMES = "|".join(_DAYS) + "|" + "|".join(sorted(_SHORT, key=len, reverse=True))
_DAY = (r"(?:tonight|today|tomorrow|this\s+(?:morning|afternoon|evening)|(?:the\s+|this\s+)?weekend"
        r"|(?:(?:on|this|next)\s+)?(?:" + _NAMES + r"))")
_PART = r"(?:(?:in\s+the\s+|this\s+)?(?:morning|afternoon|evening|night))"
_WHEN_RE = re.compile(
    r"(?<!\S)(?:(?:for|on|until|till|to)\s+)?(?:(?P<d1>" + _DAY + r")(?:\s+|$))?(?:(?P<p1>" + _PART + r")(?:\s+|$))?"
    r"(?:(?P<at>(?:at|around)\s+)?" + _CLOCK + r")?(?:\s+(?P<d2>" + _DAY + r"))?(?:\s+(?P<p2>" + _PART + r"))?\s*$",
    re.IGNORECASE)
_LEAD = r"^(?:jarvis[,:]?\s+)?(?:please\s+)?"
_DO = (r"(?:(?:i'?ll|i\s+will|i'?m\s+going\s+to|i\s+am\s+going\s+to|i\s+should|i\s+need\s+to|i\s+have\s+to|i\s+want\s+to|"
       r"i'?d\s+like\s+to|let'?s|let\s+me)\s+)?(?:do|finish|work\s+on|start|tackle|knock\s+out|complete|handle)")
_SCHEDULE_RES = (
    re.compile(_LEAD + _DO + r"\s+(?P<rest>\S.*)$"),
    re.compile(_LEAD + r"(?:schedule|block(?:\s+out)?|book|calendar)\s+(?:(?:some\s+|an?\s+)?(?:time|hour|slot)\s+"
               r"(?:for|to\s+(?:do|work\s+on))\s+)?(?P<rest>\S.*)$"),
)
_LATER_RES = (
    re.compile(_LEAD + r"(?:postpone|defer|delay|snooze|push(?:\s+back|\s+off)?|put\s+off|later)\s+(?P<rest>\S.*)$"),
)
_REMIND_RE = re.compile(_LEAD + r"remind\s+me\s+(?:about|of|to\s+do|to\s+work\s+on|to\s+finish|to)\s+(?P<rest>\S.*)$")
_UNDO_RE = re.compile(_LEAD + r"(?:undo(?:\s+(?:that|it|the\s+last\s+one))?|take\s+(?:that|it)\s+back)$")
_TAIL_RE = re.compile(r"\s+(?:please|now)$")
_FILLER = ("to", "for", "on", "until", "till", "at", "around", "by")


@dataclass(frozen=True)
class When:
    """A time as said: ``day`` ("", "today", "tonight", "tomorrow", "weekend" or "weekday" with ``weekday`` 0-6), ``part``
    ("", "morning", "afternoon", "evening", "night") and ``clock`` (an instant._Clock, or None)."""

    day: str = ""
    weekday: int = -1
    part: str = ""
    clock: _Clock | None = None

    def said(self) -> bool:
        return bool(self.day or self.part or self.clock)


@dataclass(frozen=True)
class Said:
    """A form read: ``kind``, the words of the thing (``thing``: what is left of the sentence once its time is taken off), its time
    (``when``, a When or None when none was said) and ``remind`` (it began "remind me")."""

    kind: str
    thing: str = ""
    when: When | None = None
    remind: bool = False


def _day_of(word: str) -> tuple[str, int]:
    text = " ".join(word.casefold().split())
    if text in ("tonight", "today", "tomorrow"):
        return text, -1
    if text.startswith("this ") and text.split()[1] in DEFAULT_HOUR:
        return "today", -1
    if text.endswith("weekend"):
        return "weekend", -1
    name = text.split()[-1]
    index = _DAYS.index(name) if name in _DAYS else _SHORT.get(name, -1)
    return ("weekday", index) if index >= 0 else ("", -1)


def _part_of(word: str) -> str:
    text = " ".join(word.casefold().split())
    for part in DEFAULT_HOUR:
        if text.endswith(part):
            return part
    return ""


def _when_of(match: re.Match[str]) -> When | None:
    """The When the tail's match says; None when it says nothing, says two different days or parts, or a clock that is no time."""
    days = {_day_of(found) for found in (match.group("d1"), match.group("d2")) if found}
    if len(days) > 1:
        return None
    day, weekday = next(iter(days)) if days else ("", -1)
    found_parts = {_part_of(found) for found in (match.group("p1"), match.group("p2")) if found}
    if match.group("d1") and match.group("d1").casefold().startswith("this ") and len(match.group("d1").split()) == 2:
        found_parts.add(_part_of(match.group("d1")))
    if match.group("d2") and match.group("d2").casefold().startswith("this ") and len(match.group("d2").split()) == 2:
        found_parts.add(_part_of(match.group("d2")))
    found_parts.discard("")
    if len(found_parts) > 1:
        return None
    part = next(iter(found_parts)) if found_parts else ""
    clock = None
    spoken_clock = match.group(0)
    if match.group("h") or match.group("noon") or match.group("half"):
        clock = _clock_of(match)
        if clock is None:
            return None
        bare = not (match.group("at") or match.group("ap") or match.group("noon") or match.group("half")
                    or match.group("m") and ":" in spoken_clock)
        if bare:
            return None                                  # "survey 10": a number alone is not a time
    result = When(day, weekday, part, clock)
    return result if result.said() else None


def _clean(text: str) -> str:
    text = " ".join(str(text or "").replace("’", "'").split())
    text = text.rstrip(".!, ").strip()
    while True:
        shorter = _TAIL_RE.sub("", text)
        if shorter == text:
            return text
        text = shorter


def parse(text: Any) -> Said | None:
    """The form ``text`` is, or None (an ordinary Ask). Pure. A question, or a sentence with nothing left to name a thing, is none."""
    said = _clean(text)
    if not said or said.endswith("?") or len(said) > 240:
        return None
    lowered = said.casefold()
    if _UNDO_RE.match(lowered):
        return Said(KIND_UNDO)
    for pattern, kind, remind in ([(rx, KIND_SCHEDULE, False) for rx in _SCHEDULE_RES]
                                  + [(rx, KIND_LATER, False) for rx in _LATER_RES] + [(_REMIND_RE, KIND_LATER, True)]):
        found = pattern.match(lowered)
        if found is None:
            continue
        rest = found.group("rest").strip()
        tail = _WHEN_RE.search(rest)
        when = _when_of(tail) if tail is not None and tail.group(0).strip() else None
        if tail is not None and tail.group(0).strip() and when is None:
            return None                                  # a time that is unclear (two days, "13 pm"): not for sure
        thing = rest[:tail.start()].strip() if when is not None and tail is not None else rest
        words = thing.split()
        while words and words[-1] in _FILLER:
            words.pop()
        thing = " ".join(words)
        if not thing:
            return None
        if (kind == KIND_SCHEDULE or remind) and when is None:
            return None                                  # "do the survey": no time said, an ordinary Ask
        return Said(kind, thing, when, remind)
    return None


# ---- the thing: one open row by its own words ----------------------------------------------------------------------------

_STOP = frozenset("""a an the my our your that this these those it its of to for on in at with and or about from by up
    task todo item one thing time some""".split())
_KIND = frozenset("""survey form report assignment homework project quiz exam test essay demo meeting call application interview
    review email reply draft paper presentation""".split())


def _words(text: Any) -> list[str]:
    found = []
    for word in go_links.title_key(text).split():
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        found.append(word)
    return found


def match_rows(thing: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The open rows the thing names, in the list's order. Every distinctive word of the thing (not a joining word, not a kind word
    such as survey or demo) must be in the row's title; a thing of kind words only needs them all. A row whose content words are
    exactly the thing's wins alone."""
    wanted = [word for word in _words(thing) if word not in _STOP]
    if not wanted or not any(len(word) >= 3 for word in wanted):
        return []
    distinct = [word for word in wanted if word not in _KIND]
    need = set(distinct or wanted)
    found = []
    for row in rows:
        have = set(_words(row.get("text", "")))
        if need <= have and (not distinct or have & set(wanted)):
            found.append(row)
    if len(found) > 1:
        exact = [row for row in found if {word for word in _words(row.get("text", "")) if word not in _STOP} == set(wanted)]
        if len(exact) == 1:
            return exact
    return found


# ---- the time ----------------------------------------------------------------------------------------------------------------

PASSED = "That time has passed"
NOT_HALF = "I book on the hour or the half hour: say 8 or 8:30"
OUTSIDE = "I only book between 7 AM and 11 PM"
TOO_FAR = "I only book the next 7 days"
UNSURE = "I could not tell what time that is"
NEEDS_TIME = "What time? Say, for example, tomorrow at 2 PM"
LATE_TONIGHT = "Tonight is too late for that: say tomorrow"


@dataclass(frozen=True)
class Resolved:
    """What a time comes to: ``at`` (a naive wall time), or ``word`` (a board Later choice: "tonight", "tomorrow", "weekend"), or
    ``error`` (a short line: nothing is done)."""

    at: datetime | None = None
    word: str = ""
    error: str = ""


def _readings(clock: _Clock, part: str, day: str, ahead: Any) -> list[tuple[int, int]]:
    """The (hour, minute) a clock may mean on ``day``. A part of the day settles an hour; today, the bare hour's readings in order
    (``ahead`` picks the first to come); another day, the one reading 7-11 AM, 12 noon, 1-6 PM."""
    if part:
        fitted = _with_part(clock, part)
        return [(fitted.hour, fitted.minute)] if fitted is not None else []
    if clock.explicit:
        return [(clock.hour, clock.minute)]
    if day in ("", "today"):
        return list(clock.readings())
    hour = clock.hour
    chosen = hour if 7 <= hour <= 11 else 12 if hour == 12 else hour % 12 + 12
    return [(chosen, clock.minute)]


def _weekend_day(today: date, moment: time, now: datetime) -> date | None:
    """The next Saturday or Sunday (from today on) whose ``moment`` is still to come."""
    for ahead in range(8):
        day = today + timedelta(days=ahead)
        if day.weekday() >= 5 and datetime.combine(day, moment) > now:
            return day
    return None


def resolve_when(when: When | None, now: datetime, *, need_time: bool) -> Resolved:
    """The time ``when`` comes to at ``now`` (a naive wall time in the calendar's zone). ``need_time``: Schedule (a day alone is
    not enough, but tonight is 7 PM and the weekend Saturday 10 AM; else "What time?"); Later takes a bare day as the board's own
    choice (tonight, tomorrow 9 AM, the weekend) and nothing said as tonight (tomorrow once tonight is not offered)."""
    today = now.date()
    when = when or When()
    day, part, clock = when.day, when.part, when.clock
    if clock is None and not part:
        if need_time:
            if day == "tonight":
                return _checked(datetime.combine(today, next_up_time.TONIGHT_AT), now)
            if day != "weekend":
                return Resolved(error=NEEDS_TIME)
            found = _weekend_day(today, WEEKEND_AT, now)
            return _checked(datetime.combine(found, WEEKEND_AT), now) if found is not None else Resolved(error=TOO_FAR)
        if day == "tonight":
            return Resolved(word=next_up_time.TONIGHT) if now.hour < next_up_time.TONIGHT_UNTIL_HOUR \
                else Resolved(error=LATE_TONIGHT)
        if day in ("weekend", "tomorrow"):
            return Resolved(word=next_up_time.WEEKEND if day == "weekend" else next_up_time.TOMORROW)
        if day != "weekday":
            return Resolved(word=next_up_time.TONIGHT if now.hour < next_up_time.TONIGHT_UNTIL_HOUR else next_up_time.TOMORROW)
        clock = _Clock(next_up_time.TOMORROW_AT.hour, 0, True)           # "postpone it to Friday": 9 AM that day
    if day == "tonight" and not part:
        part = "evening"
    if clock is None:
        clock, part = _Clock(DEFAULT_HOUR[part], 0, True), ""
    readings = _readings(clock, part, day, None)
    if not readings:
        return Resolved(error=UNSURE)
    if day == "weekend":
        moment = time(*readings[0])
        found = _weekend_day(today, moment, now)
        return _checked(datetime.combine(found, moment), now) if found is not None else Resolved(error=TOO_FAR)
    if day == "weekday":
        moment = time(*readings[0])
        at = datetime.combine(today + timedelta(days=(when.weekday - today.weekday()) % 7), moment)
        return _checked(at if at > now else at + timedelta(days=7), now)
    tomorrow = today + timedelta(days=1)
    for target in ([tomorrow] if day == "tomorrow" else [today] if day in ("today", "tonight") else [today, tomorrow]):
        for hour, minute in readings:
            at = datetime.combine(target, time(hour, minute))
            if at > now:
                return _checked(at, now)
    return Resolved(error=PASSED)


def _checked(at: datetime, now: datetime) -> Resolved:
    """``at`` as the board's picker takes a time, or the line that says why not."""
    if at <= now:
        return Resolved(error=PASSED)
    if at.minute % next_up_time.STEP_MIN or at.second:
        return Resolved(error=NOT_HALF)
    if not datetime.combine(at.date(), next_up_time.PICK_FIRST) <= at <= datetime.combine(at.date(), next_up_time.PICK_LAST):
        return Resolved(error=OUTSIDE)
    if at.date() >= now.date() + timedelta(days=next_up_time.PICK_DAYS):
        return Resolved(error=TOO_FAR)
    return Resolved(at=at)


__all__ = ["DEFAULT_HOUR", "KIND_LATER", "KIND_SCHEDULE", "KIND_UNDO", "Resolved", "Said", "UNDO_S", "When", "match_rows", "parse",
           "resolve_when"]
