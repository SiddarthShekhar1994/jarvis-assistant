"""Part 5's "clear temp files": the owner's OWN Temp folder, old files into the Recycle Bin (plan "Jarvis changes Windows
settings", part 5; hard rules 5, 6, 12 and 14; no Qt).

The only folder it ever looks in or touches is the signed-in user's own ``%TEMP%``, resolved (8.3 names and links) and
checked to be exactly ``<profile>\\AppData\\Local\\Temp`` (``guard.user_temp_problem``): never ``C:\\Windows\\Temp``, never
another user's, never any other part of AppData - the one narrow exception to "AppData is never a place" (the Recycle Bin
logic, desktop.recycle.RecycleBin(temp_root=...), judges a path inside it by the names BELOW it only, and nothing else in
AppData passes). What it picks:

* FILES only - never a folder, never one's contents wholesale: the files at the top of Temp and in the folders below it, down
  to ``MAX_DEPTH`` (3) levels. A link or junction (and anything behind one), a OneDrive placeholder, a hidden-and-system
  entry, a code folder (.git, node_modules ...), a secret-shaped name (desktop.paths.components_problem) and a name Windows
  would not take (paths.lexical_problem) are skipped; so is any file changed within the last 7 days (its modified time).
* oldest first, at most ``MAX_FILES`` (500) files, within ``MAX_ENTRIES`` (20,000) entries looked at and ``SCAN_SECONDS`` (8)
  seconds; when one of those caps stopped the scan, ``TempScan.capped`` says so (the card then says it is the first batch).

``TempCleaner.recycle(path)`` makes ONE file's trip to the Recycle Bin through the app's own logic (every pre-check, one
IFileOperation call with its sink's verdict: never a permanent delete); a file in use or one Windows refuses raises (the
caller skips it and counts it). ``restore(path, ...)`` is the Undo of one: the bin's own Restore, never over a file that is
there now. Every call re-checks that the path is inside the Temp folder and that no folder on the way is a link.

``TempCleaner`` takes the two seams: ``disk`` (a backend.DesktopBackend: Win32Backend in the app, the tests' fake) and
``seam`` (a recycle.BinSeam: Win32RecycleBin in the app, the tests' FakeRecycleBin); nothing here reaches the OS but through
them. Logs carry counts and bytes only - never a name, a path or a time.

Public API
==========
``TEMP_DAYS``, ``MAX_FILES``, ``MAX_ENTRIES``, ``MAX_DEPTH``, ``SCAN_SECONDS``; ``TempFile(path, size, mtime)``,
``TempScan(files, capped)`` (``count``, ``size``); ``TempCleaner(disk, seam, root, profile, clock=)`` (``scan(now)``,
``recycle(path)``, ``restore(path, size, since, until)``); ``resolve_user_temp(disk, temp, profile)``.
"""

from __future__ import annotations

import logging
import ntpath
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import guard, paths
from .backend import (FILE_ATTRIBUTE_HIDDEN, FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS, FILE_ATTRIBUTE_RECALL_ON_OPEN,
                      FILE_ATTRIBUTE_REPARSE_POINT, FILE_ATTRIBUTE_SYSTEM, DesktopBackend)

logger = logging.getLogger(__name__)

TEMP_DAYS = 7
MAX_FILES = 500
MAX_ENTRIES = 20_000
MAX_DEPTH = 3
SCAN_SECONDS = 8.0
RESTORED, GONE, TAKEN = "restored", "gone", "taken"      # what restore() says
_DAY_S = 86_400
_OFFLINE = FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS | FILE_ATTRIBUTE_RECALL_ON_OPEN


@dataclass(frozen=True)
class TempFile:
    """One old file of the Temp folder: its path (the owner's: never logged), its size in bytes and its modified time
    (seconds since the epoch)."""

    path: str = field(repr=False)
    size: int = 0
    mtime: float = 0.0

    def __repr__(self) -> str:
        return f"TempFile(size={self.size})"


