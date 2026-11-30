"""The owner's answers about briefing items: ``%LOCALAPPDATA%\\briefing-reader\\briefing_prefs.json``.

    BriefingPrefs(path, max_entries=MAX_ENTRIES, clock=None)
        answer(key, label, verdict)   keep the owner's answer about one thing ("important", "not_important" or
                                      "done"); the same key again replaces it. The PrefEntry kept, or None (a bad
                                      verdict, a key with no words, a read-only file)
        verdict_for(text)             the verdict of the newest answer that matches ``text`` (an item's key or
                                      title), or None
        entry_for(text)               that answer itself (PrefEntry), or None
        entries()                     every answer, newest first
        forget(key) / clear()         remove one answer (True when there was one) / every answer
        prompt_lines(limit=60)        the answers as short lines for the rundown run's request (newest first)
    normalise_key(text)               "Acme Hackathon Round 2 submission (old date)" -> "acme hackathon round
                                      submission old date": lowercase, links, addresses, dates, times, numbers and
                                      punctuation removed, small words dropped, spaces collapsed
    match_tokens(key)                 the words of a key that matching uses (normalise_key's, without the generic
                                      task words such as "round", "submission", "final", "due", "reply")
    keys_match(first, second)         True when two keys mean the same thing (the rule below)
    prefs_path(data_dir)              <data dir>\\briefing_prefs.json

The matching rule: an answer matches an item when the answer's match tokens are a subset of the item's, or the
item's of the answer's, and the smaller set has at least 2 words; a key of a single word matches only that same
single word. So "done" on "Acme Hackathon Round 2 submission (old date)" (tokens "acme hackathon") also covers
"Acme Hackathon final submission", while "Example Corp" never matches "Example Labs".

The file: ``{"version": 1, "entries": [{"key", "label", "verdict", "at"}, ...]}``, newest first, at most
``max_entries`` (the oldest dropped), ASCII-escaped JSON with LF line ends, written through a temporary file, fsync
and atomic.replace. A missing file is empty. An unreadable, corrupt or wrong-shaped file makes the store read-only
for this run with no answers: it is never overwritten (logged without its content). A failed write keeps the change
for this run (``saved`` False).

Logs hold counts and verdict words only: never a key, a label or an item's text. Qt-free; standard library only.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from . import atomic

logger = logging.getLogger(__name__)

PREFS_FILE = "briefing_prefs.json"
FILE_VERSION = 1
MAX_ENTRIES = 500
MAX_FILE_BYTES = 1_000_000
LABEL_CAP = 160
KEY_WORDS_CAP = 12

VERDICT_IMPORTANT = "important"
VERDICT_NOT_IMPORTANT = "not_important"
VERDICT_DONE = "done"
VERDICTS = (VERDICT_IMPORTANT, VERDICT_DONE, VERDICT_NOT_IMPORTANT)
# The verdicts that take a thing off the briefing (an "important" one ranks it first instead).
DROP_VERDICTS = frozenset({VERDICT_DONE, VERDICT_NOT_IMPORTANT})

# Small words never kept in a key.
STOP_WORDS = frozenset({
    "a", "an", "the", "and", "or", "of", "for", "to", "in", "on", "at", "by", "with", "from", "about", "into",
    "your", "you", "my", "me", "his", "her", "their", "our", "is", "are", "was", "were", "be", "been", "it", "its",
    "this", "that", "these", "those", "as", "via", "per", "re", "fw", "fwd", "please", "pls", "just", "still",
})
# Task words that say what is due, not what it is about: kept in a key, left out when keys are matched.
GENERIC_WORDS = frozenset({
    "round", "submission", "submit", "submitted", "final", "deadline", "due", "draft", "reply", "replies", "rsvp",
    "application", "apply", "applied", "update", "updated", "reminder", "remind", "old", "date", "new", "today",
    "tomorrow", "tonight", "week", "weekend", "next", "last", "soon", "asap", "urgent", "action", "needed", "needs",
    "need", "follow", "followup", "up", "check", "info", "more", "starts", "start", "ends", "end", "opens", "closes",
    "am", "pm", "eod", "noon",
})
_MONTH_WORDS = frozenset({
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "january",
    "february", "march", "april", "june", "july", "august", "september", "october", "november", "december",
})
_DAY_WORDS = frozenset({
    "mon", "tue", "tues", "wed", "weds", "thu", "thur", "thurs", "fri", "sat", "sun", "monday", "tuesday",
    "wednesday", "thursday", "friday", "saturday", "sunday",
})
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_ADDRESS_RE = re.compile(r"[\w.!#$%&'*+/=?^`{|}~-]+@[\w-]+(?:\.[\w-]+)+")
_POSSESSIVE_RE = re.compile(r"['\u2019]s\b")
_NON_WORD_RE = re.compile(r"[\W_]+")

STATE_MISSING = "missing"
STATE_OK = "ok"
STATE_UNREADABLE = "unreadable"


def normalise_key(text: Any) -> str:
    """A thing's key: its words in lowercase, with links, addresses, dates, times, numbers, punctuation and small
    words removed and spaces collapsed (at most KEY_WORDS_CAP words). "" when no word is left."""
    if not isinstance(text, str):
        return ""
    plain = unicodedata.normalize("NFKC", text).casefold()
    plain = _URL_RE.sub(" ", plain)
    plain = _ADDRESS_RE.sub(" ", plain)
    plain = _POSSESSIVE_RE.sub("", plain)
    words: list[str] = []
    for word in _NON_WORD_RE.sub(" ", plain).split():
        if len(word) < 2 or any(char.isdigit() for char in word):
            continue
        if word in STOP_WORDS or word in _MONTH_WORDS or word in _DAY_WORDS:
            continue
        words.append(word)
        if len(words) >= KEY_WORDS_CAP:
            break
    return " ".join(words)


def match_tokens(key: str) -> frozenset[str]:
    """The words of ``key`` (normalised again) that matching compares: without the generic task words."""
    return frozenset(word for word in normalise_key(key).split() if word not in GENERIC_WORDS)


def tokens_match(first: frozenset[str], second: frozenset[str]) -> bool:
    """The matching rule on two token sets (see the module docs)."""
    if not first or not second:
        return False
    if first == second:
        return True
    smaller = first if len(first) <= len(second) else second
    return len(smaller) >= 2 and (first <= second or second <= first)


def keys_match(first: str, second: str) -> bool:
    """True when two keys (or titles) mean the same thing: tokens_match on their match tokens."""
    return tokens_match(match_tokens(first), match_tokens(second))


def prefs_path(data_dir: Path) -> Path:
    return Path(data_dir) / PREFS_FILE


@dataclass(frozen=True)
class PrefEntry:
    key: str
    label: str
    verdict: str
    at: str = ""

    def __repr__(self) -> str:   # never the key or the label
        return f"PrefEntry({self.verdict})"

    @property
    def tokens(self) -> frozenset[str]:
        return match_tokens(self.key)


class _Unreadable(Exception):
    """briefing_prefs.json is not a file Jarvis wrote (the reason is a fixed word)."""


def _clean_label(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    plain = "".join(char if unicodedata.category(char)[0] != "C" else " " for char in text)
    plain = " ".join(plain.split())
    return plain[:LABEL_CAP].rstrip()


def _entry_from(item: Any) -> PrefEntry:
    if not isinstance(item, dict):
        raise _Unreadable("entry")
    key, label, verdict, at = item.get("key"), item.get("label", ""), item.get("verdict"), item.get("at", "")
    if not isinstance(key, str) or not isinstance(label, str) or verdict not in VERDICTS or not isinstance(at, str):
        raise _Unreadable("entry")
    key = normalise_key(key)
    if not key:
        raise _Unreadable("key")
    return PrefEntry(key, _clean_label(label), verdict, at[:40])


def _parse(raw: bytes) -> list[PrefEntry]:
    try:
        text = raw.decode("utf-8-sig").replace("\r\n", "\n")
        data = json.loads(text)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise _Unreadable("json") from exc
    if not isinstance(data, dict) or data.get("version") != FILE_VERSION or not isinstance(data.get("entries"), list):
        raise _Unreadable("shape")
    entries: list[PrefEntry] = []
    seen: set[str] = set()
    for item in data["entries"]:
        entry = _entry_from(item)
        if entry.key not in seen:
            seen.add(entry.key)
            entries.append(entry)
    return entries


def _serialize(entries: Iterable[PrefEntry]) -> str:
    data = {"version": FILE_VERSION,
            "entries": [{"key": e.key, "label": e.label, "verdict": e.verdict, "at": e.at} for e in entries]}
    return json.dumps(data, ensure_ascii=True, indent=1) + "\n"


class BriefingPrefs:
    """The owner's answers about briefing items (briefing_prefs.json). Thread-safe; every change is written at once."""

    def __init__(self, path: Path, *, max_entries: int = MAX_ENTRIES,
                 clock: Callable[[], datetime] | None = None) -> None:
        self.path = Path(path)
        self.max_entries = max(1, int(max_entries))
        self._clock = clock or (lambda: datetime.now().astimezone())
        self._lock = threading.Lock()
        self._entries: list[PrefEntry] = []
        self.state = STATE_MISSING
        self.saved = True
        self._load()

    # ---- reading --------------------------------------------------------------------------------

    @property
    def read_only(self) -> bool:
        return self.state == STATE_UNREADABLE

    def entries(self) -> tuple[PrefEntry, ...]:
        """Every answer, newest first."""
        with self._lock:
            return tuple(self._entries)

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def entry_for(self, text: str) -> PrefEntry | None:
        """The newest answer that matches ``text`` (a key or a title), or None."""
        tokens = match_tokens(text)
        if not tokens:
            return None
        with self._lock:
            return next((entry for entry in self._entries if tokens_match(entry.tokens, tokens)), None)

    def verdict_for(self, text: str) -> str | None:
        """The verdict of the newest answer that matches ``text``, or None."""
        entry = self.entry_for(text)
        return entry.verdict if entry is not None else None

    def prompt_lines(self, limit: int = 60) -> tuple[str, ...]:
        """The answers for the rundown run's request, newest first: "<verdict>: <key> (<label>)"."""
        with self._lock:
            entries = self._entries[:max(0, int(limit))]
        lines = []
        for entry in entries:
            verdict = entry.verdict.replace("_", " ")
            label = f" ({entry.label})" if entry.label and normalise_key(entry.label) != entry.key else ""
            lines.append(f"{verdict}: {entry.key}{label}")
        return tuple(lines)

    # ---- changes --------------------------------------------------------------------------------

    def answer(self, key: str, label: str, verdict: str) -> PrefEntry | None:
        """Keep the owner's answer about one thing (newest first; the same key replaces its old answer; past
        ``max_entries`` the oldest goes). None when nothing was kept: a verdict not in VERDICTS, a key with no
        words, a read-only file."""
        if verdict not in VERDICTS:
            return None
        clean = normalise_key(key) or normalise_key(label)
        if not clean or self.read_only:
            if self.read_only:
                logger.info("Briefing answers: not kept (briefing_prefs.json is read-only this run)")
            return None
        entry = PrefEntry(clean, _clean_label(label), verdict, self._clock().isoformat(timespec="seconds"))
        with self._lock:
            self._entries = [entry, *(old for old in self._entries if old.key != clean)][:self.max_entries]
            count = len(self._entries)
            self._save()
        logger.info("Briefing answers: kept a %s answer (%d in all)", verdict, count)
        return entry

    def forget(self, key: str) -> bool:
        """Remove the answer kept under ``key`` (normalised). True when there was one."""
        clean = normalise_key(key)
        if not clean or self.read_only:
            return False
        with self._lock:
            kept = [entry for entry in self._entries if entry.key != clean]
            if len(kept) == len(self._entries):
                return False
            self._entries = kept
            self._save()
        logger.info("Briefing answers: one answer forgotten")
        return True

    def clear(self) -> bool:
        """Remove every answer. True when the file was written (or there was nothing to clear)."""
        if self.read_only:
            return False
        with self._lock:
            count = len(self._entries)
            self._entries = []
            ok = self._save()
        logger.info("Briefing answers: cleared (%d)", count)
        return ok

    # ---- the file -------------------------------------------------------------------------------

    def _load(self) -> None:
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                raise _Unreadable("size")
            raw = self.path.read_bytes()
        except FileNotFoundError:
            self.state = STATE_MISSING
            return
        except _Unreadable as exc:
            self._unreadable(str(exc))
            return
        except OSError as exc:
            self._unreadable(type(exc).__name__)
            return
        try:
            self._entries = _parse(raw)[:self.max_entries]
        except _Unreadable as exc:
            self._unreadable(str(exc))
            return
        self.state = STATE_OK
        logger.info("Briefing answers: %d kept", len(self._entries))

    def _unreadable(self, why: str) -> None:
        self.state = STATE_UNREADABLE
        self._entries = []
        logger.warning("Briefing answers: briefing_prefs.json could not be read (%s); none used, and the file is "
                       "left as it is", why)

    def _save(self) -> bool:
        """Write the answers (the lock is held). False (kept for this run only) when the write failed."""
        part: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, part = tempfile.mkstemp(prefix=f"{self.path.name}.", suffix=".tmp", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="ascii", newline="\n") as fh:
                fh.write(_serialize(self._entries))
                fh.flush()
                os.fsync(fh.fileno())
            atomic.replace(part, self.path)
            part = None
            self.state = STATE_OK
            self.saved = True
            return True
        except OSError as exc:
            logger.warning("Briefing answers: could not save briefing_prefs.json (%s); kept for this run only",
                           exc.strerror or type(exc).__name__)
            self.saved = False
            return False
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass
