"""What the weekly review needs and Jarvis did not keep (weekly review part 1, "Ledgers"; no Qt, standard library only).

One small file in the app's data folder, ``week_ledger.json`` (written whole and atomically, LF, ascii, like todo_done.py and
autonomy_log.py):

    {"version": 1, "first": ISO time the ledger started,
     "ticks":   {ref: {"kind": "notion" | "deadline" | "card", "title": text, "at": ISO time}},
     "blocks":  {card id: {"ref": row ref, "title": text, "start": wall time, "end": wall time, "made_at": ISO time,
                           "status": "made" | "added" | "undone" | "failed" | "dropped"}},
     "history": {week start (YYYY-MM-DD): {count name: whole number}},
     "closed":  {week start (YYYY-MM-DD): ISO time the owner closed that week's review frame}}

``ticks``    a to-do the owner ticked on the board (the Notion row, a deadline row or a Todo card). An un-tick removes it. A tick
             is kept even when Notion later refuses the write and the row goes back to open (the owner did it; the revert is a
             permissions problem, not a slip).
``blocks``   a Schedule block Jarvis asked for (next_up_ui.NextUp). "made": the card is taken and goes out (at once, or waits for
             a click); "added": the event was made. "undone", "failed" and "dropped" (the card was refused or is gone) blocks are
             kept but never counted (``blocks_between`` skips them), so a block that never stood is not a block Jarvis made.
             ``start`` and ``end`` are wall times in the calendar's zone, as next_up_time keeps them.
``history``  counts only (no titles), one row per week, the newest HISTORY_WEEKS weeks.
``closed``   the weeks whose review frame the owner closed (weekly review part 3), so it is not shown again for that week; a date
             and a time only, the newest HISTORY_WEEKS weeks.

Ticks and blocks older than KEEP_DAYS days are dropped. A missing, corrupt or unreadable file is an empty ledger. Titles are in
the file only: logs hold kinds, statuses and counts, never a title or a ref.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import atomic

logger = logging.getLogger(__name__)

LEDGER_FILE = "week_ledger.json"
VERSION = 1
KEEP_DAYS = 30
HISTORY_WEEKS = 8
MAX_TICKS = 500
MAX_BLOCKS = 300
MAX_COUNTS = 24
TITLE_CAP = 300
TICK_KINDS = ("notion", "deadline", "card")
STATUS_MADE, STATUS_ADDED, STATUS_UNDONE, STATUS_FAILED, STATUS_DROPPED = "made", "added", "undone", "failed", "dropped"
STATUSES = (STATUS_MADE, STATUS_ADDED, STATUS_UNDONE, STATUS_FAILED, STATUS_DROPPED)
COUNTED = (STATUS_MADE, STATUS_ADDED)           # a block in one of these is a block Jarvis made
_NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")


def _local_now() -> datetime:
    return datetime.now().astimezone()


def _aware(moment: datetime) -> datetime:
    return moment if moment.utcoffset() is not None else moment.astimezone()


def _wall(moment: datetime) -> datetime:
    return moment.replace(tzinfo=None)


def _stamp(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except (ValueError, OverflowError):
        return None


def _title(value: object) -> str:
    return " ".join(str(value or "").split())[:TITLE_CAP]


@dataclass(frozen=True)
class Tick:
    ref: str
    kind: str
    title: str                 # memory and file only, never logged
    at: datetime


@dataclass(frozen=True)
class Block:
    card: str
    ref: str
    title: str                 # memory and file only, never logged
    start: datetime            # wall time in the calendar's zone
    end: datetime
    made_at: datetime
    status: str


class WeekLedger:
    """The file above, kept in memory. Safe to call from any thread."""

    def __init__(self, directory: Path | str, *, clock: Callable[[], datetime] | None = None) -> None:
        self.path = Path(directory) / LEDGER_FILE
        self._clock = clock or _local_now
        self._lock = threading.Lock()
        self._ticks: dict[str, dict[str, str]] = {}
        self._blocks: dict[str, dict[str, str]] = {}
        self._history: dict[str, dict[str, int]] = {}
        self._closed: dict[str, str] = {}
        self._first: datetime | None = None
        self._load()
        if self._first is None:                      # a new ledger starts now, and says so in its file
            self._first = _aware(self._clock())
            self._save()

    # ---- to-do ticks ------------------------------------------------------------------------------

    def tick(self, ref: str, kind: str, title: object) -> bool:
        """The owner ticked the to-do ``ref`` (a row key). True when it was written to the file."""
        if not isinstance(ref, str) or not ref or kind not in TICK_KINDS:
            return False
        now = _aware(self._clock())
        with self._lock:
            self._ticks[ref] = {"kind": kind, "title": _title(title), "at": now.isoformat(timespec="seconds")}
            self._prune_locked(now)
            return self._save()

    def untick(self, ref: str) -> bool:
        """The owner un-ticked it: it is not done. True when there was a tick to remove."""
        with self._lock:
            if self._ticks.pop(ref, None) is None:
                return False
            self._save()
            return True

    def ticks_between(self, a: datetime, b: datetime) -> list[Tick]:
        """The ticks with ``a <= at < b`` (a time without a zone is this PC's), oldest first."""
        low, high = _aware(a), _aware(b)
        with self._lock:
            entries = dict(self._ticks)
        found = []
        for ref, item in entries.items():
            at = _stamp(item.get("at"))
            if at is not None and low <= _aware(at) < high:
                found.append(Tick(ref, item.get("kind", ""), item.get("title", ""), at))
        found.sort(key=lambda tick: (_aware(tick.at), tick.ref))
        return found

    # ---- Schedule blocks --------------------------------------------------------------------------

    def block_made(self, card: str, ref: str, title: object, start: datetime, end: datetime) -> bool:
        """Jarvis asked for a calendar block (``card``'s id) for the row ``ref``; ``start`` and ``end`` are wall times. A card
        asked for again starts over as "made"."""
        if not isinstance(card, str) or not card or end <= start:
            return False
        now = _aware(self._clock())
        with self._lock:
            self._blocks[card] = {"ref": str(ref or ""), "title": _title(title),
                                  "start": _wall(start).isoformat(timespec="minutes"),
                                  "end": _wall(end).isoformat(timespec="minutes"),
                                  "made_at": now.isoformat(timespec="seconds"), "status": STATUS_MADE}
            self._prune_locked(now)
            return self._save()

    def block_status(self, card: str, status: str) -> bool:
        """The card's block went on to ``status``. False for a card the ledger does not know, a word that is not a status or no
        change; a block that never stood (undone, failed, dropped) never goes to "dropped" or "failed" (the first word stays)."""
        if status not in STATUSES:
            return False
        with self._lock:
            entry = self._blocks.get(card)
            if entry is None or entry.get("status") == status:
                return False
            if entry.get("status") not in COUNTED and status in (STATUS_DROPPED, STATUS_FAILED):
                return False
            entry["status"] = status
            self._save()
            return True

    def block_of_ref(self, ref: str) -> list[str]:
        """The card ids of the blocks asked for the row ``ref``, newest first."""
        with self._lock:
            found = [(item.get("made_at", ""), card) for card, item in self._blocks.items() if item.get("ref") == ref]
        return [card for _at, card in sorted(found, reverse=True)]

    def blocks_between(self, a: datetime, b: datetime, *, counted: bool = True) -> list[Block]:
        """The blocks that start ``a <= start < b`` (both read as wall times in the calendar's zone), by start. ``counted``
        (the default): only blocks that stand ("made" or "added"); False: every block, whatever became of it."""
        low, high = _wall(a), _wall(b)
        with self._lock:
            entries = dict(self._blocks)
        found = []
        for card, item in entries.items():
            start, end, made = _stamp(item.get("start")), _stamp(item.get("end")), _stamp(item.get("made_at"))
            if start is None or end is None or made is None or not low <= _wall(start) < high:
                continue
            if counted and item.get("status") not in COUNTED:
                continue
            found.append(Block(card, item.get("ref", ""), item.get("title", ""), _wall(start), _wall(end), made,
                               item.get("status", "")))
        found.sort(key=lambda block: (block.start, block.card))
        return found

    # ---- the week-by-week counts ------------------------------------------------------------------

    def record_week(self, week_start: date, counts: Mapping[str, int]) -> bool:
        """Keep a week's counts (names and whole numbers only; no title can get in). The newest HISTORY_WEEKS weeks stay."""
        if isinstance(week_start, datetime):
            week_start = week_start.date()
        if not isinstance(week_start, date) or not isinstance(counts, Mapping):
            return False
        clean = _clean_counts(counts)
        with self._lock:
            self._history[week_start.isoformat()] = clean
            while len(self._history) > HISTORY_WEEKS:
                del self._history[min(self._history)]
            return self._save()

    def history(self) -> dict[date, dict[str, int]]:
        """{week start: counts}, oldest first."""
        with self._lock:
            kept = {key: dict(value) for key, value in self._history.items()}
        return {date.fromisoformat(key): value for key, value in sorted(kept.items())}

    def first_seen(self) -> datetime:
        """When the ledger started (the review says "counted since ..." from it)."""
        return self._first or _aware(self._clock())

    # ---- the review frame closed ------------------------------------------------------------------

    def close_review(self, week_start: date) -> bool:
        """The owner closed the review frame of the week that starts on ``week_start``: it is not shown again for that week."""
        if isinstance(week_start, datetime):
            week_start = week_start.date()
        if not isinstance(week_start, date):
            return False
        with self._lock:
            self._closed[week_start.isoformat()] = _aware(self._clock()).isoformat(timespec="seconds")
            while len(self._closed) > HISTORY_WEEKS:
                del self._closed[min(self._closed)]
            return self._save()

    def review_closed(self, week_start: date) -> bool:
        """Whether the review frame of the week that starts on ``week_start`` was closed."""
        if isinstance(week_start, datetime):
            week_start = week_start.date()
        with self._lock:
            return isinstance(week_start, date) and week_start.isoformat() in self._closed

    # ---- clear ------------------------------------------------------------------------------------

    def clear(self) -> bool:
        """Forget everything (Settings' clear). The ledger starts again from now."""
        with self._lock:
            self._ticks, self._blocks, self._history, self._closed = {}, {}, {}, {}
            self._first = _aware(self._clock())
            return self._save()

    def counts(self) -> dict[str, int]:
        """How much is kept: for a log line (numbers only)."""
        with self._lock:
            return {"ticks": len(self._ticks), "blocks": len(self._blocks), "weeks": len(self._history)}

    # ---- the file ---------------------------------------------------------------------------------

    def _prune_locked(self, now: datetime) -> None:
        cutoff = now - timedelta(days=KEEP_DAYS)
        for table, field in ((self._ticks, "at"), (self._blocks, "made_at")):
            for key in [key for key, item in table.items()
                        if (at := _stamp(item.get(field))) is None or _aware(at) < cutoff]:
                del table[key]
        for table, cap, field in ((self._ticks, MAX_TICKS, "at"), (self._blocks, MAX_BLOCKS, "made_at")):
            while len(table) > cap:
                del table[min(table, key=lambda key: (table[key].get(field, ""), key))]

    def _load(self) -> None:
        try:
            text = self.path.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            return
        except (OSError, UnicodeError) as exc:
            logger.warning("Could not read %s (%s); it starts empty", LEDGER_FILE, type(exc).__name__)
            return
        try:
            data = json.loads(text)
        except (ValueError, RecursionError, MemoryError):
            logger.warning("%s is not valid JSON; it starts empty", LEDGER_FILE)
            return
        if not isinstance(data, dict) or data.get("version") != VERSION:
            logger.warning("%s is not a file of this version; it starts empty", LEDGER_FILE)
            return
        first = _stamp(data.get("first"))
        self._first = _aware(first) if first is not None else None
        ticks = data.get("ticks")
        for ref, item in (ticks.items() if isinstance(ticks, dict) else ()):
            if (isinstance(ref, str) and ref and isinstance(item, dict) and item.get("kind") in TICK_KINDS
                    and _stamp(item.get("at")) is not None):
                self._ticks[ref] = {"kind": item["kind"], "title": _title(item.get("title")), "at": item["at"]}
        blocks = data.get("blocks")
        for card, item in (blocks.items() if isinstance(blocks, dict) else ()):
            if not (isinstance(card, str) and card and isinstance(item, dict)):
                continue
            start, end = _stamp(item.get("start")), _stamp(item.get("end"))
            if (start is None or end is None or end <= start or _stamp(item.get("made_at")) is None
                    or item.get("status") not in STATUSES):
                continue
            ref = item.get("ref")
            self._blocks[card] = {"ref": ref if isinstance(ref, str) else "", "title": _title(item.get("title")),
                                  "start": item["start"], "end": item["end"], "made_at": item["made_at"],
                                  "status": item["status"]}
        history = data.get("history")
        for week, counts in (history.items() if isinstance(history, dict) else ()):
            try:
                key = date.fromisoformat(week).isoformat()
            except (TypeError, ValueError):
                continue
            if isinstance(counts, dict):
                self._history[key] = _clean_counts(counts)
        while len(self._history) > HISTORY_WEEKS:
            del self._history[min(self._history)]
        closed = data.get("closed")
        for week, stamp in (closed.items() if isinstance(closed, dict) else ()):
            try:
                key = date.fromisoformat(week).isoformat()
            except (TypeError, ValueError):
                continue
            if _stamp(stamp) is not None:
                self._closed[key] = stamp
        while len(self._closed) > HISTORY_WEEKS:
            del self._closed[min(self._closed)]
        self._prune_locked(_aware(self._clock()))

    def _save(self) -> bool:
        body = {"version": VERSION, "first": self._first.isoformat(timespec="seconds") if self._first else "",
                "ticks": self._ticks, "blocks": self._blocks, "history": self._history,
                "closed": self._closed}
        text = json.dumps(body, ensure_ascii=True, indent=1, sort_keys=True) + "\n"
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
            logger.warning("Could not save %s (%s); it is kept for this run only", LEDGER_FILE,
                           exc.strerror or type(exc).__name__)
            return False
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass


def _clean_counts(counts: Mapping[Any, Any]) -> dict[str, int]:
    clean: dict[str, int] = {}
    for name, value in counts.items():
        if (isinstance(name, str) and _NAME_RE.fullmatch(name) and isinstance(value, int)
                and not isinstance(value, bool) and 0 <= value <= 10_000_000 and len(clean) < MAX_COUNTS):
            clean[name] = value
    return clean


def note(ledger: object, method: str, *args: Any) -> bool:
    """Call ``ledger.<method>(*args)`` for a hook: a missing ledger does nothing and an error never reaches the caller (one log
    line: the method's name and the error's type, never an argument). True when the call went through."""
    try:
        if ledger is None:
            return False
        getattr(ledger, method)(*args)
        return True
    except Exception as exc:  # noqa: BLE001 - the tick or the block is what matters, not the ledger
        logger.warning("Week ledger: %s was not kept (%s)", method, type(exc).__name__)
        return False


__all__ = ["Block", "COUNTED", "HISTORY_WEEKS", "KEEP_DAYS", "LEDGER_FILE", "STATUS_ADDED", "STATUS_DROPPED", "STATUS_FAILED",
           "STATUS_MADE", "STATUS_UNDONE", "TICK_KINDS", "Tick", "WeekLedger", "note"]
