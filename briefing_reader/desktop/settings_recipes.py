"""Changing the owner's Windows settings by recipe (plan "Jarvis changes Windows settings", parts 1 and 2; hard rules
3, 6, 12 and 14; no Qt).

A recipe is reviewed code with a fixed list of what it may touch (``Recipe.touches``), its own before and after rows,
its own read-back and its own Undo. Claude never names a registry key, a file or a call: the only things a plan can
carry are a recipe id and one of that recipe's own values (validate.CHANGE_SETTING; ``RECIPE_VALUES`` is the pure
table it reads - this module never imports validate). Every recipe is checked against guard.OFF_LIMITS_SETTINGS
(security, accounts, privacy permissions, network, financial, admin-only) before it is made, and a registry touch is
under HKCU only.

The flow, always with the owner's click on the card between 1 and 2:

1. ``SettingsControl.propose(recipe_id, value)`` reads the current values and returns a ``SettingsCard``: one
   ``SettingRow`` per setting - what it is now, what it would become, in plain words, and how Undo puts it back. A row
   already at its target is kept with ``changes`` False ("already on"): shown, never ticked, never touched.
2. ``carry_out(card, ticked)`` makes the ticked rows one by one. Each row: its "doing" line - carrying the before-value -
   is saved (written and flushed to disk) BEFORE the OS call, and when it can't be saved nothing is done for that row;
   then the change; then a read-back (verify): "done", or "failed" with a reason code (``didnt_stick`` when the read-back
   disagrees, ``os_error`` on an exception). One "setting changed" broadcast follows the rows, so the change applies
   live. A cancel event stops before the next row (the rest are skipped).
3. ``undo(run_id)``: rebuilt from the journal (it works after a restart), for runs within ``undo_days`` (7). A row
   whose setting is no longer what Jarvis left (Windows flipped it again) comes back as "changed" - "Now Off, put
   back to On?" - and nothing is done unless ``force``; else it is set back to the before-value, verified and
   journalled ("undone" / "undo_refused"). A .rdp file is put back from its kept old bytes only while its hash is the
   one saved after the change; ``force`` never overrides that: the owner's own edits are not thrown away.

The journal is desktop.settings_journal (a ``settings`` subfolder of the desktop journal folder: desktop.journal never
sees it). Every OS call goes through a seam, ``SettingsBackend``: the app uses ``Win32Settings``; tests use
tests/desktop_fakes.FakeSettings. While the test guard is on (backend.TEST_GUARD_ENV) constructing ``Win32Settings``
raises RealBackendInTests - and so does EVERY public method of it (``_real``; its ``reaches_os`` attribute marks each),
before anything else happens. The real methods re-check their arguments ("refused by the last guard").

Recipe 1, ``ANIMATIONS`` ("Turn animations back on", value "on"): Windows' client-area animation (SystemParametersInfo),
its minimise/maximise animation (SystemParametersInfo), the Visual effects preset (the per-user VisualFXSetting value:
"Best performance" becomes "Custom", the other presets are left alone) and, for each .rdp file in the owner's
Documents folder (at most 3), the two experience lines ``connection type`` (to LAN) and ``disable menu anims`` (to 0).
Only those lines are edited: every other byte stays (UTF-16 LE with its BOM, UTF-8 or ANSI, CRLF line endings; a
missing line is appended in the same encoding), and the old bytes are kept next to the journal first. The card always
carries ``steps``: the how-to for the device the owner connects FROM (its .rdp file lives there), the main answer
when no .rdp file is found here. ``settings_request`` is the pure local route ("turn animations back on",
"Windows keeps disabling animation effects" ...), ask.routes.ROUTE_SETTING; desktop.settings_watch watches for Windows
switching them off again.

Words are Jarvis's own short sentences (``card_words``, ``run_words``); ``live_note`` is the Live line: recipe ids,
kinds and counts only. Logs carry recipe ids, row ids, counts, reason codes and exception types only - never a value,
a file name, a path or a device name (``settings: recipe=animations rows=3 done=3 failed=0``).

Public API
==========
``Touch(kind, where)`` (kinds ``SPI``, ``HKCU``, ``RDP_FILE``, ``BROADCAST``), ``SettingRow``, ``Recipe``,
``SettingsCard`` (``changing()``, ``rdp_found``), ``RowEnd``, ``SettingsRun`` (``counts()``, ``undoable``);
``RECIPES``, ``RECIPE_VALUES``, ``ANIMATIONS``; ``SettingsBackend`` (Protocol), ``Win32Settings()``;
``SettingsControl(backend_factory, journal_folder, clock=, undo_days=, watch=)`` (``propose``, ``carry_out``, ``undo``,
``runs``, ``last_run``), ``SettingsUnavailable``; ``card_words``, ``run_words``, ``live_note``, ``value_words``,
``row_label``; ``settings_request(text)``; the rdp helpers ``rdp_state``, ``edit_rdp``; the row keys ``KEY_*``, the
outcomes ``DONE`` ... and the reason codes ``DIDNT_STICK`` ....
"""

from __future__ import annotations

import functools
import hashlib
import logging
import ntpath
import os
import re
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, TypeVar

from . import guard
from .backend import KNOWN_FOLDERS, RealBackendInTests, cloud_tag, link_tag, real_backend_blocked
from .settings_journal import (DOING, DONE as J_DONE, FAILED as J_FAILED, UNDO_REFUSED, UNDONE as J_UNDONE,
                               JournalError, Record, SettingsJournal, run_files)
from .settings_journal import items as journal_items

logger = logging.getLogger(__name__)

# ---- the shape --------------------------------------------------------------------------------------------------

SPI, HKCU, RDP_FILE, BROADCAST = "spi", "hkcu", "rdp_file", "broadcast"
TOUCH_KINDS = (SPI, HKCU, RDP_FILE, BROADCAST)
ANIMATIONS = "animations"

# A row's fixed id (what it is, never what it holds).
KEY_CLIENT = "client_area_animation"
KEY_MINMAX = "minmax_animation"
KEY_VISUAL_FX = "visual_fx_preset"
KEY_RDP = "rdp_experience"
ROW_KEYS = (KEY_CLIENT, KEY_MINMAX, KEY_VISUAL_FX, KEY_RDP)

# What came of a row (RowEnd.outcome).
DONE, FAILED, SKIPPED, ALREADY = "done", "failed", "skipped", "already"
UNDONE, CHANGED = "undone", "changed"
OUTCOMES = (DONE, FAILED, SKIPPED, ALREADY, UNDONE, CHANGED)
# Why a row failed or was skipped (RowEnd.reason; also a journal line's reason_code).
DIDNT_STICK = "didnt_stick"          # the read-back disagrees with what was set
OS_ERROR = "os_error"                # Windows (or the file system) raised
NOT_SAVED = "not_saved"              # the "doing" line could not be saved: nothing was done
REFUSED = "refused"                  # a check refused it (the recipe, the value, the row)
UNREADABLE = "unreadable"            # a file that can't be read or understood
GONE = "gone"                        # the file is not there (or no longer one Jarvis may touch)
NO_BACKUP = "no_backup"              # the kept old bytes are missing: nothing to put back
UNAVAILABLE = "unavailable"          # the settings seam can't be reached
CANCELLED = "cancelled"              # the owner stopped the run before this row
UNTICKED = "unticked"                # the owner did not tick this row
INTERRUPTED = "interrupted"          # a crash left it "doing": not known to have happened
ALREADY_BACK = "already_back"        # Undo: it was back as it was before

