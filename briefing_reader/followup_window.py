"""The time words of a typed follow-up question ("who am I waiting on, last 3 weeks?"), read in code: no model,
no mail.

    window_days(text, now=None)      the number of days the words ask for (1..MAX_WINDOW_DAYS), or None when
                                     they name no time ("who am I waiting on?" keeps today's default)
    split_window(text, now=None)     (days or None, the text with the time phrase taken out)
    only_filler(text)                True when what is left holds only polite or "check my sent emails" words

Understood: "last|past|previous N days|weeks|months" (N a number, a word up to twelve, "a", "a couple of",
"a few"; "last week" is 7 days, "last month" 30), "this week" (since Monday), "this month" (since the 1st),
"since <weekday>", "since <month> <day>" / "since <day> <month>", "today", "yesterday". More than 90 days is 90.
Pure: ``now`` is the caller's clock (a naive or an aware datetime); nothing is logged.
"""

from __future__ import annotations

import re
from datetime import date, datetime

MAX_WINDOW_DAYS = 90

_WORD_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                 "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "couple of": 2, "a couple of": 2,
                 "few": 3, "a few": 3}
_UNIT_DAYS = {"day": 1, "week": 7, "month": 30}
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")
_MONTH_NAME = "(?P<month>" + "|".join(name + "|" + name[:3] + r"\.?" if name != "may" else name
                                      for name in _MONTHS) + ")"
_DAY_NUMBER = r"(?P<day>\d{1,2})(?:st|nd|rd|th)?"

_NUMBER = r"(?P<n>\d{1,3}|" + "|".join(sorted((re.escape(word) for word in _WORD_NUMBERS), key=len, reverse=True)) + ")"
_LAST_RE = re.compile(r"\b(?:(?:from|in|over|during|within|since)\s+)?(?:the\s+)?(?:last|past|previous)\s+(?:"
                      + _NUMBER + r"\s+)?(?P<unit>day|week|month)s?\b", re.IGNORECASE)
_THIS_RE = re.compile(r"\b(?:(?:from|in|during|since)\s+)?this\s+(?P<unit>week|month)\b", re.IGNORECASE)
_SINCE_WEEKDAY_RE = re.compile(r"\bsince\s+(?:last\s+)?(?P<weekday>" + "|".join(_WEEKDAYS) + r")\b", re.IGNORECASE)
_SINCE_DATE_RE = (re.compile(r"\bsince\s+" + _MONTH_NAME + r"\s+" + _DAY_NUMBER + r"\b", re.IGNORECASE),
                  re.compile(r"\bsince\s+(?:the\s+)?" + _DAY_NUMBER + r"\s+(?:of\s+)?" + _MONTH_NAME + r"(?![a-z])",
                             re.IGNORECASE))
_YESTERDAY_RE = re.compile(r"\byesterday\b", re.IGNORECASE)
_TODAY_RE = re.compile(r"\b(?:from\s+|since\s+|during\s+)?today\b", re.IGNORECASE)

# Words that may stay around a time phrase without changing what is asked ("check my sent emails ...").
_FILLER = frozenset({"check", "look", "at", "in", "through", "into", "search", "scan", "go", "my", "sent", "email",
                     "emails", "e-mail", "e-mails", "mail", "mails", "inbox", "message", "messages", "threads",
                     "thread", "from", "the", "over", "for", "within", "during", "please", "now", "and", "on",
                     "only", "just", "of", "also", "sir", "jarvis", "thanks", "thank", "you", "me", "so", "that",
                     "just", "to", "see", "show", "tell", "s", "about", "with"})
_POLITE = frozenset({"please", "now", "sir", "jarvis", "thanks", "thank", "you"})


def _clean(value: object) -> str:
    return " ".join(str(value or "").replace("\u2019", "'").split())


def _today(now: datetime | None) -> date:
    return (now or datetime.now()).date()


def _cap(days: int) -> int:
    return max(1, min(MAX_WINDOW_DAYS, int(days)))


def _month_number(name: str) -> int:
    key = name.casefold().rstrip(".")
    for number, full in enumerate(_MONTHS, start=1):
        if key == full or key == full[:3]:
            return number
    return 0


def split_window(text: str, now: datetime | None = None) -> tuple[int | None, str]:
    """(the days the time words ask for, ``text`` without that phrase); (None, text) when there is none."""
    words = _clean(text)
    today = _today(now)
    found = _LAST_RE.search(words)
    if found:
        raw = (found.group("n") or "1").casefold()
        count = int(raw) if raw.isdigit() else _WORD_NUMBERS.get(raw, 1)
        return _cap(max(1, count) * _UNIT_DAYS[found.group("unit").casefold()]), _cut(words, found)
    found = _SINCE_WEEKDAY_RE.search(words)
    if found:
        target = _WEEKDAYS.index(found.group("weekday").casefold())
        return _cap(((today.weekday() - target) % 7 or 7) + 1), _cut(words, found)
    for pattern in _SINCE_DATE_RE:
        found = pattern.search(words)
        if found:
            month, day = _month_number(found.group("month")), int(found.group("day"))
            try:
                start = date(today.year, month, day)
                if start > today:
                    start = date(today.year - 1, month, day)
            except ValueError:
                continue
            return _cap((today - start).days + 1), _cut(words, found)
    found = _THIS_RE.search(words)
    if found:
        return _cap(today.weekday() + 1 if found.group("unit").casefold() == "week" else today.day), _cut(words, found)
    found = _YESTERDAY_RE.search(words)
    if found:
        return 2, _cut(words, found)
    found = _TODAY_RE.search(words)
    if found:
        return 1, _cut(words, found)
    return None, words


def _cut(words: str, found: re.Match[str]) -> str:
    return " ".join((words[:found.start()] + " " + words[found.end():]).split())


def window_days(text: str, now: datetime | None = None) -> int | None:
    """The days the time words of ``text`` ask for (1..90), or None when it names no time."""
    return split_window(text, now)[0]


def only_filler(text: str, *, polite_only: bool = False) -> bool:
    """True when ``text`` holds nothing but filler words (``polite_only``: only "please", "now", ...)."""
    allowed = _POLITE if polite_only else _FILLER
    return all(token in allowed for token in re.findall(r"[a-z0-9'-]+", _clean(text).casefold()))
