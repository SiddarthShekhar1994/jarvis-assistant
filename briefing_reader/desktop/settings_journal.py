"""The settings journal: what Jarvis changed in the owner's Windows settings, saved before and after each change
(plan "Jarvis changes Windows settings", part 1; hard rules 12 and 14; no Qt).

It is desktop.journal's sibling, kept apart on purpose: its folder is ``<journal folder>\\settings`` (a subfolder),
and desktop.journal's ``journal_files``, ``recover`` and ``purge`` look right in the journal folder only, so they
never see these runs. One JSON Lines file per run, ``<run_id>.jsonl`` (``run_id_ok``: letters, digits, "_" and "-"),
in that folder. While the tests run ``default_folder()`` refuses (backend.RealBackendInTests), as the journal's does:
a test can only ever pass its own temporary folder.

Each line is one ``Record``: row ``seq`` of the run's card going into ``state`` (desktop.journal's state names:
``doing``, ``done``, ``failed``, ``skipped``, ``undone``, ``undo_refused``). The lines are appended, never rewritten;
a row's state is its latest line (``items``). Write-ahead (hard rule 12): SettingsControl appends "doing" - with the
row's ``before`` value - written, flushed and FlushFileBuffers'd (os.fsync) BEFORE the OS call, and does nothing for
that row when it cannot be saved (``JournalError``); then "done" or "failed" (with a reason code). Putting a row back
(the owner's Undo click) is a "doing" line with ``undo`` set, then "undone" or "undo_refused".

A file a recipe edits (a Remote Desktop .rdp file) has its old bytes kept next to the journal first, as
``<run_id>-<seq>.rdp.bak`` (``keep_bytes``: written to a temporary name, flushed to disk, then renamed into place);
the "done" line then carries the sha256 of the new content, and Undo puts the old bytes back only while the file still
has exactly that hash.

The journal holds values, a file's path and its old bytes - Undo needs them - so it is the owner's own local file: it
is never logged and never sent anywhere. Logs carry run ids, counts, states, reason codes and exception types only.
``purge`` removes the runs older than ``PURGE_DAYS`` (30) with their kept bytes.

Part 5's clear temp files keeps a LIST instead of bytes: ``<run_id>-<seq>.temp.jsonl`` (``keep_list``: the path and size of
each temp file the row moves - saved before the first one moves, then again with the ones that went - and ``read_list``),
what its Undo restores from the Recycle Bin. Like the old bytes it is the owner's own local file, never logged.

Public API
==========
``SETTINGS_SUBFOLDER``, ``PURGE_DAYS``, ``BACKUP_SUFFIX``, ``LIST_SUFFIX``; the states (desktop.journal's) ``PLANNED``, ``DOING``,
``DONE``, ``FAILED``, ``SKIPPED``, ``UNDONE``, ``UNDO_REFUSED``; ``Record`` (``to_line()``, ``from_json(value)``),
``Item`` (``state``, ``reason_code``, ``first``, ``last``, ``done``, ``undoing``), ``items(records)``,
``JournalError``, ``SettingsJournal(journal_folder, run_id, clock=)`` (``append(record)``, ``read()``, ``records()``,
``items()``, ``backup_name(seq)``, ``keep_bytes(seq, data)``, ``read_kept(seq)``, ``list_name(seq)``, ``keep_list(seq,
files)``, ``read_list(seq)``), ``settings_folder(journal_folder)``,
``default_folder()``, ``run_files(journal_folder)``, ``last_activity(path)``, ``purge(journal_folder, now=, days=)``;
``append_line``, ``keep_file`` and ``read_lines``: the write-ahead line, the kept bytes and the reading of a journal file,
which the PC job's undo journal (pcjob.journal) does the same way (``append_line`` and ``keep_file`` take one lock a file,
so two threads writing the same journal take turns).
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .backend import RealBackendInTests, real_backend_blocked
from .journal import (DOING, DONE, FAILED, PLANNED, SKIPPED, STATES, UNDO_REFUSED, UNDONE, JournalError,
                      run_id_ok)

logger = logging.getLogger(__name__)

__all__ = ["BACKUP_SUFFIX", "LIST_SUFFIX", "DOING", "DONE", "FAILED", "PLANNED", "PURGE_DAYS", "SETTINGS_SUBFOLDER", "SKIPPED",
           "UNDONE", "UNDO_REFUSED", "STATES", "Item", "JournalError", "Record", "SettingsJournal", "default_folder",
           "append_line", "items", "keep_file", "last_activity", "purge", "read_lines", "run_files", "run_id_ok",
           "settings_folder"]

SETTINGS_SUBFOLDER = "settings"
JOURNAL_SUFFIX = ".jsonl"
BACKUP_SUFFIX = ".rdp.bak"
LIST_SUFFIX = ".temp.jsonl"          # part 5: the temp files a clear-temp run moved (their paths and sizes), for its Undo
MAX_LISTED = 2000
PURGE_DAYS = 30
_DAY_S = 86_400
_MAX_LINE = 1 << 20                  # a longer line is not a record
_MAX_KEPT = 1 << 20                  # kept bytes (a .rdp file is a few hundred bytes)
_TEXT_CAP = 400
_SHA256_RE = re.compile(r"(?:[0-9a-f]{64})?")
_BACKUP_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}-\d{1,4}\.(?:rdp\.bak|temp\.jsonl)")
_TEMP_SUFFIX = ".tmp"


@dataclass(frozen=True)
class Record:
    """One line of a run's settings journal: row ``seq`` of recipe ``recipe`` (``key``: the row's fixed id) going into
    ``state``; ``before`` and ``after`` its values as text (never logged), ``sha256`` the new content's hash of a
    file's row, ``path`` that file (never logged), ``backup`` the name of its kept old bytes, ``undo`` a step of
    putting the row back, ``at`` when (seconds since the epoch)."""

    seq: int
    recipe: str
    key: str
    state: str
    before: str = field(default="", repr=False)
    after: str = field(default="", repr=False)
    at: float = 0.0
    reason_code: str = ""
    undo: bool = False
    sha256: str = field(default="", repr=False)
    path: str = field(default="", repr=False)
    backup: str = field(default="", repr=False)

    def __repr__(self) -> str:
        return f"Record({self.seq}, {self.key}, {self.state}{', undo' if self.undo else ''})"

    def to_line(self) -> bytes:
        value = {"seq": self.seq, "recipe": self.recipe, "key": self.key, "state": self.state, "before": self.before,
                 "after": self.after, "at": self.at, "reason_code": self.reason_code, "undo": self.undo,
                 "sha256": self.sha256, "path": self.path, "backup": self.backup}
        return (json.dumps(value, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")

    @classmethod
    def from_json(cls, value: Any) -> Record | None:
        """A record read back; None for anything that is not one (a torn line, an unknown state ...)."""
        if not isinstance(value, dict):
            return None
        seq, at = value.get("seq"), value.get("at", 0.0)
        if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
            return None
        if not isinstance(at, (int, float)) or isinstance(at, bool):
            return None
        for name in ("recipe", "key", "state", "before", "after", "reason_code", "sha256", "path", "backup"):
            text = value.get(name, "")
            if not isinstance(text, str) or len(text) > _TEXT_CAP:
                return None
        if not isinstance(value.get("undo", False), bool) or value.get("state") not in STATES:
            return None
        if not _SHA256_RE.fullmatch(value.get("sha256", "")) or not value.get("key"):
            return None
        return cls(seq, value.get("recipe", ""), value["key"], value["state"], value.get("before", ""),
                   value.get("after", ""), float(at), value.get("reason_code", ""), value.get("undo", False),
                   value.get("sha256", ""), value.get("path", ""), value.get("backup", ""))


@dataclass(frozen=True)
class Item:
    """One row of a run: its records in the order they were saved."""

    seq: int
    key: str
    records: tuple[Record, ...] = field(repr=False)

    @property
    def first(self) -> Record:
        return self.records[0]

    @property
    def last(self) -> Record:
        return self.records[-1]

    @property
    def state(self) -> str:
        return self.last.state

    @property
    def reason_code(self) -> str:
        return self.last.reason_code

    @property
    def undoing(self) -> bool:
        """Putting it back is in flight (or was, when a crash came)."""
        return self.last.state == DOING and self.last.undo

    @property
    def done(self) -> Record | None:
        """Its latest "done" line of the change itself (not of an Undo): its after-value, hash and path."""
        return next((record for record in reversed(self.records) if record.state == DONE and not record.undo), None)

    @property
    def doing(self) -> Record | None:
        """Its latest "doing" line of the change itself (not of an Undo): it holds the before-value."""
        return next((record for record in reversed(self.records) if record.state == DOING and not record.undo), None)


def items(records: Iterable[Record]) -> dict[int, Item]:
    """The run's rows by ``seq`` (a line whose key differs from its row's first line is ignored)."""
    grouped: dict[int, list[Record]] = {}
    for record in records:
        lines = grouped.setdefault(record.seq, [])
        if lines and lines[0].key != record.key:
            continue
        lines.append(record)
    return {seq: Item(seq, lines[0].key, tuple(lines)) for seq, lines in sorted(grouped.items())}


def settings_folder(journal_folder: str | Path) -> Path:
    """Where the settings runs live: a subfolder of the desktop journal folder (desktop.journal never looks in it)."""
    return Path(journal_folder) / SETTINGS_SUBFOLDER


def default_folder() -> Path:
    """The app's settings journal folder, ``<desktop journal folder>\\settings`` (local: never OneDrive). Never while
    the tests run (backend.RealBackendInTests): a test passes its own temporary folder."""
    if real_backend_blocked():
        raise RealBackendInTests("the real settings journal folder is never used while the tests run")
    from .journal import default_folder as journal_default_folder

    return settings_folder(journal_default_folder())


# --------------------------------------------------------------------------
# What every journal of this kind does the same way (the PC job's undo journal, pcjob.journal, uses these too)
# --------------------------------------------------------------------------

LABEL = "Settings journal"


_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_of(path: Path) -> threading.Lock:
    """The one lock of a journal file (or kept file) in this process, by its resolved, case-folded path: two threads writing the
    same file take turns (an append is a seek and a write, which two threads would mix)."""
    try:
        key = os.path.realpath(path)
    except (OSError, ValueError):
        key = str(path)
    with _locks_guard:
        return _locks.setdefault(key.casefold(), threading.Lock())


def append_line(folder: Path, path: Path, data: bytes, label: str, run_id: str) -> None:
    """Add ``data`` (one line) to the journal file ``path``: written, flushed and on disk (FlushFileBuffers) before this
    returns. JournalError when it cannot be saved. ``label`` and ``run_id`` are all a log says."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with _lock_of(path), open(path, "a+b") as handle:
            if handle.seek(0, os.SEEK_END) > 0:
                handle.seek(-1, os.SEEK_END)
                if handle.read(1) != b"\n":
                    data = b"\n" + data                     # a line torn by a crash ends here; ours start afresh
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())                       # FlushFileBuffers: on the disk before the OS call
    except OSError as exc:
        logger.warning("%s %s: a record was not saved (%s %s)", label, run_id, type(exc).__name__,
                       getattr(exc, "winerror", "") or "")
        raise JournalError(getattr(exc, "errno", 0) or 0, f"the {label.lower()} could not be saved") from None


