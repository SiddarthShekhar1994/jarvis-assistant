"""The "Windows switched animations off again" watch (plan "Jarvis changes Windows settings", part 2; no Qt, no OS).

``AnimationWatch.observe(on, now)`` is told what Windows' "Animation effects" reads as, every time the app looks (about
every 30 seconds: the app's own poll of ``SettingsBackend.client_area_animation``; that wiring is a later part), and says
True exactly when animations went from on to off and Jarvis itself did not just do it. Jarvis's own changes - the card's
change and its Undo - are marked by ``expect(on, until)`` (settings_recipes.SettingsControl calls it): the watch then
takes ``on`` as the new state at once, and a change to ``on`` seen before ``until`` is Jarvis's, never a flip.

Each flip is counted - the count, the date of the last one and the local ISO week the count belongs to (Monday start:
"2026-W49"), nothing else - in a small JSON file the caller names
(``counts_path(data_dir)`` is the app's: ``desktop\\animation_flips.json`` in its data folder), so the owner can see
whether the Remote Desktop fix worked. The count is PER WEEK: the first flip of a new week makes it 1 again (and a file
from an earlier week reads as 0 when it is loaded). An older file ({"flips", "last"}, no week) is migrated: its week is the
week of its "last" date, so a count from an earlier week is not carried into this one. No value, file name or device name
is ever kept or logged.

Public API
==========
``AnimationWatch(counts_file, clock=)`` (``observe(on, now=)``, ``expect(on, until)``, ``flips`` (this week's),
``last_flip``, ``week``, ``reset()``), ``iso_week(epoch)``, ``counts_path(data_dir)``, ``COUNTS_FILE``.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

COUNTS_FILE = "animation_flips.json"
_MAX_FLIPS = 1_000_000


def counts_path(data_dir: str | Path) -> Path:
    """The app's flip-counter file inside its data folder (the caller never passes the real one in a test)."""
    return Path(data_dir) / "desktop" / COUNTS_FILE


class AnimationWatch:
    """See the module docstring. ``counts_file``: where the flip count is kept; ``clock``: seconds since the epoch (used
    when ``observe`` is not given a time)."""

    def __init__(self, counts_file: str | Path, *, clock: Callable[[], float] = time.time) -> None:
        self._path = Path(counts_file)
        self._clock = clock
        self._lock = threading.Lock()
        self._last: bool | None = None                 # what animations read as the last time anyone looked
        self._expected: tuple[bool, float] | None = None
        self._flips, self._last_flip, self._week = self._load()
        if self._week != iso_week(self._clock()):        # a count from an earlier week is not this week's
            self._flips, self._week = 0, iso_week(self._clock())

    def __repr__(self) -> str:                         # the file is the owner's; never in a log
        return f"AnimationWatch(flips={self._flips})"

    @property
    def flips(self) -> int:
        """How many times Windows switched animations off again this local ISO week (counted by ``observe``)."""
        return self._flips

    @property
    def week(self) -> str:
        """The local ISO week the count belongs to ("2026-W49")."""
        return self._week

    @property
    def last_flip(self) -> str:
        """The date of the last flip as "YYYY-MM-DD" ("" for none yet)."""
        return self._last_flip

    def expect(self, on: bool, until: float) -> None:
        """Jarvis itself just set animations to ``on``: that is the new state, and a change to ``on`` seen before
        ``until`` (seconds since the epoch) is not Windows'."""
        with self._lock:
            self._last = bool(on)
            self._expected = (bool(on), float(until))

    def observe(self, on: bool, now: float | None = None) -> bool:
        """Animations read as ``on`` at ``now``. True exactly when they went from on to off and Jarvis did not do it
        (the flip is counted); the first look only records the state."""
        moment = float(self._clock() if now is None else now)
        with self._lock:
            before, self._last = self._last, bool(on)
            expected = self._expected
            if expected is not None and moment > expected[1]:
                self._expected = expected = None       # the few seconds Jarvis's own change covers are over
            if before is not True or on:
                return False
            if expected is not None and expected[0] is False:
                return False                           # Jarvis's own Undo
            week = iso_week(moment)
            if week != self._week:                     # a new week starts at 1
                self._flips, self._week = 0, week
            self._flips = min(self._flips + 1, _MAX_FLIPS)
            self._last_flip = datetime.fromtimestamp(moment).strftime("%Y-%m-%d")
            self._save()
        logger.info("settings: windows switched animations off (flips=%d)", self._flips)
        return True

    def reset(self) -> None:
        """Forget the count (the owner's own reset)."""
        with self._lock:
            self._flips, self._last_flip, self._week = 0, "", iso_week(self._clock())
            self._save()

    # ---- the counts file --------------------------------------------------------------------------------------------

    def _load(self) -> tuple[int, str, str]:
        try:
            value = json.loads(self._path.read_text(encoding="ascii"))
        except (OSError, ValueError, UnicodeDecodeError, RecursionError):
            return 0, "", ""
        if not isinstance(value, dict):
            return 0, "", ""
        flips, last = value.get("flips", 0), value.get("last", "")
        if not isinstance(flips, int) or isinstance(flips, bool) or not 0 <= flips <= _MAX_FLIPS:
            flips = 0
        if not isinstance(last, str) or not _date_ok(last):
            last = ""
        week = value.get("week", "")
        if not isinstance(week, str) or not _week_ok(week):
            week = ""
        if not week and last:                          # an older file: the count belongs to the week of its last flip
            week = iso_week(datetime.strptime(last, "%Y-%m-%d").timestamp())
        return flips, last, week

    def _save(self) -> None:
        data = json.dumps({"flips": self._flips, "last": self._last_flip, "week": self._week}, separators=(",", ":")) + "\n"
        temporary = self._path.with_name(f"{self._path.name}.{secrets.token_hex(3)}.tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(temporary, "w", encoding="ascii", newline="\n") as handle:
                handle.write(data)
            os.replace(temporary, self._path)
        except OSError as exc:
            logger.warning("settings: the flip count was not saved (%s)", type(exc).__name__)
            try:
                temporary.unlink()
            except OSError:
                pass


def iso_week(epoch: float) -> str:
    """The local ISO week (Monday start) of a moment, as "2026-W49"."""
    year, week, _day = datetime.fromtimestamp(float(epoch)).isocalendar()
    return f"{year}-W{week:02d}"


def _week_ok(text: str) -> bool:
    try:
        datetime.strptime(text + "-1", "%G-W%V-%u")
    except ValueError:
        return False
    return True


def _date_ok(text: str) -> bool:
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return text == ""
    return True
