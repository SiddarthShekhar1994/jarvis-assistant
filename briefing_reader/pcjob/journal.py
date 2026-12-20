"""The PC job's undo journal: what a command the owner allowed is about to change, saved BEFORE it runs, so one click later puts it
back - also after a restart (PLAN-full-access section 5; no Qt, nothing in the app uses it yet).

It is desktop.settings_journal's sibling, kept in the same manner: its folder is ``<journal folder>\\pc`` (a subfolder beside
``settings``, which neither desktop.journal nor the settings journal ever looks in), one JSON Lines file a job, ``<job_id>.jsonl``
(``run_id_ok``: letters, digits, "_" and "-"). While the tests run ``default_folder()`` refuses (backend.RealBackendInTests): a
test can only ever pass its own temporary folder.

Each line is one ``PcRecord``: step ``seq`` of the job going into ``state`` (desktop.journal's state names: ``doing``, ``done``,
``failed``, ``undone``, ``undo_refused`` ...). Lines are appended, never rewritten; a step's state is its latest line (``items``,
the settings journal's). Write-ahead (hard rule 12): the "doing" line - with what is saved of the step's before-state - is
written, flushed and fsync'd BEFORE the command may run, and when it cannot be saved (``JournalError``) the command does not run.
Putting a step back is a "doing" line with ``undo`` set, then "undone" or "undo_refused".

What a line holds is small (``data``: a few short texts and numbers, in the order the shape of the step gives them). Bytes a step
needs - a file's old bytes, a registry value as it was - are kept beside the journal as ``<job_id>-<seq>.keep`` (and, what was
there at the moment of each attempt of an Undo, ``<job_id>-<seq>-now-<n>.keep``, one per attempt): written to a temporary name,
flushed to disk, then renamed into place.

The journal holds paths, values and a file's old bytes - Undo needs them - so it is the owner's own local file: it is never
logged and never sent anywhere. Logs carry job ids, counts, states and exception types only. ``purge`` removes the jobs older
than ``PURGE_DAYS`` (30) with their kept bytes and temporary files, and the kept and temporary files of a job whose file is gone
(a file still in use is left, and tried again at the next purge). A journal file over ``MAX_JOURNAL`` (16 MB) is not read.

Known gaps (nothing here is signed): a journal line could be forged by something that can already write Jarvis's own files - the
policy closes Jarvis's folders to Claude, and every place an Undo writes to is judged again by the policy's own rules, so a closed
place is refused all the same (pcjob.undo). A line is not checked for where it came from, only for what it says.

Public API
==========
``PC_SUBFOLDER``, ``PURGE_DAYS``, ``MAX_KEPT``, ``MAX_JOURNAL``; the states (desktop.journal's); ``PcRecord`` (``to_line()``, ``from_json(value)``),
``Item`` and ``items(records)`` (the settings journal's: a step's records), ``JournalError``, ``PcJournal(journal_folder, job_id,
clock=)`` (``append``, ``read``, ``records``, ``items``, ``kept_name``, ``next_now``, ``keep_bytes``, ``read_kept``, ``has_step``), ``pc_folder(journal_folder)``,
``default_folder()``, ``job_files(journal_folder)``, ``last_activity(path)``, ``purge(journal_folder, now=, days=)``.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from ..desktop.backend import RealBackendInTests, real_backend_blocked
from ..desktop.journal import (DOING, DONE, FAILED, PLANNED, SKIPPED, STATES, UNDO_REFUSED, UNDONE, JournalError,
                               run_id_ok)
from ..desktop.settings_journal import Item, append_line, items, keep_file, read_lines
from . import decision as dec

logger = logging.getLogger(__name__)

__all__ = ["DOING", "DONE", "FAILED", "MAX_JOURNAL", "MAX_KEPT", "PC_SUBFOLDER", "PLANNED", "PURGE_DAYS", "SHAPES", "SKIPPED", "STATES", "UNDONE",
           "UNDO_REFUSED", "Item", "JournalError", "PcJournal", "PcRecord", "default_folder", "items", "job_files", "last_activity",
           "pc_folder", "purge", "run_id_ok"]

PC_SUBFOLDER = "pc"
JOURNAL_SUFFIX = ".jsonl"
KEPT_SUFFIX = ".keep"
PURGE_DAYS = 30
MAX_KEPT = 50 * 1024 * 1024                  # a file's old bytes (the policy overwrites nothing bigger)
MAX_JOURNAL = 16 * 1024 * 1024               # a journal file longer than this is not read
MAX_NOW = 99                                 # attempts of one step's Undo that keep what was there
MAX_FIELDS = 16
_DAY_S = 86_400
_MAX_LINE = 1 << 16                          # a longer line is not a record
_TEXT_CAP = 1100                             # a path is at most 1024 characters
_REASON_CAP = 60
_NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,23}")
_LABEL = "PC journal"
SHAPES = (dec.U_REGISTRY_SET, dec.U_REGISTRY_REMOVE, dec.U_FILE_WRITE, dec.U_NEW_ITEM, dec.U_MOVE, dec.U_COPY, dec.U_RECYCLE)


@dataclass(frozen=True)
class PcRecord:
    """One line of a job's journal: step ``seq`` of undo shape ``shape`` going into ``state``; ``data`` what is saved of it (short
    texts, numbers and flags: paths, a hash, an identity - never logged), ``reason`` a fixed word for a failure or a refusal,
    ``undo`` a step of putting it back, ``at`` when (seconds since the epoch)."""

    seq: int
    shape: str
    state: str
    at: float = 0.0
    reason: str = ""
    undo: bool = False
    data: dict[str, str | int | bool] = field(default_factory=dict, repr=False)

    def __repr__(self) -> str:
        return f"PcRecord({self.seq}, {self.shape}, {self.state}{', undo' if self.undo else ''})"

    @property
    def key(self) -> str:
        """The settings journal's ``items`` groups a step's lines by this."""
        return self.shape

    def to_line(self) -> bytes:
        value = {"seq": self.seq, "shape": self.shape, "state": self.state, "at": self.at, "reason": self.reason,
                 "undo": self.undo, "data": self.data}
        return (json.dumps(value, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")

    @classmethod
    def from_json(cls, value: Any) -> PcRecord | None:
        """A record read back; None for anything that is not one (a torn line, an unknown state or shape, a field that is too
        long or of another kind ...)."""
        if not isinstance(value, dict):
            return None
        seq, at, reason, data = value.get("seq"), value.get("at", 0.0), value.get("reason", ""), value.get("data", {})
        if not isinstance(seq, int) or isinstance(seq, bool) or not 1 <= seq <= 9999:
            return None
        if not isinstance(at, (int, float)) or isinstance(at, bool) or not math.isfinite(at) or not isinstance(reason, str) or len(reason) > _REASON_CAP:
            return None
        if value.get("shape") not in SHAPES or value.get("state") not in STATES or not isinstance(value.get("undo", False), bool):
            return None
        if not isinstance(data, dict) or len(data) > MAX_FIELDS:
            return None
        for name, item in data.items():
            if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
                return None
            if isinstance(item, str):
                if len(item) > _TEXT_CAP:
                    return None
            elif not isinstance(item, int):                    # a bool is an int
                return None
        return cls(seq, value["shape"], value["state"], float(at), reason, value.get("undo", False), dict(data))


def pc_folder(journal_folder: str | Path) -> Path:
    """Where the PC jobs live: a subfolder of the desktop journal folder, beside ``settings`` (neither looks in it)."""
    return Path(journal_folder) / PC_SUBFOLDER


def default_folder() -> Path:
    """The app's PC journal folder, ``<desktop journal folder>\\pc`` (local: never OneDrive). Never while the tests run
    (backend.RealBackendInTests): a test passes its own temporary folder."""
    if real_backend_blocked():
        raise RealBackendInTests("the real PC journal folder is never used while the tests run")
    from ..desktop.journal import default_folder as journal_default_folder

    return pc_folder(journal_default_folder())


class PcJournal:
    """One job's journal file, ``<journal folder>\\pc\\<job_id>.jsonl``. ``clock`` gives a record's ``at`` when it has none."""

    def __init__(self, journal_folder: str | Path, job_id: str, *, clock: Callable[[], float] = time.time) -> None:
        if not run_id_ok(job_id):
            raise ValueError("a job id is letters, digits, '_' and '-' only")
        self.folder = pc_folder(journal_folder)
        self.job_id = job_id
        self.path = self.folder / (job_id + JOURNAL_SUFFIX)
        self._clock = clock

    def __repr__(self) -> str:                      # the folder is the owner's; never in a log
        return f"PcJournal(job_id={self.job_id!r})"

    def append(self, record: PcRecord) -> PcRecord:
        """Save one record (written, flushed and on disk - FlushFileBuffers - before this returns). JournalError when it cannot
        be saved: the command it was to come before then does not run."""
        stamped = record if record.at else replace(record, at=float(self._clock()))
        line = self.check(stamped)
        append_line(self.folder, self.path, line, _LABEL, self.job_id)
        return stamped

    @staticmethod
    def check(record: PcRecord) -> bytes:
        """The line ``record`` would be saved as. JournalError when it is too long, or when read() would drop it (a step number
        out of range, an unknown shape, a field of the wrong kind ...): a record that can't be read back is not saved."""
        try:
            line = record.to_line()
        except (TypeError, ValueError, RecursionError, OverflowError):
            raise JournalError(0, "this record could not be read back") from None
        if len(line) > _MAX_LINE:
            raise JournalError(0, "this record is too long to keep")
        try:
            readable = PcRecord.from_json(json.loads(line.decode("ascii"))) is not None
        except (ValueError, RecursionError, OverflowError, TypeError):
            readable = False
        if not readable:
            raise JournalError(0, "this record could not be read back")
        return line

    def read(self) -> tuple[list[PcRecord], int]:
        """The records saved so far, in order, and how many lines could not be read (a line a crash tore ...). JournalError for a
        file that is too big (``MAX_JOURNAL``, not read) or that can't be opened."""
        try:
            return read_lines(self.path, PcRecord.from_json, MAX_JOURNAL)
        except JournalError:
            raise
        except OSError as exc:
            logger.warning("%s %s: the journal was not read (%s %s)", _LABEL, self.job_id, type(exc).__name__,
                           getattr(exc, "winerror", "") or "")
            raise JournalError(getattr(exc, "errno", 0) or 0, "the journal could not be read") from None

    def records(self) -> list[PcRecord]:
        return self.read()[0]

    def items(self) -> dict[int, Item]:
        return items(self.records())

    def has_step(self, seq: int) -> bool:
        """A line or kept bytes of step ``seq`` are in the journal already."""
        if seq in self.items():
            return True
        try:
            return (self.folder / self.kept_name(seq)).exists()
        except (OSError, ValueError):
            return True                                      # can't tell: never taken for free

    # ---- kept bytes -----------------------------------------------------------------------------------------------

    def kept_name(self, seq: int, *, now: int = 0) -> str:
        """The kept bytes of step ``seq`` (``now`` n: what was there when attempt n of its Undo began): derived, never read from a
        record."""
        if isinstance(seq, bool) or not isinstance(seq, int) or not 1 <= seq <= 9999:
            raise ValueError("a step number is 1 to 9999")
        if isinstance(now, bool):
            now = int(now)
        if not isinstance(now, int) or not 0 <= now <= MAX_NOW:
            raise ValueError("an attempt number is 1 to 99")
        return f"{self.job_id}-{seq}{f'-now-{now}' if now else ''}{KEPT_SUFFIX}"

    def next_now(self, seq: int) -> int:
        """The number of the next attempt of step ``seq``'s Undo to keep what is there (JournalError when all are used)."""
        for number in range(1, MAX_NOW + 1):
            if not (self.folder / self.kept_name(seq, now=number)).exists():
                return number
        raise JournalError(0, "no more copies of what was there are kept")

    def keep_bytes(self, seq: int, data: bytes, *, now: int = 0) -> str:
        """Keep ``data`` as step ``seq``'s bytes (a temporary name, flushed to disk, then renamed into place); the name kept.
        JournalError when it cannot be saved: nothing is then changed."""
        try:
            name = self.kept_name(seq, now=now)
        except ValueError:
            raise JournalError(0, "these bytes are not kept") from None
        return keep_file(self.folder, name, data, MAX_KEPT, _LABEL, self.job_id)

    def read_kept(self, seq: int, *, now: int = 0) -> bytes | None:
        """Step ``seq``'s kept bytes; None when there are none (or they can't be read, or are more than were ever kept)."""
        try:
            with open(self.folder / self.kept_name(seq, now=now), "rb") as handle:
                data = handle.read(MAX_KEPT + 1)
        except (OSError, ValueError):
            return None
        return data if len(data) <= MAX_KEPT else None