def keep_file(folder: Path, name: str, data: bytes, cap: int, label: str, run_id: str) -> str:
    """Keep ``data`` in ``folder`` as ``name``: a temporary name, flushed to disk, then renamed into place; the name kept.
    JournalError when it is not bytes, is longer than ``cap`` or cannot be saved."""
    if not isinstance(data, bytes) or len(data) > cap:
        raise JournalError(0, "these bytes are not kept")
    temporary = folder / f"{name}.{secrets.token_hex(3)}{_TEMP_SUFFIX}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with _lock_of(folder / name):
            with open(temporary, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, folder / name)
    except OSError as exc:
        logger.warning("%s %s: old bytes were not kept (%s %s)", label, run_id, type(exc).__name__,
                       getattr(exc, "winerror", "") or "")
        try:
            temporary.unlink()
        except OSError:
            pass
        raise JournalError(getattr(exc, "errno", 0) or 0, "the old bytes could not be kept") from None
    return name


def read_lines(path: Path, from_json: Callable[[Any], Any], cap: int = 0) -> tuple[list[Any], int]:
    """The records in the journal file ``path`` (``from_json`` makes one from a decoded line, None when it is not one),
    in order, and how many lines could not be read (a line a crash tore ...). ``cap`` (not 0): a file longer than that is
    not read at all (JournalError)."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(cap + 1) if cap else handle.read()
    except FileNotFoundError:
        return [], 0
    if cap and len(data) > cap:
        raise JournalError(0, "this journal is too big to read")
    records: list[Any] = []
    bad = 0
    for line in data.split(b"\n"):
        if not line.strip():
            continue
        record = None
        if len(line) <= _MAX_LINE:
            try:
                record = from_json(json.loads(line.decode("ascii")))
            except (UnicodeDecodeError, ValueError, RecursionError, OverflowError, TypeError):
                record = None
        if record is None:
            bad += 1
        else:
            records.append(record)
    return records, bad


class SettingsJournal:
    """One run's journal file, ``<journal folder>\\settings\\<run_id>.jsonl``. ``clock`` gives a record's ``at`` when
    it has none."""

    def __init__(self, journal_folder: str | Path, run_id: str, *, clock: Callable[[], float] = time.time) -> None:
        if not run_id_ok(run_id):
            raise ValueError("a run id is letters, digits, '_' and '-' only")
        self.folder = settings_folder(journal_folder)
        self.run_id = run_id
        self.path = self.folder / (run_id + JOURNAL_SUFFIX)
        self._clock = clock

    def __repr__(self) -> str:                      # the folder is the owner's; never in a log
        return f"SettingsJournal(run_id={self.run_id!r})"

    def append(self, record: Record) -> Record:
        """Save one record (written, flushed and on disk - FlushFileBuffers - before this returns). JournalError when
        it cannot be saved: the change it was to come before is then not made."""
        stamped = record if record.at else replace(record, at=float(self._clock()))
        append_line(self.folder, self.path, stamped.to_line(), LABEL, self.run_id)
        return stamped

    def read(self) -> tuple[list[Record], int]:
        """The records saved so far, in order, and how many lines could not be read (a line a crash tore ...)."""
        return read_lines(self.path, Record.from_json)

    def records(self) -> list[Record]:
        return self.read()[0]

    def items(self) -> dict[int, Item]:
        return items(self.records())

    # ---- a file's old bytes ------------------------------------------------------------------------

    def backup_name(self, seq: int) -> str:
        """The kept old bytes of row ``seq``: ``<run_id>-<seq>.rdp.bak`` in the same folder (derived, never read from
        a record)."""
        if isinstance(seq, bool) or not isinstance(seq, int) or not 1 <= seq <= 9999:
            raise ValueError("a row number is 1 to 9999")
        return f"{self.run_id}-{seq}{BACKUP_SUFFIX}"

    def keep_bytes(self, seq: int, data: bytes) -> str:
        """Keep ``data`` as row ``seq``'s old bytes (a temporary name, flushed to disk, then renamed into place); the
        name kept. JournalError when it cannot be saved: the file is then not touched."""
        return self._keep(self.backup_name(seq), data)

    def _keep(self, name: str, data: bytes) -> str:
        return keep_file(self.folder, name, data, _MAX_KEPT, LABEL, self.run_id)

    def read_kept(self, seq: int) -> bytes | None:
        """Row ``seq``'s kept old bytes; None when there are none (or they can't be read)."""
        try:
            return (self.folder / self.backup_name(seq)).read_bytes()
        except (OSError, ValueError):
            return None

    # ---- a clear-temp run's files (part 5) ----------------------------------------------------------

    def list_name(self, seq: int) -> str:
        """The kept list of row ``seq``'s moved files: ``<run_id>-<seq>.temp.jsonl`` in the same folder."""
        if isinstance(seq, bool) or not isinstance(seq, int) or not 1 <= seq <= 9999:
            raise ValueError("a row number is 1 to 9999")
        return f"{self.run_id}-{seq}{LIST_SUFFIX}"

    def keep_list(self, seq: int, files: Iterable[tuple[str, int]]) -> str:
        """Keep the (path, size) of each file a clear-temp row moves (or is about to), one JSON line each, replacing any
        earlier list of that row (a temporary name, flushed to disk, then renamed into place); the name kept.
        JournalError when it cannot be saved: nothing is then moved."""
        lines = []
        for path, size in files:
            if not isinstance(path, str) or isinstance(size, bool) or not isinstance(size, int):
                raise JournalError(0, "this list is not kept")
            lines.append(json.dumps({"p": path, "s": size}, ensure_ascii=True, separators=(",", ":")) + "\n")
            if len(lines) > MAX_LISTED:
                raise JournalError(0, "this list is too long to keep")
        return self._keep(self.list_name(seq), "".join(lines).encode("ascii"))

    def read_list(self, seq: int) -> list[tuple[str, int]] | None:
        """Row ``seq``'s kept list of moved files as (path, size); None when there is none (or it can't be read). A
        line that is not a path and a size is left out."""
        try:
            data = (self.folder / self.list_name(seq)).read_bytes()
        except (OSError, ValueError):
            return None
        found: list[tuple[str, int]] = []
        for line in data.split(b"\n"):
            if not line.strip() or len(line) > _MAX_LINE:
                continue
            try:
                value = json.loads(line.decode("ascii"))
            except (UnicodeDecodeError, ValueError, RecursionError):
                continue
            path, size = (value.get("p"), value.get("s")) if isinstance(value, dict) else (None, None)
            if isinstance(path, str) and path and isinstance(size, int) and not isinstance(size, bool) and size >= 0:
                found.append((path, size))
            if len(found) >= MAX_LISTED:
                break
        return found