RUN_CHANGE, RUN_UNDO, RUN_JOURNAL = "change", "undo", "journal"
MAX_RDP_FILES = 3
MAX_RDP_BYTES = 256 * 1024           # a .rdp file is a few hundred bytes; bigger is not one
UNDO_DAYS = 7
EXPECT_S = 10.0                      # a change Jarvis made is not "Windows flipped it" for this long
_DAY_S = 86_400

# The settings' places (HKCU only; guard.setting_touch_problem checks them again).
VFX_KEY = "Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\VisualEffects"
VFX_VALUE = "VisualFXSetting"
VFX_WHERE = "HKCU\\" + VFX_KEY + "\\" + VFX_VALUE
FX_LET_WINDOWS, FX_APPEARANCE, FX_PERFORMANCE, FX_CUSTOM = 0, 1, 2, 3

SPI_GETCLIENTAREAANIMATION, SPI_SETCLIENTAREAANIMATION = 0x1042, 0x1043
SPI_GETANIMATION, SPI_SETANIMATION = 0x48, 0x49
SPIF_UPDATEINIFILE, SPIF_SENDCHANGE = 0x1, 0x2
HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG = 0xFFFF, 0x1A, 0x2
BROADCAST_TIMEOUT_MS = 1000
BROADCAST_AREA = "VisualEffects"
RDP_TARGET_CONNECTION = 6            # "LAN (10 Mbps or higher)"
RDP_TARGET_MENU_ANIMS = 0            # "disable menu anims:i:0": menu and window animation on
_CONNECTION_WORDS = {1: "Modem", 2: "Low-speed broadband", 3: "Satellite", 4: "High-speed broadband", 5: "WAN",
                     6: "LAN", 7: "Auto-detect"}

_LABELS = {KEY_CLIENT: "Animation effects", KEY_MINMAX: "Animate windows when minimizing and maximizing",
           KEY_VISUAL_FX: "Visual effects preset"}
_ON_OFF_WORDS = {"on": "On", "off": "Off"}
_FX_WORDS = {"0": "Let Windows choose", "1": "Best appearance", "2": "Best performance", "3": "Custom",
             "none": "Let Windows choose"}
_REASON_WORDS = {
    DIDNT_STICK: "didn't stick", OS_ERROR: "Windows said no",
    NOT_SAVED: "couldn't be saved to the journal first, so it was left alone", REFUSED: "was refused",
    UNREADABLE: "couldn't be read", GONE: "is gone", NO_BACKUP: "has no kept copy to put back",
    UNAVAILABLE: "couldn't be reached", INTERRUPTED: "was interrupted", CHANGED: "changed since, so it was left alone",
}


class SettingsUnavailable(RuntimeError):
    """The settings seam can't be made (the real one refuses while the tests run) or its current values can't be read."""


@dataclass(frozen=True)
class Touch:
    """One thing a recipe may touch: its ``kind`` (SPI, HKCU, RDP_FILE, BROADCAST) and ``where`` - a fixed text: the
    registry value's full path (under HKCU), the SPI action's name, the kind of file or the message."""

    kind: str
    where: str


@dataclass(frozen=True)
class SettingRow:
    """One row of a card: its number (``seq``), its fixed ``key``, its ``label`` in the owner's words, the value now
    (``before``) and the value it would become (``after``) as text, each in words, and how Undo puts it back
    (``undo_words``). ``changes`` is False for a row already at its target: shown, never ticked. ``path`` is a file's
    path (the .rdp row only; the owner's: never logged)."""

    seq: int
    key: str
    label: str = field(repr=False)
    before: str = field(repr=False)
    after: str = field(repr=False)
    before_words: str = field(default="", repr=False)
    after_words: str = field(default="", repr=False)
    undo_words: str = field(default="", repr=False)
    path: str = field(default="", repr=False)

    def __repr__(self) -> str:
        return f"SettingRow({self.seq}, {self.key})"

    @property
    def changes(self) -> bool:
        return self.before != self.after


@dataclass(frozen=True)
class Recipe:
    """A recipe: its id, its title (the card's heading), its ``values`` (what a plan may ask for), everything it may
    touch, whether it needs admin rights (v1: none do), its risk in words, the owner's phrases and the sentence for
    when it is done."""

    recipe_id: str
    title: str
    values: tuple[str, ...]
    touches: tuple[Touch, ...]
    needs_admin: bool = False
    risk_words: str = ""
    phrases: tuple[str, ...] = ()
    done_words: str = ""

    def __repr__(self) -> str:
        return f"Recipe({self.recipe_id})"


@dataclass(frozen=True)
class SettingsCard:
    """What the owner is asked to approve: the recipe and value, the rows (``changing()``: the ones to tick), the
    plain how-to ``steps`` for the device the owner connects from, and when it was made (seconds since the epoch)."""

    run_id: str
    recipe_id: str
    value: str
    rows: tuple[SettingRow, ...] = ()
    steps: tuple[str, ...] = field(default=(), repr=False)
    made_at: float = 0.0

    def __repr__(self) -> str:
        return f"SettingsCard({self.run_id}, {self.recipe_id}, {len(self.rows)} rows)"

    def changing(self) -> tuple[SettingRow, ...]:
        """The rows that would change something: the ones the card ticks."""
        return tuple(row for row in self.rows if row.changes)

    @property
    def rdp_found(self) -> bool:
        """A Remote Desktop file was found here (else ``steps`` is the main answer)."""
        return any(row.key == KEY_RDP for row in self.rows)


@dataclass(frozen=True)
class RowEnd:
    """What came of one row: DONE, FAILED (with a ``reason``), SKIPPED (CANCELLED or UNTICKED), ALREADY, and for an Undo
    UNDONE or CHANGED (``now_words``: "Now Off, put back to On?")."""

    seq: int
    key: str
    outcome: str
    reason: str = ""
    label: str = field(default="", repr=False)
    now_words: str = field(default="", repr=False)

    def __repr__(self) -> str:
        return f"RowEnd({self.seq}, {self.key}, {self.outcome}{', ' + self.reason if self.reason else ''})"


@dataclass(frozen=True)
class SettingsRun:
    """A run's outcome, row by row (``kind``: RUN_CHANGE, RUN_UNDO or RUN_JOURNAL for one read back from the journal),
    and when it last changed."""

    run_id: str
    recipe_id: str
    value: str = ""
    ends: tuple[RowEnd, ...] = ()
    kind: str = RUN_CHANGE
    at: float = 0.0

    def __repr__(self) -> str:
        return f"SettingsRun({self.run_id}, {self.recipe_id}, {self.kind}, {len(self.ends)} rows)"

    def counts(self) -> dict[str, int]:
        """How many rows ended each way (every outcome present; safe to log)."""
        tally = {outcome: 0 for outcome in OUTCOMES}
        for end in self.ends:
            tally[end.outcome] = tally.get(end.outcome, 0) + 1
        return tally

    @property
    def undoable(self) -> tuple[int, ...]:
        """The rows Undo could put back (done and not undone)."""
        return tuple(end.seq for end in self.ends if end.outcome == DONE)


