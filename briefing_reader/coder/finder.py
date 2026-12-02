"""The project finder (PLAN-coder section 8 part 5): which folder a coding request means.

    find_projects(roots, wanted, *, environ, jarvis_dirs, now) -> list[Found]

Looks one level deep in each root ([coder] roots, default C:\\Projects): every sub-folder is a candidate, matched against the
project's name as the owner said it ("planner" finds "planner-app"; dashes, underscores, dots and spaces are all the same,
case never matters). A folder Jarvis never works in (policy.folder_problem with Jarvis's own folders as ``jarvis_dirs``: its
data and the installed app, AppData, Windows, the Claude settings ...) is never offered. The best match first, then by when
the folder was last touched; the first ``limit`` get their tags read (git: "Undo works" only for the top of a repo; the
project's own test command). With no name every folder is a candidate, the newest first, and none is "best".

Nothing here changes, runs or opens anything but ``git rev-parse`` style reads (coder.git.probe) and a look at the folder's
names. Logs: counts only, never a name or a path.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import git as cgit
from . import policy
from .frames import Candidate, project_tags

logger = logging.getLogger(__name__)

SCAN_CAP = 400                 # sub-folders looked at over all the roots
LIMIT = 4                      # the picker shows this many at most
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
EXACT, ALL_WORDS, PREFIX, SOME_WORDS = 100, 80, 60, 40
_WORDS = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class Found:
    """One folder that may be the project. ``git`` and ``tests`` are read for the first few only (None: not read)."""

    path: Path
    name: str
    score: int = 0
    modified: float = 0.0
    git: bool | None = None
    tests: bool | None = None

    def __repr__(self) -> str:                      # never a name or a path
        return f"Found(score={self.score}, git={self.git}, tests={self.tests})"

    @property
    def key(self) -> str:
        """An id the page can send back ("p" and ten hex characters of the path)."""
        digest = hashlib.sha1(os.path.normcase(str(self.path)).encode("utf-8", "replace")).hexdigest()
        return "p" + digest[:10]


@dataclass
class Search:
    """What a search found: the folders (best first), how many it looked at and the roots it could read."""

    found: list[Found] = field(default_factory=list)
    scanned: int = 0
    roots_read: int = 0

    def __repr__(self) -> str:
        return f"Search({len(self.found)} found, {self.scanned} scanned)"


def words_of(text: object) -> list[str]:
    """The lower-case words of a name: "Planner_App-2" -> ["planner", "app", "2"]."""
    return _WORDS.findall(str(text or "").casefold())


def score(folder_name: str, wanted: str) -> int:
    """How well a folder's name is the name the owner said: EXACT (the same words), ALL_WORDS (every word said is one of the
    folder's), PREFIX (every word said starts one of the folder's words), SOME_WORDS (at least one is), 0 none."""
    mine, asked = words_of(folder_name), words_of(wanted)
    if not asked or not mine:
        return 0
    if mine == asked or "".join(mine) == "".join(asked):
        return EXACT
    if all(word in mine for word in asked):
        return ALL_WORDS
    if all(any(have.startswith(word) for have in mine) for word in asked):
        return PREFIX
    if any(word in mine for word in asked):
        return SOME_WORDS
    return 0


def last_touched(path: Path) -> float:
    """When the folder was last changed: its own time, and a repo's HEAD and index (opening a file changes neither the
    folder nor its listing, a commit or a staged change changes those)."""
    newest = 0.0
    for name in ("", ".git/HEAD", ".git/index", ".git/FETCH_HEAD"):
        try:
            newest = max(newest, (path / name if name else path).stat().st_mtime)
        except OSError:
            continue
    return newest


def opened_words(modified: float, now: datetime) -> str:
    """"Opened today", "Opened yesterday", "Opened Nov 22" (this year) or "Opened Nov 2025"; "" when not known."""
    if not modified:
        return ""
    try:
        then = datetime.fromtimestamp(modified)
    except (OSError, OverflowError, ValueError):
        return ""
    days = (now.date() - then.date()).days
    if days <= 0:
        return "Opened today"
    if days == 1:
        return "Opened yesterday"
    month = MONTHS[then.month - 1]
    return f"Opened {month} {then.day}" if then.year == now.year else f"Opened {month} {then.year}"


def _folders(root: Path, budget: int) -> list[Path]:
    try:
        with os.scandir(root) as entries:
            found = []
            for entry in entries:
                if len(found) >= budget:
                    break
                try:
                    if entry.is_dir(follow_symlinks=False) and not entry.name.startswith("."):
                        found.append(Path(entry.path))
                except OSError:
                    continue
            return found
    except OSError:
        return []


def find_projects(roots: Iterable[str | Path], wanted: str, *, environ: Mapping[str, str],
                  jarvis_dirs: Iterable[Path | str] = (), limit: int = LIMIT) -> Search:
    """The folders under ``roots`` that can be the project named ``wanted`` (see the module doc), without their tags."""
    dirs = tuple(jarvis_dirs)
    search = Search()
    seen: set[str] = set()
    for root in roots:
        text = str(root or "").strip()
        if not text:
            continue
        base = Path(text)
        if not base.is_dir():
            continue
        search.roots_read += 1
        for path in _folders(base, SCAN_CAP - search.scanned):
            search.scanned += 1
            key = os.path.normcase(os.path.realpath(str(path)))
            if key in seen:
                continue
            seen.add(key)
            rank = score(path.name, wanted) if words_of(wanted) else 0
            if words_of(wanted) and not rank:
                continue
            if policy.folder_problem(path, environ, dirs):
                continue
            search.found.append(Found(path=path, name=path.name, score=rank, modified=last_touched(path)))
    search.found.sort(key=lambda item: (-item.score, -item.modified, item.name.casefold()))
    del search.found[max(1, int(limit)):]
    logger.info("Coder: project search (%d roots, %d folders looked at, %d found)", search.roots_read, search.scanned,
                len(search.found))
    return search


def read_tags(found: Found) -> Found:
    """The same folder with its git and test facts read (a repo's own top is where Undo works)."""
    try:
        git = cgit.probe(found.path).repo
    except Exception as exc:  # noqa: BLE001 - a folder git can't read has no Undo
        logger.info("Coder: git was not read for a candidate (%s)", type(exc).__name__)
        git = False
    try:
        tests = policy.find_test_command(found.path) is not None
    except Exception as exc:  # noqa: BLE001
        logger.info("Coder: the test command was not read for a candidate (%s)", type(exc).__name__)
        tests = False
    return Found(path=found.path, name=found.name, score=found.score, modified=found.modified, git=git, tests=tests)


def candidates(search: Search, now: datetime) -> list[tuple[Found, Candidate]]:
    """Each found folder (tags read) with the picker's row for it; the best match, when there is a clear one, marked."""
    top = search.found[0].score if search.found else 0
    clear = top >= ALL_WORDS and sum(1 for item in search.found if item.score == top) == 1
    rows: list[tuple[Found, Candidate]] = []
    for index, item in enumerate(search.found):
        read = read_tags(item)
        tags = project_tags(opened=opened_words(read.modified, now), git=read.git, tests=read.tests)
        rows.append((read, Candidate(key=read.key, name=read.name, where=str(read.path), tags=tags,
                                     best=clear and index == 0)))
    return rows


__all__ = ["Found", "LIMIT", "Search", "candidates", "find_projects", "last_touched", "opened_words", "read_tags", "score",
           "words_of"]