# --------------------------------------------------------------------------
# Listing and purging jobs
# --------------------------------------------------------------------------

def job_files(journal_folder: str | Path) -> list[Path]:
    """The PC job journals (plain files named ``<job_id>.jsonl`` right in the pc folder; links and anything else are left
    alone), oldest name first."""
    found: list[Path] = []
    try:
        with os.scandir(pc_folder(journal_folder)) as listing:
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
    """When a job's journal last changed: its newest record's time, else the file's own."""
    name = path.name[:-len(JOURNAL_SUFFIX)]
    try:
        newest = max((record.at for record in PcJournal(path.parent.parent, name).records()), default=0.0)
    except OSError:                                      # too big, or not readable: the file's own time
        newest = 0.0
    return newest or path.stat().st_mtime


_TEMP_RE = r"(?:\.[0-9a-f]{6}\.jarvis-tmp)?"


def _mine(job_id: str) -> re.Pattern[str]:
    """The names of one job's kept bytes and of the temporary files made on the way to them (exactly: "a-*" also lists job
    "a-1"'s)."""
    return re.compile(re.escape(job_id) + r"-\d{1,4}(?:-now-\d{1,2})?" + re.escape(KEPT_SUFFIX) + _TEMP_RE)


def _litter(folder: Path) -> list[tuple[Path, str]]:
    """The plain files in the pc folder that are kept bytes or their temporary files."""
    found: list[tuple[Path, str]] = []
    try:
        with os.scandir(folder) as listing:
            for entry in listing:
                if entry.name.endswith(KEPT_SUFFIX) or entry.name.endswith(".jarvis-tmp"):
                    try:
                        if entry.is_file(follow_symlinks=False):
                            found.append((Path(entry.path), entry.name))
                    except OSError:
                        continue
    except OSError:
        pass
    return found