# ---- the library --------------------------------------------------------------------------------------------------

_ANIMATION_PHRASES = ("turn animations back on", "turn on animation effects", "enable animations",
                      "put the animations back", "fix the animations", "windows keeps disabling animation effects",
                      "my animations keep turning off")
RECIPES: dict[str, Recipe] = {
    ANIMATIONS: Recipe(
        ANIMATIONS, "Turn animations back on", ("on",),
        (Touch(SPI, "SPI_SETCLIENTAREAANIMATION"), Touch(SPI, "SPI_SETANIMATION"), Touch(HKCU, VFX_WHERE),
         Touch(RDP_FILE, "Documents folder rdp files: the connection type and menu animation lines"),
         Touch(BROADCAST, "WM_SETTINGCHANGE")),
        False, "Changes how Windows and Remote Desktop animate; Undo sets each one back.", _ANIMATION_PHRASES,
        "Animations are back on."),
}
RECIPE_VALUES: dict[str, tuple[str, ...]] = {recipe_id: recipe.values for recipe_id, recipe in RECIPES.items()}


def recipe_problem(recipe_id: str, value: str) -> str:
    """"" when ``value`` is one of recipe ``recipe_id``'s own and the recipe passes guard's settings checks, else why not."""
    recipe = RECIPES.get(recipe_id) if isinstance(recipe_id, str) else None
    if recipe is None or value not in recipe.values:
        return "unknown_recipe"
    return guard.setting_recipe_problem(recipe)


# ---- the owner's words (the local route) --------------------------------------------------------------------------

_PREFIX = r"(?:jarvis[,:]?\s+)?(?:please\s+)?"
_SUFFIX = r"[.!?]?"
_ANIM = r"(?:the\s+)?(?:animations?|animation\s+effects?)"
_SETTING_RES = tuple(re.compile(_PREFIX + "(?:" + core + ")" + _SUFFIX, re.IGNORECASE) for core in (
    rf"turn\s+{_ANIM}(?:\s+back)?\s+on",
    rf"turn\s+on\s+{_ANIM}",
    rf"enable\s+{_ANIM}",
    rf"(?:put|bring|switch)\s+{_ANIM}\s+back(?:\s+on)?",
    rf"fix\s+{_ANIM}",
    rf"windows\s+keeps\s+(?:disabling|turning\s+off|switching\s+off)\s+{_ANIM}",
    r"my\s+(?:animations?|animation\s+effects?)\s+(?:are|keep)\s+(?:off|turning\s+off|going\s+off)",
))


def settings_request(text: Any) -> tuple[str, str] | None:
    """The (recipe id, value) a typed request asks for, or None: a case-insensitive full match of the
    whitespace-collapsed text, with an optional leading "jarvis," / "please" and a trailing ".", "!" or "?" (as
    ask.routes reads its shortcuts). Pure."""
    if not isinstance(text, str):
        return None
    words = " ".join(text.split())
    if not words or len(words) > 200:
        return None
    if any(pattern.fullmatch(words) for pattern in _SETTING_RES):
        return ANIMATIONS, "on"
    return None


# ---- a .rdp file's experience lines (pure) -------------------------------------------------------------------------

_LINE_RE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+")
_CONNECTION_RE = re.compile(r"connection type\s*:\s*i\s*:\s*(\d+)\s*", re.IGNORECASE)
_MENU_ANIMS_RE = re.compile(r"disable menu anims\s*:\s*i\s*:\s*(\d+)\s*", re.IGNORECASE)
_BOM_UTF16_LE, _BOM_UTF16_BE, _BOM_UTF8 = b"\xff\xfe", b"\xfe\xff", b"\xef\xbb\xbf"


def _decode(data: bytes) -> tuple[str, str, bytes]:
    """A .rdp file's text, its codec and its BOM (kept as it is): UTF-16 with a BOM (Windows' own), UTF-16 LE without
    one, UTF-8 (with or without a BOM), else ANSI (latin-1: every byte kept). ValueError when it can't be read."""
    if data.startswith(_BOM_UTF16_LE):
        return data[2:].decode("utf-16-le"), "utf-16-le", _BOM_UTF16_LE
    if data.startswith(_BOM_UTF16_BE):
        return data[2:].decode("utf-16-be"), "utf-16-be", _BOM_UTF16_BE
    if data.startswith(_BOM_UTF8):
        return data[3:].decode("utf-8"), "utf-8", _BOM_UTF8
    odd = data[1:8:2]
    if len(data) >= 4 and odd == b"\x00" * len(odd):
        return data.decode("utf-16-le"), "utf-16-le", b""
    try:
        return data.decode("utf-8"), "utf-8", b""
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1", b""


def _experience(text: str) -> tuple[int | None, int | None]:
    connection = menu = None
    for line in _LINE_RE.findall(text):
        content = line.rstrip("\r\n")
        found = _CONNECTION_RE.fullmatch(content)
        if found:
            connection = int(found.group(1))
        found = _MENU_ANIMS_RE.fullmatch(content)
        if found:
            menu = int(found.group(1))
    return connection, menu


def _state_text(connection: int | None, menu: int | None) -> str:
    return f"{'-' if connection is None else connection},{'-' if menu is None else menu}"


def rdp_state(data: bytes) -> str:
    """A .rdp file's experience lines as text, "<connection type>,<menu animations disabled>" ("-" for a missing
    line): "7,1" is Auto-detect with menu animation off. ValueError when the bytes can't be read as text."""
    text, _codec, _bom = _decode(data)
    return _state_text(*_experience(text))


def edit_rdp(data: bytes) -> bytes:
    """``data`` with ONLY the two experience lines changed - ``connection type`` to LAN and ``disable menu anims`` to 0 -
    and every other byte as it was: the codec and the BOM, every line ending. A missing line is appended at the end in
    the same encoding. ValueError when the bytes can't be read as text."""
    text, codec, bom = _decode(data)
    lines = _LINE_RE.findall(text)
    ending = "\r\n" if "\r\n" in text else ("\n" if "\n" in text else ("\r" if "\r" in text else "\r\n"))
    wanted = {"connection": f"connection type:i:{RDP_TARGET_CONNECTION}",
              "menu": f"disable menu anims:i:{RDP_TARGET_MENU_ANIMS}"}
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        content = line.rstrip("\r\n")
        tail = line[len(content):]
        if _CONNECTION_RE.fullmatch(content):
            out.append(wanted["connection"] + tail)
            seen.add("connection")
        elif _MENU_ANIMS_RE.fullmatch(content):
            out.append(wanted["menu"] + tail)
            seen.add("menu")
        else:
            out.append(line)
    missing = [wanted[name] for name in ("connection", "menu") if name not in seen]
    if missing:
        if out and not out[-1].endswith(("\r", "\n")):
            out[-1] += ending
        out.extend(line + ending for line in missing)
    return bom + "".join(out).encode(codec)


