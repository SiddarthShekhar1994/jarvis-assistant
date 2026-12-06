"""The owner's own rules, taught in plain words ("teach by correcting", chief of staff part E1; no Qt, standard library +
Jarvis's own modules).

"never book my mornings", "always file mail from Shopfast", "don't suggest gym blocks": a sentence the owner types or says
becomes a saved rule AT ONCE, said back in plain words with an Undo, and listed on Approvals (What I do on my own, each with
Remove). ``parse(sentence)`` is DETERMINISTIC: no model, no network, nothing but the owner's own words. It returns

    a ``Rule``       one of the fixed shapes below
    a ``Refusal``    the sentence would WIDEN what reaches other people ("always reply yes to Sam"): "That reaches other
                     people, so it stays your click." Nothing is saved
    None             not a rule at all ("never mind", "always on time?", "don't forget to email Sam", every question): the
                     words go on to Ask exactly as before

The fixed shapes (a rule can only NARROW what Jarvis does on its own, or file mail, which is the owner's own and undoable):

    calendar   a window nothing is put on the owner's calendar in: "never book my mornings" (before 12 PM), "... evenings"
               (from 6 PM), "... before 10", "... after 6 pm", "... on weekends", "... on Fridays" (days alone, or with a
               time of day: "on Friday mornings")
    keep       "never file / archive mail from X": the morning inbox run leaves X's mail alone
    file       "always file / archive mail from X": the morning inbox run files it (the usual gates and 7-day Undo hold)
    urgent     "anything / mail from X is urgent", "always flag X": starred and first in the digest
    stop       "don't / stop suggest(ing) X": a card whose title holds every word of X is left out of the list, as a stopped
               kind group is (trust.py)

X is an address, a domain, or a word of the sender's display name (compared without case). Rules never come from mail, pages
or a model's suggestion.

``Store(directory)``: ``owner_rules.json`` in the app's data folder, written whole and atomically (LF, ascii, version 1); a
file that is not valid is empty. ``add`` (dedupes: the stored rule comes back, with its own id when it was there already),
``remove``, ``restore`` (Undo), ``rules``, and the questions the parts that obey rules ask: ``blocks_calendar(start, end)``,
``blocks_day(day)``, ``keep_sender(address)``, ``file_sender``, ``urgent_sender``, ``stops(title)``. ``active(cfg)``:
``[autonomy] enabled`` and ``rules``.

Logs hold ids and shapes only: never the sentence, a sender, a title or words.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from email.utils import parseaddr
from pathlib import Path
from typing import Any

from . import atomic

logger = logging.getLogger(__name__)

FILE = "owner_rules.json"
VERSION = 1
MAX_RULES = 100
SENTENCE_CAP = 300

CALENDAR, KEEP, FILE_SHAPE, URGENT, STOP = "calendar", "keep", "file", "urgent", "stop"
SHAPES = (CALENDAR, KEEP, FILE_SHAPE, URGENT, STOP)
ADDRESS, DOMAIN, NAME = "address", "domain", "name"
WIDENING_TEXT = "That reaches other people, so it stays your click."
DAY = 1440
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def active(cfg: Any) -> bool:
    """``[autonomy] rules`` and the master switch are both on (a config without the table: on)."""
    table = getattr(cfg, "autonomy", None)
    if table is None:
        return True
    return bool(getattr(table, "enabled", True)) and bool(getattr(table, "rules", True))


# --------------------------------------------------------------------------
# What a rule is
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Rule:
    id: str
    shape: str
    days: tuple[int, ...] = ()       # calendar: weekdays 0 (Monday) .. 6; () = every day
    start: int = 0                   # calendar: the window's first minute of the day
    end: int = DAY                   # calendar: the window's end (exclusive)
    who: str = ""                    # keep / file / urgent: the sender; stop: the words
    how: str = ""                    # keep / file / urgent: ADDRESS, DOMAIN or NAME
    label: str = ""                  # the owner's wording of ``who`` ("my landlord"), for saying it back

    def __repr__(self) -> str:       # never the words
        return f"Rule({self.id}, {self.shape})"

    @property
    def key(self) -> tuple:
        """What makes two rules the same rule."""
        return (self.shape, self.days, self.start, self.end, self.who.casefold(), self.how)

    @property
    def short(self) -> str:
        """The rule in a few plain words, for a card's line and the list: "nothing on your calendar before 12 PM"."""
        shown = self.label or self.who
        if self.shape == CALENDAR:
            return "nothing on your calendar" + _when(self)
        if self.shape == KEEP:
            return f"never file mail from {shown}"
        if self.shape == FILE_SHAPE:
            return f"always file mail from {shown}"
        if self.shape == URGENT:
            return f"mail from {shown} is urgent"
        return f"don't suggest {shown}"

    @property
    def said(self) -> str:
        """The rule said back to the owner."""
        shown = self.label or self.who
        if self.shape == CALENDAR:
            return f"I won't put anything on your calendar{_when(self)}."
        if self.shape == KEEP:
            return f"I'll never file mail from {shown}."
        if self.shape == FILE_SHAPE:
            return f"I'll always file mail from {shown}."
        if self.shape == URGENT:
            return f"I'll treat mail from {shown} as urgent."
        return f"I won't suggest {shown} any more."


@dataclass(frozen=True)
class Refusal:
    text: str = WIDENING_TEXT

    def __repr__(self) -> str:
        return "Refusal()"


def _clock(minute: int) -> str:
    hour, rest = divmod(minute % DAY, 60)
    word = "AM" if hour < 12 else "PM"
    hour = hour % 12 or 12
    return f"{hour}:{rest:02d} {word}" if rest else f"{hour} {word}"


def _days_text(days: tuple[int, ...]) -> str:
    if not days:
        return ""
    if days == (5, 6):
        return "on weekends"
    if days == (0, 1, 2, 3, 4):
        return "on weekdays"
    names = [_DAYS[day].capitalize() + "s" for day in days]
    return "on " + (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1])


def _window_text(start: int, end: int) -> str:
    if start <= 0 and end >= DAY:
        return ""
    if start <= 0:
        return f"before {_clock(end)}"
    if end >= DAY:
        return f"after {_clock(start)}"
    return f"between {_clock(start)} and {_clock(end)}"


def _when(rule: Rule) -> str:
    words = " ".join(part for part in (_days_text(rule.days), _window_text(rule.start, rule.end)) if part)
    return f" {words}" if words else ""


# --------------------------------------------------------------------------
# Reading the owner's sentence (pure)
# --------------------------------------------------------------------------

_LEAD = r"(?:(?:hey\s+)?jarvis[,:]?\s+)?(?:please\s+)?"
_NEG = r"(?:never|don'?t|do\s+not|stop)(?:\s+ever)?"
_NO = r"(?:never|don'?t|do\s+not)(?:\s+ever)?"
_MAIL = r"(?:(?:any|all|my|the)\s+)?(?:mail|e-?mails?|messages?|newsletters?)"
_VERBS_WIDE = (r"send(?:s|ing)?|repl(?:y|ies|ying)|respond(?:s|ing)?|accept(?:s|ing)?|rsvp(?:s|ing)?|invit(?:e|es|ing)"
               r"|unsubscribe|delet(?:e|es|ing)|pay(?:s|ing)?|shar(?:e|es|ing)|cancel(?:s|ling|ing)?|forward(?:s|ing)?")
_WIDEN_RE = re.compile(r"\b(?:always|automatically|auto|every\s+time|whenever|from\s+now\s+on)\b.*\b(?:" + _VERBS_WIDE
                       + r")\b|\bauto[- ](?:" + _VERBS_WIDE + r")\b"
                       r"|\b" + _NO + r"\s+(?:ask|asking|check|checking|wait|waiting)\b.*\b(?:" + _VERBS_WIDE + r")\b",
                       re.IGNORECASE)
_CAL_RE = re.compile(rf"{_LEAD}{_NO}\s+(?:book|schedule|put|add|place|plan|set\s+up|create|make)\s+(?P<rest>.+)",
                     re.IGNORECASE)
