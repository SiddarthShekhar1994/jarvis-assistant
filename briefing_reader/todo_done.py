"""The to-dos the owner ticked on the board that have no card to keep it: ``%LOCALAPPDATA%\\briefing-reader\\todo_done.json``
(no Qt; standard library only).

``{"version": 1, "done": {"dl-0123456789ab": {"at": "2026-11-30T09:15:00-08:00"}}}``: a deadline row (the briefing page's
Deadlines section or a calendar event named like one, agenda.merge_deadlines) has no action id, so a tick on it is kept
here under its agenda.deadline_key (its due day and its title). The to-do frame (board.frames.from_todos) shows a key
in this list as a done row, so the tick stays through every rescan of the page and the calendar. A Todo card's tick is
the card's own: actions.ActionStore (STATUS_DONE), never this file.

``TodoDoneStore(path, clock=None)``
    ``set(key, done)`` ticks or un-ticks a key (True when written; False: a key that is not a deadline's, or the file
    could not be written - the tick is kept in memory for this run), ``is_done(key)``, ``keys()`` (every key done now)
    and ``len()``. Entries older than PRUNE_DAYS (the deadline is long past by then) are dropped, and at most MAX_DONE are
    kept (the oldest go first). A missing, corrupt or unreadable file counts as empty (a ticked row shows open again:
    harmless). Every change reads the file first and writes it back atomically (lock, temporary file, fsync,
    atomic.replace), LF, ASCII.

Logs hold counts only: never a title, a key or a time.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from pathlib import Path

from . import atomic

logger = logging.getLogger(__name__)

TODO_DONE_FILE = "todo_done.json"
VERSION = 1
PRUNE_DAYS = 30
MAX_DONE = 200
_KEY_RE = re.compile(r"dl-[0-9a-f]{12}")        # agenda.deadline_key's shape (agenda.DEADLINE_KEY_PREFIX)


def _local_now() -> datetime:
    return datetime.now().astimezone()


def _aware(moment: datetime) -> datetime:
    return moment if moment.utcoffset() is not None else moment.astimezone()


def done_keys(host: object) -> frozenset[str]:
    """The keys ticked now, from ``host``'s list (its ``_todo_done``); none when it has none or it can't be read."""
    store = getattr(host, "_todo_done", None)
    try:
        return store.keys() if store is not None else frozenset()
    except Exception:  # noqa: BLE001 - a list that can't be read: nothing is ticked
        return frozenset()


def valid_key(key: object) -> bool:
    """A deadline's key (agenda.deadline_key): "dl-" and 12 lowercase hex characters."""
    return isinstance(key, str) and _KEY_RE.fullmatch(key) is not None


class TodoDoneStore:
    """See the module doc. Safe to call from any thread."""

    def __init__(self, path: Path, *, clock: Callable[[], datetime] | None = None) -> None:
        self.path = Path(path)
        self._clock = clock or _local_now
        self._lock = threading.Lock()
        self._entries: dict[str, str] = _load(self.path)

    def __len__(self) -> int:
        return len(self.keys())

    def set(self, key: str, done: bool) -> bool:
        """Tick (``done``) or un-tick ``key``; True when it was written to the file."""
        if not valid_key(key):
            return False
        now = _aware(self._clock())
        with self._lock:
            if done:                                 # (memory is the truth: the file is never merged back over it)
                self._entries[key] = now.isoformat(timespec="seconds")
            else:
                self._entries.pop(key, None)
            self._prune_locked(now)
            return _write(self.path, self._entries)

    def is_done(self, key: str) -> bool:
        return key in self.keys()

    def keys(self) -> frozenset[str]:
        """Every key ticked and not older than PRUNE_DAYS."""
        cutoff = _aware(self._clock()) - timedelta(days=PRUNE_DAYS)
        with self._lock:
            entries = dict(self._entries)
        return frozenset(key for key, at in entries.items() if _newer(at, cutoff))

    def _prune_locked(self, now: datetime) -> None:
        cutoff = now - timedelta(days=PRUNE_DAYS)
        for key in [key for key, at in self._entries.items() if not _newer(at, cutoff)]:
            del self._entries[key]
        while len(self._entries) > MAX_DONE:
            oldest = min(self._entries, key=lambda item: (self._entries[item], item))
            del self._entries[oldest]


def _newer(at: str, cutoff: datetime) -> bool:
    try:
        return _aware(datetime.fromisoformat(at)) >= cutoff
    except (TypeError, ValueError, OverflowError, OSError):   # (a hand-edited year-1 stamp: the entry is dropped)
        return False


def _load(path: Path) -> dict[str, str]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError) as exc:
        logger.warning("Could not read %s (%s); no to-do is ticked", path.name, type(exc).__name__)
        return {}
    try:
        data = json.loads(text)
    except (ValueError, RecursionError, MemoryError) as exc:
        logger.warning("%s is not valid JSON (%s); no to-do is ticked", path.name, type(exc).__name__)
        return {}
    done = data.get("done") if isinstance(data, dict) else None
    if not isinstance(done, dict):
        logger.warning("%s is not a table of ticked to-dos; no to-do is ticked", path.name)
        return {}
    kept: dict[str, str] = {}
    for key, value in done.items():
        at = value.get("at") if isinstance(value, dict) else None
        if not valid_key(key) or not isinstance(at, str):
            continue
        try:
            datetime.fromisoformat(at)
        except ValueError:
            continue
        kept[key] = at
    return kept


def _write(path: Path, entries: Mapping[str, str]) -> bool:
    body = {key: {"at": at} for key, at in entries.items()}
    data = json.dumps({"version": VERSION, "done": body}, ensure_ascii=True, indent=1, sort_keys=True) + "\n"
    part: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, part = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
        with os.fdopen(fd, "w", encoding="ascii", newline="\n") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        atomic.replace(part, path)
        part = None
        return True
    except OSError as exc:
        logger.warning("Could not save %s (%s); the tick is kept for this run only", path.name,
                       exc.strerror or type(exc).__name__)
        return False
    finally:
        if part is not None:
            try:
                os.unlink(part)
            except OSError:
                pass


__all__ = ["MAX_DONE", "PRUNE_DAYS", "TODO_DONE_FILE", "TodoDoneStore", "done_keys", "valid_key"]