def rdp_words(state: str) -> str:
    """The words for a ``rdp_state`` text: "Auto-detect, menu animation off"."""
    connection, _, menu = state.partition(",")
    where = _CONNECTION_WORDS.get(int(connection), "Other") if connection.isdigit() else "Not set"
    anims = {"0": "menu animation on", "1": "menu animation off"}.get(menu, "menu animation not set")
    return f"{where}, {anims}"


def value_words(key: str, text: str) -> str:
    """A row's value as the owner reads it ("On", "Best performance", "LAN, menu animation on")."""
    if key in (KEY_CLIENT, KEY_MINMAX):
        return _ON_OFF_WORDS.get(text, "Unknown")
    if key == KEY_VISUAL_FX:
        return _FX_WORDS.get(text, "Unknown")
    if key == KEY_RDP:
        return rdp_words(text)
    return "Unknown"


def row_label(key: str, path: str = "") -> str:
    """A row's label in the owner's words; a Remote Desktop row names its file ("Remote Desktop (Home PC.rdp)")."""
    if key == KEY_RDP:
        name = ntpath.basename(path) if path else "file"
        return f"Remote Desktop ({name})"
    return _LABELS.get(key, "Setting")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---- the seam and the real one -------------------------------------------------------------------------------------

_F = TypeVar("_F", bound=Callable[..., Any])


def _real(method: _F) -> _F:
    """An OS-touching method of Win32Settings: it raises RealBackendInTests while the test guard is on, before anything
    else happens (``reaches_os`` marks it; the tests check every public method has it)."""
    @functools.wraps(method)
    def guarded(self: Any, *args: Any, **kwargs: Any) -> Any:
        if real_backend_blocked():
            raise RealBackendInTests(f"Win32Settings.{method.__name__} never runs while the tests run")
        return method(self, *args, **kwargs)

    guarded.reaches_os = True                     # type: ignore[attr-defined]
    return guarded                                # type: ignore[return-value]


class SettingsBackend(Protocol):
    def client_area_animation(self) -> bool:
        """Windows' "Animation effects" (SPI_GETCLIENTAREAANIMATION): on or off."""
        ...

    def set_client_area_animation(self, on: bool) -> None:
        """Turn them on or off and tell the running programs (SPI_SETCLIENTAREAANIMATION)."""
        ...

    def minmax_animation(self) -> bool:
        """"Animate windows when minimizing and maximizing" (SPI_GETANIMATION)."""
        ...

    def set_minmax_animation(self, on: bool) -> None:
        """Turn it on or off (SPI_SETANIMATION)."""
        ...

    def visual_fx_setting(self) -> int | None:
        """The Visual effects preset (the per-user VisualFXSetting value: 0 let Windows choose, 1 best appearance, 2 best
        performance, 3 custom); None when it isn't set."""
        ...

    def set_visual_fx_setting(self, value: int) -> None:
        """Set the preset (0 to 3 only)."""
        ...

    def broadcast_change(self) -> None:
        """Tell the running programs the visual effects changed (WM_SETTINGCHANGE), once."""
        ...

    def rdp_files(self) -> tuple[str, ...]:
        """The top-level .rdp files of the owner's Documents folder (hidden ones included, links skipped), at most
        MAX_RDP_FILES."""
        ...

    def read_file(self, path: str) -> bytes:
        """A file ``rdp_files()`` lists right now (any other path is refused)."""
        ...

    def write_file(self, path: str, data: bytes) -> None:
        """Replace a file ``rdp_files()`` lists right now (a temporary file, then a replace)."""
        ...


class Win32Settings:
    """The real settings seam (Windows); see the module docstring. Every public method raises RealBackendInTests while
    the test guard is on, and each re-checks its arguments."""

    def __init__(self) -> None:
        if real_backend_blocked():
            raise RealBackendInTests("the real settings are never constructed while the tests run")

    @_real
    def client_area_animation(self) -> bool:
        return _spi_bool(SPI_GETCLIENTAREAANIMATION)

    @_real
    def set_client_area_animation(self, on: bool) -> None:
        if not isinstance(on, bool):
            raise ValueError("refused by the last guard")
        _spi_set_bool(SPI_SETCLIENTAREAANIMATION, on)

    @_real
    def minmax_animation(self) -> bool:
        return _animation_info(None)

    @_real
    def set_minmax_animation(self, on: bool) -> None:
        if not isinstance(on, bool):
            raise ValueError("refused by the last guard")
        _animation_info(on)

    @_real
    def visual_fx_setting(self) -> int | None:
        return _registry_read()

    @_real
    def set_visual_fx_setting(self, value: int) -> None:
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 3:
            raise ValueError("refused by the last guard")
        _registry_write(value)

    @_real
    def broadcast_change(self) -> None:
        _broadcast()

    @_real
    def rdp_files(self) -> tuple[str, ...]:
        return _scan_rdp(_documents_folder())

    @_real
    def read_file(self, path: str) -> bytes:
        _listed_now(path, _scan_rdp(_documents_folder()))
        return _read_small(path)

    @_real
    def write_file(self, path: str, data: bytes) -> None:
        if not isinstance(data, bytes) or len(data) > MAX_RDP_BYTES:
            raise ValueError("refused by the last guard")
        _listed_now(path, _scan_rdp(_documents_folder()))
        _atomic_write(path, data)


def _listed_now(path: Any, listed: tuple[str, ...]) -> None:
    """Only a path ``rdp_files()`` lists right now is read or written; anything else is refused."""
    if not isinstance(path, str) or path not in listed:
        raise ValueError("refused by the last guard")


def _spi_function() -> Any:
    import ctypes
    from ctypes import wintypes

    function = ctypes.WinDLL("user32", use_last_error=True).SystemParametersInfoW
    function.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
    function.restype = wintypes.BOOL
    return function


def _fail() -> OSError:
    import ctypes

    return ctypes.WinError(ctypes.get_last_error())


def _spi_bool(action: int) -> bool:
    """SystemParametersInfoW's get of a BOOL (SPI_GETCLIENTAREAANIMATION)."""
    import ctypes
    from ctypes import wintypes

    flag = wintypes.BOOL(0)
    if not _spi_function()(action, 0, ctypes.byref(flag), 0):
        raise _fail()
    return bool(flag.value)


def _spi_set_bool(action: int, on: bool) -> None:
    """SystemParametersInfoW's set of a BOOL (SPI_SETCLIENTAREAANIMATION): the BOOL itself is pvParam (cast to a
    pointer), saved to the owner's profile and sent to the running programs."""
    import ctypes

    if not _spi_function()(action, 0, ctypes.c_void_p(1 if on else 0), SPIF_UPDATEINIFILE | SPIF_SENDCHANGE):
        raise _fail()


def _animation_info(on: bool | None) -> bool:
    """SPI_GETANIMATION (``on`` None) or SPI_SETANIMATION: an ANIMATIONINFO{cbSize = 8, iMinAnimate}."""
    import ctypes
    from ctypes import wintypes

    class AnimationInfo(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("iMinAnimate", ctypes.c_int)]

    size = ctypes.sizeof(AnimationInfo)
    info = AnimationInfo(size, 0 if on is None else int(on))
    if on is None:
        if not _spi_function()(SPI_GETANIMATION, size, ctypes.byref(info), 0):
            raise _fail()
        return bool(info.iMinAnimate)
    if not _spi_function()(SPI_SETANIMATION, size, ctypes.byref(info), SPIF_UPDATEINIFILE | SPIF_SENDCHANGE):
        raise _fail()
    return on