_FILLER_RE = re.compile(r"\b(?:anything|everything|something|events?|meetings?|stuff|things?|appointments?|blocks?|me"
                        r"|for\s+me|(?:on|in|into|to|onto)\s+(?:my|the)\s+calendar|my\s+calendar|please|ever|else)\b",
                        re.IGNORECASE)
_DAY_RE = re.compile(r"\b(weekends?|weekdays?|mondays?|tuesdays?|wednesdays?|thursdays?|fridays?|saturdays?|sundays?)\b")
_PART_RE = re.compile(r"\b(mornings?|afternoons?|evenings?)\b")
_TIME = r"(?:noon|midnight|(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>[ap]\.?m\.?)?)"
_BOUND_RE = re.compile(r"\b(?P<way>before|after)\s+" + _TIME + r"(?![\d:])")
_CONNECTORS = frozenset({"on", "in", "during", "at", "my", "the", "every", "each", "of", "and", "is", "are", "any", "all",
                         "a", "an", "to", "than", "early", "late", "day", "days", "i", "it"})
_KEEP_RE = re.compile(rf"{_LEAD}{_NEG}\s+(?:file|filing|archive|archiving|tidy|tidying)\s+(?:away\s+)?(?:{_MAIL}\s+)?"
                      r"from\s+(?P<who>.+)", re.IGNORECASE)
_FILE_RE = re.compile(rf"{_LEAD}always\s+(?:file|archive|tidy)\s+(?:away\s+)?(?:{_MAIL}\s+)?from\s+(?P<who>.+)",
                      re.IGNORECASE)
_URGENT_IS_RE = re.compile(rf"{_LEAD}(?:anything|everything|{_MAIL})\s+from\s+(?P<who>.+?)\s+is\s+(?:always\s+)?"
                           r"(?:urgent|important|a\s+priority)", re.IGNORECASE)
_URGENT_FLAG_RE = re.compile(rf"{_LEAD}always\s+(?:flag|star)\s+(?:{_MAIL}\s+from\s+)?(?P<who>.+?)"
                             r"(?:\s+as\s+(?:urgent|important))?", re.IGNORECASE)
_STOP_RE = re.compile(rf"{_LEAD}{_NEG}\s+suggest(?:ing)?\s+(?P<what>.+)", re.IGNORECASE)
_ADDRESS_RE = re.compile(r"[a-z0-9._%+'-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+")
_DOMAIN_RE = re.compile(r"@?([a-z0-9-]+(?:\.[a-z0-9-]+)+)")
_NAME_OK_RE = re.compile(r"[a-z0-9][a-z0-9 '&.-]*")
_NOT_A_SENDER = frozenset({"everyone", "everybody", "anyone", "anybody", "all", "everything", "anything", "people",
                           "them", "him", "her", "that", "this", "it", "me", "you", "us", "someone", "somebody"})
_NOT_A_THING = frozenset({"that", "this", "it", "those", "these", "things", "thing", "anything", "everything", "stuff",
                          "them", "any", "more", "again", "me", "to"})


def _plain(sentence: object) -> str:
    text = " ".join(str(sentence or "").split())
    return text[:SENTENCE_CAP + 1]


def parse(sentence: object) -> Rule | Refusal | None:
    """The rule the owner's sentence makes (see the module docstring), a Refusal, or None. Pure and deterministic."""
    text = _plain(sentence)
    if not text or len(text) > SENTENCE_CAP or text.endswith("?"):
        return None
    text = text.rstrip(".!").strip()
    if not text:
        return None
    if _WIDEN_RE.search(text):
        return Refusal()
    return _calendar(text) or _sender_rule(text) or _stop(text)


