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

Recipes 2, 3 and 10 (part 4) run on the same engine, card, journal and Undo:

* ``DARK_MODE`` ("theme", value "dark" or "light"): the per-user Personalize values AppsUseLightTheme and
  SystemUsesLightTheme (0 dark, 1 light; missing reads as light), then the "ImmersiveColorSet" settings broadcast.
* ``FILE_EXTENSIONS`` ("file_extensions", "show" or "hide"): Explorer's HideFileExt (0 show, 1 hide; missing reads as
  hide). ``HIDDEN_FILES`` ("hidden_files", "show" or "hide"): Explorer's Hidden (1 show, 2 hide; missing reads as hide).
  After either, a shell change notification and the "ShellState" broadcast (open File Explorer windows may need F5).
* ``KEEP_AWAKE`` ("keep_awake", "1" to "12" hours or "off"): Jarvis holds the PC awake itself with one system power
  request (the handle lives in ``Win32Settings``: at most one hold, a new one replaces its end time) and lets go at the
  end (settings_ui's timer, through ``SettingsControl.end_awake``) or on Undo. No Windows setting is written and nothing
  held survives Jarvis closing. Its row's values are "normal" and "until:<epoch seconds>"; the journal keeps them as for
  any row, so Undo works - and when nothing is held any more it is "already back".
Each has a local route in ``settings_request`` ("dark mode", "show file extensions", "keep the pc awake for 3 hours").

Recipes 4, 5 and 7 (part 5) run on the same engine, card, journal and Undo; each has its own seam methods (marked ``_real``
like all the others) and its own module for the OS side:

* ``STARTUP_APPS`` ("startup_apps"; desktop.settings_startup): the per-user startup list - the user's Run values and Startup
  folder shortcuts with their on/off flags, and (read only) the all-users Run values, shown as rows that can't be ticked
  ("Needs admin: not offered") and never written. "show my startup apps" is the card with every entry, rows unticked, each
  flipped; "turn off <name> at startup" is the card with that one row ticked ("off:<name>" is its value: the name is the
  owner's own words - a plan can only carry "list"); a name that matches nothing is an ``info`` card. Only the flag changes
  (off: 0x03 and the time, on: 0x02; the old bytes - or "no flag" - are in the journal first and Undo writes them back
  exactly); the Run value and the shortcut stay. App names show on the card only: never in a log, the tally or a journal
  log line (the journal file keeps the one name its Undo needs).
* ``CLEAR_TEMP`` ("clear_temp"; desktop.settings_temp): the owner's OWN Temp folder only (the one narrow exception to
  "AppData is never a place": guard.user_temp_problem). One row - "214 files, 1.3 GB, older than a week" - and the click moves
  them (never more than the card showed) to the Recycle Bin through the bin's own logic: never a permanent delete. A file in
  use stays and is counted ("12 were in use and stayed"); the run is capped (500 files, 90 seconds). Undo restores them from
  the bin while within the undo days. Logs carry counts and bytes only.
* ``BRIGHTNESS`` ("brightness": "up", "down" - 20 percent either way, clamped - or 10 to 100 in tens; desktop.settings_display):
  one row per monitor that answers DDC/CI ("Monitor 1": no device names), read back after setting; one that doesn't answer
  is a failed row with its words, and when none does the card offers "Open that page" (Display settings). Undo sets each back.

Part 6 adds the answers for what Jarvis can't change itself - desktop.settings_guided: guided recipes (sound output,
night light, Do Not Disturb, default apps), the "not in the library" answer for kinds of ask no recipe covers and the
off-limits answer. They are not recipes (nothing is touched, nothing journalled): the one thing the seam does for them is
``open_settings_page(page)`` for an id of guard.SETTINGS_PAGES, from ``SettingsControl.open_page``, after the owner's click on
the card; Do Not Disturb is read back with ``dnd_state()`` (``SettingsControl.read_dnd``).

Words are Jarvis's own short sentences (``card_words``, ``run_words``); ``live_note`` is the Live line: recipe ids,
kinds and counts only. Logs carry recipe ids, row ids, counts, reason codes and exception types only - never a value,
a file name, a path, a time or a device name (``settings: recipe=animations rows=3 done=3 failed=0``).

Public API
==========
``Touch(kind, where)`` (kinds ``SPI``, ``HKCU``, ``RDP_FILE``, ``BROADCAST``, ``POWER_REQUEST``, ``STARTUP_FLAG``,
``TEMP_FILES``, ``MONITOR_BRIGHTNESS``), ``SettingRow``,
``Recipe``, ``ValueWords``, ``SettingsCard`` (``changing()``, ``rdp_found``), ``RowEnd``, ``SettingsRun`` (``counts()``,
``undoable``); ``RECIPES``, ``RECIPE_VALUES``, ``ANIMATIONS``, ``DARK_MODE``, ``FILE_EXTENSIONS``, ``HIDDEN_FILES``,
``KEEP_AWAKE``, ``STARTUP_APPS``, ``CLEAR_TEMP``, ``BRIGHTNESS``; ``SettingsBackend`` (Protocol), ``Win32Settings()``;
``SettingsControl(backend_factory, journal_folder, clock=, undo_days=, watch=)`` (``propose``, ``carry_out``, ``undo``,
``end_awake``, ``runs``, ``last_run``), ``SettingsUnavailable``; ``card_words``, ``run_words``, ``live_note``,
``value_words``, ``row_label``, ``recipe_title``, ``recipe_words``, ``recipe_note``, ``awake_end``, ``clock_words``;
``settings_request(text)``; the rdp helpers ``rdp_state``, ``edit_rdp``; the row keys ``KEY_*``, the outcomes ``DONE``
... and the reason codes ``DIDNT_STICK`` ....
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
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, TypeVar

from . import guard, settings_display, settings_guided, settings_startup, settings_temp
from .backend import KNOWN_FOLDERS, RealBackendInTests, cloud_tag, link_tag, real_backend_blocked
from .settings_journal import (DOING, DONE as J_DONE, FAILED as J_FAILED, UNDO_REFUSED, UNDONE as J_UNDONE,
                               JournalError, Record, SettingsJournal, run_files)
from .settings_journal import items as journal_items
from .settings_startup import StartupEntry
from .settings_temp import TempFile, TempScan

logger = logging.getLogger(__name__)

# ---- the shape --------------------------------------------------------------------------------------------------

SPI, HKCU, RDP_FILE, BROADCAST, POWER_REQUEST = "spi", "hkcu", "rdp_file", "broadcast", "power_request"
STARTUP_FLAG, TEMP_FILES, MONITOR_BRIGHTNESS = "startup_flag", "temp_files", "monitor_brightness"     # part 5's kinds
TOUCH_KINDS = (SPI, HKCU, RDP_FILE, BROADCAST, POWER_REQUEST, STARTUP_FLAG, TEMP_FILES, MONITOR_BRIGHTNESS)
ANIMATIONS, DARK_MODE, FILE_EXTENSIONS, HIDDEN_FILES, KEEP_AWAKE = (
    "animations", "theme", "file_extensions", "hidden_files", "keep_awake")
STARTUP_APPS, CLEAR_TEMP, BRIGHTNESS = "startup_apps", "clear_temp", "brightness"

# A row's fixed id (what it is, never what it holds).
KEY_CLIENT = "client_area_animation"
KEY_MINMAX = "minmax_animation"
KEY_VISUAL_FX = "visual_fx_preset"
KEY_RDP = "rdp_experience"
KEY_APPS_THEME = "apps_theme"
KEY_SYSTEM_THEME = "system_theme"
KEY_FILE_EXT = "file_name_extensions"
KEY_HIDDEN = "hidden_items"
KEY_AWAKE = "keep_awake"
KEY_STARTUP = "startup_app"
KEY_TEMP = "temp_files"
KEY_BRIGHTNESS = "monitor_brightness"
ROW_KEYS = (KEY_CLIENT, KEY_MINMAX, KEY_VISUAL_FX, KEY_RDP, KEY_APPS_THEME, KEY_SYSTEM_THEME, KEY_FILE_EXT, KEY_HIDDEN,
            KEY_AWAKE, KEY_STARTUP, KEY_TEMP, KEY_BRIGHTNESS)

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
IN_USE = "in_use"                    # every file of the row was in use or refused: none moved
NO_ANSWER = "no_answer"              # a monitor that doesn't take brightness commands
BIN_REFUSED = "bin_refused"          # the Recycle Bin took none of them

RUN_CHANGE, RUN_UNDO, RUN_JOURNAL = "change", "undo", "journal"
# The rows that change nothing a "setting changed" broadcast would tell the running programs about.
_NO_BROADCAST = (KEY_RDP, KEY_AWAKE, KEY_STARTUP, KEY_TEMP, KEY_BRIGHTNESS)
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
THEME_KEY = "Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize"
APPS_THEME_VALUE, SYSTEM_THEME_VALUE = "AppsUseLightTheme", "SystemUsesLightTheme"
APPS_THEME_WHERE = "HKCU\\" + THEME_KEY + "\\" + APPS_THEME_VALUE
SYSTEM_THEME_WHERE = "HKCU\\" + THEME_KEY + "\\" + SYSTEM_THEME_VALUE
ADVANCED_KEY = "Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\Advanced"
FILE_EXT_VALUE, HIDDEN_VALUE = "HideFileExt", "Hidden"
FILE_EXT_WHERE = "HKCU\\" + ADVANCED_KEY + "\\" + FILE_EXT_VALUE
HIDDEN_WHERE = "HKCU\\" + ADVANCED_KEY + "\\" + HIDDEN_VALUE
SHELL_NOTIFY_WHERE = "SHChangeNotify SHCNE_ASSOCCHANGED"
SHCNE_ASSOCCHANGED, SHCNF_IDLIST = 0x08000000, 0
POWER_REQUEST_SYSTEM_REQUIRED = 1            # PowerRequestSystemRequired
POWER_REASON = "Jarvis: the owner asked to keep the PC awake"
MAX_AWAKE_HOURS = 12
MAX_AWAKE_S = MAX_AWAKE_HOURS * 3600
AWAKE_NORMAL = "normal"
AWAKE_UNTIL = "until:"
# Part 5.
STARTUP_ROWS = 8                     # the card shows 8 rows at most (board.protocol.ROWS_CAP)
STARTUP_OFF = "off:"                 # a startup value that names one app ("off:<name>", the owner's own words)
MAX_STARTUP_NAME = 60
STARTUP_LOCKED_WORDS = "Needs admin: not offered"
STARTUP_UNKNOWN_WORDS = "Windows keeps this one in a form I leave alone"
BRIGHTNESS_STEP = 20                 # "up" and "down": this many percent
BRIGHTNESS_TOLERANCE = 2             # a read-back within this many percent of what was set counts as set
BRIGHTNESS_SILENT_WORDS = "Your monitor doesn't take brightness commands"
BRIGHTNESS_PAGE = "display"          # guard.SETTINGS_PAGES: where the card sends the owner when no monitor answers
BRIGHTNESS_VALUES = ("up", "down") + tuple(str(percent) for percent in range(10, 101, 10))
TEMP_RUN_SECONDS = 90.0              # a clear-temp run (or its Undo) stops after this long
TEMP_BIN = "bin"                     # the clear-temp row's target: "In the Recycle Bin"