def _registry_read() -> int | None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, VFX_KEY, 0, winreg.KEY_READ) as key:
            value, kind = winreg.QueryValueEx(key, VFX_VALUE)
    except FileNotFoundError:
        return None
    if kind != winreg.REG_DWORD or isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _registry_write(value: int) -> None:
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, VFX_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, VFX_VALUE, 0, winreg.REG_DWORD, value)


def _broadcast() -> None:
    """SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, "VisualEffects", SMTO_ABORTIFHUNG, 1000 ms)."""
    import ctypes
    from ctypes import wintypes

    function = ctypes.WinDLL("user32", use_last_error=True).SendMessageTimeoutW
    function.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_wchar_p, wintypes.UINT, wintypes.UINT,
                         ctypes.POINTER(ctypes.c_size_t)]
    function.restype = ctypes.c_ssize_t
    result = ctypes.c_size_t(0)
    if not function(HWND_BROADCAST, WM_SETTINGCHANGE, 0, BROADCAST_AREA, SMTO_ABORTIFHUNG, BROADCAST_TIMEOUT_MS,
                    ctypes.byref(result)):
        raise _fail()


def _documents_folder() -> str | None:
    from .backend import _shell_known_folder

    return _shell_known_folder(KNOWN_FOLDERS["documents"])


def _scan_rdp(folder: str | None) -> tuple[str, ...]:
    """The top-level .rdp files of ``folder`` (hidden ones included): plain files only - a symbolic link, a junction
    or any other reparse point is skipped (OneDrive's cloud files are allowed) - none larger than MAX_RDP_BYTES, at
    most MAX_RDP_FILES, by name."""
    if not folder:
        return ()
    found: list[str] = []
    try:
        with os.scandir(folder) as listing:
            for entry in listing:
                if not entry.name.casefold().endswith(".rdp"):
                    continue
                try:
                    if entry.is_symlink() or entry.is_junction() or not entry.is_file(follow_symlinks=False):
                        continue
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                tag = getattr(info, "st_reparse_tag", 0)
                if tag and (link_tag(tag) or not cloud_tag(tag)):
                    continue
                if info.st_size > MAX_RDP_BYTES:
                    continue
                found.append(os.path.join(folder, entry.name))
    except OSError:
        return ()
    return tuple(sorted(found, key=lambda path: path.casefold())[:MAX_RDP_FILES])


def _read_small(path: str) -> bytes:
    with open(path, "rb") as handle:
        data = handle.read(MAX_RDP_BYTES + 1)
    if len(data) > MAX_RDP_BYTES:
        raise ValueError("refused by the last guard")
    return data


def _atomic_write(path: str, data: bytes) -> None:
    """Write ``data`` to a temporary file beside ``path`` (flushed to disk), then replace ``path`` with it; the old
    file's hidden, system and archive marks are kept."""
    import ctypes

    folder = os.path.dirname(path)
    marks = os.stat(path).st_file_attributes & 0x26              # hidden, system, archive
    temporary = os.path.join(folder, f".{secrets.token_hex(4)}.tmp")
    try:
        with open(temporary, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    if marks:
        set_attributes = ctypes.WinDLL("kernel32", use_last_error=True).SetFileAttributesW
        set_attributes.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32]
        set_attributes.restype = ctypes.c_int
        if not set_attributes(path, marks):
            logger.info("settings: a file's marks were not kept (winerror %d)", ctypes.get_last_error())


# ---- words ----------------------------------------------------------------------------------------------------------

def _count(number: int, word: str) -> str:
    return f"{number} {word}{'' if number == 1 else 's'}"


def card_words(card: SettingsCard) -> str:
    """A short plain sentence for a card: how many changes it asks for ("3 changes to make; 1 already fine.")."""
    changing = len(card.changing())
    fine = len(card.rows) - changing
    if not changing:
        text = "Nothing to change: everything is already fine."
    else:
        text = f"{_count(changing, 'change')} to make"
        text += f"; {fine} already fine." if fine else "."
    if card.recipe_id == ANIMATIONS and changing and not card.rdp_found:
        text += " No Remote Desktop file was found here; the steps for the device you connect from are on the card."
    return text


def run_words(run: SettingsRun) -> str:
    """Jarvis's own sentence for what came of a run ("Animations are back on. 3 of 3 changed and checked." / "1 didn't
    stick: Animation effects. 2 of 3 changed and checked."); an Undo says what was put back and what changed since."""
    counts = run.counts()
    recipe = RECIPES.get(run.recipe_id)
    if run.kind == RUN_UNDO:
        return _undo_words(run, counts)
    total = counts[DONE] + counts[FAILED] + sum(1 for end in run.ends if end.outcome == SKIPPED
                                                and end.reason == CANCELLED)
    if not total:
        if counts[ALREADY] and not counts[SKIPPED]:
            return "Nothing needed changing: everything was already fine."
        return "Nothing was changed."
    parts: list[str] = []
    stopped = any(end.outcome == SKIPPED and end.reason == CANCELLED for end in run.ends)
    if stopped:
        parts.append("Stopped.")
    sticky = [end.label for end in run.ends if end.outcome == FAILED and end.reason == DIDNT_STICK]
    others = [end for end in run.ends if end.outcome == FAILED and end.reason != DIDNT_STICK]
    if not counts[FAILED] and not stopped and counts[DONE] == total:
        parts.append((recipe.done_words if recipe is not None and recipe.done_words else "Done."))
    if sticky:
        parts.append(f"{len(sticky)} didn't stick: {', '.join(sticky)}.")
    if others:
        reasons = ", ".join(f"{end.label} ({_REASON_WORDS.get(end.reason, 'failed')})" for end in others)
        parts.append(f"{len(others)} couldn't be changed: {reasons}.")
    parts.append(f"{counts[DONE]} of {total} changed and checked.")
    if stopped:
        parts.append("The rest were left as they were.")
    left = sum(1 for end in run.ends if end.outcome == SKIPPED and end.reason == UNTICKED)
    if left:
        parts.append(f"{_count(left, 'row')} you didn't tick {'was' if left == 1 else 'were'} left alone.")
    return " ".join(parts)


def _undo_words(run: SettingsRun, counts: dict[str, int]) -> str:
    asked = counts[UNDONE] + counts[CHANGED] + counts[FAILED]
    if not asked:
        return "There was nothing to put back."
    parts: list[str] = []
    if counts[UNDONE]:
        parts.append(f"Put back {counts[UNDONE]} of {asked}, checked.")
    for end in run.ends:
        if end.outcome == CHANGED:
            parts.append(f"{end.label}: {end.now_words}")
        elif end.outcome == FAILED:
            parts.append(f"{end.label} {_REASON_WORDS.get(end.reason, 'failed')}.")
    return " ".join(parts)


def live_note(run: SettingsRun) -> str:
    """The Live line for a run: its recipe id, kind and the counts only ("settings animations change: done=3 ...")."""
    counts = run.counts()
    tally = " ".join(f"{outcome}={counts[outcome]}" for outcome in OUTCOMES if counts[outcome])
    return f"settings {run.recipe_id} {run.kind}: {tally or 'nothing'}"


# ---- reading and writing one row -----------------------------------------------------------------------------------

def _bool_text(flag: bool) -> str:
    return "on" if flag else "off"


def _read_row(backend: SettingsBackend, key: str, path: str = "") -> str:
    """A row's value as text, read now ("on", "off", "0" to "3" or "none", a .rdp file's ``rdp_state``)."""
    if key == KEY_CLIENT:
        return _bool_text(backend.client_area_animation())
    if key == KEY_MINMAX:
        return _bool_text(backend.minmax_animation())
    if key == KEY_VISUAL_FX:
        value = backend.visual_fx_setting()
        return str(value) if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 3 else "none"
    if key == KEY_RDP:
        return rdp_state(backend.read_file(path))
    raise ValueError("refused by the last guard")


def _write_row(backend: SettingsBackend, key: str, text: str) -> None:
    """Set one simple row (not a file)."""
    if key in (KEY_CLIENT, KEY_MINMAX):
        if text not in ("on", "off"):
            raise ValueError("refused by the last guard")
        (backend.set_client_area_animation if key == KEY_CLIENT else backend.set_minmax_animation)(text == "on")
    elif key == KEY_VISUAL_FX:
        if text not in ("0", "1", "2", "3"):
            raise ValueError("refused by the last guard")
        backend.set_visual_fx_setting(int(text))
    else:
        raise ValueError("refused by the last guard")


def _winerror(exc: BaseException) -> int:
    return int(getattr(exc, "winerror", 0) or 0)


def _animation_steps() -> tuple[str, ...]:
    return ("On the device you connect from, open Remote Desktop Connection and choose Show Options.",
            "On the Experience tab, pick \"LAN (10 Mbps or higher)\".",
            "Tick \"Menu and window animation\".",
            "On the General tab, choose Save.")


# ---- the control ------------------------------------------------------------------------------------------------------

