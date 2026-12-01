"""Which standing job is running right now (no Qt): ``standing_running\\<job id>.json``, one small file per Claude run.

    RunningFiles(files)
        begin(job_id, kind, started, limit_s, pid=None) -> bool
                      the RUNNER, when a job's Claude run starts: written atomically (the job id, the kind, the
                      runner's pid, the start, the run's time limit). Nothing of the owner's is in it.
        end(job_id)   the RUNNER, when the run ends (done, failed, cancelled or raised): the file is removed.
        active(now)   the APP (read only): the job ids whose run is going on. An entry that cannot be believed is
                      left out: its process is gone (the runner crashed or was killed), it is older than the run's
                      time limit (plus ``GRACE_S``), it starts in the future, or it is damaged.
        sweep(now)    the RUNNER, at the start of each check: removes those entries, so a crash never leaves a
                      run showing for longer than the next check.

The runner is a process of its own, so this file is the only way the app learns that a run is going. One file per
job (a job never runs twice at once) needs no lock; the app only reads. Log lines hold counts only.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from .store import StandingFiles, parse_stamp, read_json, stamp, write_json

logger = logging.getLogger(__name__)

RUNNING_FOLDER = "standing_running"
GRACE_S = 60                  # a run may overshoot its limit by this long (process start, the last read) before it is stale
FUTURE_S = 300                # an entry that starts further ahead than this is not believed (the clock was set back)
_ID_RE = re.compile(r"[ar]-[0-9a-f]{12}")


def folder(files: StandingFiles) -> Path:
    return Path(files.data_dir) / RUNNING_FOLDER


def pid_alive(pid: int) -> bool:
    """Is a process with this id running (Windows: a handle that has not exited; elsewhere: signal 0)? A pid that
    cannot be told counts as not running, so a stale entry never keeps a heart beating."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel32.GetExitCodeProcess.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            handle = kernel32.OpenProcess(0x1000, False, pid)         # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            try:
                code = wintypes.DWORD(0)
                return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception as exc:  # noqa: BLE001 - not told: not running
            logger.debug("Standing: a process could not be looked up (%s)", type(exc).__name__)
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True            # it exists, we may not signal it
    return True


class RunningFiles:
    def __init__(self, files: StandingFiles, *, alive: Callable[[int], bool] = pid_alive) -> None:
        self.files = files
        self.alive = alive

    @property
    def path(self) -> Path:
        return folder(self.files)

    def begin(self, job_id: str, kind: str, started: datetime, limit_s: float, pid: int | None = None) -> bool:
        """A job's run starts (False when it could not be written: the run goes on, only unseen)."""
        if not _ID_RE.fullmatch(job_id or ""):
            return False
        return write_json(self.path / f"{job_id}.json",
                          {"job": job_id, "kind": str(kind), "pid": os.getpid() if pid is None else int(pid),
                           "started": stamp(started), "limit_s": int(limit_s)},
                          what="a running mark")

    def end(self, job_id: str) -> None:
        try:
            (self.path / f"{job_id}.json").unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("Standing: a running mark could not be removed (%s)", type(exc).__name__)

    def _entries(self) -> list[tuple[str, dict | None]]:
        try:
            names = sorted(entry.name for entry in os.scandir(self.path)
                           if entry.is_file() and entry.name.endswith(".json"))
        except OSError:
            return []
        found: list[tuple[str, dict | None]] = []
        for name in names:
            data, _problem = read_json(self.path / name, limit=4096)
            found.append((name[:-5], data))
        return found

    def _fresh(self, job_id: str, data: dict | None, now: datetime) -> bool:
        if data is None or not _ID_RE.fullmatch(job_id) or data.get("job") != job_id:
            return False
        started = parse_stamp(data.get("started"))
        limit = data.get("limit_s")
        if started is None or isinstance(limit, bool) or not isinstance(limit, (int, float)) or limit <= 0:
            return False
        if started - now > timedelta(seconds=FUTURE_S) or now - started > timedelta(seconds=limit + GRACE_S):
            return False
        return self.alive(data.get("pid"))             # type: ignore[arg-type]

    def active(self, now: datetime) -> frozenset[str]:
        """The jobs whose run is going on (read only: never writes or deletes)."""
        return frozenset(job_id for job_id, data in self._entries() if self._fresh(job_id, data, now))

    def sweep(self, now: datetime) -> int:
        """Remove the entries that are not believed (the runner only). How many went."""
        gone = 0
        for job_id, data in self._entries():
            if not self._fresh(job_id, data, now):
                self.end(job_id)
                gone += 1
        if gone:
            logger.info("Standing: %d stale running mark(s) removed", gone)
        return gone