# --------------------------------------------------------------------------
# Listing and purging runs
# --------------------------------------------------------------------------

def run_files(journal_folder: str | Path) -> list[Path]:
    """The settings run journals (plain files named ``<run_id>.jsonl`` right in the settings folder; links and
    anything else are left alone), oldest name first."""
    found: list[Path] = []
    try:
        with os.scandir(settings_folder(journal_folder)) as listing:
            for entry in listing:
                name = entry.name
                if not name.endswith(JOURNAL_SUFFIX) or not run_id_ok(name[:-len(JOURNAL_SUFFIX)]):
                    continue
                try:
                    if entry.is_symlink() or entry.is_junction() or not entry.is_file(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                found.append(Path(entry.path))
    except OSError:
        return []
    return sorted(found, key=lambda path: path.name)


def last_activity(path: Path) -> float:
    """When a run's journal last changed: its newest record's time, else the file's own."""
    name = path.name[:-len(JOURNAL_SUFFIX)]
    newest = max((record.at for record in SettingsJournal(path.parent.parent, name).records()), default=0.0)
    return newest or path.stat().st_mtime


def purge(journal_folder: str | Path, now: float | None = None, days: int = PURGE_DAYS) -> int:
    """Remove the settings runs whose last record is more than ``days`` old, with their kept bytes (Jarvis's own
    records; the owner's files are never touched). The number of runs removed."""
    cutoff = (time.time() if now is None else now) - max(1, int(days)) * _DAY_S
    removed = 0
    for path in run_files(journal_folder):
        try:
            if last_activity(path) >= cutoff:
                continue
            run_id = path.name[:-len(JOURNAL_SUFFIX)]
            path.unlink()
            removed += 1
            for suffix in (BACKUP_SUFFIX, LIST_SUFFIX):
                for kept in path.parent.glob(f"{run_id}-*{suffix}"):
                    if _BACKUP_RE.fullmatch(kept.name):
                        kept.unlink(missing_ok=True)
        except OSError as exc:
            logger.info("Settings journal: an old run was not purged (%s %s)", type(exc).__name__,
                        getattr(exc, "winerror", "") or "")
    if removed:
        logger.info("Settings journal: purged %d run(s) older than %d days", removed, days)
    return removed