class SettingsControl:
    """See the module docstring. ``backend_factory``: makes the settings seam at the first use, on the desktop thread
    (the real one refuses to be made while the tests run - then nothing can be changed, and Jarvis says so);
    ``journal_folder``: the desktop journal folder (the settings runs live in its ``settings`` subfolder); ``clock``:
    seconds since the epoch; ``undo_days``: how long Undo is offered (7); ``watch``: a settings_watch.AnimationWatch,
    told what Jarvis itself changed so it isn't counted as Windows switching animations off again."""

    def __init__(self, backend_factory: Callable[[], SettingsBackend], journal_folder: str | Path, *,
                 clock: Callable[[], float] = time.time, undo_days: int = UNDO_DAYS, watch: Any = None) -> None:
        self._factory = backend_factory
        self._backend: SettingsBackend | None = None
        self._failed = False
        self._folder = Path(journal_folder)
        self._clock = clock
        self.undo_days = max(1, int(undo_days))
        self.watch = watch
        self._lock = threading.RLock()

    def backend(self) -> SettingsBackend | None:
        """The settings seam, made at the first call; None when it can't be (logged by its type once)."""
        if self._backend is None and not self._failed:
            try:
                self._backend = self._factory()
            except Exception as exc:  # noqa: BLE001 - RealBackendInTests in the tests; anything else: no settings
                self._failed = True
                logger.warning("settings: the settings can't be reached (%s)", type(exc).__name__)
        return self._backend

    def _journal(self, run_id: str) -> SettingsJournal:
        return SettingsJournal(self._folder, run_id, clock=self._clock)

    # ---- the card -----------------------------------------------------------------------------------------------

    def propose(self, recipe_id: str, value: str) -> SettingsCard:
        """Read what is set now and build the card for ``recipe_id`` and ``value``. ValueError for a recipe or value that
        is not in the library (or one the guard refuses); SettingsUnavailable when the settings can't be read."""
        problem = recipe_problem(recipe_id, value)
        if problem:
            logger.warning("settings: a recipe was refused (%s)", problem.partition(":")[0])
            raise ValueError("refused by the last guard")
        with self._lock:
            backend = self.backend()
            if backend is None:
                raise SettingsUnavailable("the settings can't be reached")
            try:
                rows = _animation_rows(backend)
            except Exception as exc:  # noqa: BLE001 - nothing was changed; the card can't be made
                logger.warning("settings: recipe=%s the current values can't be read (%s %s)", recipe_id,
                               type(exc).__name__, _winerror(exc))
                raise SettingsUnavailable("the settings can't be read") from None
            card = SettingsCard(f"set-{uuid.uuid4().hex[:12]}", recipe_id, value, tuple(rows), _animation_steps(),
                                float(self._clock()))
            logger.info("settings: recipe=%s proposed rows=%d changing=%d", recipe_id, len(rows),
                        len(card.changing()))
            return card

    # ---- making the changes ---------------------------------------------------------------------------------------

    def carry_out(self, card: SettingsCard, ticked: Collection[int] = (), cancel: Any = None,
                  progress: Callable[[RowEnd], None] | None = None) -> SettingsRun:
        """Make the ticked rows of ``card`` (only ones that change something), one by one (see the module docstring).
        ``progress(end)``: told, on this thread, as each ticked row ends (done or failed), so a card can tick them off
        one by one; what it raises is ignored."""
        with self._lock:
            ticked_rows = {int(number) for number in ticked if isinstance(number, int) and not isinstance(number, bool)}
            ends: list[RowEnd] = []
            problem = recipe_problem(card.recipe_id, card.value)
            backend = None if problem else self.backend()
            if problem or backend is None:
                reason = REFUSED if problem else UNAVAILABLE
                for row in card.rows:
                    ends.append(RowEnd(row.seq, row.key, ALREADY if not row.changes else FAILED,
                                       "" if not row.changes else reason, row.label))
                return self._finished(card, tuple(ends))
            journal = self._journal(card.run_id)
            stopped = False
            system_changed = False
            for row in sorted(card.rows, key=lambda each: each.seq):
                if not row.changes:
                    ends.append(RowEnd(row.seq, row.key, ALREADY, "", row.label))
                elif row.seq not in ticked_rows:
                    ends.append(RowEnd(row.seq, row.key, SKIPPED, UNTICKED, row.label))
                elif stopped or (cancel is not None and cancel.is_set()):
                    stopped = True
                    ends.append(RowEnd(row.seq, row.key, SKIPPED, CANCELLED, row.label))
                else:
                    end = self._change_row(backend, journal, card, row)
                    ends.append(end)
                    system_changed = system_changed or (end.outcome == DONE and row.key != KEY_RDP)
                    if progress is not None:
                        try:
                            progress(end)
                        except Exception as exc:  # noqa: BLE001 - a card that can't follow changes nothing here
                            logger.info("settings: the progress call failed (%s)", type(exc).__name__)
            if system_changed:
                self._broadcast(backend)
            if any(end.key == KEY_CLIENT and end.outcome == DONE for end in ends):
                self._expect(True)
            return self._finished(card, tuple(ends))

    def _finished(self, card: SettingsCard, ends: tuple[RowEnd, ...]) -> SettingsRun:
        run = SettingsRun(card.run_id, card.recipe_id, card.value, ends, RUN_CHANGE, float(self._clock()))
        counts = run.counts()
        asked = sum(1 for end in ends if end.outcome in (DONE, FAILED) or (end.outcome == SKIPPED
                                                                          and end.reason == CANCELLED))
        logger.info("settings: recipe=%s rows=%d done=%d failed=%d", card.recipe_id, asked, counts[DONE],
                    counts[FAILED])
        return run

    def _broadcast(self, backend: SettingsBackend) -> None:
        try:
            backend.broadcast_change()
        except Exception as exc:  # noqa: BLE001 - the values are set and verified; programs just notice a little later
            logger.info("settings: the change broadcast was not made (%s %s)", type(exc).__name__, _winerror(exc))

    def _expect(self, on: bool) -> None:
        if self.watch is not None:
            try:
                self.watch.expect(on, float(self._clock()) + EXPECT_S)
            except Exception as exc:  # noqa: BLE001 - a watch that can't be told changes nothing here
                logger.info("settings: the watch was not told (%s)", type(exc).__name__)

    def _save(self, journal: SettingsJournal, record: Record) -> bool:
        try:
            journal.append(record)
        except JournalError:
            return False
        return True

    def _change_row(self, backend: SettingsBackend, journal: SettingsJournal, card: SettingsCard,
                    row: SettingRow) -> RowEnd:
        def line(state: str, **more: Any) -> Record:
            return Record(row.seq, card.recipe_id, row.key, state, row.before, row.after, **more)

        def failed(reason: str, exc: BaseException | None = None) -> RowEnd:
            if exc is not None:
                logger.warning("settings: recipe=%s row=%s failed (%s %s)", card.recipe_id, row.key,
                               type(exc).__name__, _winerror(exc))
            else:
                logger.warning("settings: recipe=%s row=%s failed (%s)", card.recipe_id, row.key, reason)
            self._save(journal, line(J_FAILED, reason_code=reason, path=row.path))
            return RowEnd(row.seq, row.key, FAILED, reason, row.label)

        if row.key == KEY_RDP:
            return self._change_rdp(backend, journal, card, row, line, failed)
        if not self._save(journal, line(DOING)):             # write-ahead: the before-value is on disk first
            logger.warning("settings: recipe=%s row=%s not done: the journal could not be saved", card.recipe_id,
                           row.key)
            return RowEnd(row.seq, row.key, FAILED, NOT_SAVED, row.label)
        try:
            _write_row(backend, row.key, row.after)
            now = _read_row(backend, row.key)
        except Exception as exc:  # noqa: BLE001 - a refusal, Windows' error: the row failed, the others go on
            return failed(OS_ERROR, exc)
        if now != row.after:
            return failed(DIDNT_STICK)
        self._save(journal, line(J_DONE))
        return RowEnd(row.seq, row.key, DONE, "", row.label)

    def _change_rdp(self, backend: SettingsBackend, journal: SettingsJournal, card: SettingsCard, row: SettingRow,
                    line: Callable[..., Record], failed: Callable[..., RowEnd]) -> RowEnd:
        try:
            current = backend.read_file(row.path)
            state = rdp_state(current)
            new = edit_rdp(current)
        except UnicodeError as exc:
            return failed(UNREADABLE, exc)
        except Exception as exc:  # noqa: BLE001 - the file can't be read now (or is no longer one Jarvis may touch)
            return failed(OS_ERROR, exc)
        if state != row.before:
            return failed(CHANGED)                            # the file is not as the card showed: left alone
        try:
            name = journal.keep_bytes(row.seq, current)       # the old bytes next to the journal, before anything
            journal.append(line(DOING, path=row.path, backup=name))
        except JournalError:
            logger.warning("settings: recipe=%s row=%s not done: the journal could not be saved", card.recipe_id,
                           row.key)
            return RowEnd(row.seq, row.key, FAILED, NOT_SAVED, row.label)
        try:
            backend.write_file(row.path, new)
            reread = backend.read_file(row.path)
            now = rdp_state(reread)
        except Exception as exc:  # noqa: BLE001
            return failed(OS_ERROR, exc)
        if now != row.after:
            return failed(DIDNT_STICK)
        self._save(journal, line(J_DONE, path=row.path, backup=name, sha256=_sha256(reread)))
        return RowEnd(row.seq, row.key, DONE, "", row.label)

    # ---- putting it back ----------------------------------------------------------------------------------------

    def undo(self, run_id: str, seqs: Collection[int] | None = None, *, force: bool = False) -> SettingsRun:
        """Put back the rows of run ``run_id`` (all of them, or ``seqs``) that were done within ``undo_days``, from the
        journal. A row whose setting is not what Jarvis left comes back CHANGED and is left alone unless ``force``; a
        file's row never is forced."""
        with self._lock:
            try:
                journal = self._journal(run_id)
            except ValueError:
                return SettingsRun(str(run_id)[:64], "", "", (), RUN_UNDO, float(self._clock()))
            rows = journal.items()
            recipe_id = next((item.first.recipe for item in rows.values() if item.first.recipe), "")
            recipe = RECIPES.get(recipe_id)
            value = recipe.values[0] if recipe is not None and len(recipe.values) == 1 else ""
            backend = self.backend()
            cutoff = float(self._clock()) - self.undo_days * _DAY_S
            ends: list[RowEnd] = []
            system_changed = False
            wanted = None if seqs is None else {int(number) for number in seqs}
            for seq, item in rows.items():
                done = item.done
                if done is None or (wanted is not None and seq not in wanted):
                    continue
                if item.state not in (J_DONE, UNDO_REFUSED) and not item.undoing:
                    continue                                     # not changed, or put back already
                if done.at < cutoff:
                    continue                                     # past the days Undo is offered
                label = row_label(item.key, done.path)
                if backend is None:
                    ends.append(RowEnd(seq, item.key, FAILED, UNAVAILABLE, label))
                    continue
                end = self._put_back(backend, journal, item.key, done, label, force)
                ends.append(end)
                system_changed = system_changed or (end.outcome == UNDONE and item.key != KEY_RDP)
            if backend is not None and system_changed:
                self._broadcast(backend)
            if any(end.key == KEY_CLIENT and end.outcome == UNDONE for end in ends):
                self._expect(False)
            run = SettingsRun(run_id, recipe_id, value, tuple(ends), RUN_UNDO, float(self._clock()))
            counts = run.counts()
            logger.info("settings: recipe=%s undo rows=%d undone=%d changed=%d failed=%d", recipe_id or "-",
                        len(ends), counts[UNDONE], counts[CHANGED], counts[FAILED])
            return run

    def _put_back(self, backend: SettingsBackend, journal: SettingsJournal, key: str, done: Record, label: str,
                  force: bool) -> RowEnd:
        seq = done.seq

        def line(state: str, **more: Any) -> Record:
            return Record(seq, done.recipe, key, state, done.before, done.after, undo=True, path=done.path,
                          backup=done.backup, **more)

        def refused(reason: str, exc: BaseException | None = None) -> RowEnd:
            logger.warning("settings: recipe=%s row=%s not put back (%s)", done.recipe or "-", key,
                           type(exc).__name__ if exc is not None else reason)
            self._save(journal, line(UNDO_REFUSED, reason_code=reason))
            return RowEnd(seq, key, FAILED, reason, label)

        if key == KEY_RDP:
            return self._put_back_rdp(backend, journal, done, label, line, refused)
        try:
            current = _read_row(backend, key)
        except Exception as exc:  # noqa: BLE001
            return refused(OS_ERROR, exc)
        if current == done.before:                               # back as it was already
            self._save(journal, line(J_UNDONE, reason_code=ALREADY_BACK))
            return RowEnd(seq, key, UNDONE, ALREADY_BACK, label)
        if current != done.after and not force:
            words = f"Now {value_words(key, current)}, put back to {value_words(key, done.before)}?"
            return RowEnd(seq, key, CHANGED, CHANGED, label, words)
        if not self._save(journal, line(DOING)):                 # write-ahead, as for the change
            return RowEnd(seq, key, FAILED, NOT_SAVED, label)
        try:
            _write_row(backend, key, done.before)
            now = _read_row(backend, key)
        except Exception as exc:  # noqa: BLE001
            return refused(OS_ERROR, exc)
        if now != done.before:
            return refused(DIDNT_STICK)
        self._save(journal, line(J_UNDONE))
        return RowEnd(seq, key, UNDONE, "", label)

    def _put_back_rdp(self, backend: SettingsBackend, journal: SettingsJournal, done: Record, label: str,
                      line: Callable[..., Record], refused: Callable[..., RowEnd]) -> RowEnd:
        seq = done.seq
        old = journal.read_kept(seq)
        try:
            current = backend.read_file(done.path)
        except ValueError:
            return refused(GONE)                                 # no longer a file Jarvis may touch
        except FileNotFoundError:
            return refused(GONE)
        except Exception as exc:  # noqa: BLE001
            return refused(OS_ERROR, exc)
        if old is None:
            return refused(NO_BACKUP)
        if _sha256(current) == _sha256(old):                     # it is the old file again already
            self._save(journal, line(J_UNDONE, reason_code=ALREADY_BACK))
            return RowEnd(seq, KEY_RDP, UNDONE, ALREADY_BACK, label)
        if _sha256(current) != done.sha256:                      # edited since: the owner's own words stay (no force)
            return RowEnd(seq, KEY_RDP, CHANGED, CHANGED, label, "The file changed since, so I left it as it is.")
        if not self._save(journal, line(DOING)):
            return RowEnd(seq, KEY_RDP, FAILED, NOT_SAVED, label)
        try:
            backend.write_file(done.path, old)
            reread = backend.read_file(done.path)
        except Exception as exc:  # noqa: BLE001
            return refused(OS_ERROR, exc)
        if _sha256(reread) != _sha256(old):
            return refused(DIDNT_STICK)
        self._save(journal, line(J_UNDONE))
        return RowEnd(seq, KEY_RDP, UNDONE, "", label)

    # ---- the journal's runs (Activity's Undo later) ------------------------------------------------------------------

    def _run_from_journal(self, run_id: str) -> SettingsRun | None:
        journal = self._journal(run_id)
        records = journal.records()
        if not records:
            return None
        ends: list[RowEnd] = []
        for seq, item in journal_items(records).items():
            label = row_label(item.key, item.last.path or item.first.path)
            state = item.state
            if state == J_UNDONE:
                ends.append(RowEnd(seq, item.key, UNDONE, "", label))
            elif state == J_DONE or item.undoing or state == UNDO_REFUSED:
                ends.append(RowEnd(seq, item.key, DONE, "", label))
            elif state == DOING:
                ends.append(RowEnd(seq, item.key, FAILED, INTERRUPTED, label))
            elif state == J_FAILED:
                ends.append(RowEnd(seq, item.key, FAILED, item.reason_code, label))
            else:
                ends.append(RowEnd(seq, item.key, SKIPPED, item.reason_code, label))
        recipe_id = next((record.recipe for record in records if record.recipe), "")
        recipe = RECIPES.get(recipe_id)
        value = recipe.values[0] if recipe is not None and len(recipe.values) == 1 else ""
        return SettingsRun(run_id, recipe_id, value, tuple(ends), RUN_JOURNAL, max(record.at for record in records))

    def runs(self, within_days: int | None = None) -> tuple[SettingsRun, ...]:
        """The runs in the journal changed within ``within_days`` (default ``undo_days``), newest first, each row as
        the journal last saw it (``SettingsRun.undoable``: the rows Undo can put back)."""
        cutoff = float(self._clock()) - max(1, int(within_days or self.undo_days)) * _DAY_S
        found: list[SettingsRun] = []
        with self._lock:
            for path in run_files(self._folder):
                run = self._run_from_journal(path.name[:-len(".jsonl")])
                if run is not None and run.at >= cutoff:
                    found.append(run)
        return tuple(sorted(found, key=lambda run: run.at, reverse=True))

    def last_run(self) -> SettingsRun | None:
        """The newest run within ``undo_days`` that still has a row Undo can put back, else None."""
        return next((run for run in self.runs() if run.undoable), None)


