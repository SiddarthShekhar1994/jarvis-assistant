"""Undo for a PC job (PLAN-full-access section 5; BRIEF pc-6): before a command the owner allowed runs, Jarvis reads - by its own code,
never from Claude's words - what the command will change and saves it in the journal (pcjob.journal); one click later it puts
that back, also after a restart. No Qt, nothing in the app uses it yet.

One small class per undo shape the policy gives out (decision.UNDO_SHAPES): ``set_registry_value``, ``remove_registry_value``,
``write_file``, ``new_item``, ``move_item``, ``copy_item`` - and ``recycle``, the one of Jarvis's own recycle tool (the files and
folders it moved to the Recycle Bin; undo = taken back out of the bin, never over anything new). Each has

    prepare(decision) -> Before | None      read now; None when it can't be saved (the card then says "Can't be undone")
    line(before) -> str                     Jarvis's plain words for the card ("Undo: puts it back to 1"); a value the look tool
                                            would hide is never shown
    settle(before) -> dict                  read after the command: what it left (the "done" line's data)
    undo(item, confirm="") -> Outcome       from the journal alone

``PcUndo`` picks the class by the decision's shape and runs the Undo of a step or of the whole job (newest step first, stopping
at the first step that is refused or needs the owner's word). ``Outcome`` is UNDONE, ASK(now, back, token) - what is there now is
not what the command left, the owner must confirm - or REFUSED(reason, a fixed word). The owner's yes is the ASK's ``token`` (a
short hash of what is there now) passed back as ``confirm``: if what is there has changed since he was asked, it is a new ASK.
One Undo of a job at a time: another while one runs - or while a timed-out one is still stuck - is REFUSED("busy").

The rules, each with its own test:
  * Never overwrites something new in the old place, never deletes: a file, folder or copy the job made goes to the Recycle Bin
    (RecycleBin.recycle); a file's bytes go back through a temporary file and a rename, after the bytes that were there are kept in
    the journal; a registry value is written back, or removed when it was absent (its key stays).
  * Before any Undo the place or key named in the journal (a file on disk, which may have been changed) is judged again by the
    policy's own write rules (policy.judge_write): a place the policy closes is refused.
  * A file is opened as itself (never through a link, never one with more than one hard link, never one whose real path is not the
    judged one); registry values are read in the 64-bit view of HKCU only, with their exact type; a link, or a type that can't be
    put back exactly, is "Can't be undone".
  * Everything that touches a disk, the registry or the journal runs on a bounded worker (``limit_s``): a read that hangs is a
    refusal. A worker that timed out is cancelled: before every change (keeping bytes, writing, renaming, recycling) it looks, and
    a cancelled one changes nothing more (``cancelled()``; the seams look right before their one call). A call that finds all the
    places taken waits for one (up to the limit) before it is refused: parallel calls queue, they are not turned away.
  * The recycle tool's batch (``Recycle.perform``) looks at the job's end before every path and hands the bin an identity that stops
    matching when the batch's time runs out, so a bin call that was stuck and wakes up late refuses. ``Move`` says when the worker
    REALLY ends (the caller keeps its slot and refuses an Undo until then).
  * Logs carry the shape, the outcome word and counts: never a path, a key, a value or bytes.

The real disk and registry are ``undo_win`` (WinFiles, WinRegistry); the tests use a pretend disk over a temporary folder and a
FakeRegistry.

Known gaps: the journal is not signed (see pcjob.journal); a name with [ ] is judged by the policy as a wildcard and is "Can't be
undone" (the safe direction), and so is renaming a file to a type that runs; a move to another drive is "Can't be undone" (a rename only); how the real registry holds a REG_SZ
with an embedded NUL, or a REG_MULTI_SZ with empty items, is not verified (no real registry is ever written by a test); the Recycle
Bin's own refusal-free "nuke" mode (desktop.recycle) is not this module's; no folder is flushed after a rename.
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import ntpath
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..desktop import fileops as fo
from ..desktop.backend import FileIdentity
from . import look, policy
from .decision import (U_COPY, U_FILE_WRITE, U_MOVE, U_NEW_ITEM, U_RECYCLE, U_REGISTRY_REMOVE, U_REGISTRY_SET, Decision)
from .journal import DOING, DONE, FAILED, MAX_KEPT, SHAPES, UNDO_REFUSED, Item, JournalError, PcJournal, PcRecord
from .journal import UNDONE as STATE_UNDONE

logger = logging.getLogger(__name__)

UNDONE, ASK, REFUSED = "undone", "ask", "refused"            # what an Undo came to (an Outcome's kind)
MAX_REGISTRY = 1 << 20                  # a registry value saved: at most 1 MB
MAX_NAMES = 2000                        # a folder's own entries looked at
MAX_TREE = 2000                         # everything under a folder, looked at
LIMIT_S = 30.0                          # one prepare, settle or undo
SETTLE_S = 5.0                          # reading what a command left, for its closing line (the job does not wait for more)
MAX_BUSY = 4                            # bounded jobs at once (a stuck one keeps its place until it is over)
SHOWN = 40                              # characters of a value on a card
MAX_RECYCLE = 20                        # the paths of one recycle call
BIN_SLACK_S = 10.0                      # the bin's own date of an item may differ this much from Jarvis's clock
CANT = "Can't be undone."               # the card's words for a step Jarvis can't save
MAX_SHOWN_SOURCE = look.SCAN_CHARS      # a value longer than this is not shown at all

# Fixed words an Outcome's ``reason`` holds (REFUSED), besides desktop.fileops' own R_ codes and "closed:<decision kind>".
R_NOTHING = "nothing_to_do"             # UNDONE: it is as it was before already
R_KEY_STAYS = "key_stays"               # UNDONE: the value is removed, its (empty) key stays
R_TOO_LONG = "too_long"
R_FAILED = "failed"
R_NO_STEP = "no_step"                   # no such step in the journal, or none that was saved before its command
R_SAVED_CHANGED = "saved_copy_changed"  # the bytes kept in the journal are not the ones that were saved
R_NOT_PLACE = fo.R_MOVED_SINCE          # the place the journal names is not the place it was
R_BAD_LINE = "bad_journal_line"
R_BUSY = "busy"                         # an Undo of this job is running (or stuck) already
R_STOPPED = "stopped"                   # a recycle batch: the job ended, so nothing more is moved
R_GONE = "may_be_gone"                  # a recycle step the shell may have deleted for good: nothing in the bin to put back


class _Cant(Exception):
    """A step can't be saved (prepare): ``reason`` is a fixed word, only ever logged."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _Refuse(Exception):
    """An Undo that is refused, with its fixed reason word."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _Ask(Exception):
    """An Undo that needs the owner's word: plain words for what is there now and for what it would be put back to, and the token
    of what is there now (his yes only counts for that)."""

    def __init__(self, now: str, back: str, token: str) -> None:
        super().__init__("ask")
        self.now, self.back, self.token = now, back, token


class TimedOut(Exception):
    """A bounded call took longer than its limit (or the bound is full of stuck calls)."""


_local = threading.local()


def cancelled() -> bool:
    """On a bounded worker whose call timed out: True. Everything that CHANGES something looks right before it does (a seam's one
    call too: undo_win, the tests' fakes), so a call that was stuck and wakes up later changes nothing."""
    flag = getattr(_local, "cancel", None)
    return flag is not None and flag.is_set()


class FileRefused(Exception):
    """A file the seam will not open (``reason``: link, hardlink, cloud, device, drive, not_that_file, too_big, folder)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class RegistryRefused(Exception):
    """A registry key or value the seam will not use (``reason``: link, type, hive)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# --------------------------------------------------------------------------
# What the seams report
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Facts:
    """What one opened file or folder says of itself (opened as itself: never through a link)."""

    is_dir: bool
    size: int
    mtime_ns: int
    volume: int
    file_id: int

    def same(self, other: Facts | None) -> bool:
        """The same item, unchanged: the same volume and id and, for a file, the same size and time of last change."""
        if other is None or (self.volume, self.file_id) != (other.volume, other.file_id) or self.is_dir != other.is_dir:
            return False
        return self.is_dir or (self.size, self.mtime_ns) == (other.size, other.mtime_ns)

    def __repr__(self) -> str:
        return f"Facts(dir={self.is_dir})"


@dataclass(frozen=True)
class RegData:
    """One registry value: its type (look's words: string, expand_string, multi_string, dword, qword, binary, plus none) and its
    data (text, a list of text, a number, or bytes)."""

    kind: str
    data: Any = field(repr=False)


class Files(Protocol):
    """The disk, as Undo uses it. Every path is the real path the policy judged; every method may raise OSError, and FileRefused
    for what it will not open."""

    def inspect(self, path: str) -> Facts | None:
        """The facts of what is at ``path`` (opened as itself; its final path must be ``path``), None when nothing is there.
        FileRefused for a link, a file with more than one hard link, an online-only file, a device, another kind of drive."""
        ...

    def read(self, path: str, cap: int) -> tuple[Facts, bytes]:
        """The facts and the whole content of the file at ``path`` (one open); FileRefused("too_big") above ``cap``."""
        ...

    def names(self, path: str, limit: int) -> list[str] | None:
        """The names of what is directly in the folder ``path``; None when there are more than ``limit``."""
        ...

    def tree(self, path: str, limit: int) -> list[tuple[str, int, int]] | None:
        """Everything under the folder ``path``: (name relative to it, size, time of last change); None when there are more than
        ``limit`` entries. A link is not entered."""
        ...

    def replace_bytes(self, path: str, data: bytes) -> None:
        """Make ``path`` hold ``data``: the folder it is in is held, the bytes go to a temporary file in it, flushed, then over
        the file (which keeps its streams, attributes and access rights) or, when nothing is there, renamed into place."""
        ...

    def rename(self, source: str, target: str) -> None:
        """Move ``source`` to ``target`` on its own volume, never over anything (OSError)."""
        ...


class Registry(Protocol):
    """HKCU in the 64-bit view, as Undo uses it. ``parts`` are the key's names below HKCU."""

    def key_exists(self, parts: tuple[str, ...]) -> bool: ...

    def read_value(self, parts: tuple[str, ...], name: str) -> RegData | None:
        """The value ("" is the default value), None when there is none; RegistryRefused for a key that is a link or a type
        that can't be put back exactly."""
        ...

    def write_value(self, parts: tuple[str, ...], name: str, value: RegData) -> None:
        """Set the value, making the key when it is not there."""
        ...

    def delete_value(self, parts: tuple[str, ...], name: str) -> None:
        """Remove the value (its key stays)."""
        ...


# --------------------------------------------------------------------------
# What prepare saves, and what an Undo answers
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Before:
    """What is saved before a command runs: ``data`` the small facts the journal line holds, ``kept`` the bytes that go beside it
    (a file's old bytes - an empty file's are none, and kept all the same -, a registry value as it was; None for nothing to
    keep). Nothing of it is ever logged."""

    shape: str
    data: dict[str, str | int | bool] = field(repr=False)
    kept: bytes | None = field(default=None, repr=False)

    def __repr__(self) -> str:
        return f"Before({self.shape})"


@dataclass(frozen=True)
class Outcome:
    """What an Undo came to: UNDONE (``reason``: "" or a note word), ASK (``now`` and ``back``: plain words for what is there and
    for what it would be put back to; ``token``: what the owner's yes must carry back) or REFUSED (``reason``: a fixed word)."""

    kind: str
    reason: str = ""
    now: str = field(default="", repr=False)
    back: str = field(default="", repr=False)
    token: str = field(default="", repr=False)


@dataclass(frozen=True)
class JobUndo:
    """The Undo of a whole job: the steps that came to an answer, newest first, and the step it stopped at (0: it went through; -1: it
    could not start - the journal can't be read, or another Undo of the job is running)."""

    results: tuple[tuple[int, Outcome], ...] = ()
    stopped: int = 0

    @property
    def complete(self) -> bool:
        return not self.stopped


@dataclass(frozen=True)
class Seams:
    """What a job's Undo reaches the PC with: the disk, the registry and the Recycle Bin (the real ones are ``undo_win.real_seams()``;
    the tests' are pretend ones)."""

    files: Files = field(repr=False)
    registry: Registry = field(repr=False)
    bin: Any = field(repr=False)

    def __repr__(self) -> str:
        return "Seams()"


# --------------------------------------------------------------------------
# Plain words
# --------------------------------------------------------------------------

def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _size_text(size: int) -> str:
    if size < 1024:
        return f"{size} byte{'s' if size != 1 else ''}"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def _cut(text: str) -> str:
    return text if len(text) <= SHOWN else text[:SHOWN - 1] + "\u2026"


NOT_SHOWN = "a value Jarvis doesn't show"


def value_words(name: str, value: RegData | None, names_only: bool = False) -> str:
    """A registry value in plain words for a card: what the look tool would show of it, cut short; nothing of a value it would hide
    (a name or text that says a secret, a text in doubt), of one longer than the look reads, or of binary data; nothing of any value
    of a key the look tool shows by name only (``names_only``: RunMRU, TypedPaths ...)."""
    if value is None:
        return "not set"
    if names_only:
        return NOT_SHOWN
    data = value.data
    if isinstance(data, (bytes, bytearray)):
        return f"binary data ({len(data)} bytes)"
    if isinstance(data, list):
        if len(data) > look.SCAN_ITEMS or any(len(str(each)) > MAX_SHOWN_SOURCE for each in data):
            return f"a list of {len(data)} items"
    elif isinstance(data, str) and len(data) > MAX_SHOWN_SOURCE:
        return f"a long text ({len(data)} characters)"
    row = look.Look._value(look.RegValue(name, value.kind, data))
    shown = row.get("value")
    if shown is None or shown in (look.HIDDEN, look.ASK):
        return NOT_SHOWN
    return _cut(str(shown))


def _tree_sha(rows: list[tuple[str, int, int]]) -> str:
    """A digest of everything under a folder: its names, and its files' sizes and times of last change."""
    return sha("\n".join(sorted(f"{name.casefold()}|{size}|{mtime}" for name, size, mtime in rows)).encode("utf-8", "replace"))


def _token(*parts: Any) -> str:
    """What the owner's yes is tied to: a short hash of what is there now."""
    return sha("|".join(str(each) for each in parts).encode("utf-8", "replace"))[:16]


def _identity(facts: Facts) -> FileIdentity:
    """The Recycle Bin's identity of an item, from the facts that were checked (the bin compares it once more right before its call)."""
    return FileIdentity(facts.volume, facts.file_id, facts.size, facts.mtime_ns, facts.is_dir)


def _file_words(facts: Facts | None) -> str:
    if facts is None:
        return "nothing there"
    return "a folder" if facts.is_dir else f"a file of {_size_text(facts.size)}"


# --------------------------------------------------------------------------
# The journal's small facts
# --------------------------------------------------------------------------

def _facts_data(facts: Facts) -> dict[str, str | int | bool]:
    return {"dir": facts.is_dir, "vol": facts.volume, "fid": facts.file_id, "size": facts.size, "mtime": facts.mtime_ns}


def _facts_of(data: dict[str, Any]) -> Facts | None:
    values = [data.get(name) for name in ("dir", "vol", "fid", "size", "mtime")]
    if not isinstance(values[0], bool) or any(isinstance(each, bool) or not isinstance(each, int) for each in values[1:]):
        return None
    return Facts(values[0], values[3], values[4], values[1], values[2])


def _text(data: dict[str, Any], name: str) -> str:
    value = data.get(name)
    if not isinstance(value, str) or not value:
        raise _Refuse(R_BAD_LINE)
    return value


def _flag(data: dict[str, Any], name: str) -> bool:
    value = data.get(name, False)
    return value is True


def _after_of(item: Item) -> dict[str, Any] | None:
    """What the command left, as its "done" (or "failed") line saved it; None when the job ended before (a crash)."""
    for record in reversed(item.records):
        if not record.undo and record.state in (DONE, FAILED) and record.data:
            return record.data
    return None


# ---- registry values, saved as bytes --------------------------------------------------------------------------------

_KINDS = ("string", "expand_string", "multi_string", "dword", "qword", "binary", "none")


def encode_value(value: RegData) -> bytes:
    data = value.data
    if value.kind in ("binary", "none"):
        data = bytes(data).hex()
    return json.dumps({"kind": value.kind, "data": data}, sort_keys=True, separators=(",", ":")).encode("ascii")


def decode_value(raw: bytes) -> RegData | None:
    """A saved value read back, exactly; None for anything that is not one."""
    try:
        found = json.loads(raw.decode("ascii"))
        kind, data = found["kind"], found["data"]
    except (UnicodeDecodeError, ValueError, KeyError, TypeError, RecursionError):
        return None
    if kind not in _KINDS:
        return None
    if kind in ("string", "expand_string"):
        return RegData(kind, data) if isinstance(data, str) else None
    if kind == "multi_string":
        return RegData(kind, list(data)) if isinstance(data, list) and all(isinstance(each, str) for each in data) else None
    if kind in ("dword", "qword"):
        top = 1 << (32 if kind == "dword" else 64)
        return RegData(kind, data) if isinstance(data, int) and not isinstance(data, bool) and 0 <= data < top else None
    try:
        return RegData(kind, bytes.fromhex(data)) if isinstance(data, str) else None
    except ValueError:
        return None


def raw_size(value: RegData) -> int:
    """The bytes the registry holds for a value (text is two bytes a character, with its end mark)."""
    data = value.data
    if isinstance(data, str):
        return 2 * (len(data) + 1)
    if isinstance(data, list):
        return 2 * (sum(len(each) + 1 for each in data) + 1)
    if isinstance(data, int):
        return 4 if value.kind == "dword" else 8
    return len(data)


def _valid(value: RegData | None) -> bool:
    """A value the saved form can bring back exactly."""
    return value is not None and decode_value(encode_value(value)) == value


# --------------------------------------------------------------------------
# The bound and what Undo is made of
# --------------------------------------------------------------------------

class Context:
    """What every shape shares: the journal, the job (the policy's view of this PC), the disk, the registry, the Recycle Bin and
    the bound. ``bin`` is anything with ``recycle(path, identity=None)`` (desktop.recycle.RecycleBin)."""

    def __init__(self, journal: PcJournal, job: Any, files: Files, registry: Registry, bin: Any, *,
                 limit_s: float = LIMIT_S) -> None:
        self.journal, self.job, self.files, self.registry, self.bin = journal, job, files, registry, bin
        self.limit_s = float(limit_s)
        self._busy = threading.BoundedSemaphore(MAX_BUSY)
        self.gate = threading.Lock()            # held by the one Undo that is running - until its worker is over, stuck or not

    def __repr__(self) -> str:
        return "Context()"

    def run(self, work: Callable[[], Any], release: threading.Lock | None = None, limit_s: float | None = None) -> Any:
        """``work()`` on a worker thread and its answer (or what it raises); TimedOut when it takes longer than the limit, or when
        MAX_BUSY stuck calls still hold every place after the limit (a place is waited for: parallel calls queue for one, they are
        not refused). A call that times out is cancelled (``cancelled()``). ``release`` (a lock the caller holds) is released when
        the worker is over - or here, when no worker was started. ``limit_s``: a shorter limit than the context's."""
        limit = self.limit_s if limit_s is None else min(self.limit_s, max(0.0, float(limit_s)))
        if not self._busy.acquire(timeout=limit):
            if release is not None:
                release.release()
            raise TimedOut()
        box: list[tuple[bool, Any]] = []
        done = threading.Event()
        cancel = threading.Event()

        def go() -> None:
            _local.cancel = cancel
            try:
                box.append((True, work()))
            except BaseException as exc:  # noqa: BLE001 - whatever it does, the caller gets it
                box.append((False, exc))
            finally:
                _local.cancel = None
                self._busy.release()
                if release is not None:
                    release.release()
                done.set()

        try:
            threading.Thread(target=go, name="pc-undo", daemon=True).start()
        except Exception:  # noqa: BLE001 - no thread: the place goes back
            self._busy.release()
            if release is not None:
                release.release()
            raise TimedOut() from None
        if not done.wait(limit):
            cancel.set()
            raise TimedOut()
        ok, value = box[0]
        if ok:
            return value
        raise value

    @staticmethod
    def check() -> None:
        """On a worker: stop (TimedOut) when its call has timed out - looked at right before every change."""
        if cancelled():
            raise TimedOut()

    def judge(self, text: str, name: str | None = None, *, item: str = policy.ITEM_FILE) -> policy.Judged:
        """The policy's own write rules on one place or key; _Refuse("closed:<kind>") for one it closes."""
        found = policy.judge_write(self.job, text, name, item=item)
        if found.refused:
            raise _Refuse(f"closed:{found.refused}")
        if found.fs is None and found.reg is None:
            raise _Refuse("closed:refused_unreadable")
        return found

    def place(self, text: str, item: str) -> str:
        """The real path of ``text`` once the policy's write rules have judged it as ``item`` (a file, a folder somebody made, or a
        folder that is moved)."""
        found = self.judge(text, item=item)
        if found.fs is None:                                   # a registry key where a path should be
            raise _Refuse("closed:refused_unreadable")
        return found.fs.real_full

    def keep_now(self, seq: int, data: bytes) -> None:
        """What is there now, kept in the journal (a copy of its own for this attempt) before anything is changed."""
        self.check()
        self.journal.keep_bytes(seq, data, now=self.journal.next_now(seq))

    def begin_undo(self, item: Item) -> None:
        """The "doing" line of an Undo, before anything is changed (JournalError: nothing is changed)."""
        self.check()
        self.journal.append(PcRecord(item.seq, item.key, DOING, undo=True))


# --------------------------------------------------------------------------
# The shapes
# --------------------------------------------------------------------------

class Shape:
    """One undo shape. ``prepare``, ``line``, ``settle`` and ``undo`` as the module doc says; the work of each is in the
    underscore methods."""

    name = ""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx

    # ---- prepare -------------------------------------------------------------------------------------------------

    def prepare(self, decision: Decision) -> Before | None:
        try:
            targets = tuple(decision.targets)
            if not all(isinstance(each, str) and each and len(each) <= 1024 for each in targets):
                raise _Cant("targets")
            return self.ctx.run(lambda: self._prepare(decision, targets))
        except _Cant as cant:
            logger.info("PC undo: %s not saved (%s)", self.name, cant.reason)
        except _Refuse as refused:                  # the policy's own rules close the place: it can't be put back
            logger.info("PC undo: %s not saved (%s)", self.name, refused.reason)
        except TimedOut:
            logger.info("PC undo: %s not saved (%s)", self.name, R_TOO_LONG)
        except (FileRefused, RegistryRefused) as refused:
            logger.info("PC undo: %s not saved (%s)", self.name, refused.reason)
        except Exception as exc:  # noqa: BLE001 - whatever goes wrong, nothing is promised
            logger.info("PC undo: %s not saved (%s)", self.name, type(exc).__name__)
        return None

    def _prepare(self, decision: Decision, targets: tuple[str, ...]) -> Before:
        raise NotImplementedError

    def line(self, before: Before) -> str:
        raise NotImplementedError

    # ---- settle --------------------------------------------------------------------------------------------------

    def settle(self, before: Before, limit_s: float | None = None) -> dict[str, str | int | bool]:
        """What the command left (read now): the data of the step's "done" line. {} when it can't be read."""
        try:
            return self.ctx.run(lambda: self._settle(before), limit_s=limit_s)
        except TimedOut:
            logger.info("PC undo: %s not read after (%s)", self.name, R_TOO_LONG)
        except (FileRefused, RegistryRefused) as refused:
            logger.info("PC undo: %s not read after (%s)", self.name, refused.reason)
        except Exception as exc:  # noqa: BLE001
            logger.info("PC undo: %s not read after (%s)", self.name, type(exc).__name__)
        return {}

    def _settle(self, before: Before) -> dict[str, str | int | bool]:
        raise NotImplementedError

    # ---- undo ----------------------------------------------------------------------------------------------------

    def undo(self, item: Item, confirm: str = "") -> Outcome:
        """Put the step back (see the module doc), on the bounded worker that is calling. Never raises."""
        try:
            outcome = self._undo(item, confirm)
        except _Ask as ask:
            outcome = Outcome(ASK, now=ask.now, back=ask.back, token=ask.token)
        except _Refuse as refused:
            outcome = Outcome(REFUSED, refused.reason)
        except TimedOut:
            outcome = Outcome(REFUSED, R_TOO_LONG)
        except JournalError:
            outcome = Outcome(REFUSED, fo.R_JOURNAL)
        except (FileRefused, RegistryRefused) as refused:
            outcome = Outcome(REFUSED, refused.reason)
        except Exception as exc:  # noqa: BLE001
            logger.warning("PC undo: %s broke (%s)", self.name, type(exc).__name__)
            outcome = Outcome(REFUSED, R_FAILED)
        return outcome

    def _undo(self, item: Item, confirm: str) -> Outcome:
        raise NotImplementedError

    @staticmethod
    def _yes(confirm: str, token: str, now: Callable[[], str], back: Callable[[], str]) -> None:
        """The owner's yes is this ASK's token: anything else (what is there has changed since, or no token) is an ASK."""
        if not (isinstance(confirm, str) and confirm and confirm == token):
            raise _Ask(now(), back(), token)

    @staticmethod
    def _before_data(item: Item) -> dict[str, Any]:
        doing = item.doing
        if doing is None:
            raise _Refuse(R_NO_STEP)
        return doing.data


# ---- registry -----------------------------------------------------------------------------------------------------------

def _value_name(name: str) -> str:
    """The name of a value as the registry has it: a command calls the default value "(default)" - exactly that, not
    "(default) " - and the registry's own name for it is the empty one."""
    return "" if name.casefold() == "(default)" else name


class _RegistryShape(Shape):
    """A value of a key under HKCU, saved as it was (its exact type and data), or as absent."""

    def _prepare(self, decision: Decision, targets: tuple[str, ...]) -> Before:
        if len(targets) != 1 or targets[0].count("::") != 1:
            raise _Cant("targets")
        key, _sep, name = targets[0].partition("::")
        if not name:
            raise _Cant("name")                         # a value with no name is the default one: asked for as "(default)"
        found = self.ctx.judge(key, name)
        reg = found.reg
        if reg is None or reg.hive != "HKCU":
            raise _Cant("hive")
        key_there = self.ctx.registry.key_exists(reg.parts)
        value = self.ctx.registry.read_value(reg.parts, _value_name(name)) if key_there else None
        if value is not None and not _valid(value):
            raise _Cant("type")
        if value is not None and raw_size(value) > MAX_REGISTRY:
            raise _Cant("too_big")
        kept = encode_value(value) if value is not None else None
        return Before(self.name, {"key": reg.key, "name": name, "key_there": key_there, "there": value is not None,
                                  "kind": value.kind if value else "", "size": len(kept or b""), "kept": sha(kept) if kept else ""}, kept)

    def _settle(self, before: Before) -> dict[str, str | int | bool]:
        reg = self.ctx.judge(_text(before.data, "key"), _text(before.data, "name")).reg
        assert reg is not None
        value = self.ctx.registry.read_value(reg.parts, _value_name(_text(before.data, "name"))) \
            if self.ctx.registry.key_exists(reg.parts) else None
        return {"there": value is not None, "sha": sha(encode_value(value)) if value is not None else ""}

    def _undo(self, item: Item, confirm: str) -> Outcome:
        data = self._before_data(item)
        key, name = _text(data, "key"), _text(data, "name")
        reg = self.ctx.judge(key, name).reg
        if reg is None or reg.hive != "HKCU" or reg.key.casefold() != key.casefold():
            raise _Refuse(R_NOT_PLACE)
        was: RegData | None = None
        if _flag(data, "there"):
            kept = self.ctx.journal.read_kept(item.seq)
            if kept is None or sha(kept) != data.get("kept"):
                raise _Refuse(R_SAVED_CHANGED)
            was = decode_value(kept)
            if was is None:
                raise _Refuse(R_SAVED_CHANGED)
        registry = self.ctx.registry
        real = _value_name(name)
        now = registry.read_value(reg.parts, real) if registry.key_exists(reg.parts) else None
        if now == was:
            return Outcome(UNDONE, R_NOTHING)
        after = _after_of(item)
        ours = after is not None and (sha(encode_value(now)) if now is not None else "") == after.get("sha", "") \
            and (now is not None) == _flag(after, "there")
        if not ours:
            names_only = look._names_only(reg)
            self._yes(confirm, _token(key.casefold(), name, sha(encode_value(now)) if now is not None else "none"),
                      lambda: value_words(name, now, names_only), lambda: value_words(name, was, names_only))
        if now is not None:
            self.ctx.keep_now(item.seq, encode_value(now))                           # what is there is kept first
        self.ctx.begin_undo(item)
        self.ctx.check()
        if was is not None:
            registry.write_value(reg.parts, real, was)
        else:
            registry.delete_value(reg.parts, real)
        if (registry.read_value(reg.parts, real) if registry.key_exists(reg.parts) else None) != was:
            raise _Refuse(R_FAILED)
        return Outcome(UNDONE, R_KEY_STAYS if was is None and not _flag(data, "key_there") else "")


    def _words(self, data: dict[str, Any], before: Before) -> str:
        """The saved value in plain words - none of it for a key the look tool shows by name only, or one the policy now closes."""
        try:
            reg = self.ctx.judge(str(data.get("key", "")), str(data.get("name", ""))).reg
            hidden = reg is None or look._names_only(reg)
        except _Refuse:
            hidden = True
        return value_words(str(data.get("name", "")), decode_value(before.kept or b""), hidden)


class SetRegistryValue(_RegistryShape):
    name = U_REGISTRY_SET

    def line(self, before: Before) -> str:
        data = before.data
        if not _flag(data, "there"):
            tail = "" if _flag(data, "key_there") else " The empty key stays."
            return "Undo: removes the value again (it wasn't set)." + tail
        words = self._words(data, before)
        if words == NOT_SHOWN:
            return "Undo: puts the old value back (Jarvis doesn't show it)."
        return f"Undo: puts it back to {words}."


class RemoveRegistryValue(_RegistryShape):
    name = U_REGISTRY_REMOVE

    def line(self, before: Before) -> str:
        data = before.data
        if not _flag(data, "there"):
            return "Nothing to put back: that value isn't set."
        words = self._words(data, before)
        if words == NOT_SHOWN:
            return "Undo: puts the value back (Jarvis doesn't show it)."
        return f"Undo: puts the value back ({words})."


# ---- files --------------------------------------------------------------------------------------------------------------

class WriteFile(Shape):
    """A file that exists: its bytes (up to 50 MB) are kept, and put back while the file is still what the command left."""

    name = U_FILE_WRITE

    def _prepare(self, decision: Decision, targets: tuple[str, ...]) -> Before:
        if len(targets) != 1:
            raise _Cant("targets")
        path = self.ctx.place(targets[0], policy.ITEM_FILE)
        facts, data = self.ctx.files.read(path, MAX_KEPT)
        if facts.is_dir:
            raise _Cant("folder")
        return Before(self.name, {"path": path, "size": len(data), "sha": sha(data)}, data)

    def line(self, before: Before) -> str:
        size = before.data.get("size")
        return f"Undo: puts the file back as it was ({_size_text(size) if isinstance(size, int) else 'its old content'})."

    def _settle(self, before: Before) -> dict[str, str | int | bool]:
        path = _text(before.data, "path")
        if self.ctx.files.inspect(path) is None:
            return {"there": False}
        facts, data = self.ctx.files.read(path, MAX_KEPT)
        return {"there": True, "size": len(data), "sha": sha(data)}

    def _undo(self, item: Item, confirm: str) -> Outcome:
        data = self._before_data(item)
        path, old_sha = _text(data, "path"), _text(data, "sha")
        if self.ctx.place(path, policy.ITEM_FILE).casefold() != path.casefold():
            raise _Refuse(R_NOT_PLACE)
        kept = self.ctx.journal.read_kept(item.seq)
        if kept is None or sha(kept) != old_sha:
            raise _Refuse(R_SAVED_CHANGED)
        files = self.ctx.files
        now: bytes | None = None
        facts = files.inspect(path)
        if facts is not None:
            if facts.is_dir:
                raise _Refuse(fo.R_OCCUPIED)
            facts, now = files.read(path, MAX_KEPT)
        if now is not None and sha(now) == old_sha:
            return Outcome(UNDONE, R_NOTHING)
        after = _after_of(item)
        if after is None:
            ours = False
        elif now is None:
            ours = not _flag(after, "there")
        else:
            ours = _flag(after, "there") and sha(now) == after.get("sha")
        if not ours:
            self._yes(confirm, _token(path.casefold(), "none" if now is None else sha(now)),
                      lambda: "no file there" if now is None else _file_words(facts), lambda: f"the old file ({_size_text(len(kept))})")
        if now is not None:
            self.ctx.keep_now(item.seq, now)                                         # what is there is kept first
        self.ctx.begin_undo(item)
        self.ctx.check()
        try:
            files.replace_bytes(path, kept)
        except OSError as exc:
            raise _Refuse(fo.R_DISK_FULL if exc.errno == errno.ENOSPC else fo.R_ACCESS if isinstance(exc, PermissionError)
                          else R_FAILED) from None
        if sha(files.read(path, MAX_KEPT)[1]) != old_sha:
            raise _Refuse(R_FAILED)
        return Outcome(UNDONE)


class _MadeItem(Shape):
    """A file or folder the command made at a place where nothing was: undone by moving it to the Recycle Bin."""

    index = 0                                           # which of the decision's targets is the made one

    def _made(self, decision: Decision) -> bool:
        raise NotImplementedError

    def _prepare(self, decision: Decision, targets: tuple[str, ...]) -> Before:
        wanted = self.index + 1
        if len(targets) != wanted:
            raise _Cant("targets")
        folder = self._is_folder(decision, targets)
        path = self.ctx.place(targets[self.index], policy.ITEM_MOVED_FOLDER if folder else policy.ITEM_FILE)
        if self.ctx.files.inspect(path) is not None:
            raise _Cant("there")                        # something is there already: the command will not make it
        parent = self.ctx.files.inspect(ntpath.dirname(path))
        if parent is None or not parent.is_dir:
            raise _Cant("parent")                       # a folder the command would make on the way is not put back
        return Before(self.name, {"path": path, "dir": folder})

    def _is_folder(self, decision: Decision, targets: tuple[str, ...]) -> bool:
        raise NotImplementedError

    def _settle(self, before: Before) -> dict[str, str | int | bool]:
        path = _text(before.data, "path")
        files = self.ctx.files
        facts = files.inspect(path)
        if facts is None:
            return {"there": False}
        out: dict[str, str | int | bool] = {"there": True, **_facts_data(facts)}
        if facts.is_dir:
            rows = files.tree(path, MAX_TREE)
            out["tree"] = _tree_sha(rows) if rows is not None else ""
        elif facts.size <= MAX_KEPT:
            out["sha"] = sha(files.read(path, MAX_KEPT)[1])
        return out

    def _undo(self, item: Item, confirm: str) -> Outcome:
        data = self._before_data(item)
        path = _text(data, "path")
        folder = _flag(data, "dir")
        if self.ctx.place(path, policy.ITEM_MOVED_FOLDER if folder else policy.ITEM_FILE).casefold() != path.casefold():
            raise _Refuse(R_NOT_PLACE)
        files = self.ctx.files
        facts = files.inspect(path)
        if facts is None:
            return Outcome(UNDONE, R_NOTHING)
        after = _after_of(item)
        ours = after is not None and _flag(after, "there") and self._is_ours(path, facts, after)
        if not ours:
            self._yes(confirm, self._now_token(path, facts), lambda: self._now_words(path, facts),
                      lambda: "moves it to the Recycle Bin")
        self.ctx.begin_undo(item)
        self.ctx.check()
        try:
            self.ctx.bin.recycle(path, _identity(facts))        # the bin compares it once more right before its call
        except fo.RecycleUnavailable as unavailable:
            raise _Refuse(unavailable.reason) from None
        except OSError as exc:
            raise _Refuse(fo.R_ACCESS if isinstance(exc, PermissionError) else R_FAILED) from None
        if files.inspect(path) is not None:
            raise _Refuse(R_FAILED)
        return Outcome(UNDONE)

    def _now_token(self, path: str, facts: Facts) -> str:
        if facts.is_dir:
            rows = self.ctx.files.tree(path, MAX_TREE)
            return _token(path.casefold(), "dir", _tree_sha(rows) if rows is not None else "big")
        return _token(path.casefold(), "file", facts.volume, facts.file_id, facts.size, facts.mtime_ns)

    def _is_ours(self, path: str, facts: Facts, after: dict[str, Any]) -> bool:
        """What is there is what the command left: the same item unchanged - or, for a file, the same content (a later step that
        changed it and was put back has made it a new file of the same bytes); for a folder, everything under it the same (names,
        sizes, times of last change; too many to look at is not the same)."""
        if facts.is_dir:
            if not _flag(after, "dir"):
                return False
            saved = after.get("tree")
            rows = self.ctx.files.tree(path, MAX_TREE)
            return bool(saved) and isinstance(saved, str) and rows is not None and _tree_sha(rows) == saved
        if _facts_of(after) is not None and facts.same(_facts_of(after)):
            return True
        saved_sha = after.get("sha")
        if not isinstance(saved_sha, str) or not saved_sha or _flag(after, "dir") or facts.size > MAX_KEPT:
            return False
        return sha(self.ctx.files.read(path, MAX_KEPT)[1]) == saved_sha

    def _now_words(self, path: str, facts: Facts) -> str:
        if facts.is_dir:
            names = self.ctx.files.names(path, MAX_NAMES)
            return "a folder" if names is None or names else "an empty folder"
        return _file_words(facts)


class NewItem(_MadeItem):
    name = U_NEW_ITEM

    def _is_folder(self, decision: Decision, targets: tuple[str, ...]) -> bool:
        return "folder" in decision.what.casefold()

    def line(self, before: Before) -> str:
        return "Undo: moves the new folder to the Recycle Bin." if _flag(before.data, "dir") \
            else "Undo: moves the new file to the Recycle Bin."


class CopyItem(_MadeItem):
    name = U_COPY
    index = 1                                           # targets: the source, then where the copy lands

    def _is_folder(self, decision: Decision, targets: tuple[str, ...]) -> bool:
        source = policy.judge_read(self.ctx.job, targets[0])
        if source.refused or source.fs is None:
            raise _Cant("source")
        facts = self.ctx.files.inspect(source.fs.real_full)
        if facts is None:
            raise _Cant("source")
        return facts.is_dir

    def line(self, before: Before) -> str:
        return "Undo: moves the copy to the Recycle Bin. The original is not touched."


class MoveItem(Shape):
    """A file or folder moved or renamed: put back by moving it to where it was, never over anything."""

    name = U_MOVE

    def _prepare(self, decision: Decision, targets: tuple[str, ...]) -> Before:
        if len(targets) != 2:
            raise _Cant("targets")
        files = self.ctx.files
        probe = self.ctx.place(targets[0], policy.ITEM_FOLDER)
        facts = files.inspect(probe)
        if facts is None:
            raise _Cant("source")
        item = policy.ITEM_MOVED_FOLDER if facts.is_dir else policy.ITEM_FILE
        source = self.ctx.place(targets[0], item)
        landing = self.ctx.place(targets[1], item)
        if files.inspect(landing) is not None:
            raise _Cant("there")                        # something is where it would land: the command will not do it
        return Before(self.name, {"src": source, "dst": landing, **_facts_data(facts)})

    def line(self, before: Before) -> str:
        return "Undo: moves it back to where it was."

    def _settle(self, before: Before) -> dict[str, str | int | bool]:
        facts = self.ctx.files.inspect(_text(before.data, "dst"))
        if facts is None:
            return {"there": False}
        return {"there": True, **_facts_data(facts)}

    def _undo(self, item: Item, confirm: str) -> Outcome:
        data = self._before_data(item)
        source, landing = _text(data, "src"), _text(data, "dst")
        was = _facts_of(data)
        if was is None:
            raise _Refuse(R_BAD_LINE)
        kind = policy.ITEM_MOVED_FOLDER if was.is_dir else policy.ITEM_FILE
        for text in (source, landing):
            if self.ctx.place(text, kind).casefold() != text.casefold():
                raise _Refuse(R_NOT_PLACE)
        files = self.ctx.files
        here = files.inspect(landing)
        old = files.inspect(source)
        if old is not None:
            if here is None and (old.volume, old.file_id, old.is_dir) == (was.volume, was.file_id, was.is_dir):
                return Outcome(UNDONE, R_NOTHING)       # it never left (the command did not run, or failed)
            raise _Refuse(fo.R_OCCUPIED)                 # something else is in the old place: never overwritten
        if here is None:
            raise _Refuse(R_NOT_PLACE)                   # it is not where the command put it
        parent = files.inspect(ntpath.dirname(source))
        if parent is None or not parent.is_dir:
            raise _Refuse(fo.R_OLD_PLACE_GONE)
        after = _after_of(item)
        left = _facts_of(after) if after is not None and _flag(after, "there") else None
        if not (left is not None and here.same(left)):
            self._yes(confirm, _token(landing.casefold(), here.volume, here.file_id, here.size, here.mtime_ns, here.is_dir),
                      lambda: _file_words(here), lambda: "moves it back to where it was")
        self.ctx.begin_undo(item)
        self.ctx.check()
        try:
            files.rename(landing, source)
        except OSError as exc:
            raise _Refuse(fo.R_NAME_CLASH if isinstance(exc, FileExistsError) else fo.R_ACCESS if isinstance(
                exc, PermissionError) else R_FAILED) from None
        back = files.inspect(source)
        if back is None or not back.same(here):
            raise _Refuse(R_FAILED)
        return Outcome(UNDONE)


# ---- the recycle tool's step -------------------------------------------------------------------------------------------------

class _Permit(FileIdentity):
    """The identity a batch hands the bin: it stops matching once ``void`` is set (the batch's time ran out), and the bin compares it
    once more right before its one call, so a call that was stuck and wakes up late refuses ("changed") instead of moving."""

    def __init__(self, void: threading.Event, *fields: Any) -> None:
        super().__init__(*fields)
        object.__setattr__(self, "_void", void)

    def same_item(self, other: Any) -> bool:
        return not self._void.is_set() and super().same_item(other)


class Move:
    """One recycle batch in flight: what it has moved, and when its worker REALLY ends (``over``, set in the worker's own ``finally``
    - not when ``perform`` returned, which may be long before). ``void`` is set when the batch's time ran out. ``when_over(fn)``:
    ``fn`` runs on a thread of its own once the worker is over (at once when it is)."""

    def __init__(self) -> None:
        self.paths: list[str] = []
        self.started = threading.Event()
        self.void = threading.Event()
        self.over = threading.Event()
        self._lock = threading.Lock()
        self._then: list[Callable[[], None]] = []

    def __repr__(self) -> str:
        return "Move()"

    def finish(self) -> None:
        with self._lock:
            first = not self.over.is_set()
            self.over.set()
            then, self._then = self._then, []
        if first:
            for fn in then:
                self._go(fn)

    def when_over(self, fn: Callable[[], None]) -> None:
        with self._lock:
            if not self.over.is_set():
                self._then.append(fn)
                return
        self._go(fn)

    @staticmethod
    def _go(fn: Callable[[], None]) -> None:
        def run() -> None:
            try:
                fn()
            except Exception as exc:  # noqa: BLE001 - nothing to tell: the step stays "doing", Undo asks the owner
                logger.warning("PC undo: the end of a recycle was not recorded (%s)", type(exc).__name__)

        threading.Thread(target=run, name="pc-recycle-end", daemon=True).start()


@dataclass(frozen=True)
class RecycleItem:
    """One path of a recycle call, as it was when the card was made: its judged real path, its identity and, for a folder, a digest
    of everything under it."""

    path: str = field(repr=False)
    is_dir: bool
    volume: int
    file_id: int
    size: int
    mtime_ns: int
    tree: str = field(default="", repr=False)

    def identity(self, void: threading.Event | None = None) -> FileIdentity:
        if void is None:
            return FileIdentity(self.volume, self.file_id, self.size, self.mtime_ns, self.is_dir)
        return _Permit(void, self.volume, self.file_id, self.size, self.mtime_ns, self.is_dir)

    def here(self, facts: Facts | None) -> bool:
        """``facts`` is this very item (the same volume, id and kind: a restored item keeps them)."""
        return facts is not None and (facts.volume, facts.file_id, facts.is_dir) == (self.volume, self.file_id, self.is_dir)


def encode_items(items: list[RecycleItem]) -> bytes:
    rows = [{"p": each.path, "d": each.is_dir, "v": each.volume, "f": each.file_id, "s": each.size, "m": each.mtime_ns, "t": each.tree}
            for each in items]
    return json.dumps(rows, sort_keys=True, separators=(",", ":")).encode("ascii")


def decode_items(raw: bytes) -> list[RecycleItem] | None:
    """The paths a recycle step saved, read back exactly; None for anything that is not one."""
    try:
        rows = json.loads(raw.decode("ascii"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_RECYCLE:
        return None
    found: list[RecycleItem] = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"p", "d", "v", "f", "s", "m", "t"}:
            return None
        path, is_dir, tree = row["p"], row["d"], row["t"]
        numbers = [row[name] for name in ("v", "f", "s", "m")]
        if not isinstance(path, str) or not path or len(path) > 1024 or not isinstance(is_dir, bool) \
                or not isinstance(tree, str) or len(tree) > 100 \
                or any(isinstance(each, bool) or not isinstance(each, int) for each in numbers):
            return None
        found.append(RecycleItem(path, is_dir, *numbers, tree))
    return found


def recycle_paths(before: Before) -> tuple[str, ...]:
    """The paths a recycle step will move, for the card (empty when the step holds none)."""
    found = decode_items(before.kept or b"") if before.shape == U_RECYCLE else None
    return tuple(each.path for each in found) if found else ()


class Recycle(Shape):
    """What Jarvis's own recycle tool moves to the Recycle Bin: up to 20 files and folders, one card, one step. ``prepare`` judges
    every path by the policy's write rules (a folder as a moved folder) and by the bin's own checks, and keeps each one's identity;
    one bad path is no step at all. Undo takes each back out of the bin (RecycleBin.find, then restore), newest first, never over
    anything that is in the old place now."""

    name = U_RECYCLE

    def _prepare(self, decision: Decision, targets: tuple[str, ...]) -> Before:
        if not 1 <= len(targets) <= MAX_RECYCLE:
            raise _Cant("targets")
        files = self.ctx.files
        found: list[RecycleItem] = []
        drives: dict[str, int] = {}                       # the bytes the batch puts in each drive's bin
        for text in targets:
            probe = self.ctx.place(text, policy.ITEM_FOLDER)
            facts = files.inspect(probe)
            if facts is None:
                raise _Cant("gone")
            path = self.ctx.place(text, policy.ITEM_MOVED_FOLDER if facts.is_dir else policy.ITEM_FILE)
            size, tree = facts.size, ""
            if facts.is_dir:
                rows = files.tree(path, MAX_TREE)
                if rows is None:
                    raise _Cant("big")
                size = sum(max(0, row[1]) for row in rows)
                tree = _tree_sha(rows)                    # a file added or changed anywhere below is a change
            problem = self.ctx.bin.check(path, size=size) or self.ctx.bin.look(path)   # (look: the bin's own walk of the click)
            if problem:
                raise _Cant(problem)
            drive = ntpath.splitdrive(path)[0].casefold()
            drives[drive] = drives.get(drive, 0) + max(0, size)
            found.append(RecycleItem(path, facts.is_dir, facts.volume, facts.file_id, facts.size, facts.mtime_ns, tree))
        keys = [ntpath.normcase(each.path).rstrip("\\") for each in found]
        if len(set(keys)) != len(keys) or any(one != other and one.startswith(other + "\\") for one in keys for other in keys):
            raise _Cant("nested")                         # the same item twice, or something and what is inside it
        for drive, total in drives.items():               # room in each bin for the whole batch, not for one item at a time
            first = next(each.path for each in found if ntpath.splitdrive(each.path)[0].casefold() == drive)
            problem = self.ctx.bin.check(first, size=total)
            if problem:
                raise _Cant(problem)
        kept = encode_items(found)
        return Before(self.name, {"n": len(found), "size": len(kept), "kept": sha(kept)}, kept)

    def line(self, before: Before) -> str:
        count = before.data.get("n")
        return "Undo: takes it back out of the Recycle Bin." if count == 1 else \
            f"Undo: takes all {count if isinstance(count, int) else 'of them'} back out of the Recycle Bin."

    def _settle(self, before: Before) -> dict[str, str | int | bool]:
        found = decode_items(before.kept or b"") or []
        gone = 0
        for each in found:
            try:
                gone += 1 if self.ctx.files.inspect(each.path) is None else 0
            except FileRefused:
                pass                                       # a link there now: not gone
        return {"n": len(found), "gone": gone}

    def perform(self, before: Before, stop: Callable[[], bool] | None = None, move: Move | None = None) -> tuple[int, str]:
        """Move each path to the Recycle Bin, in order, each with the identity the card was made with (the bin compares it once more
        right before its call); the first one it will not take stops the batch, and so does ``stop()`` (the job ended), looked at
        before every path. (How many went, "" or the fixed reason it stopped.) On the bounded worker; never raises. ``move`` tells the
        caller when the worker REALLY ends: when the time runs out the call returns (R_TOO_LONG) but the worker may still be inside
        the bin's one call - whose identity is then void, so it refuses if it wakes up late."""
        move = move if move is not None else Move()
        found = decode_items(before.kept or b"")
        if found is None:
            move.finish()
            return 0, R_BAD_LINE

        def work() -> str:
            try:
                move.started.set()
                if move.void.is_set():                     # the time ran out before this worker got going
                    return R_TOO_LONG
                return self._perform(found, move, stop)
            finally:
                move.finish()

        try:
            reason = self.ctx.run(work)
        except TimedOut:
            move.void.set()
            if not move.started.is_set():
                move.finish()                              # no worker was ever started (or it is not going to do anything)
            return len(move.paths), R_TOO_LONG
        except Exception as exc:  # noqa: BLE001
            logger.warning("PC undo: %s broke (%s)", self.name, type(exc).__name__)
            return len(move.paths), R_FAILED
        return len(move.paths), reason

    def _perform(self, found: list[RecycleItem], move: Move, stop: Callable[[], bool] | None) -> str:
        for each in found:
            self.ctx.check()
            try:
                if stop is not None and stop():
                    return R_STOPPED
            except Exception:  # noqa: BLE001 - a stop test that breaks stops it
                return R_STOPPED
            try:
                self.ctx.bin.recycle(each.path, each.identity(move.void))
            except fo.RecycleUnavailable as unavailable:
                return unavailable.reason
            except OSError as exc:
                return fo.R_ACCESS if isinstance(exc, PermissionError) else R_FAILED
            move.paths.append(each.path)
        return ""

    @staticmethod
    def _end_of(item: Item) -> Any:
        return next((record for record in reversed(item.records) if not record.undo and record.state in (DONE, FAILED)), None)

    def _undo(self, item: Item, confirm: str) -> Outcome:
        data = self._before_data(item)
        kept = self.ctx.journal.read_kept(item.seq)
        if kept is None or sha(kept) != data.get("kept"):
            raise _Refuse(R_SAVED_CHANGED)
        found = decode_items(kept)
        if found is None:
            raise _Refuse(R_BAD_LINE)
        for each in found:
            if self.ctx.place(each.path, policy.ITEM_MOVED_FOLDER if each.is_dir else policy.ITEM_FILE).casefold() != each.path.casefold():
                raise _Refuse(R_NOT_PLACE)
        files, bin_ = self.ctx.files, self.ctx.bin
        end = self._end_of(item)
        since = (item.doing.at if item.doing is not None and item.doing.at else 0.0) - BIN_SLACK_S
        until = (end.at if end is not None and end.at else time.time()) + BIN_SLACK_S
        plan: list[tuple[RecycleItem, Any]] = []
        for each in reversed(found):
            facts = files.inspect(each.path)
            if facts is not None:
                if each.here(facts):
                    continue                             # it is there: never taken, or put back already
                raise _Refuse(fo.R_OCCUPIED)             # something new is in its place: never over it
            parent = files.inspect(ntpath.dirname(each.path))
            if parent is None or not parent.is_dir:
                raise _Refuse(fo.R_OLD_PLACE_GONE)
            try:
                entry = bin_.find(each.path, size=each.size, is_dir=each.is_dir, since=since, until=until)
            except fo.RecycleUnavailable as unavailable:
                raise _Refuse(unavailable.reason) from None
            if entry is None:                            # (a step the bin reported as "not recycled": the shell may have deleted it)
                raise _Refuse(R_GONE if end is not None and end.reason == fo.R_NOT_RECYCLED else fo.R_BIN_EMPTIED)
            plan.append((each, entry))
        if not plan:
            return Outcome(UNDONE, R_NOTHING)
        if end is None:                                  # the job ended mid-command: what was taken is not known, the owner says
            self._yes(confirm, _token(*(each.path.casefold() for each, _entry in plan)),
                      lambda: f"{len(plan)} of {len(found)} may be in the Recycle Bin", lambda: "takes them back out of the Recycle Bin")
        self.ctx.begin_undo(item)
        for each, entry in plan:
            self.ctx.check()
            try:
                bin_.restore(entry, each.path)
            except fo.RecycleUnavailable as unavailable:
                raise _Refuse(unavailable.reason) from None
            except OSError as exc:
                raise _Refuse(fo.R_ACCESS if isinstance(exc, PermissionError) else R_FAILED) from None
            if not each.here(files.inspect(each.path)):
                raise _Refuse(fo.R_NOT_RESTORED)
        return Outcome(UNDONE)


# --------------------------------------------------------------------------
# The whole of it
# --------------------------------------------------------------------------

class PcUndo:
    """Undo for one job: the shapes, over the job's journal and seams. See the module doc."""

    def __init__(self, journal: PcJournal, job: Any, files: Files, registry: Registry, bin: Any, *,
                 limit_s: float = LIMIT_S) -> None:
        self.ctx = Context(journal, job, files, registry, bin, limit_s=limit_s)
        self._shapes: dict[str, Shape] = {shape.name: shape for shape in (
            SetRegistryValue(self.ctx), RemoveRegistryValue(self.ctx), WriteFile(self.ctx), NewItem(self.ctx), MoveItem(self.ctx),
            CopyItem(self.ctx), Recycle(self.ctx))}
        self._one_at_a_time = threading.Lock()

    def __repr__(self) -> str:
        return "PcUndo()"

    def prepare(self, decision: Decision) -> Before | None:
        """What is saved before the decision's command runs; None when it can't be undone (no shape, or it can't be saved)."""
        shape = self._shapes.get(getattr(decision, "undo_shape", ""))
        return shape.prepare(decision) if shape is not None and decision.is_card else None

    def line(self, before: Before) -> str:
        """The card's words for the Undo (never raises)."""
        try:
            return self._shapes[before.shape].line(before)
        except Exception:  # noqa: BLE001 - a card is never the place for an error
            return CANT

    def settle(self, before: Before, limit_s: float | None = None) -> dict[str, str | int | bool]:
        shape = self._shapes.get(getattr(before, "shape", ""))
        return shape.settle(before, limit_s) if shape is not None else {}

    def recycle(self, before: Before, stop: Callable[[], bool] | None = None, move: Move | None = None) -> tuple[int, str]:
        """The recycle tool's one call: every path of the step moved to the Recycle Bin, in order (how many went, "" or the fixed
        reason the batch stopped: a path the bin refused, ``stop()`` - the job ended - or the time). Only after ``begin``; never
        raises. ``move`` (made by the caller) says when the worker really ends, which may be after this returns."""
        shape = self._shapes[U_RECYCLE]
        assert isinstance(shape, Recycle)
        if before.shape != U_RECYCLE:
            if move is not None:
                move.finish()
            return 0, R_NO_STEP
        return shape.perform(before, stop, move)

    def begin(self, seq: int, before: Before) -> PcRecord:
        """Write-ahead: the kept bytes, then the step's "doing" line, on disk before the command may run. JournalError: it must
        not run (also for a step number that can't be read back, or that the job has used already)."""
        journal = self.ctx.journal
        if isinstance(seq, bool) or not isinstance(seq, int) or not 1 <= seq <= 9999 or before.shape not in SHAPES:
            raise JournalError(0, "this step can't be kept")
        record = PcRecord(seq, before.shape, DOING, data=dict(before.data))
        journal.check(record)
        if journal.has_step(seq):
            raise JournalError(0, "this step is in the journal already")
        if before.kept is not None:
            journal.keep_bytes(seq, before.kept)
        return journal.append(record)

    def end(self, seq: int, before: Before, ok: bool, after: dict[str, str | int | bool] | None = None,
            reason: str = "") -> PcRecord:
        """The step's "done" (or "failed") line, with what the command left (``settle``)."""
        return self.ctx.journal.append(PcRecord(seq, before.shape, DONE if ok else FAILED, reason=reason, data=dict(after or {})))

    # ---- Undo ---------------------------------------------------------------------------------------------------

    def undo(self, seq: int, confirm: str = "") -> Outcome:
        """Put step ``seq`` back, from the journal alone. ``confirm``: the ``token`` of the ``ASK`` the owner said yes to."""
        if not self._one_at_a_time.acquire(blocking=False):
            return Outcome(REFUSED, R_BUSY)
        try:
            return self._bounded(lambda: self._by_seq(seq, confirm))
        finally:
            self._one_at_a_time.release()

    def undo_job(self, confirmed: Mapping[int, str] | None = None) -> JobUndo:
        """Every step that can still be put back, newest first, stopping at the first that is refused or needs the owner's word
        (``confirmed``: step -> the token of the ASK he said yes to). A step with no readable "doing" line is a refusal too: the
        job is not complete. Works from the journal alone. ``stopped`` is the step it stopped at (-1: the journal can't be read,
        or another Undo of this job is running)."""
        if not self._one_at_a_time.acquire(blocking=False):
            return JobUndo(((0, Outcome(REFUSED, R_BUSY)),), -1)
        try:
            tokens = confirmed if isinstance(confirmed, Mapping) else {}
            found = self._bounded(self._read_items)
            if isinstance(found, Outcome):
                return JobUndo(((0, found),), -1)
            results: list[tuple[int, Outcome]] = []
            for seq in sorted(found, reverse=True):
                item = found[seq]
                if item.state == STATE_UNDONE:
                    continue
                token = tokens.get(seq, "")
                outcome = self._bounded(lambda item=item, token=token: self._finish(item, token))
                results.append((seq, outcome))
                if outcome.kind != UNDONE:
                    logger.info("PC undo: a job's Undo stopped after %d step(s)", len(results))
                    return JobUndo(tuple(results), seq)
            logger.info("PC undo: a job's Undo went through %d step(s)", len(results))
            return JobUndo(tuple(results), 0)
        finally:
            self._one_at_a_time.release()

    def _bounded(self, work: Callable[[], Any]) -> Any:
        """``work`` on a bounded worker, one at a time: while an earlier one is still running (stuck) it is REFUSED("busy"); one
        that takes too long is REFUSED("too_long") and cancelled. ``work`` never raises."""
        if not self.ctx.gate.acquire(blocking=False):
            return Outcome(REFUSED, R_BUSY)
        try:
            return self.ctx.run(work, release=self.ctx.gate)
        except TimedOut:
            return Outcome(REFUSED, R_TOO_LONG)
        except Exception as exc:  # noqa: BLE001
            logger.warning("PC undo: an Undo broke (%s)", type(exc).__name__)
            return Outcome(REFUSED, R_FAILED)

    def _read_items(self) -> dict[int, Item] | Outcome:
        try:
            return self.ctx.journal.items()
        except JournalError:
            return Outcome(REFUSED, fo.R_JOURNAL)
        except Exception as exc:  # noqa: BLE001
            logger.warning("PC undo: the journal broke (%s)", type(exc).__name__)
            return Outcome(REFUSED, R_FAILED)

    def _by_seq(self, seq: int, confirm: str) -> Outcome:
        found = self._read_items()
        if isinstance(found, Outcome):
            return found
        return self._finish(found.get(seq), confirm)

    def _finish(self, item: Item | None, confirm: str) -> Outcome:
        """The Undo of one step and its closing line in the journal (on the worker)."""
        if item is None or item.doing is None or item.first.shape not in SHAPES:
            return Outcome(REFUSED, R_NO_STEP)
        if item.state == STATE_UNDONE:
            return Outcome(REFUSED, fo.R_NOT_UNDOABLE)
        outcome = self._shapes[item.first.shape].undo(item, confirm)
        if outcome.kind != ASK and not cancelled():          # an ASK changed nothing: nothing to record
            state = STATE_UNDONE if outcome.kind == UNDONE else UNDO_REFUSED
            try:
                self.ctx.journal.append(PcRecord(item.seq, item.first.shape, state, reason=outcome.reason, undo=True))
            except JournalError:
                logger.warning("PC undo: the end of an Undo was not saved")
        logger.info("PC undo: %s %s %s", item.first.shape, outcome.kind, outcome.reason.partition(":")[0])
        return outcome