def _calendar(text: str) -> Rule | None:
    match = _CAL_RE.fullmatch(text)
    if match is None:
        return None
    rest = _FILLER_RE.sub(" ", match.group("rest").casefold())
    days: set[int] = set()
    for word in _DAY_RE.findall(rest):
        if word.startswith("weekend"):
            days.update((5, 6))
        elif word.startswith("weekday"):
            days.update(range(5))
        else:
            days.add(next(i for i, name in enumerate(_DAYS) if word.startswith(name)))
    rest = _DAY_RE.sub(" ", rest)
    parts = _PART_RE.findall(rest)
    rest = _PART_RE.sub(" ", rest)
    bounds = list(_BOUND_RE.finditer(rest))
    rest = _BOUND_RE.sub(" ", rest)
    if len(parts) + len(bounds) > 1:
        return None                                    # one window only: anything else goes to Ask
    if any(word not in _CONNECTORS for word in re.findall(r"[a-z0-9']+", rest)):
        return None                                    # words that are not about when: not a rule we can read
    start, end = 0, DAY
    if parts:
        start, end = {"morning": (0, 720), "afternoon": (720, 1020), "evening": (1080, DAY)}[parts[0].rstrip("s")]
    elif bounds:
        window = _bound(bounds[0])
        if window is None:
            return None
        start, end = window
    elif not days:
        return None
    return Rule(_new_id(), CALENDAR, tuple(sorted(days)), start, end)


def _bound(match: re.Match[str]) -> tuple[int, int] | None:
    """(start, end) of "before 10" / "after 6 pm" / "before noon"; None for a time that is not one."""
    way = match.group("way")
    text = match.group(0)
    if "noon" in text:
        minute = 720
    elif "midnight" in text:
        minute = 0 if way == "after" else DAY
    else:
        hour, extra = int(match.group("h")), int(match.group("m") or 0)
        meridiem = (match.group("ap") or "").replace(".", "")
        if hour > 24 or extra > 59 or (hour == 24 and extra):
            return None
        if meridiem:
            if not 1 <= hour <= 12:
                return None
            hour = hour % 12 + (12 if meridiem == "pm" else 0)
        elif way == "after" and 1 <= hour <= 11:
            hour += 12                                 # "after 6" means 6 in the evening
        minute = hour * 60 + extra
    if way == "before":
        return (0, minute) if 0 < minute <= DAY else None
    return (minute, DAY) if 0 <= minute < DAY else None


def _who(text: str) -> tuple[str, str, str] | None:
    """(who, how, label) from the words after "from": an address, a domain or a word of a name; None when it is no one in
    particular."""
    label = " ".join(text.strip().strip("\"'.!,;").split())
    lowered = label.casefold()
    if not lowered or len(lowered) > 80:
        return None
    if _ADDRESS_RE.fullmatch(lowered):
        return lowered, ADDRESS, label
    domain = _DOMAIN_RE.fullmatch(lowered)
    if domain:
        return domain.group(1), DOMAIN, label
    words = lowered.split()
    while words and words[0] in ("my", "the", "our", "any", "all"):
        words = words[1:]
    name = " ".join(words)
    if not 2 <= len(name) <= 40 or not _NAME_OK_RE.fullmatch(name) or name in _NOT_A_SENDER:
        return None
    return name, NAME, label


def _sender_rule(text: str) -> Rule | None:
    for shape, pattern in ((KEEP, _KEEP_RE), (FILE_SHAPE, _FILE_RE), (URGENT, _URGENT_IS_RE), (URGENT, _URGENT_FLAG_RE)):
        match = pattern.fullmatch(text)
        if match is None:
            continue
        who = _who(match.group("who"))
        if who is None:
            return None
        return Rule(_new_id(), shape, who=who[0], how=who[1], label=who[2])
    return None


def _stop(text: str) -> Rule | None:
    match = _STOP_RE.fullmatch(text)
    if match is None:
        return None
    what = " ".join(match.group("what").casefold().strip("\"'.!,; ").split())
    for tail in (" to me", " again", " any more", " anymore"):
        if what.endswith(tail):
            what = what[:-len(tail)].strip()
    words = re.findall(r"[a-z0-9']+", what)
    if not 2 <= len(what) <= 40 or not words or all(word in _NOT_A_THING for word in words):
        return None
    return Rule(_new_id(), STOP, who=" ".join(words), label=" ".join(words))


def _new_id() -> str:
    return "r" + uuid.uuid4().hex[:8]


# --------------------------------------------------------------------------
# The store
# --------------------------------------------------------------------------

