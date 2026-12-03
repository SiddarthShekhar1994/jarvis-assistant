"""The "Windows switched animations off again" watch (plan "Jarvis changes Windows settings", part 2; no Qt, no OS).

``AnimationWatch.observe(on, now)`` is told what Windows' "Animation effects" reads as, every time the app looks (about
every 30 seconds: the app's own poll of ``SettingsBackend.client_area_animation``; that wiring is a later part), and says
True exactly when animations went from on to off and Jarvis itself did not just do it. Jarvis's own changes - the card's
change and its Undo - are marked by ``expect(on, until)`` (settings_recipes.SettingsControl calls it): the watch then
takes ``on`` as the new state at once, and a change to ``on`` seen before ``until`` is Jarvis's, never a flip.

Each flip is kept as its moment (whole seconds since the epoch) and the date of the last one, nothing else, in a small
JSON file the caller names (``counts_path(data_dir)`` is the app's: ``desktop\\animation_flips.json`` in its data
folder), so the owner can see whether the Remote Desktop fix worked. The count is the LAST 7 DAYS (``WINDOW_S``), rolling:
a flip counts while it is less than 7 days old at the moment the count is read, and older moments are dropped when the
file is next saved. An older file ({"flips", "last"[, "week"]}, no moments) is migrated: its flips are placed at noon of
its "last" date, so they count only while that date is within the last 7 days. No value, file name or device name is
ever kept or logged.

Public API
==========
``AnimationWatch(counts_file, clock=)`` (``observe(on, now=)``, ``expect(on, until)``, ``flips`` (the last 7 days'),
``events`` (flips since the app started: an event's id), ``last_flip``, ``reset()``), ``counts_path(data_dir)``, ``COUNTS_FILE``, ``WINDOW_S``.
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
_MAX_KEPT = 1_000                  # moments kept at most (a flip is seen at most every ~30 s; the count caps here)
WINDOW_S = 7 * 24 * 3600           # the count is the flips of the last 7 days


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
        self._events = 0                               # flips told of since the app started (never kept): an event's id
        self._times, self._last_flip = self._load()

    def __repr__(self) -> str:                         # the file is the owner's; never in a log
        return f"AnimationWatch(flips={self.flips})"

    @property
    def flips(self) -> int:
        """How many times Windows switched animations off again in the last 7 days (counted by ``observe``), as of the
        clock now."""
        with self._lock:
            return self._recent(float(self._clock()))

    def _recent(self, moment: float) -> int:
        return sum(1 for when in self._times if when > moment - WINDOW_S)

    @property
    def events(self) -> int:
        """How many flips this watch has told of since it was made (in memory only): one flip event, one number."""
        return self._events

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
            kept = [when for when in self._times if when > moment - WINDOW_S]   # older ones are dropped
            self._times = (kept + [int(moment)])[-_MAX_KEPT:]
            self._last_flip = datetime.fromtimestamp(moment).strftime("%Y-%m-%d")
            self._events += 1
            self._save()
            count = self._recent(moment)
        logger.info("settings: windows switched animations off (flips=%d)", count)
        return True

    def reset(self) -> None:
        """Forget the count (the owner's own reset)."""
        with self._lock:
            self._times, self._last_flip = [], ""
            self._save()

    # ---- the counts file --------------------------------------------------------------------------------------------

    def _load(self) -> tuple[list[int], str]:
        try:
            value = json.loads(self._path.read_text(encoding="ascii"))
        except (OSError, ValueError, UnicodeDecodeError, RecursionError):
            return [], ""
        if not isinstance(value, dict):
            return [], ""
        last = value.get("last", "")
        if not isinstance(last, str) or not _date_ok(last):
            last = ""
        times = value.get("times")
        if isinstance(times, list):                    # a damaged moment is dropped, not trusted
            kept = [when for when in times if isinstance(when, int) and not isinstance(when, bool) and 0 < when < 2**40]
            return sorted(kept)[-_MAX_KEPT:], last
        flips = value.get("flips", 0)                  # an older file: its flips are placed at noon of its last date
        if not isinstance(flips, int) or isinstance(flips, bool) or not 0 <= flips <= _MAX_FLIPS or not last:
            return [], last
        noon = int(datetime.strptime(last, "%Y-%m-%d").replace(hour=12).timestamp())
        return [noon] * min(flips, _MAX_KEPT), last

    def _save(self) -> None:
        data = json.dumps({"times": self._times, "last": self._last_flip}, separators=(",", ":")) + "\n"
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


def _date_ok(text: str) -> bool:
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return text == ""
    return True