SPI_GETCLIENTAREAANIMATION, SPI_SETCLIENTAREAANIMATION = 0x1042, 0x1043
SPI_GETANIMATION, SPI_SETANIMATION = 0x48, 0x49
SPIF_UPDATEINIFILE, SPIF_SENDCHANGE = 0x1, 0x2
HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG = 0xFFFF, 0x1A, 0x2
BROADCAST_TIMEOUT_MS = 1000
BROADCAST_AREA = "VisualEffects"
BROADCAST_AREAS = (BROADCAST_AREA, "ImmersiveColorSet", "ShellState")    # lParam of WM_SETTINGCHANGE: these only
RDP_TARGET_CONNECTION = 6            # "LAN (10 Mbps or higher)"
RDP_TARGET_MENU_ANIMS = 0            # "disable menu anims:i:0": menu and window animation on
_CONNECTION_WORDS = {1: "Modem", 2: "Low-speed broadband", 3: "Satellite", 4: "High-speed broadband", 5: "WAN",
                     6: "LAN", 7: "Auto-detect"}

_LABELS = {KEY_CLIENT: "Animation effects", KEY_MINMAX: "Animate windows when minimizing and maximizing",
           KEY_VISUAL_FX: "Visual effects preset", KEY_APPS_THEME: "App mode", KEY_SYSTEM_THEME: "Windows mode",
           KEY_FILE_EXT: "File name extensions", KEY_HIDDEN: "Hidden items", KEY_AWAKE: "Sleep", KEY_TEMP: "Temp files"}
_ON_OFF_WORDS = {"on": "On", "off": "Off"}
_THEME_WORDS = {"dark": "Dark", "light": "Light"}
_SHOWN_WORDS = {"show": "Shown", "hide": "Hidden"}
_HIDDEN_WORDS = {"1": "Shown", "2": "Hidden"}
_FX_WORDS = {"0": "Let Windows choose", "1": "Best appearance", "2": "Best performance", "3": "Custom",
             "none": "Let Windows choose"}