def _tokens(text: str) -> set[str]:
    out = set()
    for word in re.findall(r"[a-z0-9']+", text.casefold()):
        out.add(word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word)
    return out


def _naive(moment: datetime) -> datetime:
    return moment.replace(tzinfo=None)


class Store:
    """The file above, kept in memory (any thread: one lock)."""

    def __init__(self, directory: Path) -> None:
        self.path = Path(directory) / FILE
        self._lock = threading.RLock()
        self._rules: list[Rule] = []
        self._load()

    # ---- the list ----------------------------------------------------------------------------------

    def rules(self) -> tuple[Rule, ...]:
        with self._lock:
            return tuple(self._rules)

    def __len__(self) -> int:
        with self._lock:
            return len(self._rules)

    def get(self, rule_id: str) -> Rule | None:
        with self._lock:
            return next((rule for rule in self._rules if rule.id == rule_id), None)

    def add(self, rule: Rule) -> Rule | None:
        """Keep ``rule``. The rule already kept that says the same comes back instead (``stored.id != rule.id`` then: nothing
        was added); None when the list is full."""
        with self._lock:
            same = next((kept for kept in self._rules if kept.key == rule.key), None)
            if same is not None:
                return same
            if len(self._rules) >= MAX_RULES:
                return None
            self._rules.append(rule)
            self._save()
        logger.info("Owner rules: %s added (%s)", rule.id, rule.shape)
        return rule

    def remove(self, rule_id: str) -> Rule | None:
        """Take a rule away (returned, for an Undo); None when there is no such rule."""
        with self._lock:
            kept = next((rule for rule in self._rules if rule.id == rule_id), None)
            if kept is None:
                return None
            self._rules.remove(kept)
            self._save()
        logger.info("Owner rules: %s removed (%s)", kept.id, kept.shape)
        return kept

    def restore(self, rule: Rule) -> bool:
        """Put a removed rule back. False when it is there already, one says the same, or the list is full."""
        with self._lock:
            if len(self._rules) >= MAX_RULES or any(kept.id == rule.id or kept.key == rule.key for kept in self._rules):
                return False
            self._rules.append(rule)
            self._save()
        logger.info("Owner rules: %s restored (%s)", rule.id, rule.shape)
        return True

    # ---- the questions -----------------------------------------------------------------------------

    def blocks_calendar(self, start: datetime, end: datetime | None = None) -> Rule | None:
        """The calendar rule a timed event from ``start`` to ``end`` (wall times in the calendar's zone) runs into, or None.
        An event with no end, or none after its start, counts as the minute it starts in."""
        first = _naive(start)
        last = _naive(end) if end is not None and end > start else first
        with self._lock:
            rules = [rule for rule in self._rules if rule.shape == CALENDAR]
        for rule in rules:
            day = first.date()
            while day <= last.date():
                if not rule.days or day.weekday() in rule.days:
                    begin = datetime.combine(day, datetime.min.time()) + timedelta(minutes=rule.start)
                    finish = datetime.combine(day, datetime.min.time()) + timedelta(minutes=rule.end)
                    if (first < finish and last > begin) or (last == first and begin <= first < finish):
                        return rule
                day += timedelta(days=1)
        return None

    def blocks_day(self, first: date, last: date | None = None) -> Rule | None:
        """The calendar rule an all-day event (``first``..``last``) runs into: only a rule for whole days (weekends,
        Fridays) holds a day; a time of day does not stop an all-day reminder."""
        with self._lock:
            rules = [rule for rule in self._rules if rule.shape == CALENDAR and rule.start <= 0 and rule.end >= DAY]
        last = last if last is not None and last >= first else first
        for rule in rules:
            day = first
            while day <= last:
                if not rule.days or day.weekday() in rule.days:
                    return rule
                day += timedelta(days=1)
        return None

    def keep_sender(self, address: str, name: str = "") -> Rule | None:
        return self._sender(KEEP, address, name)

    def file_sender(self, address: str, name: str = "") -> Rule | None:
        return self._sender(FILE_SHAPE, address, name)

    def urgent_sender(self, address: str, name: str = "") -> Rule | None:
        return self._sender(URGENT, address, name)

    def _sender(self, shape: str, address: str, name: str) -> Rule | None:
        shown, mail = parseaddr(str(address or ""))
        mail = (mail or str(address or "")).strip().casefold()
        words = _tokens(name or shown)
        domain = mail.rpartition("@")[2] if "@" in mail else ""
        with self._lock:
            rules = [rule for rule in self._rules if rule.shape == shape]
        for rule in rules:
            if rule.how == ADDRESS and mail and rule.who == mail:
                return rule
            if rule.how == DOMAIN and domain and (domain == rule.who or domain.endswith("." + rule.who)):
                return rule
            if rule.how == NAME and words and _tokens(rule.who) <= words:
                return rule
        return None

    def stops(self, title: str) -> Rule | None:
        """The "don't suggest" rule whose every word is in ``title``."""
        words = _tokens(str(title or ""))
        with self._lock:
            rules = [rule for rule in self._rules if rule.shape == STOP]
        return next((rule for rule in rules if _tokens(rule.who) and _tokens(rule.who) <= words), None)

    # ---- the file ----------------------------------------------------------------------------------

    def _load(self) -> None:
        try:
            text = self.path.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            return
        except (OSError, UnicodeError) as exc:
            logger.warning("Could not read %s (%s); it is ignored", FILE, type(exc).__name__)
            return
        try:
            data = json.loads(text)
        except (ValueError, RecursionError, MemoryError):
            logger.warning("%s is not valid JSON; it is ignored", FILE)
            return
        if not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("rules"), list):
            logger.warning("%s is not a file of this version; it is ignored", FILE)
            return
        for item in data["rules"]:
            rule = _rule_from(item)
            if rule is not None and all(rule.id != kept.id and rule.key != kept.key for kept in self._rules):
                self._rules.append(rule)
        del self._rules[MAX_RULES:]

    def _save(self) -> bool:
        body = [{"id": rule.id, "shape": rule.shape, "days": list(rule.days), "start": rule.start, "end": rule.end,
                 "who": rule.who, "how": rule.how, "label": rule.label} for rule in self._rules]
        text = json.dumps({"version": VERSION, "rules": body}, ensure_ascii=True, indent=1, sort_keys=True) + "\n"
        part: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, part = tempfile.mkstemp(prefix=f"{self.path.name}.", suffix=".tmp", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="ascii", newline="\n") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            atomic.replace(part, self.path)
            part = None
            return True
        except OSError as exc:
            logger.warning("Could not save %s (%s); it is kept for this run only", FILE,
                           exc.strerror or type(exc).__name__)
            return False
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass


def _int(value: Any, low: int, high: int, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return default
    return value


def _rule_from(item: Any) -> Rule | None:
    """One rule of the file, or None for an entry that is not a rule (it is left out, never repaired)."""
    if not isinstance(item, Mapping):
        return None
    rule_id, shape = item.get("id"), item.get("shape")
    if not isinstance(rule_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,20}", rule_id) or shape not in SHAPES:
        return None
    who, how, label = item.get("who"), item.get("how"), item.get("label")
    who = who.strip()[:80] if isinstance(who, str) else ""
    label = label.strip()[:80] if isinstance(label, str) else ""
    if shape == CALENDAR:
        days = item.get("days")
        days = tuple(sorted({day for day in days if isinstance(day, int) and not isinstance(day, bool)
                             and 0 <= day <= 6})) if isinstance(days, Sequence) and not isinstance(days, str) else ()
        start, end = _int(item.get("start"), 0, DAY - 1, 0), _int(item.get("end"), 1, DAY, DAY)
        if start >= end or (not days and start <= 0 and end >= DAY):
            return None
        return Rule(rule_id, shape, days, start, end)
    if not who:
        return None
    if shape == STOP:
        return Rule(rule_id, shape, who=who, label=label or who)
    if how not in (ADDRESS, DOMAIN, NAME):
        return None
    return Rule(rule_id, shape, who=who.casefold(), how=how, label=label or who)
