"""The daily career line: once a day Jarvis SAYS the career actions, without Play (bug hunt 2026-12-08, item 6).

The scheduled rundown waits for Play ("Reading the briefing: 1 section(s) (waiting for Play)"); on Dec 7-8 it was never
played, so the career-first rundown never reached the owner's ears. The window now says one short line a day on its
digest tick (ui._career_daily_tick, every 30 s): the career actions due soon by name and the overdue ones by count and
the first names, in the career module's words ("Career first, sir: Fabrikam assessment due tomorrow. Three career tasks
are overdue: Contoso Workday task, 4 days; Northwind questionnaire, 4 days; and Litware form, 5 days."). A row a mail
shows done (career_done: ``looks_done``) is not a career action, so it is never said.

    line(rows, today, address)   the words ("" when no career action is due soon or overdue)
    Ledger(path)                 career_daily.json: the day it was told (kept across restarts: once a day)
    audio_hold(...)              why the owner would not hear it now (no audio device, Remote Desktop without audio)

The window holds it like the digest (locked, a recording, focus mode, a call, the quiet hours), while the briefing plays
or Jarvis is speaking, and while ``audio_hold`` says so; it is given at the next tick that may. No Qt here.
Logs: counts only; never a title.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any

from . import atomic, career

logger = logging.getLogger(__name__)

DAILY_FILE = "career_daily.json"
SOON_SAID = 2                      # career actions due soon named aloud
HOLD_NO_DEVICE = "no audio device"
HOLD_REMOTE = "Remote Desktop without audio"
REMOTE_AUDIO = "remote audio"      # the device Windows gives a Remote Desktop session that brings its sound home
_SM_REMOTESESSION = 0x1000


def line(rows: Iterable[Any], today: date, address: str = "sir") -> str:
    """The day's career line: the upcoming career actions (career.pick's order, SOON_SAID named with when_words) and the
    overdue ones (one by name, more by count and career.overdue_list); "" when there is neither."""
    acts = career.actions(rows, today)
    ahead, behind = career.upcoming(acts, today), career.late(acts, today)
    if not ahead and not behind:
        return ""
    who = f", {address}" if address else ""
    parts: list[str] = []
    if ahead:
        named = [f"{career.spoken_title(row.title)} {career.when_words(row, today)}" for row in ahead[:SOON_SAID]]
        more = len(ahead) - SOON_SAID
        if more > 0:
            named.append(f"{career._number(more)} more coming up")
        parts.append((" and " if len(named) == 2 else "; ").join(named) + ".")
    if len(behind) == 1:
        row = behind[0]
        parts.append(f"{career.spoken_title(row.title)} is overdue {career.late_words(row, today)}.")
    elif behind:
        parts.append(f"{career._number(len(behind)).capitalize()} career tasks are overdue: "
                     f"{career.overdue_list(behind, today)}.")
    return f"Career first{who}: " + " ".join(parts)


def counts(rows: Iterable[Any], today: date) -> tuple[int, int]:
    """(due soon, overdue) for the log."""
    acts = career.actions(rows, today)
    return len(career.upcoming(acts, today)), len(career.late(acts, today))


def remote_session() -> bool:
    """Windows says this is a Remote Desktop session (GetSystemMetrics SM_REMOTESESSION); False elsewhere or unknown."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.user32.GetSystemMetrics(_SM_REMOTESESSION))
    except Exception:  # noqa: BLE001 - unknown: as if at the PC
        return False


def audio_hold(has_device: bool, device_name: str, remote: bool) -> str:
    """Why a spoken line would not be heard now: no audio output at all (HOLD_NO_DEVICE), or a Remote Desktop session
    whose sound is not brought home (no "Remote Audio" device: it plays on the PC's own speakers, or nowhere) -
    HOLD_REMOTE. "" when it may be said."""
    if not has_device:
        return HOLD_NO_DEVICE
    if remote and REMOTE_AUDIO not in str(device_name or "").casefold():
        return HOLD_REMOTE
    return ""


class Ledger:
    """career_daily.json: ``{"version": 1, "told": "YYYY-MM-DD"}`` - the last day the line was given. Memory only when
    ``path`` is None; an unreadable file is empty (the line may come once more)."""

    VERSION = 1

    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path is not None else None
        self.day = ""
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError, UnicodeError) as exc:
            logger.warning("%s could not be read (%s); it is ignored", DAILY_FILE, type(exc).__name__)
            return
        if isinstance(data, dict) and data.get("version") == self.VERSION and isinstance(data.get("told"), str):
            self.day = data["told"]

    def told(self, today: date) -> bool:
        return self.day == today.isoformat()

    def mark(self, today: date) -> None:
        self.day = today.isoformat()
        if self.path is None:
            return
        part: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, part = tempfile.mkstemp(prefix=f"{self.path.name}.", suffix=".tmp", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="ascii", newline="\n") as fh:
                fh.write(json.dumps({"version": self.VERSION, "told": self.day}) + "\n")
            atomic.replace(part, self.path)
            part = None
        except Exception as exc:  # noqa: BLE001 - memory still knows; a restart may say it once more
            logger.warning("%s could not be written (%s)", DAILY_FILE, type(exc).__name__)
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass
