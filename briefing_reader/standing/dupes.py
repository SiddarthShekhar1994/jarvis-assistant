"""The same to-do said again in other words (no Qt, nothing logged).

A deadlines agent read the same mails and calendar every run and proposed the same to-do again each time with a new
title ("Complete all course evaluations (5 classes)", then "Complete all 5 course evaluations (by 23:30)",
...): a card's key is its title and due, so each one was new and APPROVALS filled up with repeats (L-B5 of the
bug hunt of 2026-12-08). Here two to-dos are the same thing when they are due the same day and their titles share
most of their words.

    words(title)          the title's words that say what it is: lower case, no filler ("complete", "the", "by",
                          ...), no clock times ("23:30", "12pm")
    similar(a, b)         two titles say the same thing: more than half of all their words shared, or (three words or more)
                          four in five of the shorter one's words in the longer one
    same_thing(title, due, other_title, other_due)
                          the same to-do: the same due DAY (or neither has one) and similar titles
    twin_key(key, keys)   a key ("title|due", standing.agents) of an earlier proposal that is the same to-do
    twin_row(title, due, rows)
                          a To-do row ((title, due day) pairs) that is the same to-do
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_WORD_RE = re.compile(r"[0-9a-z][0-9a-z']*")
_CLOCK_RE = re.compile(r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|\b\d{1,2}:\d{2}\b")
FILLER = frozenset("""
    a an the and or of to for in on at by with from your my his her their our all any this that these those it its
    do does doing done complete completing finish finishing submit submitting take taking make making get getting
    send sending turn turning fill filling out up please due before after until today tonight tomorrow optional about
    date inferred check asap
    """.split())


def words(title: str) -> frozenset[str]:
    text = _CLOCK_RE.sub(" ", title.casefold().replace("'s ", " "))
    found = (word.strip("'") for word in _WORD_RE.findall(text))
    return frozenset(word for word in found if word and word not in FILLER)


def similar(a: str, b: str) -> bool:
    one, two = words(a), words(b)
    if not one or not two:
        return False
    shared = len(one & two)
    if shared * 2 > len(one | two):
        return True
    shorter = min(len(one), len(two))
    return shorter >= 3 and shared * 5 >= shorter * 4


def day_of(due: object) -> str:
    """"2026-12-07T23:30" / "2026-12-07" / a date -> "2026-12-07"; nothing -> ""."""
    text = str(due or "").strip()
    return text[:10] if re.match(r"\d{4}-\d{2}-\d{2}", text) else ""


def same_thing(title: str, due: object, other_title: str, other_due: object) -> bool:
    return day_of(due) == day_of(other_due) and similar(title, other_title)


def split_key(key: str) -> tuple[str, str]:
    title, _bar, due = key.rpartition("|")
    return (title, due) if _bar else (key, "")


def twin_key(key: str, keys: Iterable[str]) -> str:
    """The first of ``keys`` that is the same to-do as ``key`` (not ``key`` itself); "" none. A reply's key
    ("account|message id") never matches: its "title" is an account name and its due a message id, not a day."""
    title, due = split_key(key)
    if not day_of(due) and due:
        return ""
    for other in keys:
        if other == key:
            continue
        other_title, other_due = split_key(other)
        if (day_of(other_due) or not other_due) and same_thing(title, due, other_title, other_due):
            return other
    return ""


def twin_row(title: str, due: object, rows: Iterable[tuple[str, object]]) -> str:
    """The title of the first To-do row that is the same to-do; "" none."""
    for row_title, row_due in rows:
        if same_thing(title, due, row_title, row_due):
            return row_title
    return ""


__all__ = ["FILLER", "day_of", "same_thing", "similar", "split_key", "twin_key", "twin_row", "words"]