_REASON_WORDS = {
    DIDNT_STICK: "didn't stick", OS_ERROR: "Windows said no",
    NOT_SAVED: "couldn't be saved to the journal first, so it was left alone", REFUSED: "was refused",
    UNREADABLE: "couldn't be read", GONE: "is gone", NO_BACKUP: "has no kept copy to put back",
    UNAVAILABLE: "couldn't be reached", INTERRUPTED: "was interrupted", CHANGED: "changed since, so it was left alone",
    IN_USE: "was in use, so it stayed", NO_ANSWER: "doesn't take brightness commands",
    BIN_REFUSED: "wasn't taken by the Recycle Bin",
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
    path (the .rdp row), a startup entry's reference ("run|<name>": part 5) or a monitor's number - the owner's: never
    logged. ``problem`` (part 5) is why the row can't be changed at all ("Needs admin: not offered"; a monitor that doesn't
    answer): it is shown with its words and never ticked, whatever its values say."""

    seq: int
    key: str
    label: str = field(repr=False)
    before: str = field(repr=False)
    after: str = field(repr=False)
    before_words: str = field(default="", repr=False)
    after_words: str = field(default="", repr=False)
    undo_words: str = field(default="", repr=False)
    path: str = field(default="", repr=False)
    problem: str = field(default="", repr=False)

    def __repr__(self) -> str:
        return f"SettingRow({self.seq}, {self.key})"

    @property
    def changes(self) -> bool:
        return not self.problem and self.before != self.after


@dataclass(frozen=True)
class ValueWords:
    """The words of one value of a recipe: the card's ``title`` ("Dark mode"), the sentence for when it is ``done``, the
    ``subject`` of Jarvis's line when the card is made ("Dark mode" -> "Dark mode is two changes, sir. On the card."),
    what he says when it is ``already`` so (no card) and, when it differs from the recipe's ``done_note``, the ``note``
    for this value ("" for none)."""

    title: str
    done: str = ""
    subject: str = ""
    already: str = ""
    note: str | None = None


@dataclass(frozen=True)
class Recipe:
    """A recipe: its id, its title (the card's heading), its ``values`` (what a plan may ask for), everything it may
    touch, whether it needs admin rights (v1: none do), its risk in words (the card's note), the owner's phrases, the
    sentence for when it is done (``done_note``: one more line for the done card) and, for a recipe whose title and
    words depend on the value, ``words`` (value -> ``ValueWords``; see ``recipe_title`` and ``recipe_words``)."""

    recipe_id: str
    title: str
    values: tuple[str, ...]
    touches: tuple[Touch, ...]
    needs_admin: bool = False
    risk_words: str = ""
    phrases: tuple[str, ...] = ()
    done_words: str = ""
    done_note: str = ""
    words: tuple[tuple[str, ValueWords], ...] = field(default=(), repr=False)

    def __repr__(self) -> str:
        return f"Recipe({self.recipe_id})"


@dataclass(frozen=True)
class SettingsCard:
    """What the owner is asked to approve: the recipe and value, the rows (``changing()``: the ones to tick), the
    plain how-to ``steps`` for the device the owner connects from, and when it was made (seconds since the epoch).
    Part 5 adds: ``untick`` (the card starts with no row ticked: the startup list), ``extra`` (one more sentence for the
    note: "Showing 8 of 14", "the first 500 files"), ``info`` (no changes to offer, only this sentence: an app that is not
    in the startup list) and ``page`` (a Settings page id of guard.SETTINGS_PAGES the card's button opens when nothing
    here can be changed: no monitor answers)."""

    run_id: str
    recipe_id: str
    value: str
    rows: tuple[SettingRow, ...] = ()
    steps: tuple[str, ...] = field(default=(), repr=False)
    made_at: float = 0.0
    untick: bool = False
    extra: str = field(default="", repr=False)
    info: str = field(default="", repr=False)
    page: str = ""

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
    UNDONE or CHANGED (``now_words``: "Now Off, put back to On?"). ``note`` (part 5) is one more sentence for the row
    ("12 were in use and stayed", "Put back 202 of 214"): counts only, never a name."""

    seq: int
    key: str
    outcome: str
    reason: str = ""
    label: str = field(default="", repr=False)
    now_words: str = field(default="", repr=False)
    note: str = field(default="", repr=False)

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
_THEME_PHRASES = ("dark mode", "light mode", "dark theme", "light theme", "turn on dark mode", "switch to light mode")
_EXTENSION_PHRASES = ("show file extensions", "hide file extensions", "turn on file extensions")
_HIDDEN_PHRASES = ("show hidden files", "show hidden files and folders", "hide hidden files")
_AWAKE_PHRASES = ("keep the pc awake", "keep the pc awake for 3 hours", "don't let the pc sleep",
                  "let the pc sleep again")
_AWAKE_VALUES = tuple(str(hours) for hours in range(1, MAX_AWAKE_HOURS + 1)) + ("off",)
_AWAKE_WORDS = tuple(
    (value, ValueWords(f"Keep the PC awake for {value} hour{'' if value == '1' else 's'}" if value != "off"
                       else "Let the PC sleep again",
                       "The PC will stay awake." if value != "off" else "The PC can sleep again.", "",
                       "It's already staying awake that long, {sir}." if value != "off"
                       else "Nothing is keeping the PC awake, {sir}.", None if value != "off" else ""))
    for value in _AWAKE_VALUES)
_STARTUP_PHRASES = ("show my startup apps", "what starts with windows", "turn off steam at startup",
                    "stop steam from starting with windows", "don't start steam with windows")
_TEMP_PHRASES = ("clear temp files", "clean up my temp files", "delete temp files", "free up space from temp files")
_BRIGHTNESS_PHRASES = ("brightness up", "brightness down", "turn the brightness up", "turn the brightness down",
                       "make the screen brighter", "make the screen dimmer", "set brightness to 70")
_BRIGHTNESS_WORDS = (
    ("up", ValueWords("Brightness up", "Brightness is up.", "Brightness up", "It's already as bright as it goes, {sir}.")),
    ("down", ValueWords("Brightness down", "Brightness is down.", "Brightness down",
                        "It's already as dim as it goes, {sir}.")),
) + tuple((value, ValueWords(f"Brightness {value}%", f"Brightness is {value}%.", f"Brightness {value}%",
                             f"It's already at {value}%, {{sir}}.")) for value in BRIGHTNESS_VALUES[2:])
RECIPES: dict[str, Recipe] = {
    ANIMATIONS: Recipe(
        ANIMATIONS, "Turn animations back on", ("on",),
        (Touch(SPI, "SPI_SETCLIENTAREAANIMATION"), Touch(SPI, "SPI_SETANIMATION"), Touch(HKCU, VFX_WHERE),
         Touch(RDP_FILE, "Documents folder rdp files: the connection type and menu animation lines"),
         Touch(BROADCAST, "WM_SETTINGCHANGE")),
        False, "Changes how Windows and Remote Desktop animate; Undo sets each one back.", _ANIMATION_PHRASES,
        "Animations are back on."),
    DARK_MODE: Recipe(
        DARK_MODE, "Dark or light mode", ("dark", "light"),
        (Touch(HKCU, APPS_THEME_WHERE), Touch(HKCU, SYSTEM_THEME_WHERE), Touch(BROADCAST, "WM_SETTINGCHANGE")),
        False, "Changes how apps and Windows look; Undo sets each one back.", _THEME_PHRASES, "",
        words=(("dark", ValueWords("Dark mode", "Dark mode is on.", "Dark mode", "It's already dark, {sir}.")),
               ("light", ValueWords("Light mode", "Light mode is on.", "Light mode", "It's already light, {sir}.")))),
    FILE_EXTENSIONS: Recipe(
        FILE_EXTENSIONS, "File name extensions", ("show", "hide"),
        (Touch(HKCU, FILE_EXT_WHERE), Touch(BROADCAST, SHELL_NOTIFY_WHERE), Touch(BROADCAST, "WM_SETTINGCHANGE")),
        False, "Changes what folder windows show after a file's name; Undo sets it back.", _EXTENSION_PHRASES, "",
        "Open folder windows may need F5.",
        (("show", ValueWords("Show file extensions", "File name extensions are showing.", "Showing file extensions",
                             "File name extensions are already showing, {sir}.")),
         ("hide", ValueWords("Hide file extensions", "File name extensions are hidden.", "Hiding file extensions",
                             "File name extensions are already hidden, {sir}.")))),
    HIDDEN_FILES: Recipe(
        HIDDEN_FILES, "Hidden files", ("show", "hide"),
        (Touch(HKCU, HIDDEN_WHERE), Touch(BROADCAST, SHELL_NOTIFY_WHERE), Touch(BROADCAST, "WM_SETTINGCHANGE")),
        False, "Changes whether folder windows show hidden files and folders; Undo sets it back.", _HIDDEN_PHRASES, "",
        "Open folder windows may need F5.",
        (("show", ValueWords("Show hidden files", "Hidden files are showing.", "Showing hidden files",
                             "Hidden files are already showing, {sir}.")),
         ("hide", ValueWords("Hide hidden files", "Hidden files are hidden.", "Hiding hidden files",
                             "Hidden files are already hidden, {sir}.")))),
    KEEP_AWAKE: Recipe(
        KEEP_AWAKE, "Keep the PC awake", _AWAKE_VALUES, (Touch(POWER_REQUEST, guard.POWER_REQUEST_WHERE),),
        False, "Jarvis holds the PC awake itself; no Windows setting changes. Ends early if Jarvis closes.",
        _AWAKE_PHRASES, "The PC will stay awake.", "Ends early if Jarvis closes.", _AWAKE_WORDS),
    # Part 5. The startup list's value is "list" (a plan may carry nothing else: an app's name is the owner's own words, so
    # "turn off <name> at startup" is the local route's, as "off:<name>": ``recipe_problem`` takes that too).
    STARTUP_APPS: Recipe(
        STARTUP_APPS, "Startup apps", ("list",),
        (Touch(STARTUP_FLAG, guard.STARTUP_FLAGS_RUN_WHERE), Touch(STARTUP_FLAG, guard.STARTUP_FLAGS_FOLDER_WHERE)),
        False, "Only the on/off switch changes: the app and its shortcut stay. Undo puts the switch back as it was.",
        _STARTUP_PHRASES, "Startup apps changed.", "They take effect the next time you sign in.",
        (("list", ValueWords("Startup apps", "Startup apps changed.", "The startup list",
                             "There's nothing to change in what starts with Windows, {sir}.")),
         ("off", ValueWords("Turn off at startup", "Turned off at startup.", "That startup app",
                            "It's already off at startup, {sir}.")))),
    CLEAR_TEMP: Recipe(
        CLEAR_TEMP, "Clear temp files", ("clear",), (Touch(TEMP_FILES, guard.TEMP_FILES_WHERE),),
        False, "Moves old files from your own Temp folder to the Recycle Bin; nothing is deleted for good. Undo puts "
               "them back from the Recycle Bin.",
        _TEMP_PHRASES, "Old temp files are in the Recycle Bin.", "Empty the Recycle Bin when you're sure.",
        (("clear", ValueWords("Clear temp files", "Old temp files are in the Recycle Bin.", "Clearing the temp files",
                              "There are no temp files older than a week, {sir}.")),)),
    BRIGHTNESS: Recipe(
        BRIGHTNESS, "Screen brightness", BRIGHTNESS_VALUES, (Touch(MONITOR_BRIGHTNESS, guard.MONITOR_BRIGHTNESS_WHERE),),
        False, "Changes the brightness of each monitor that answers; Undo sets each back.", _BRIGHTNESS_PHRASES,
        "Brightness changed.", "", _BRIGHTNESS_WORDS),
}
RECIPE_VALUES: dict[str, tuple[str, ...]] = {recipe_id: recipe.values for recipe_id, recipe in RECIPES.items()}


def recipe_words(recipe_id: str, value: str = "") -> ValueWords:
    """The words of recipe ``recipe_id`` for ``value``: its own where it has them, else the recipe's title and done
    sentence (empty ``ValueWords`` for a recipe that is not in the library)."""
    recipe = RECIPES.get(recipe_id) if isinstance(recipe_id, str) else None
    if recipe is None:
        return ValueWords("")
    words = dict(recipe.words)
    own = words.get(value)
    if own is None and recipe_id == STARTUP_APPS and isinstance(value, str) and value.startswith(STARTUP_OFF):
        own = words.get("off")                       # "off:<name>": the words of turning one off (never the name)
    return own if own is not None else ValueWords(recipe.title, recipe.done_words)


def recipe_note(recipe_id: str, value: str = "") -> str:
    """The extra line for a done card of a recipe and value ("Open folder windows may need F5."; "" for none)."""
    recipe = RECIPES.get(recipe_id) if isinstance(recipe_id, str) else None
    if recipe is None:
        return ""
    own = recipe_words(recipe_id, value).note
    return recipe.done_note if own is None else own


def recipe_title(recipe_id: str, value: str = "") -> str:
    """The card's heading for a recipe and value ("Dark mode"; "Turn animations back on")."""
    return recipe_words(recipe_id, value).title


def recipe_problem(recipe_id: str, value: str) -> str:
    """"" when ``value`` is one of recipe ``recipe_id``'s own and the recipe passes guard's settings checks, else why not."""
    recipe = RECIPES.get(recipe_id) if isinstance(recipe_id, str) else None
    if recipe is None or (value not in recipe.values and not _named_startup(recipe_id, value)):
        return "unknown_recipe"
    return guard.setting_recipe_problem(recipe)


def _named_startup(recipe_id: Any, value: Any) -> bool:
    """The startup recipe's one value that is not in its table: "off:<name>", the owner's own words naming one app (1 to
    MAX_STARTUP_NAME plain characters). Only the local route makes it - a plan can carry "list" and nothing else
    (``RECIPE_VALUES``)."""
    if recipe_id != STARTUP_APPS or not isinstance(value, str) or not value.startswith(STARTUP_OFF):
        return False
    name = value[len(STARTUP_OFF):]
    return (0 < len(name) <= MAX_STARTUP_NAME and name == name.strip() and guard.strip_hidden(name) == name
            and not any(ord(char) < 0x20 for char in name))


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


_MODE = r"(?:mode|theme)"
_FILE_EXT = r"(?:the\s+)?file\s+(?:name\s+)?extensions"
_HIDDEN = r"(?:the\s+|my\s+)?hidden\s+(?:files(?:\s+and\s+folders)?|items|folders)"
_DEVICE = r"(?:the|my)\s+(?:pc|computer|laptop)"
_NUMBER_WORDS = {"an": 1, "a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                 "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
_DURATION = rf"(?P<hours>(?:{'|'.join(_NUMBER_WORDS)}|\d{{1,3}})\s+hours?)"


def _theme_cores(value: str, other: str) -> tuple[tuple[str, tuple[str, str]], ...]:
    return ((rf"{value}\s+{_MODE}", (DARK_MODE, value)),
            (rf"(?:turn\s+on|switch\s+to|use|enable)\s+(?:the\s+)?{value}\s+{_MODE}", (DARK_MODE, value)),
            (rf"make\s+it\s+{value}\s+{_MODE}", (DARK_MODE, value)),
            (rf"turn\s+off\s+(?:the\s+)?{other}\s+{_MODE}", (DARK_MODE, value)))


_VALUE_ROUTES = tuple((re.compile(_PREFIX + "(?:" + core + ")" + _SUFFIX, re.IGNORECASE), asked) for core, asked in (
    _theme_cores("dark", "light") + _theme_cores("light", "dark") + (
        (rf"show\s+{_FILE_EXT}", (FILE_EXTENSIONS, "show")), (rf"turn\s+on\s+{_FILE_EXT}", (FILE_EXTENSIONS, "show")),
        (rf"hide\s+{_FILE_EXT}", (FILE_EXTENSIONS, "hide")), (rf"turn\s+off\s+{_FILE_EXT}", (FILE_EXTENSIONS, "hide")),
        (rf"show\s+{_HIDDEN}", (HIDDEN_FILES, "show")), (rf"hide\s+{_HIDDEN}", (HIDDEN_FILES, "hide")),
        (rf"(?:you\s+can\s+)?let\s+{_DEVICE}\s+sleep(?:\s+again)?", (KEEP_AWAKE, "off")),
        (rf"stop\s+keeping\s+{_DEVICE}\s+awake", (KEEP_AWAKE, "off")))))
_AWAKE_RE = re.compile(
    _PREFIX + rf"(?:keep\s+{_DEVICE}\s+awake|do(?:n['’]?t|\s+not)\s+let\s+{_DEVICE}\s+(?:go\s+to\s+)?sleep|"
    rf"stop\s+{_DEVICE}\s+from\s+sleeping)(?:\s+for\s+{_DURATION})?" + _SUFFIX, re.IGNORECASE)
DEFAULT_AWAKE_HOURS = "2"


def _awake_hours(text: str | None) -> str | None:
    """The hours a "for N hours" names as the value text ("1" to "12"), "2" for none named; None for more than twelve
    (or none): the words then fall through to an ordinary Ask."""
    if not text:
        return DEFAULT_AWAKE_HOURS
    number = text.split()[0].casefold()
    hours = _NUMBER_WORDS.get(number, int(number) if number.isdigit() else 0)
    return str(hours) if 1 <= hours <= MAX_AWAKE_HOURS else None


def settings_request(text: Any) -> tuple[str, str] | None:
    """The (recipe id, value) a typed request asks for, or None: a case-insensitive full match of the
    whitespace-collapsed text, with an optional leading "jarvis," / "please" and a trailing ".", "!" or "?" (as
    ask.routes reads its shortcuts). The recipes above come first; then desktop.settings_guided's (a guided page, a kind
    of ask with no recipe, an off-limits area: their ids are not recipes - ``RECIPES`` never holds them). Pure."""
    if not isinstance(text, str):
        return None
    words = " ".join(text.split())
    if not words or len(words) > 200:
        return None
    if any(pattern.fullmatch(words) for pattern in _SETTING_RES):
        return ANIMATIONS, "on"
    for pattern, asked in _VALUE_ROUTES:
        if pattern.fullmatch(words):
            return asked
    found = _AWAKE_RE.fullmatch(words)
    if found:
        hours = _awake_hours(found.group("hours"))
        return (KEEP_AWAKE, hours) if hours else None
    asked = _part5_request(words)
    if asked is not None:
        return asked
    return settings_guided.guided_request(words)      # part 6: guided pages, "not in the library", off limits


# Part 5: the startup list, clearing the temp files and the brightness.
_APP = r"(?P<name>[A-Za-z0-9][A-Za-z0-9 .&'()+_-]{0,58}?)"
_WHEN_WINDOWS = r"(?:with|when|at|on)\s+windows(?:\s+(?:starts?(?:\s?up)?|boots?(?:\s+up)?))?"
_STARTUP_LIST_RES = tuple(re.compile(_PREFIX + "(?:" + core + ")" + _SUFFIX, re.IGNORECASE) for core in (
    r"(?:show|list|see)\s+(?:me\s+)?(?:my|the)\s+startup\s+(?:apps|programs)",
    r"what(?:\s+(?:apps|programs))?\s+(?:starts|start|runs)(?:\s+up)?\s+(?:with\s+windows|at\s+startup)",
    r"what\s+starts\s+up\s+with\s+windows"))
_STARTUP_OFF_RES = tuple(re.compile(_PREFIX + "(?:" + core + ")" + _SUFFIX, re.IGNORECASE) for core in (
    rf"turn\s+off\s+{_APP}\s+(?:at|on|during)\s+(?:windows\s+)?start\s?up",
    rf"turn\s+off\s+{_APP}\s+when\s+windows\s+starts(?:\s+up)?",
    rf"stop\s+{_APP}\s+(?:from\s+)?(?:starting|launching|running|opening)(?:\s+up)?\s+{_WHEN_WINDOWS}",
    rf"(?:don['’]?t|do\s+not)\s+(?:let\s+)?(?:start|launch|run|open)\s+{_APP}\s+{_WHEN_WINDOWS}",
    rf"(?:don['’]?t|do\s+not)\s+let\s+{_APP}\s+(?:start|launch|run|open)\s+{_WHEN_WINDOWS}"))
_NOT_AN_APP = frozenset({"it", "them", "that", "this", "everything", "all", "all apps", "all of them", "apps", "programs",
                         "my apps", "my programs", "the apps", "anything", "stuff", "windows"})
_TEMP_RES = tuple(re.compile(_PREFIX + "(?:" + core + ")" + _SUFFIX, re.IGNORECASE) for core in (
    r"(?:clear|clean)\s+(?:out\s+|up\s+)?(?:my\s+|the\s+|all\s+)?(?:temp|temporary)\s+files",
    r"delete\s+(?:my\s+|the\s+|all\s+)?(?:temp|temporary)\s+files",
    r"free\s+up\s+(?:some\s+)?(?:disk\s+)?space\s+(?:from|by\s+(?:clearing|cleaning|deleting))\s+(?:my\s+|the\s+)?"
    r"(?:temp|temporary)\s+files"))
_BRIGHT = r"(?:the\s+)?(?:screen\s+)?brightness"
_BRIGHTNESS_RES = tuple((re.compile(_PREFIX + "(?:" + core + ")" + _SUFFIX, re.IGNORECASE), group) for core, group in (
    (rf"(?:turn\s+)?{_BRIGHT}\s+(?P<way>up|down)", "way"),
    (rf"turn\s+(?P<way>up|down)\s+{_BRIGHT}", "way"),
    (r"make\s+(?:the\s+)?(?:screen|display|monitor)\s+(?P<more>brighter|dimmer)", "more"),
    (rf"(?:set|change|put)\s+{_BRIGHT}\s+(?:to|at)\s+(?P<percent>\d{{1,3}})(?:\s*(?:%|percent))?", "percent")))


def _part5_request(words: str) -> tuple[str, str] | None:
    """Part 5's routes on whitespace-collapsed ``words``: the startup list, one app turned off at startup, the temp files and
    the brightness (up, down or a percent in tens); None for anything else."""
    if any(pattern.fullmatch(words) for pattern in _STARTUP_LIST_RES):
        return STARTUP_APPS, "list"
    for pattern in _STARTUP_OFF_RES:
        found = pattern.fullmatch(words)
        if found:
            name = " ".join(found.group("name").split())
            if name.casefold() in _NOT_AN_APP:
                return None
            area = guard.off_limits_area(name)
            if area:                                            # "turn off windows security at startup": off limits
                return settings_guided.OFF_LIMITS, area
            return STARTUP_APPS, STARTUP_OFF + name
    if any(pattern.fullmatch(words) for pattern in _TEMP_RES):
        return CLEAR_TEMP, "clear"
    for pattern, group in _BRIGHTNESS_RES:
        found = pattern.fullmatch(words)
        if found:
            said = found.group(group).casefold()
            if group == "percent":
                return (BRIGHTNESS, said.lstrip("0") or "0") if said.lstrip("0") in BRIGHTNESS_VALUES[2:] else None
            return BRIGHTNESS, "up" if said in ("up", "brighter") else "down"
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


def clock_words(epoch: float, now: float | None = None) -> str:
    """A local time as the owner reads it: "3:40 PM"; with ``now``, a time on another day than ``now``'s says so
    ("3:40 AM tomorrow", "3:40 AM on Friday" past tomorrow). Pure; the PC's own time zone."""
    moment = datetime.fromtimestamp(float(epoch))
    words = f"{moment.hour % 12 or 12}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"
    if now is not None:
        days = (moment.date() - datetime.fromtimestamp(float(now)).date()).days
        if days == 1:
            words += " tomorrow"
        elif days > 1:
            words += f" on {moment.strftime('%A')}"
    return words


def awake_end(text: str) -> int:
    """The end (seconds since the epoch) a keep-awake row's text names ("until:1700003600"), 0 for "normal" or
    anything else."""
    if isinstance(text, str) and text.startswith(AWAKE_UNTIL) and text[len(AWAKE_UNTIL):].isdigit():
        return int(text[len(AWAKE_UNTIL):])
    return 0


def value_words(key: str, text: str) -> str:
    """A row's value as the owner reads it ("On", "Best performance", "LAN, menu animation on", "Awake until 3:40 PM")."""
    if key in (KEY_CLIENT, KEY_MINMAX):
        return _ON_OFF_WORDS.get(text, "Unknown")
    if key == KEY_VISUAL_FX:
        return _FX_WORDS.get(text, "Unknown")
    if key == KEY_RDP:
        return rdp_words(text)
    if key in (KEY_APPS_THEME, KEY_SYSTEM_THEME):
        return _THEME_WORDS.get(text, "Unknown")
    if key == KEY_FILE_EXT:
        return _SHOWN_WORDS.get(text, "Unknown")
    if key == KEY_HIDDEN:
        return _HIDDEN_WORDS.get(text, "Unknown")
    if key == KEY_AWAKE:
        end = awake_end(text)
        return f"Awake until {clock_words(end)}" if end else ("Normal" if text == AWAKE_NORMAL else "Unknown")
    if key == KEY_STARTUP:
        return {"on": "On", "off": "Off"}.get(text, "Unknown")
    if key == KEY_TEMP:
        return temp_words(text)
    if key == KEY_BRIGHTNESS:
        return f"{text}%" if text.isdigit() else ("No answer" if text == "none" else "Unknown")
    return "Unknown"


def temp_state(text: str) -> tuple[int, int, bool] | None:
    """A clear-temp row's text as (files, bytes, capped): "214:1395864371:0"; None for anything else."""
    parts = text.split(":") if isinstance(text, str) else []
    if len(parts) != 3 or not all(part.isdigit() and len(part) <= 15 for part in parts) or parts[2] not in ("0", "1"):
        return None
    return int(parts[0]), int(parts[1]), parts[2] == "1"


def _size_words(size: int) -> str:
    """A size as the owner reads it ("1.3 GB", "420 MB", "12 KB", "0 bytes")."""
    if size >= 1 << 30:
        return f"{size / (1 << 30):.1f} GB"
    if size >= 1 << 20:
        return f"{size / (1 << 20):.0f} MB" if size >= 100 << 20 else f"{size / (1 << 20):.1f} MB"
    if size >= 1 << 10:
        return f"{size >> 10} KB"
    return f"{size} bytes" if size != 1 else "1 byte"


def temp_words(text: str) -> str:
    """A clear-temp row's value in words: "214 files, 1.3 GB, older than a week"; "In the Recycle Bin" for its target."""
    if text == TEMP_BIN:
        return "In the Recycle Bin"
    state = temp_state(text)
    if state is None:
        return "Unknown"
    count, size, _capped = state
    return f"{count} file{'' if count == 1 else 's'}, {_size_words(size)}, older than a week"


def startup_name(path: str) -> str:
    """The name a startup row's reference ("run|<name>", "folder|<name>.lnk") shows: a shortcut without its ending."""
    origin, _, name = path.partition("|")
    return settings_startup.display_name(StartupEntry(origin, name))


def row_label(key: str, path: str = "") -> str:
    """A row's label in the owner's words; a Remote Desktop row names its file ("Remote Desktop (Home PC.rdp)"), a startup
    row its app, a brightness row its monitor's number ("Monitor 2")."""
    if key == KEY_RDP:
        name = ntpath.basename(path) if path else "file"
        return f"Remote Desktop ({name})"
    if key == KEY_STARTUP:
        return startup_name(path) or "Startup app"
    if key == KEY_BRIGHTNESS:
        return f"Monitor {path}" if path.isdigit() else "Monitor"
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

    def app_theme(self) -> int | None:
        """The per-user AppsUseLightTheme value (0 dark, 1 light); None when it isn't set (Windows reads that as light)."""
        ...

    def set_app_theme(self, value: int) -> None:
        """Set it (0 or 1 only)."""
        ...

    def system_theme(self) -> int | None:
        """The per-user SystemUsesLightTheme value (0 dark, 1 light); None when it isn't set."""
        ...

    def set_system_theme(self, value: int) -> None:
        """Set it (0 or 1 only)."""
        ...

    def file_ext_hidden(self) -> int | None:
        """Explorer's HideFileExt value (0 show the extensions, 1 hide them); None when it isn't set (hidden)."""
        ...

    def set_file_ext_hidden(self, value: int) -> None:
        """Set it (0 or 1 only)."""
        ...

    def hidden_items(self) -> int | None:
        """Explorer's Hidden value (1 show hidden files, 2 don't); None when it isn't set (not shown)."""
        ...

    def set_hidden_items(self, value: int) -> None:
        """Set it (1 or 2 only)."""
        ...

    def awake_until(self) -> int | None:
        """When Jarvis's own hold on the PC ends (seconds since the epoch); None when it holds nothing. A hold whose
        end has passed is let go here and reads as nothing. No Windows setting is read: the hold lives in this seam."""
        ...

    def hold_awake(self, until: int) -> None:
        """Hold the PC awake until ``until`` (one hold at most: a new one replaces the end time; at most 12 hours)."""
        ...

    def release_awake(self) -> None:
        """Let go of the hold (nothing held: nothing happens)."""
        ...

    def broadcast_change(self, area: str = BROADCAST_AREA) -> None:
        """Tell the running programs a setting changed (WM_SETTINGCHANGE with the area in BROADCAST_AREAS: the visual
        effects, the colours or the shell), once."""
        ...

    def notify_shell_change(self) -> None:
        """Tell the shell its view changed (SHChangeNotify SHCNE_ASSOCCHANGED), once."""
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

    def open_settings_page(self, page: str) -> None:
        """Open the Windows Settings page ``page`` - an id of guard.SETTINGS_PAGES; any other text is refused - for the
        owner's own click on a guided card (nothing is changed by opening it)."""
        ...

    def dnd_state(self) -> str:
        """Windows' Do Not Disturb, read only ("on", "off" or "unknown": pcctl's read-back)."""
        ...

    def startup_entries(self) -> tuple[StartupEntry, ...]:
        """Part 5: everything that starts with Windows for this user - the user's Run values, the Startup folder's shortcuts
        and, read only, the all-users Run values - each with its on/off flag's bytes (None: no flag, which reads as on)."""
        ...

    def set_startup_flag(self, origin: str, name: str, data: bytes | None) -> None:
        """Set the on/off flag of the user's own startup entry ``name`` of ``origin`` ("run" or "folder": never an all-users
        one) to exactly ``data``, or delete the flag value when ``data`` is None. Only a name ``startup_entries()`` lists
        right now; nothing else (the Run value, the shortcut) is touched."""
        ...

    def temp_scan(self, now: float) -> TempScan:
        """Part 5: the old files (modified more than 7 days before ``now``) of the user's own Temp folder - oldest first,
        capped (settings_temp). Nothing is changed."""
        ...

    def recycle_temp_file(self, path: str) -> None:
        """Move ONE file of the user's own Temp folder to the Recycle Bin (never a permanent delete). fileops.RecycleUnavailable
        (with a ``reason`` and a ``stop`` flag for a bin that can't be used) or OSError (in use ...) when it didn't go."""
        ...

    def restore_temp_file(self, path: str, size: int, since: float, until: float) -> str:
        """Put back the file binned from ``path`` between ``since`` and ``until`` (its ``size`` the same): "restored",
        "taken" (something is there now: never overwritten) or "gone" (the bin doesn't have it)."""
        ...

    def monitor_levels(self) -> tuple[int | None, ...]:
        """Part 5: each monitor's brightness in percent (None: it doesn't answer DDC/CI), in Windows' order."""
        ...

    def set_monitor_level(self, number: int, percent: int) -> None:
        """Set monitor ``number`` (from 1, as ``monitor_levels`` numbers them) to ``percent`` (0 to 100)."""
        ...


class Win32Settings:
    """The real settings seam (Windows); see the module docstring. Every public method raises RealBackendInTests while
    the test guard is on, and each re-checks its arguments. Jarvis's one hold on the PC (``hold_awake``) is its power
    request's handle and end time, kept here: nothing is written to Windows and nothing survives the process."""

    _awake_request: Any = None
    _awake_end: int = 0
    _cleaner: Any = None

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
        return _registry_read(VFX_KEY, VFX_VALUE)

    @_real
    def set_visual_fx_setting(self, value: int) -> None:
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 3:
            raise ValueError("refused by the last guard")
        _registry_write(VFX_KEY, VFX_VALUE, value)

    @_real
    def app_theme(self) -> int | None:
        return _registry_read(THEME_KEY, APPS_THEME_VALUE)

    @_real
    def set_app_theme(self, value: int) -> None:
        if isinstance(value, bool) or not isinstance(value, int) or value not in (0, 1):
            raise ValueError("refused by the last guard")
        _registry_write(THEME_KEY, APPS_THEME_VALUE, value)

    @_real
    def system_theme(self) -> int | None:
        return _registry_read(THEME_KEY, SYSTEM_THEME_VALUE)

    @_real
    def set_system_theme(self, value: int) -> None:
        if isinstance(value, bool) or not isinstance(value, int) or value not in (0, 1):
            raise ValueError("refused by the last guard")
        _registry_write(THEME_KEY, SYSTEM_THEME_VALUE, value)

    @_real
    def file_ext_hidden(self) -> int | None:
        return _registry_read(ADVANCED_KEY, FILE_EXT_VALUE)

    @_real
    def set_file_ext_hidden(self, value: int) -> None:
        if isinstance(value, bool) or not isinstance(value, int) or value not in (0, 1):
            raise ValueError("refused by the last guard")
        _registry_write(ADVANCED_KEY, FILE_EXT_VALUE, value)

    @_real
    def hidden_items(self) -> int | None:
        return _registry_read(ADVANCED_KEY, HIDDEN_VALUE)

    @_real
    def set_hidden_items(self, value: int) -> None:
        if isinstance(value, bool) or not isinstance(value, int) or value not in (1, 2):
            raise ValueError("refused by the last guard")
        _registry_write(ADVANCED_KEY, HIDDEN_VALUE, value)

    @_real
    def awake_until(self) -> int | None:
        if self._awake_request is not None and self._awake_end <= time.time():
            request, self._awake_request = self._awake_request, None
            _power_release(request)                             # its time has passed: let go (a hold never outlives it)
        return self._awake_end if self._awake_request is not None else None

    @_real
    def hold_awake(self, until: int) -> None:
        now = time.time()
        if isinstance(until, bool) or not isinstance(until, int) or not now < until <= now + MAX_AWAKE_S + 3600:
            raise ValueError("refused by the last guard")
        if self._awake_request is None:
            self._awake_request = _power_hold()
        self._awake_end = until

    @_real
    def release_awake(self) -> None:
        if self._awake_request is not None:
            request, self._awake_request = self._awake_request, None
            _power_release(request)

    @_real
    def broadcast_change(self, area: str = BROADCAST_AREA) -> None:
        if area not in BROADCAST_AREAS:
            raise ValueError("refused by the last guard")
        _broadcast(area)

    @_real
    def notify_shell_change(self) -> None:
        _notify_shell()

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

    @_real
    def open_settings_page(self, page: str) -> None:
        if guard.settings_page_problem(page):
            raise ValueError("refused by the last guard")
        from .backend import _shell_open

        _shell_open(guard.SETTINGS_PAGES[page])           # only an id of the fixed list: never an address a plan gave

    @_real
    def dnd_state(self) -> str:
        from . import pcctl

        return str(pcctl._dnd_read())                      # the read-back the HUD's Do Not Disturb chip already uses

    # ---- part 5 -------------------------------------------------------------------------------------------------

    @_real
    def startup_entries(self) -> tuple[StartupEntry, ...]:
        return settings_startup.read_entries()

    @_real
    def set_startup_flag(self, origin: str, name: str, data: bytes | None) -> None:
        if origin not in (settings_startup.ORIGIN_RUN, settings_startup.ORIGIN_FOLDER) or not isinstance(name, str) \
                or not name or (data is not None and (not isinstance(data, bytes)
                                                      or not 1 <= len(data) <= settings_startup.MAX_FLAG_BYTES)):
            raise ValueError("refused by the last guard")
        settings_startup.write_flag(origin, name, data)

    @_real
    def temp_scan(self, now: float) -> TempScan:
        if isinstance(now, bool) or not isinstance(now, (int, float)):
            raise ValueError("refused by the last guard")
        return self._temp_cleaner().scan(float(now))

    @_real
    def recycle_temp_file(self, path: str) -> None:
        if not isinstance(path, str) or not path:
            raise ValueError("refused by the last guard")
        self._temp_cleaner().recycle(path)

    @_real
    def restore_temp_file(self, path: str, size: int, since: float, until: float) -> str:
        if not isinstance(path, str) or not path or isinstance(size, bool) or not isinstance(size, int) or size < 0 \
                or any(isinstance(each, bool) or not isinstance(each, (int, float)) for each in (since, until)):
            raise ValueError("refused by the last guard")
        return self._temp_cleaner().restore(path, size, float(since), float(until))

    @_real
    def monitor_levels(self) -> tuple[int | None, ...]:
        return settings_display.read_levels()

    @_real
    def set_monitor_level(self, number: int, percent: int) -> None:
        if isinstance(number, bool) or not isinstance(number, int) or isinstance(percent, bool) \
                or not isinstance(percent, int) or not 1 <= number <= settings_display.MAX_MONITORS \
                or not 0 <= percent <= 100:
            raise ValueError("refused by the last guard")
        settings_display.set_level(number, percent)

    def _temp_cleaner(self) -> settings_temp.TempCleaner:
        """The cleaner of the user's own Temp folder, made at the first use: the real disk and Recycle Bin, over the folder
        %TEMP% resolves to - and only when that is exactly <profile>\\AppData\\Local\\Temp (ValueError otherwise)."""
        if self._cleaner is None:
            from .backend import Win32Backend
            from .recycle import Win32RecycleBin

            disk = Win32Backend()
            root, profile = settings_temp.resolve_user_temp(disk, os.environ.get("TEMP") or os.environ.get("TMP"),
                                                            disk.known_folder("profile"))
            self._cleaner = settings_temp.TempCleaner(disk, Win32RecycleBin(), root, profile)
        return self._cleaner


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


def _registry_places() -> frozenset[tuple[str, str]]:
    """The (key, value name) pairs the library's recipes list among their HKCU touches: the only registry values any
    helper reads or writes (anything else is refused by the last guard)."""
    places: set[tuple[str, str]] = set()
    for recipe in RECIPES.values():
        for touch in recipe.touches:
            if touch.kind == HKCU and touch.where.startswith("HKCU\\"):
                key, _, name = touch.where[len("HKCU\\"):].rpartition("\\")
                places.add((key, name))
    return frozenset(places)


def _registry_read(key_path: str, name: str) -> int | None:
    import winreg

    if (key_path, name) not in _registry_places():
        raise ValueError("refused by the last guard")
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            value, kind = winreg.QueryValueEx(key, name)
    except FileNotFoundError:
        return None
    if kind != winreg.REG_DWORD or isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _registry_write(key_path: str, name: str, value: int) -> None:
    import winreg

    if (key_path, name) not in _registry_places():
        raise ValueError("refused by the last guard")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, value)


def _kernel32() -> Any:
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.PowerCreateRequest.argtypes = [ctypes.c_void_p]
    kernel.PowerCreateRequest.restype = wintypes.HANDLE
    kernel.PowerSetRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
    kernel.PowerSetRequest.restype = wintypes.BOOL
    kernel.PowerClearRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
    kernel.PowerClearRequest.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


def _power_hold() -> Any:
    """PowerCreateRequest(REASON_CONTEXT: a simple reason string) then PowerSetRequest(PowerRequestSystemRequired): the
    request's handle. The PC then stays awake (its screen may still turn off) until ``_power_release``."""
    import ctypes
    from ctypes import wintypes

    class Detailed(ctypes.Structure):
        _fields_ = [("LocalizedReasonModule", wintypes.HMODULE), ("LocalizedReasonId", wintypes.ULONG),
                    ("ReasonStringCount", wintypes.ULONG), ("ReasonStrings", ctypes.c_void_p)]

    class Reason(ctypes.Union):
        _fields_ = [("Detailed", Detailed), ("SimpleReasonString", ctypes.c_wchar_p)]

    class ReasonContext(ctypes.Structure):
        _fields_ = [("Version", wintypes.ULONG), ("Flags", wintypes.DWORD), ("Reason", Reason)]

    kernel = _kernel32()
    context = ReasonContext()
    context.Version = 0                                       # POWER_REQUEST_CONTEXT_VERSION
    context.Flags = 0x1                                       # POWER_REQUEST_CONTEXT_SIMPLE_STRING
    context.Reason.SimpleReasonString = POWER_REASON
    handle = kernel.PowerCreateRequest(ctypes.byref(context))
    if not handle or handle == ctypes.c_void_p(-1).value:
        raise _fail()
    if not kernel.PowerSetRequest(handle, POWER_REQUEST_SYSTEM_REQUIRED):
        error = _fail()
        kernel.CloseHandle(handle)
        raise error
    return handle


def _power_release(handle: Any) -> None:
    """PowerClearRequest(PowerRequestSystemRequired) then CloseHandle: let go of the hold."""
    kernel = _kernel32()
    kernel.PowerClearRequest(handle, POWER_REQUEST_SYSTEM_REQUIRED)
    kernel.CloseHandle(handle)


def _notify_shell() -> None:
    """SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, NULL, NULL): the shell redraws what it shows."""
    import ctypes

    function = ctypes.WinDLL("shell32", use_last_error=True).SHChangeNotify
    function.argtypes = [ctypes.c_long, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    function.restype = None
    function(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, None, None)


def _broadcast(area: str = BROADCAST_AREA) -> None:
    """SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, <area>, SMTO_ABORTIFHUNG, 1000 ms): the area is one of
    ``BROADCAST_AREAS`` ("VisualEffects", "ImmersiveColorSet", "ShellState")."""
    import ctypes
    from ctypes import wintypes

    function = ctypes.WinDLL("user32", use_last_error=True).SendMessageTimeoutW
    function.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_wchar_p, wintypes.UINT, wintypes.UINT,
                         ctypes.POINTER(ctypes.c_size_t)]
    function.restype = ctypes.c_ssize_t
    result = ctypes.c_size_t(0)
    if area not in BROADCAST_AREAS:
        raise ValueError("refused by the last guard")
    if not function(HWND_BROADCAST, WM_SETTINGCHANGE, 0, area, SMTO_ABORTIFHUNG, BROADCAST_TIMEOUT_MS,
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


def _done_sentence(run: SettingsRun) -> str:
    """The sentence for a run that was done in full: its recipe's words for the value it asked for, and the recipe's
    extra line ("Open folder windows may need F5.")."""
    if run.recipe_id not in RECIPES:
        return "Done."
    words = recipe_words(run.recipe_id, run.value).done or "Done."
    note = recipe_note(run.recipe_id, run.value)
    return f"{words} {note}" if note else words


def run_words(run: SettingsRun) -> str:
    """Jarvis's own sentence for what came of a run ("Animations are back on. 3 of 3 changed and checked." / "1 didn't
    stick: Animation effects. 2 of 3 changed and checked."); an Undo says what was put back and what changed since."""
    counts = run.counts()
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
        parts.append(_done_sentence(run))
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


def _theme_text(value: int | None) -> str:
    return "dark" if value == 0 else "light"                  # a missing value (or any other) reads as light


def _read_row(backend: SettingsBackend, key: str, path: str = "", now: float = 0.0) -> str:
    """A row's value as text, read now ("on", "off", "0" to "3" or "none", a .rdp file's ``rdp_state``, "dark" or
    "light", "show" or "hide", "1" or "2", "normal" or "until:<epoch>"; ``now``: when a hold has run out it reads as
    "normal")."""
    if key == KEY_APPS_THEME:
        return _theme_text(backend.app_theme())
    if key == KEY_SYSTEM_THEME:
        return _theme_text(backend.system_theme())
    if key == KEY_FILE_EXT:
        return "show" if backend.file_ext_hidden() == 0 else "hide"      # missing reads as hidden
    if key == KEY_HIDDEN:
        return "1" if backend.hidden_items() == 1 else "2"                # missing reads as not shown
    if key == KEY_AWAKE:
        until = backend.awake_until()
        if isinstance(until, bool) or not isinstance(until, int) or (now and until <= now):
            return AWAKE_NORMAL
        return f"{AWAKE_UNTIL}{until}"
    if key == KEY_CLIENT:
        return _bool_text(backend.client_area_animation())
    if key == KEY_MINMAX:
        return _bool_text(backend.minmax_animation())
    if key == KEY_VISUAL_FX:
        value = backend.visual_fx_setting()
        return str(value) if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 3 else "none"
    if key == KEY_RDP:
        return rdp_state(backend.read_file(path))
    if key == KEY_BRIGHTNESS:
        return _monitor_text(backend, path)
    if key == KEY_STARTUP:
        entry = _entry_at(backend.startup_entries(), path)
        if entry is None:
            raise LookupError("not listed")
        return entry.state or "unknown"
    raise ValueError("refused by the last guard")


class MonitorSilent(LookupError):
    """A monitor that doesn't answer brightness commands (now, or since the card was made)."""


def _monitor_text(backend: SettingsBackend, number: str) -> str:
    """Monitor ``number``'s brightness as percent text ("70"); MonitorSilent when it doesn't answer (or isn't there)."""
    levels = backend.monitor_levels()
    at = int(number) if isinstance(number, str) and number.isdigit() else 0
    level = levels[at - 1] if 1 <= at <= len(levels) else None
    if isinstance(level, bool) or not isinstance(level, int):
        raise MonitorSilent("no answer")
    return str(max(0, min(100, level)))


def _entry_at(entries: Collection[StartupEntry], ref: str) -> StartupEntry | None:
    """The startup entry a row's reference ("run|<name>") names among ``entries`` (None: it isn't listed now)."""
    origin, _, name = ref.partition("|")
    return next((entry for entry in entries if entry.origin == origin and entry.name == name), None)


def _same(key: str, now: str, wanted: str) -> bool:
    """A read-back agrees with what was set: equal, or - brightness only - within BRIGHTNESS_TOLERANCE percent (a monitor
    rounds to its own steps)."""
    if key == KEY_BRIGHTNESS and now.isdigit() and wanted.isdigit():
        return abs(int(now) - int(wanted)) <= BRIGHTNESS_TOLERANCE
    return now == wanted


def _settled(key: str, text: str, now: float) -> str:
    """What reading a row will say once ``text`` is set: a hold whose end has passed is "normal"."""
    if key == KEY_AWAKE and awake_end(text) and now and awake_end(text) <= now:
        return AWAKE_NORMAL
    return text


def _write_row(backend: SettingsBackend, key: str, text: str, now: float = 0.0, ref: str = "") -> None:
    """Set one simple row (not a file). ``ref``: a monitor's number for a brightness row."""
    if key == KEY_BRIGHTNESS:
        if not (isinstance(text, str) and text.isdigit() and 0 <= int(text) <= 100 and ref.isdigit()):
            raise ValueError("refused by the last guard")
        backend.set_monitor_level(int(ref), int(text))
    elif key in (KEY_APPS_THEME, KEY_SYSTEM_THEME):
        if text not in ("dark", "light"):
            raise ValueError("refused by the last guard")
        (backend.set_app_theme if key == KEY_APPS_THEME else backend.set_system_theme)(0 if text == "dark" else 1)
    elif key == KEY_FILE_EXT:
        if text not in ("show", "hide"):
            raise ValueError("refused by the last guard")
        backend.set_file_ext_hidden(0 if text == "show" else 1)
    elif key == KEY_HIDDEN:
        if text not in ("1", "2"):
            raise ValueError("refused by the last guard")
        backend.set_hidden_items(int(text))
    elif key == KEY_AWAKE:
        if text == AWAKE_NORMAL or (awake_end(text) and now and awake_end(text) <= now):
            backend.release_awake()
        elif awake_end(text):
            backend.hold_awake(awake_end(text))
        else:
            raise ValueError("refused by the last guard")
    elif key in (KEY_CLIENT, KEY_MINMAX):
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
            more: dict[str, Any] = {}
            try:
                now = float(self._clock())
                if recipe_id == ANIMATIONS:
                    rows = _animation_rows(backend)
                elif recipe_id in (STARTUP_APPS, CLEAR_TEMP, BRIGHTNESS):
                    rows, more = _part5_rows(backend, recipe_id, value, now, self.undo_days)
                else:
                    rows = _simple_rows(backend, recipe_id, value, now)
            except Exception as exc:  # noqa: BLE001 - nothing was changed; the card can't be made
                logger.warning("settings: recipe=%s the current values can't be read (%s %s)", recipe_id,
                               type(exc).__name__, _winerror(exc))
                raise SettingsUnavailable("the settings can't be read") from None
            card = SettingsCard(f"set-{uuid.uuid4().hex[:12]}", recipe_id, value, tuple(rows),
                                _animation_steps() if recipe_id == ANIMATIONS else (), float(self._clock()), **more)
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
                    system_changed = system_changed or (end.outcome == DONE and row.key not in _NO_BROADCAST)
                    if progress is not None:
                        try:
                            progress(end)
                        except Exception as exc:  # noqa: BLE001 - a card that can't follow changes nothing here
                            logger.info("settings: the progress call failed (%s)", type(exc).__name__)
            if system_changed:
                self._announce(backend, card.recipe_id)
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

    def _announce(self, backend: SettingsBackend, recipe_id: str) -> None:
        """Tell the running programs (once, after the rows): the shell first for the Explorer recipes, then the
        "setting changed" message with the area the recipe belongs to."""
        if recipe_id in (FILE_EXTENSIONS, HIDDEN_FILES):
            self._broadcast(backend.notify_shell_change)
            self._broadcast(backend.broadcast_change, "ShellState")
        elif recipe_id == DARK_MODE:
            self._broadcast(backend.broadcast_change, "ImmersiveColorSet")
        else:
            self._broadcast(backend.broadcast_change)

    def _broadcast(self, call: Callable[..., None], *args: str) -> None:
        try:
            call(*args)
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
            return Record(row.seq, card.recipe_id, row.key, state, row.before, row.after, **{"path": row.path, **more})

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
        if row.key == KEY_STARTUP:
            return self._change_startup(backend, journal, card, row, failed)
        if row.key == KEY_TEMP:
            return self._change_temp(backend, journal, card, row, line, failed)
        if not self._save(journal, line(DOING)):             # write-ahead: the before-value is on disk first
            logger.warning("settings: recipe=%s row=%s not done: the journal could not be saved", card.recipe_id,
                           row.key)
            return RowEnd(row.seq, row.key, FAILED, NOT_SAVED, row.label)
        try:
            moment = float(self._clock())
            _write_row(backend, row.key, row.after, moment, row.path)
            now = _read_row(backend, row.key, row.path, moment)
        except MonitorSilent:
            return failed(NO_ANSWER)
        except Exception as exc:  # noqa: BLE001 - a refusal, Windows' error: the row failed, the others go on
            return failed(OS_ERROR, exc)
        if not _same(row.key, now, _settled(row.key, row.after, moment)):
            return failed(DIDNT_STICK)
        self._save(journal, line(J_DONE))
        return RowEnd(row.seq, row.key, DONE, "", row.label)

    def _change_startup(self, backend: SettingsBackend, journal: SettingsJournal, card: SettingsCard, row: SettingRow,
                        failed: Callable[..., RowEnd]) -> RowEnd:
        """Flip ONE startup entry's flag: read it now (it must be the state the card showed), save the old bytes and the new
        ones to the journal first, write exactly the new flag, read it back. The Run value and the shortcut are never
        touched. The journal's "before" is the old flag's bytes in hex ("none": it had none, so Undo deletes the one made)."""
        origin, _, name = row.path.partition("|")
        if origin not in (settings_startup.ORIGIN_RUN, settings_startup.ORIGIN_FOLDER) or row.after not in ("on", "off"):
            return failed(REFUSED)
        try:
            entry = _entry_at(backend.startup_entries(), row.path)
        except Exception as exc:  # noqa: BLE001
            return failed(OS_ERROR, exc)
        if entry is None:
            return failed(GONE)
        if entry.state != row.before or (entry.flag is not None and len(entry.flag) > settings_startup.MAX_FLAG_BYTES):
            return failed(CHANGED)                            # not as the card showed: left alone
        new = settings_startup.on_flag() if row.after == "on" else settings_startup.off_flag(float(self._clock()))
        old_text = "none" if entry.flag is None else entry.flag.hex()

        def line(state: str, **more: Any) -> Record:
            return Record(row.seq, card.recipe_id, row.key, state, old_text, new.hex(), path=row.path, **more)

        if not self._save(journal, line(DOING)):              # write-ahead: the old bytes are on disk first
            logger.warning("settings: recipe=%s row=%s not done: the journal could not be saved", card.recipe_id,
                           row.key)
            return RowEnd(row.seq, row.key, FAILED, NOT_SAVED, row.label)
        try:
            backend.set_startup_flag(origin, name, new)
            again = _entry_at(backend.startup_entries(), row.path)
        except Exception as exc:  # noqa: BLE001
            return failed(OS_ERROR, exc)
        if again is None or again.flag != new:
            return failed(DIDNT_STICK)
        self._save(journal, line(J_DONE))
        return RowEnd(row.seq, row.key, DONE, "", row.label)

    def _change_temp(self, backend: SettingsBackend, journal: SettingsJournal, card: SettingsCard, row: SettingRow,
                     line: Callable[..., Record], failed: Callable[..., RowEnd]) -> RowEnd:
        """Move the card's old temp files to the Recycle Bin, one by one (never more than the card showed): the list of
        them is saved first, then each file goes through the bin's own logic; a file in use or one the bin refuses stays and
        is counted; a bin that can't be used (or the time cap) stops the rest. Read back = the bin took the file."""
        shown = temp_state(row.before)
        if shown is None:
            return failed(REFUSED)
        try:
            scan = backend.temp_scan(float(self._clock()))
        except Exception as exc:  # noqa: BLE001
            return failed(OS_ERROR, exc)
        chosen: list[TempFile] = []
        total = 0
        for file in scan.files:
            if len(chosen) >= shown[0] or total + file.size > shown[1]:
                continue
            chosen.append(file)
            total += file.size
        if not chosen:
            return failed(CHANGED)                            # nothing old is left of what the card showed
        try:
            journal.keep_list(row.seq, [(file.path, file.size) for file in chosen])     # write-ahead: the list first
            journal.append(line(DOING))
        except JournalError:
            logger.warning("settings: recipe=%s row=%s not done: the journal could not be saved", card.recipe_id,
                           row.key)
            return RowEnd(row.seq, row.key, FAILED, NOT_SAVED, row.label)
        moved: list[TempFile] = []
        stayed, stopped, out_of_time = 0, "", False
        began = time.monotonic()
        for file in chosen:
            if time.monotonic() - began > TEMP_RUN_SECONDS:
                out_of_time = True
                break
            try:
                backend.recycle_temp_file(file.path)
            except Exception as exc:  # noqa: BLE001 - in use, refused, changed: it stays; a bin that can't be used stops all
                if _bin_down(exc):
                    stopped = str(getattr(exc, "reason", "") or BIN_REFUSED)
                    break
                stayed += 1
            else:
                moved.append(file)
        left = len(chosen) - len(moved) - stayed
        size = sum(file.size for file in moved)
        logger.info("settings: recipe=%s moved=%d stayed=%d left=%d bytes=%d", card.recipe_id, len(moved), stayed, left,
                    size)
        if moved:
            try:
                journal.keep_list(row.seq, [(file.path, file.size) for file in moved])   # Undo asks for what went only
            except JournalError:
                logger.info("settings: recipe=%s the moved list was not narrowed", card.recipe_id)
        if not moved:
            return failed(IN_USE if stayed else BIN_REFUSED)
        self._save(journal, Record(row.seq, card.recipe_id, row.key, J_DONE, row.before, f"{len(moved)}:{stayed}:{size}",
                                   path=row.path))
        notes = []
        if stayed:
            notes.append(f"{stayed} {'was' if stayed == 1 else 'were'} in use and stayed")
        if stopped:
            notes.append("The Recycle Bin stopped taking files")
        if out_of_time:
            notes.append("It stopped at the time limit")
        if left > 0 and (stopped or out_of_time):
            notes.append(f"{left} {'was' if left == 1 else 'were'} not tried")
        if shown[2]:                                          # the card said it was the first batch only
            notes.append("That was the first batch; ask again for more")
        return RowEnd(row.seq, row.key, DONE, "", row.label, note=". ".join(notes) + ("." if notes else ""))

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
                end = self._put_back(backend, journal, item.key, done, label, force, item)
                ends.append(end)
                system_changed = system_changed or (end.outcome == UNDONE and item.key not in _NO_BROADCAST)
            if backend is not None and system_changed:
                self._announce(backend, recipe_id)
            if any(end.key == KEY_CLIENT and end.outcome == UNDONE for end in ends):
                self._expect(False)
            run = SettingsRun(run_id, recipe_id, value, tuple(ends), RUN_UNDO, float(self._clock()))
            counts = run.counts()
            logger.info("settings: recipe=%s undo rows=%d undone=%d changed=%d failed=%d", recipe_id or "-",
                        len(ends), counts[UNDONE], counts[CHANGED], counts[FAILED])
            return run

    def _put_back(self, backend: SettingsBackend, journal: SettingsJournal, key: str, done: Record, label: str,
                  force: bool, item: Any = None) -> RowEnd:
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
        if key == KEY_STARTUP:
            return self._put_back_startup(backend, journal, done, label, line, refused, force)
        if key == KEY_TEMP:
            return self._put_back_temp(backend, journal, done, label, line, item)
        moment = float(self._clock())
        wanted = _settled(key, done.before, moment)              # (a hold that has run out is back as "normal")
        try:
            current = _read_row(backend, key, done.path, moment)
        except MonitorSilent:
            return refused(NO_ANSWER)
        except Exception as exc:  # noqa: BLE001
            return refused(OS_ERROR, exc)
        if _same(key, current, wanted):                          # back as it was already
            self._save(journal, line(J_UNDONE, reason_code=ALREADY_BACK))
            return RowEnd(seq, key, UNDONE, ALREADY_BACK, label)
        if not _same(key, current, done.after) and not force:
            words = f"Now {value_words(key, current)}, put back to {value_words(key, done.before)}?"
            return RowEnd(seq, key, CHANGED, CHANGED, label, words)
        if not self._save(journal, line(DOING)):                 # write-ahead, as for the change
            return RowEnd(seq, key, FAILED, NOT_SAVED, label)
        try:
            _write_row(backend, key, done.before, moment, done.path)
            now = _read_row(backend, key, done.path, moment)
        except MonitorSilent:
            return refused(NO_ANSWER)
        except Exception as exc:  # noqa: BLE001
            return refused(OS_ERROR, exc)
        if not _same(key, now, wanted):
            return refused(DIDNT_STICK)
        self._save(journal, line(J_UNDONE))
        return RowEnd(seq, key, UNDONE, "", label)

    def _put_back_startup(self, backend: SettingsBackend, journal: SettingsJournal, done: Record, label: str,
                          line: Callable[..., Record], refused: Callable[..., RowEnd], force: bool) -> RowEnd:
        """Put one startup flag back exactly: the old bytes (its journal "before", hex) are written again, or the flag is
        deleted when it did not exist before. A flag that is no longer what Jarvis left (the owner or Windows switched it
        since) comes back CHANGED unless ``force``."""
        seq = done.seq
        origin, _, name = done.path.partition("|")
        try:
            old = None if done.before == "none" else bytes.fromhex(done.before)
            new = bytes.fromhex(done.after)
        except ValueError:
            return refused(NO_BACKUP)
        if origin not in (settings_startup.ORIGIN_RUN, settings_startup.ORIGIN_FOLDER) or not name:
            return refused(REFUSED)
        try:
            entry = _entry_at(backend.startup_entries(), done.path)
        except Exception as exc:  # noqa: BLE001
            return refused(OS_ERROR, exc)
        if entry is None:
            return refused(GONE)                                 # the app's entry is gone: nothing to put back
        if entry.flag == old:                                    # it is as it was before already
            self._save(journal, line(J_UNDONE, reason_code=ALREADY_BACK))
            return RowEnd(seq, KEY_STARTUP, UNDONE, ALREADY_BACK, label)
        if entry.flag != new and not force:
            words = f"Now {value_words(KEY_STARTUP, entry.state)}, put back to {value_words(KEY_STARTUP, flag_text(old))}?"
            return RowEnd(seq, KEY_STARTUP, CHANGED, CHANGED, label, words)
        if not self._save(journal, line(DOING)):
            return RowEnd(seq, KEY_STARTUP, FAILED, NOT_SAVED, label)
        try:
            backend.set_startup_flag(origin, name, old)
            again = _entry_at(backend.startup_entries(), done.path)
        except Exception as exc:  # noqa: BLE001
            return refused(OS_ERROR, exc)
        if again is None or again.flag != old:
            return refused(DIDNT_STICK)
        self._save(journal, line(J_UNDONE))
        return RowEnd(seq, KEY_STARTUP, UNDONE, "", label)

    def _put_back_temp(self, backend: SettingsBackend, journal: SettingsJournal, done: Record, label: str,
                       line: Callable[..., Record], item: Any) -> RowEnd:
        """Put the files a clear-temp row moved back from the Recycle Bin (the bin's own Restore, one by one, never over
        something that is at the old place now). Done when every file is back, was already, or isn't in the bin any more; a
        file the bin could not put back (or the time cap) leaves the row open for another Undo."""
        seq = done.seq
        files = journal.read_list(seq)
        if files is None:
            return RowEnd(seq, KEY_TEMP, FAILED, NO_BACKUP, label, note="The list of what was moved is missing.")
        doing = getattr(item, "doing", None)
        since = float((doing.at if doing is not None and doing.at else done.at) - 5.0)
        until = float(done.at + 60.0)
        if not self._save(journal, line(DOING)):
            return RowEnd(seq, KEY_TEMP, FAILED, NOT_SAVED, label)
        restored = taken = gone = 0
        stuck = False
        began = time.monotonic()
        for path, size in files:
            if time.monotonic() - began > TEMP_RUN_SECONDS:
                stuck = True
                break
            try:
                result = backend.restore_temp_file(path, size, since, until)
            except Exception as exc:  # noqa: BLE001 - this one could not be put back; the bin down stops the rest
                stuck = True
                if _bin_down(exc):
                    break
                continue
            if result == settings_temp.RESTORED:
                restored += 1
            elif result == settings_temp.TAKEN:
                taken += 1
            else:
                gone += 1
        logger.info("settings: recipe=%s undo restored=%d taken=%d gone=%d of=%d", done.recipe or "-", restored, taken,
                    gone, len(files))
        parts = [f"Put back {restored} of {len(files)} from the Recycle Bin"]
        if taken:
            parts.append(f"{taken} already had a file there")
        if gone:
            parts.append(f"{gone} {'was' if gone == 1 else 'were'} no longer in the Recycle Bin")
        note = ". ".join(parts) + "."
        if restored + taken + gone == len(files) and not stuck:
            if restored:
                self._save(journal, line(J_UNDONE))
                return RowEnd(seq, KEY_TEMP, UNDONE, "", label, note=note)
            self._save(journal, line(J_UNDONE, reason_code=ALREADY_BACK))
            return RowEnd(seq, KEY_TEMP, UNDONE, ALREADY_BACK, label, note=note)
        self._save(journal, line(UNDO_REFUSED, reason_code=OS_ERROR))
        return RowEnd(seq, KEY_TEMP, FAILED, OS_ERROR, label, note=note + " The rest stays in the Recycle Bin.")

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

    # ---- Jarvis's own hold on the PC (keep awake) -----------------------------------------------------------------

    # ---- guided pages (part 6): nothing is changed, a page is opened for the owner's own click -------------------------

    def open_page(self, page: str) -> None:
        """Open the Settings page ``page`` for the owner's click on a guided card. ValueError for anything that is not an
        id of guard.SETTINGS_PAGES (checked here and again by the real seam); SettingsUnavailable when the settings can't
        be reached or Windows would not open it. Logged as the page id only."""
        problem = guard.settings_page_problem(page)
        if problem:
            logger.warning("settings: a page was refused (%s)", problem.partition(":")[0])
            raise ValueError("refused by the last guard")
        with self._lock:
            backend = self.backend()
            if backend is None:
                raise SettingsUnavailable("the settings can't be reached")
            try:
                backend.open_settings_page(page)
            except Exception as exc:  # noqa: BLE001 - Windows did not open it
                logger.warning("settings: page=%s was not opened (%s %s)", page, type(exc).__name__, _winerror(exc))
                raise SettingsUnavailable("the page can't be opened") from None
        logger.info("settings: page=%s opened (the owner's click)", page)

    def read_dnd(self) -> str:
        """Windows' Do Not Disturb read back (read only): "on", "off" or "unknown" (when the settings can't be reached or
        Windows does not say)."""
        with self._lock:
            backend = self.backend()
            if backend is None:
                return "unknown"
            try:
                state = str(backend.dnd_state())
            except Exception as exc:  # noqa: BLE001 - can't be read
                logger.info("settings: Do Not Disturb could not be read (%s)", type(exc).__name__)
                return "unknown"
        return state if state in ("on", "off") else "unknown"

    def end_awake(self, end: int = 0) -> tuple[str, int]:
        """Let go of Jarvis's hold on the PC when its time (``end``, seconds since the epoch; 0: whatever it is) has come,
        for settings_ui's timer: ("let_go", 0) when it was let go now, ("still", <its end>) when the hold now lasts
        longer than ``end`` (a newer one: nothing is done), ("none", 0) when nothing is held. Nothing is journalled: the
        change's own row stays as it was and its Undo then finds nothing to put back."""
        with self._lock:
            backend = self.backend()
            if backend is None:
                return "none", 0
            try:
                until = backend.awake_until()
                if until is None:
                    return "none", 0
                if end and until > end:
                    return "still", int(until)
                backend.release_awake()
                logger.info("settings: recipe=%s the hold was let go", KEEP_AWAKE)
                return "let_go", 0
            except Exception as exc:  # noqa: BLE001 - the hold is Jarvis's: the process end lets go of it anyway
                logger.warning("settings: recipe=%s the hold could not be let go (%s %s)", KEEP_AWAKE, type(exc).__name__,
                               _winerror(exc))
                return "none", 0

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


def flag_text(flag: bytes | None) -> str:
    """A startup flag's state as row text: "on", "off" or "unknown" (a form Jarvis doesn't know)."""
    return settings_startup.flag_state(flag) or "unknown"


def _bin_down(exc: BaseException) -> bool:
    """The Recycle Bin can't be used at all (it is off, full, can't be reached, or Windows would delete for good), so the
    rest of a batch is not tried. Any other refusal (a file in use, one that changed) only leaves that one file."""
    from . import fileops as fo

    return isinstance(exc, fo.RecycleUnavailable) and (exc.stop or exc.reason in (
        fo.R_NO_BIN, fo.R_BIN_OFF, fo.R_BIN_UNKNOWN, fo.R_NO_BIN_HERE, fo.R_BIN_FULL))


def _part5_rows(backend: SettingsBackend, recipe_id: str, value: str, now: float,
                undo_days: int) -> tuple[list[SettingRow], dict[str, Any]]:
    """The rows of part 5's recipes from what the PC says now, and the card's own extras (``untick``, ``extra``, ``info``,
    ``page``)."""
    if recipe_id == STARTUP_APPS:
        return _startup_rows(backend, value)
    if recipe_id == CLEAR_TEMP:
        return _temp_rows(backend, now, undo_days)
    return _brightness_rows(backend, value)


def _startup_rank(entry: StartupEntry) -> int:
    if entry.origin == settings_startup.ORIGIN_MACHINE or not entry.state:
        return 2                                                 # not offered: last
    return 0 if entry.state == "on" else 1


def _startup_row(seq: int, entry: StartupEntry, turning_off: bool) -> SettingRow:
    name = settings_startup.display_name(entry)
    state = entry.state
    ref = f"{entry.origin}|{entry.name}"
    if entry.origin == settings_startup.ORIGIN_MACHINE:          # all-users: shown, never written (needs admin)
        now = state or "on"
        return SettingRow(seq, KEY_STARTUP, name, now, now, value_words(KEY_STARTUP, now), value_words(KEY_STARTUP, now),
                          "", ref, STARTUP_LOCKED_WORDS)
    if not state or (entry.flag is not None and len(entry.flag) > settings_startup.MAX_FLAG_BYTES):
        return SettingRow(seq, KEY_STARTUP, name, "on", "on", "", "", "", ref, STARTUP_UNKNOWN_WORDS)
    after = "off" if turning_off or state == "on" else "on"
    before_words = value_words(KEY_STARTUP, state)
    return SettingRow(seq, KEY_STARTUP, name, state, after, before_words, value_words(KEY_STARTUP, after),
                      f"Undo sets it back to {before_words}" if state != after else "", ref)


def _startup_rows(backend: SettingsBackend, value: str) -> tuple[list[SettingRow], dict[str, Any]]:
    """The startup list: every entry (the list route; unticked, each flipped) or the ones that match the app the owner
    named (``value`` "off:<name>": ticked to turn off). A name that matches nothing makes no rows and an ``info``
    sentence. At most STARTUP_ROWS rows show: the ones Jarvis may switch first, the all-users ones last."""
    entries = list(backend.startup_entries())
    asked = value[len(STARTUP_OFF):] if value.startswith(STARTUP_OFF) else ""
    if asked:
        key = settings_startup.name_key(asked)
        picked = [entry for entry in entries
                  if key and key in (settings_startup.name_key(entry.name),
                                     settings_startup.name_key(settings_startup.display_name(entry)))]
        if not picked:                                           # no exact match: the name as whole words inside one
            picked = [entry for entry in entries if key and f" {key} " in
                      f" {settings_startup.name_key(settings_startup.display_name(entry))} "]
        if not picked:
            return [], {"info": f"I can't find {asked} in what starts with Windows."}
    else:
        picked = entries
        if not picked:
            return [], {"info": "Nothing is set to start with Windows for you."}
    ordered = sorted(picked, key=lambda entry: (_startup_rank(entry), settings_startup.display_name(entry).casefold()))
    rows = [_startup_row(number, entry, bool(asked)) for number, entry in enumerate(ordered[:STARTUP_ROWS], 1)]
    extra = (f"Showing {STARTUP_ROWS} of {len(ordered)}. Name one and I'll turn it off." if len(ordered) > STARTUP_ROWS
             else "")
    return rows, {"untick": not asked or len(picked) > 1, "extra": extra}


def _temp_rows(backend: SettingsBackend, now: float, undo_days: int) -> tuple[list[SettingRow], dict[str, Any]]:
    """The one row of clear temp files: how many old files, how many bytes - and, once they are moved, "In the Recycle Bin"."""
    scan = backend.temp_scan(now)
    text = f"{scan.count}:{scan.size}:{1 if scan.capped else 0}"
    after = TEMP_BIN if scan.count else text
    row = SettingRow(1, KEY_TEMP, _LABELS[KEY_TEMP], text, after, temp_words(text), temp_words(after),
                     f"Undo puts them back from the Recycle Bin (for {undo_days} days)" if scan.count else "")
    extra = f"That's the first {scan.count} files. Ask again for more." if scan.capped else ""
    return [row], {"extra": extra}


def _brightness_rows(backend: SettingsBackend, value: str) -> tuple[list[SettingRow], dict[str, Any]]:
    """One row per monitor: a monitor that answers goes from its level to its target (up or down by BRIGHTNESS_STEP, or the
    percent asked; clamped to 0-100); one that doesn't is a row with its words. No monitor answering: the card's page is the
    Display settings."""
    levels = list(backend.monitor_levels())[:settings_display.MAX_MONITORS]
    rows: list[SettingRow] = []
    for number, level in enumerate(levels or [None], 1):
        label = f"Monitor {number}"
        if level is None or isinstance(level, bool) or not isinstance(level, int):
            rows.append(SettingRow(number, KEY_BRIGHTNESS, label, "none", "none", "No answer", "No answer", "", str(number),
                                   BRIGHTNESS_SILENT_WORDS))
            continue
        level = max(0, min(100, level))
        target = (min(100, level + BRIGHTNESS_STEP) if value == "up" else
                  max(0, level - BRIGHTNESS_STEP) if value == "down" else int(value))
        rows.append(SettingRow(number, KEY_BRIGHTNESS, label, str(level), str(target), f"{level}%", f"{target}%",
                               f"Undo sets it back to {level}%" if level != target else "", str(number)))
    answered = any(level is not None for level in levels)
    return rows, {"page": "" if answered else BRIGHTNESS_PAGE}


def _simple_rows(backend: SettingsBackend, recipe_id: str, value: str, now: float) -> list[SettingRow]:
    """The rows of recipes 2, 3 and 10 from what is set now."""
    if recipe_id == DARK_MODE:
        return [_row_to(seq, key, _read_row(backend, key), value)
                for seq, key in ((1, KEY_APPS_THEME), (2, KEY_SYSTEM_THEME))]
    if recipe_id == FILE_EXTENSIONS:
        return [_row_to(1, KEY_FILE_EXT, _read_row(backend, KEY_FILE_EXT), value)]
    if recipe_id == HIDDEN_FILES:
        return [_row_to(1, KEY_HIDDEN, _read_row(backend, KEY_HIDDEN), "1" if value == "show" else "2")]
    if recipe_id == KEEP_AWAKE:
        return [_awake_row(_read_row(backend, KEY_AWAKE, "", now), value, now)]
    raise ValueError("refused by the last guard")


def _row_to(seq: int, key: str, current: str, target: str) -> SettingRow:
    before_words = value_words(key, current)
    return SettingRow(seq, key, _LABELS[key], current, target, before_words, value_words(key, target),
                      f"Undo sets it back to {before_words}" if current != target else "")


def _awake_row(current: str, value: str, now: float) -> SettingRow:
    """The Sleep row: "Normal" to "Stays awake until 3:40 PM" (the end ``value`` hours from ``now``), or back to "Normal"
    for "off". Already so: nothing held for "off", or a hold that ends at or after the asked end."""
    before_words = value_words(KEY_AWAKE, current)
    if value == "off":
        target, after_words = AWAKE_NORMAL, "Normal"
    else:
        end = int(now) + int(value) * 3600
        if awake_end(current) >= end:
            target, after_words = current, before_words.replace("Awake until", "Stays awake until")
        else:
            target, after_words = f"{AWAKE_UNTIL}{end}", f"Stays awake until {clock_words(end, now)}"
    return SettingRow(1, KEY_AWAKE, _LABELS[KEY_AWAKE], current, target, before_words, after_words,
                      f"Undo sets it back to {before_words}" if current != target else "")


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