@dataclass(frozen=True)
class TempScan:
    """What a scan found: the ``files`` (oldest first, at most MAX_FILES) and whether a cap stopped it (``capped``)."""

    files: tuple[TempFile, ...] = field(default=(), repr=False)
    capped: bool = False

    @property
    def count(self) -> int:
        return len(self.files)

    @property
    def size(self) -> int:
        return sum(file.size for file in self.files)

    def __repr__(self) -> str:
        return f"TempScan(count={self.count}, size={self.size}, capped={self.capped})"


def _plain(path: str) -> str:
    """Windows' final-path form back to a plain one (\\\\?\\C:\\x -> C:\\x)."""
    text = path.replace("/", "\\")
    return text[4:] if text.startswith("\\\\?\\") and text[5:7] == ":\\" else text


def resolve_user_temp(disk: DesktopBackend, temp: Any, profile: Any) -> tuple[str, str]:
    """(the Temp folder, the profile folder) as Windows resolves them (``temp``: the %TEMP% text; ``profile``: the
    user's profile folder), when the first is exactly ``<profile>\\AppData\\Local\\Temp``; ValueError ("refused by the last
    guard") for anything else - another place, a missing folder, a path that is not plain."""
    if not isinstance(temp, str) or not isinstance(profile, str) or not temp or not profile \
            or paths.lexical_problem(temp) or paths.lexical_problem(profile):
        raise ValueError("refused by the last guard")
    try:
        root, home = _plain(disk.final_path(temp)), _plain(disk.final_path(profile))
    except OSError:
        raise ValueError("refused by the last guard") from None
    if paths.lexical_problem(root) or paths.lexical_problem(home) or guard.user_temp_problem(root, home):
        raise ValueError("refused by the last guard")
    return root.rstrip("\\"), home.rstrip("\\")