def _remove(path: Path) -> bool:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.info("PC journal: a file was not removed (%s %s)", type(exc).__name__, getattr(exc, "winerror", "") or "")
        return False
    return True


def purge(journal_folder: str | Path, now: float | None = None, days: int = PURGE_DAYS) -> int:
    """Remove the jobs whose last record is more than ``days`` old, with their kept bytes and temporary files (the job's file
    last: a file still in use is left, with its job, for the next purge), then the kept bytes and temporary files that are older
    than that and have no job file any more. Jarvis's own records; the owner's files are never touched. The number of jobs
    removed."""
    cutoff = (time.time() if now is None else now) - max(1, int(days)) * _DAY_S
    removed = 0
    folder = pc_folder(journal_folder)
    for path in job_files(journal_folder):
        try:
            if last_activity(path) >= cutoff:
                continue
            mine = _mine(path.name[:-len(JOURNAL_SUFFIX)])
            left = [kept for kept, name in _litter(folder) if mine.fullmatch(name) and not _remove(kept)]
            if left:
                continue                                      # in use: the job stays, so the next purge looks again
            path.unlink()
            removed += 1
        except OSError as exc:
            logger.info("PC journal: an old job was not purged (%s %s)", type(exc).__name__,
                        getattr(exc, "winerror", "") or "")
    jobs = [_mine(path.name[:-len(JOURNAL_SUFFIX)]) for path in job_files(journal_folder)]
    for stray, name in _litter(folder):
        try:
            old = stray.stat().st_mtime < cutoff
        except OSError:
            continue
        if old and (name.endswith(".jarvis-tmp") or not any(each.fullmatch(name) for each in jobs)):
            _remove(stray)
    if removed:
        logger.info("PC journal: purged %d job(s) older than %d days", removed, days)
    return removed
