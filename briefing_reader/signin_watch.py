"""Claude Code's sign-in, watched (the bug hunt of 2026-12-08: 22 hours signed out, and nobody was told).

    SigninWatch(path, check, clock, wall)   the window's watcher: tick() on the digest timer (GUI thread)
    load(path) / back_since(path, moment)   the shared file the standing runner reads

The window checks Claude Code's readiness (``check``: the planner engine's readiness(refresh=True); --version, --help
and `claude auth status`, never a model request) on a thread of its own: every OK_EVERY_S while signed in, every
OUT_EVERY_S while signed out. tick() takes the answer on the GUI thread (the next tick after it lands) and says what
changed: OUT the first time it is signed out (the window tells the owner once, also across restarts: "told" is kept),
BACK when it is signed in again (the window remakes a fallback briefing, and the standing runner's agents that failed
"not signed in" stop waiting: back_since). Other problems (Claude Code missing, an error) change nothing here.

The file (SIGNIN_FILE in the data folder): {"state": "out"|"ok", "since": aware ISO time of the change, "told": bool}.
Only the window writes it. Never raises into the app.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from . import atomic

logger = logging.getLogger(__name__)

SIGNIN_FILE = "claude_signin.json"
OK_EVERY_S = 15 * 60
OUT_EVERY_S = 5 * 60
OUT_PROBLEMS = frozenset({"not_signed_in", "not_subscription"})
STATE_OUT, STATE_OK = "out", "ok"
OUT, BACK = "out", "back"
OUT_LINE = ("Claude Code is signed out, {address}: briefings and agents are on hold. "
            "Run claude auth login to sign in again.")
OUT_TOAST = "Claude Code is signed out: briefings and agents are on hold. Run claude auth login."
BACK_LINE = "Claude Code is signed in again{comma}; briefings and agents carry on."


def load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(path: Path, data: dict[str, Any]) -> None:
    path = Path(path)
    try:
        fd, part = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=1)
        atomic.replace(part, path)
    except Exception as exc:  # noqa: BLE001 - the next change writes it again
        logger.info("Claude sign-in: the state file was not written (%s)", type(exc).__name__)


def _moment(text: Any) -> datetime | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.astimezone()


def back_since(path: Path, moment: datetime | None) -> bool:
    """The window saw Claude Code signed in again after ``moment`` (a failure's time): its wait may end."""
    data = load(path)
    since = _moment(data.get("since"))
    if data.get("state") != STATE_OK or since is None or moment is None:
        return False
    try:
        return since > (moment if moment.tzinfo is not None else moment.astimezone())
    except TypeError:
        return False


class SigninWatch:
    def __init__(self, path: Path, check: Callable[[], str], *, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], datetime] = lambda: datetime.now().astimezone()) -> None:
        self.path = Path(path)
        self.check = check                     # -> the readiness problem ("" signed in); runs on a thread
        self.clock = clock
        self.wall = wall
        data = load(self.path)
        self.out = data.get("state") == STATE_OUT
        self.told = bool(data.get("told")) if self.out else False
        self._last = -float("inf")             # clock() of the last check started
        self._busy = False
        self._answer: str | None = None        # set on the check's thread, taken by tick()

    def tick(self, *, start: bool = True) -> str:
        """GUI thread: OUT / BACK when the last answer changed the state ("" otherwise); a new check started when
        its time has come (``start``)."""
        answer, self._answer = self._answer, None
        change = self._take(answer) if answer is not None else ""
        if start and not self._busy and self.clock() - self._last >= (OUT_EVERY_S if self.out else OK_EVERY_S):
            self._last = self.clock()
            self._busy = True
            threading.Thread(target=self._run, name="signin-check", daemon=True).start()
        return change

    def _run(self) -> None:
        try:
            self._answer = str(self.check() or "")
        except Exception as exc:  # noqa: BLE001 - not known: no change
            logger.info("Claude sign-in: not checked (%s)", type(exc).__name__)
        finally:
            self._busy = False

    def _take(self, problem: str) -> str:
        if problem in OUT_PROBLEMS and not self.out:
            self.out, self.told = True, False
            _save(self.path, {"state": STATE_OUT, "since": self.wall().isoformat(timespec="seconds"), "told": False})
            logger.info("Claude sign-in: Claude Code is signed out (%s); briefings and agents are on hold", problem)
            return OUT
        if problem == "" and self.out:
            self.out, self.told = False, False
            _save(self.path, {"state": STATE_OK, "since": self.wall().isoformat(timespec="seconds"), "told": False})
            logger.info("Claude sign-in: Claude Code is signed in again")
            return BACK
        if problem == "" and load(self.path).get("state") != STATE_OK:
            _save(self.path, {"state": STATE_OK, "since": self.wall().isoformat(timespec="seconds"), "told": False})
        return ""

    def mark_told(self) -> None:
        """The owner was told it is signed out: not again (this session or the next) until it changes."""
        self.told = True
        data = load(self.path)
        if data.get("state") == STATE_OUT:
            data["told"] = True
            _save(self.path, data)