class TempCleaner:
    """See the module docstring. ``root`` and ``profile`` must pass guard.user_temp_problem (else ValueError)."""

    def __init__(self, disk: DesktopBackend, seam: Any, root: str, profile: str, *,
                 clock: Callable[[], float] = time.monotonic) -> None:
        if guard.user_temp_problem(root, profile):
            raise ValueError("refused by the last guard")
        self._disk = disk
        self._seam = seam
        self.root = root.rstrip("\\")
        self.profile = profile.rstrip("\\")
        self._clock = clock

    def __repr__(self) -> str:                      # the folder is the owner's; never in a log
        return "TempCleaner()"

    # ---- looking ----------------------------------------------------------------------------------------------

    def scan(self, now: float, *, days: int = TEMP_DAYS) -> TempScan:
        """The old files of the Temp folder: those last modified more than ``days`` days before ``now`` (see the module
        docstring for what is skipped and the caps). Nothing is changed."""
        cutoff = float(now) - days * _DAY_S
        started = self._clock()
        found: list[TempFile] = []
        queue: deque[tuple[str, int]] = deque([(self.root, 0)])
        visited, capped = 0, False
        try:
            if self._disk.file_info(self.root).reparse_tag:
                return TempScan()                              # Temp itself is a link: never followed
        except OSError:
            return TempScan()
        while queue:
            if visited >= MAX_ENTRIES or self._clock() - started > SCAN_SECONDS:
                capped = True
                break
            folder, depth = queue.popleft()
            try:
                entries = self._disk.list_folder(folder, limit=MAX_ENTRIES - visited + 1)
            except OSError:
                continue
            for entry in entries:
                visited += 1
                if visited > MAX_ENTRIES:
                    capped = True
                    break
                path = ntpath.join(folder, entry.name)
                attributes = int(entry.attributes)
                if entry.reparse_tag or attributes & FILE_ATTRIBUTE_REPARSE_POINT:
                    continue                                   # a link, a junction, a cloud placeholder: never followed
                if attributes & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM) == (FILE_ATTRIBUTE_HIDDEN
                                                                                    | FILE_ATTRIBUTE_SYSTEM):
                    continue
                if paths.lexical_problem(path) or paths.components_problem(path, self.root) \
                        or guard.secret_file(entry.name):
                    continue
                if entry.is_dir:
                    if depth < MAX_DEPTH:
                        queue.append((path, depth + 1))
                    continue
                if attributes & _OFFLINE:
                    continue
                mtime = int(entry.mtime_ns) / 1e9
                if mtime < cutoff:
                    found.append(TempFile(path, max(0, int(entry.size)), mtime))
            if capped:
                break
        found.sort(key=lambda file: (file.mtime, file.path.casefold()))
        if len(found) > MAX_FILES:
            capped = True
            found = found[:MAX_FILES]
        scan = TempScan(tuple(found), capped)
        logger.info("settings: temp scan files=%d bytes=%d capped=%s", scan.count, scan.size, scan.capped)
        return scan

    # ---- the Recycle Bin ----------------------------------------------------------------------------------------

    def _bin(self) -> Any:
        from . import recycle                              # late: the bin's logic is only needed when a file moves

        return recycle.RecycleBin(self._disk, self._seam, temp_root=self.root, profile=self.profile)

    def _place_problem(self, path: str, *, missing_ok: bool = False) -> str:
        """Why ``path`` is not a file this cleaner may touch (a fileops reason word), "" when it is: inside the Temp folder
        by its text, and neither Temp nor a folder on the way is a link (a folder that is not there is fine for
        ``missing_ok``: a restore makes it again)."""
        from . import fileops as fo

        if not guard.under_user_temp(path, self.root):
            return fo.R_OUTSIDE
        parent = ntpath.dirname(path.replace("/", "\\"))
        folders = [self.root]
        rest = parent[len(self.root):].strip("\\")
        walked = self.root
        for part in [piece for piece in rest.split("\\") if piece]:
            walked = walked + "\\" + part
            folders.append(walked)
        for folder in folders:
            try:
                if self._disk.file_info(folder).reparse_tag:
                    return fo.R_EXCLUDED
            except FileNotFoundError:
                if not missing_ok:
                    return fo.R_CHANGED
            except OSError:
                return fo.R_CHANGED
        return ""

    def recycle(self, path: str) -> None:
        """ONE file into the Recycle Bin (see the module docstring). fileops.RecycleUnavailable (with its reason; ``stop``
        when the bin can't be used at all) when it didn't go; OSError when Windows refused it (in use ...)."""
        from . import fileops as fo

        problem = self._place_problem(path)
        if problem:
            raise fo.RecycleUnavailable(problem)
        self._bin().recycle(path)

    def restore(self, path: str, size: int, since: float, until: float) -> str:
        """The Undo of one file: the bin's own Restore of the file binned from ``path`` between ``since`` and ``until``
        (seconds since the epoch; its ``size`` the same). RESTORED; TAKEN when something is at ``path`` now (never
        overwritten); GONE when the bin doesn't have it (emptied, or taken out since). fileops.RecycleUnavailable or OSError
        when the bin could not do it."""
        from . import fileops as fo

        problem = self._place_problem(path, missing_ok=True)
        if problem:
            raise fo.RecycleUnavailable(problem)
        try:
            there = bool(self._disk.exists(path))
        except OSError:
            there = True
        if there:
            return TAKEN
        recycler = self._bin()
        entry = recycler.find(path, size=size, is_dir=False, since=since, until=until)
        if entry is None:
            return GONE
        recycler.restore(entry, path)
        return RESTORED


__all__ = ["GONE", "MAX_DEPTH", "MAX_ENTRIES", "MAX_FILES", "RESTORED", "SCAN_SECONDS", "TAKEN", "TEMP_DAYS", "TempCleaner",
           "TempFile", "TempScan", "resolve_user_temp"]