def _animation_rows(backend: SettingsBackend) -> list[SettingRow]:
    """The rows of recipe 1 from what is set now: the two animation switches, the Visual effects preset and one row per
    .rdp file found."""
    rows: list[SettingRow] = []
    for seq, key, current in ((1, KEY_CLIENT, _bool_text(backend.client_area_animation())),
                              (2, KEY_MINMAX, _bool_text(backend.minmax_animation()))):
        before_words = value_words(key, current)
        rows.append(SettingRow(seq, key, _LABELS[key], current, "on", before_words, "On",
                               f"Undo sets it back to {before_words}" if current != "on" else ""))
    fx = _read_row(backend, KEY_VISUAL_FX)
    target = str(FX_CUSTOM) if fx == str(FX_PERFORMANCE) else fx          # only "Best performance" becomes "Custom"
    rows.append(SettingRow(3, KEY_VISUAL_FX, _LABELS[KEY_VISUAL_FX], fx, target, value_words(KEY_VISUAL_FX, fx),
                           value_words(KEY_VISUAL_FX, target),
                           f"Undo sets it back to {value_words(KEY_VISUAL_FX, fx)}" if fx != target else ""))
    wanted = _state_text(RDP_TARGET_CONNECTION, RDP_TARGET_MENU_ANIMS)
    skipped = 0
    for path in backend.rdp_files()[:MAX_RDP_FILES]:
        try:
            state = rdp_state(backend.read_file(path))
        except (OSError, ValueError):
            skipped += 1
            continue
        before_words = rdp_words(state)
        rows.append(SettingRow(len(rows) + 1, KEY_RDP, row_label(KEY_RDP, path), state, wanted, before_words,
                               rdp_words(wanted), f"Undo puts the file back as it was ({before_words})"
                               if state != wanted else "", path))
    if skipped:
        logger.info("settings: recipe=%s %d remote desktop file(s) could not be read", ANIMATIONS, skipped)
    return rows
