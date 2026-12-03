"""What Jarvis did on its own, and which cards the owner has already been shown (the "less friction" work, part 2; no Qt,
standard library + Jarvis's own modules).

One small file in the app's data folder, ``autonomy_log.json`` (written whole and atomically, LF, ascii):

    {"version": 1,
     "done": {card id: {"kind": "calendar" | "rsvp" | ..., "at": ISO time, "title": text, "undone": bool,
                         "failed": bool}},
     "seen": {card id: ISO time of the first run that showed it}}

``done``  every card Jarvis carried out by itself (calendar_auto.py), once and for good: an entry stays after the card
          was decided, so one card is never done twice, and an entry the owner undid (``undone``) is never done again
          behind their back (its card ends as a decline, stamped UNDONE: ui._ca_undone). ``failed``: the call did not go through (the card then
          shows its error and waits for a click, as ever). Kept KEEP_DAYS days. It is generic on purpose: a later
          part lists it as "Done on my own today", and the next kinds (settings, meetings) write to it the same way.
``seen``  the first time a card was shown on the Approvals list, by its id: an "Open" hand-off card retires a day after
          that (``retired``) and a briefing run that brings only cards shown before stays quiet (``repeat``). Kept
          KEEP_DAYS days.

``title`` is kept in memory and in the file (the card's own title, for the owner's list) and is NEVER logged. Logs hold
ids, kinds and counts only.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from . import atomic

logger = logging.getLogger(__name__)

LOG_FILE = "autonomy_log.json"
VERSION = 1
KEEP_DAYS = 30
MAX_ENTRIES = 1000
OPEN_RETIRE_AFTER = timedelta(hours=24)       # an Open card first shown longer ago than this is no longer shown


def _aware(moment: datetime) -> datetime:
    return moment if moment.utcoffset() is not None else moment.astimezone()


@dataclass(frozen=True)
class Done:
    key: str                 # the card's id
    kind: str                # autonomy.KINDS word
    at: datetime
    title: str               # memory and file only, never logged
    undone: bool = False
    failed: bool = False


class Log:
    """The file above, kept in memory. Used on the app's thread only."""

    def __init__(self, directory: Path) -> None:
        self.path = Path(directory) / LOG_FILE
        self.done: dict[str, Done] = {}
        self.seen: dict[str, datetime] = {}
        self._load()

    # ---- what Jarvis did ------------------------------------------------------------------------

    def get(self, key: str) -> Done | None:
        return self.done.get(key)

    def record(self, key: str, kind: str, title: object, now: datetime) -> Done:
        """Jarvis is carrying ``key`` out now. Written before the call, so a crash or a failure never lets it go twice."""
        entry = Done(key, kind, _aware(now), str(title or "")[:300])
        self.done[key] = entry
        self._trim(now)
        self._save()
        return entry

    def mark_undone(self, key: str) -> bool:
        """The owner took it back: never done by itself again. False when Jarvis never did this card."""
        entry = self.done.get(key)
        if entry is None:
            return False
        if not entry.undone:
            self.done[key] = Done(entry.key, entry.kind, entry.at, entry.title, True, entry.failed)
            self._save()
        return True

    def mark_failed(self, key: str) -> None:
        entry = self.done.get(key)
        if entry is not None and not entry.failed:
            self.done[key] = Done(entry.key, entry.kind, entry.at, entry.title, entry.undone, True)
            self._save()

    def today(self, now: datetime) -> list[Done]:
        """What Jarvis did on its own since the start of ``now``'s day, newest first (not the failed ones)."""
        moment = _aware(now)
        start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
        return sorted((entry for entry in self.done.values() if entry.at >= start and not entry.failed),
                      key=lambda entry: entry.at, reverse=True)

    # ---- which cards were shown ------------------------------------------------------------------

    def first_seen(self, key: str) -> datetime | None:
        return self.seen.get(key)

    def see(self, keys: Iterable[str], now: datetime) -> int:
        """Remember the first time each of ``keys`` was shown (a key already known keeps its time). The number of new keys."""
        moment = _aware(now)
        fresh = [key for key in keys if isinstance(key, str) and key and key not in self.seen]
        if not fresh:
            return 0
        for key in fresh:
            self.seen[key] = moment
        self._trim(now)
        self._save()
        return len(fresh)

    def retired(self, key: str, now: datetime) -> bool:
        """An "Open" card first shown more than 24 hours ago (the caller asks only for undecided Open cards)."""
        first = self.seen.get(key)
        return first is not None and _aware(now) - first > OPEN_RETIRE_AFTER

    # ---- the file --------------------------------------------------------------------------------

    def _trim(self, now: datetime) -> None:
        cutoff = _aware(now) - timedelta(days=KEEP_DAYS)
        for key in [k for k, entry in self.done.items() if entry.at < cutoff]:
            del self.done[key]
        for key in [k for k, at in self.seen.items() if at < cutoff]:
            del self.seen[key]
        if len(self.done) > MAX_ENTRIES:
            for entry in sorted(self.done.values(), key=lambda e: e.at)[:len(self.done) - MAX_ENTRIES]:
                del self.done[entry.key]
        if len(self.seen) > MAX_ENTRIES:
            for key in sorted(self.seen, key=lambda k: self.seen[k])[:len(self.seen) - MAX_ENTRIES]:
                del self.seen[key]

    def _load(self) -> None:
        try:
            text = self.path.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            return
        except (OSError, UnicodeError) as exc:
            logger.warning("Could not read %s (%s); it is ignored", LOG_FILE, type(exc).__name__)
            return
        try:
            data = json.loads(text)
        except (ValueError, RecursionError, MemoryError):
            logger.warning("%s is not valid JSON; it is ignored", LOG_FILE)
            return
        if not isinstance(data, dict) or data.get("version") != VERSION:
            logger.warning("%s is not a file of this version; it is ignored", LOG_FILE)
            return
        done, seen = data.get("done"), data.get("seen")
        for key, item in (done.items() if isinstance(done, dict) else ()):
            if not isinstance(key, str) or not isinstance(item, dict):
                continue
            try:
                at = _aware(datetime.fromisoformat(item["at"]))
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
            title, kind = item.get("title"), item.get("kind")
            self.done[key] = Done(key, kind if isinstance(kind, str) else "", at, title if isinstance(title, str) else "",
                                  item.get("undone") is True, item.get("failed") is True)
        for key, stamp in (seen.items() if isinstance(seen, dict) else ()):
            try:
                self.seen[key] = _aware(datetime.fromisoformat(stamp))
            except (TypeError, ValueError, OverflowError, OSError):
                continue

    def _save(self) -> bool:
        done = {key: {"kind": e.kind, "at": e.at.isoformat(timespec="seconds"), "title": e.title, "undone": e.undone,
                      "failed": e.failed} for key, e in self.done.items()}
        seen = {key: at.isoformat(timespec="seconds") for key, at in self.seen.items()}
        text = json.dumps({"version": VERSION, "done": done, "seen": seen}, ensure_ascii=True, indent=1,
                          sort_keys=True) + "\n"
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
            logger.warning("Could not save %s (%s); it is kept for this run only", LOG_FILE,
                           exc.strerror or type(exc).__name__)
            return False
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass
