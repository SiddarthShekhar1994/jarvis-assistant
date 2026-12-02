"""Part 5's "startup apps": reading the per-user startup list and switching an entry's on/off flag (plan "Jarvis changes
Windows settings", part 5; hard rules 3, 6, 12 and 14; no Qt).

Windows keeps what starts with it in places Jarvis only READS, and the on/off switch (the one Task Manager and Settings
use) in a per-user flag value beside each. Jarvis flips ONLY that flag:

* the user's Run values (``HKCU\\...\\CurrentVersion\\Run``): origin ``run``; its flag is the value of the same name under
  ``HKCU\\...\\Explorer\\StartupApproved\\Run``;
* the shortcuts in the user's Startup folder: origin ``folder``; its flag is the value named for the file under
  ``HKCU\\...\\Explorer\\StartupApproved\\StartupFolder``;
* the all-users Run values (``HKLM``, read only): origin ``machine``. They are listed so the card is honest about what
  starts, but they are never written - they need admin rights ("Needs admin: not offered") - and nothing under HKLM is ever
  opened for writing here (a test reads this source for it).

A flag is a REG_BINARY of 12 bytes: the first byte 0x02 or 0x06 means on, 0x03 or 0x07 off, and a missing flag means on;
the rest of "off" is the time it was switched (a FILETIME). Off is written as 0x03 + 3 zero bytes + the current FILETIME, on
as 0x02 + 11 zero bytes (``off_flag``, ``on_flag``); Undo writes the exact old bytes back, or deletes the value when it was
not there before. The Run value and the shortcut themselves are never touched.

``read_entries`` and ``write_flag`` are the real OS side (Win32Settings calls them; the tests use the fake seam and never
reach them while the test guard is on). Logs carry counts only - never an app's name (a name is the owner's and shows on
the card only).

Public API
==========
``ORIGIN_RUN``, ``ORIGIN_FOLDER``, ``ORIGIN_MACHINE``, ``MAX_ENTRIES``, ``MAX_FLAG_BYTES``; ``StartupEntry(origin, name,
flag)`` (``state``); ``flag_state(flag)``, ``on_flag()``, ``off_flag(now)``, ``display_name(entry)``,
``name_key(text)``; ``read_entries()``, ``write_flag(origin, name, data)``.
"""

from __future__ import annotations

import logging
import os
import re
import struct
from dataclasses import dataclass, field

from . import guard
from .backend import KNOWN_FOLDERS, RealBackendInTests, link_tag, real_backend_blocked

logger = logging.getLogger(__name__)

ORIGIN_RUN, ORIGIN_FOLDER, ORIGIN_MACHINE = "run", "folder", "machine"
MAX_ENTRIES = 100
MAX_FLAG_BYTES = 128                 # a flag is 12 bytes; a longer one is not one Jarvis understands or keeps
MAX_NAME = 260
RUN_KEY = "Software\\Microsoft\\Windows\\CurrentVersion\\Run"
APPROVED_KEYS = {ORIGIN_RUN: guard.STARTUP_FLAGS_RUN_WHERE[len("HKCU\\"):],
                 ORIGIN_FOLDER: guard.STARTUP_FLAGS_FOLDER_WHERE[len("HKCU\\"):]}
STARTUP_FOLDER_TAIL = "\\Microsoft\\Windows\\Start Menu\\Programs\\Startup"
_FILETIME_EPOCH = 11_644_473_600     # seconds from 1601 to 1970
_ON_FIRST, _OFF_FIRST = (0x02, 0x06), (0x03, 0x07)
_EXTENSIONS = (".lnk", ".url", ".exe")
_KEY_RE = re.compile(r"[^0-9a-z]+")


@dataclass(frozen=True)
class StartupEntry:
    """One thing that starts with Windows: its ``origin`` (ORIGIN_*), its ``name`` (a Run value's name, a shortcut's file
    name: the owner's own and never logged) and its flag's bytes (None: no flag, which reads as on)."""

    origin: str
    name: str = field(repr=False)
    flag: bytes | None = field(default=None, repr=False)

    def __repr__(self) -> str:
        return f"StartupEntry({self.origin})"

    @property
    def state(self) -> str:
        return flag_state(self.flag)


def flag_state(flag: bytes | None) -> str:
    """"on" or "off" for a flag's bytes (None - no flag - is on); "" for a flag in a form Jarvis does not know."""
    if flag is None:
        return "on"
    if not isinstance(flag, bytes) or not flag:
        return ""
    if flag[0] in _ON_FIRST:
        return "on"
    return "off" if flag[0] in _OFF_FIRST else ""


def on_flag() -> bytes:
    """The flag for "on": 0x02 and 11 zero bytes."""
    return bytes([0x02]) + bytes(11)


def off_flag(now: float) -> bytes:
    """The flag for "off": 0x03, 3 zero bytes and ``now`` (seconds since the epoch) as a FILETIME - 12 bytes."""
    filetime = max(0, int((float(now) + _FILETIME_EPOCH) * 10_000_000))
    return struct.pack("<IQ", 0x03, filetime)


def display_name(entry: StartupEntry) -> str:
    """The name the owner reads: a shortcut's file name without its ``.lnk`` / ``.url`` ending, a Run value as it is."""
    name = entry.name
    if entry.origin == ORIGIN_FOLDER and name.casefold().endswith((".lnk", ".url")):
        return name[:-4]
    return name


def name_key(text: str) -> str:
    """A name for comparing: casefolded, a ``.lnk`` / ``.url`` / ``.exe`` ending off, everything but letters and digits as
    single spaces (so "One Drive.exe" and "onedrive" are not the same, but "OneDrive" and "onedrive.exe" are)."""
    plain = str(text).casefold().strip()
    for ending in _EXTENSIONS:
        if plain.endswith(ending):
            plain = plain[:-len(ending)]
            break
    return _KEY_RE.sub(" ", plain).strip()


# ---- the real OS side ----------------------------------------------------------------------------------------------

def _name_ok(name: object) -> bool:
    return isinstance(name, str) and 0 < len(name) <= MAX_NAME and not any(ord(char) < 0x20 for char in name)


def _values(hive: int, key_path: str, binary: bool) -> dict[str, bytes | str]:
    """Every value of a key (name -> data), read only; {} when the key isn't there. ``binary``: the REG_BINARY ones
    only, else the REG_SZ and REG_EXPAND_SZ ones (their data is never kept: the name is what is listed)."""
    import winreg

    found: dict[str, bytes | str] = {}
    try:
        with winreg.OpenKey(hive, key_path, 0, winreg.KEY_READ) as key:
            index = 0
            while len(found) < MAX_ENTRIES * 2:
                try:
                    name, data, kind = winreg.EnumValue(key, index)
                except OSError:
                    break
                index += 1
                if binary and kind == winreg.REG_BINARY and isinstance(data, bytes) and len(data) <= MAX_FLAG_BYTES:
                    found[name] = data
                elif not binary and kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                    found[name] = ""
    except OSError:
        return {}
    return found


def _startup_folder() -> str | None:
    from .backend import _shell_known_folder

    roaming = _shell_known_folder(KNOWN_FOLDERS["roaming_appdata"])
    return roaming + STARTUP_FOLDER_TAIL if roaming else None


def _folder_names(folder: str | None) -> list[str]:
    """The shortcut files of the Startup folder (plain files only: a link, a junction or a folder is skipped, and
    desktop.ini), by name."""
    if not folder:
        return []
    found: list[str] = []
    try:
        with os.scandir(folder) as listing:
            for entry in listing:
                try:
                    if entry.is_symlink() or entry.is_junction() or not entry.is_file(follow_symlinks=False):
                        continue
                    tag = getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0)
                except OSError:
                    continue
                if tag and link_tag(tag):
                    continue
                if entry.name.casefold() != "desktop.ini" and _name_ok(entry.name):
                    found.append(entry.name)
                if len(found) >= MAX_ENTRIES:
                    break
    except OSError:
        return []
    return sorted(found, key=str.casefold)


def read_entries() -> tuple[StartupEntry, ...]:
    """Everything that starts with this user's Windows, with each flag: the user's Run values, the Startup folder's
    shortcuts and (read only) the all-users Run values; at most MAX_ENTRIES. Nothing is changed."""
    import winreg

    if real_backend_blocked():
        raise RealBackendInTests("the startup list is never read while the tests run")
    user = winreg.HKEY_CURRENT_USER
    run_flags = {name.casefold(): data for name, data in _values(user, APPROVED_KEYS[ORIGIN_RUN], True).items()
                 if isinstance(data, bytes)}
    folder_flags = {name.casefold(): data for name, data in _values(user, APPROVED_KEYS[ORIGIN_FOLDER], True).items()
                    if isinstance(data, bytes)}
    machine_flags = {name.casefold(): data for name, data in
                     _values(winreg.HKEY_LOCAL_MACHINE, APPROVED_KEYS[ORIGIN_RUN], True).items()
                     if isinstance(data, bytes)}
    found: list[StartupEntry] = []
    for name in sorted(_values(user, RUN_KEY, False), key=str.casefold):
        if _name_ok(name):
            found.append(StartupEntry(ORIGIN_RUN, name, run_flags.get(name.casefold())))
    for name in _folder_names(_startup_folder()):
        found.append(StartupEntry(ORIGIN_FOLDER, name, folder_flags.get(name.casefold())))
    for name in sorted(_values(winreg.HKEY_LOCAL_MACHINE, RUN_KEY, False), key=str.casefold):
        if _name_ok(name):               # the user's own flag for it (Task Manager writes it there) wins over the machine's
            found.append(StartupEntry(ORIGIN_MACHINE, name, run_flags.get(name.casefold(),
                                                                         machine_flags.get(name.casefold()))))
    entries = tuple(found[:MAX_ENTRIES])
    logger.info("settings: startup entries run=%d folder=%d machine=%d", sum(e.origin == ORIGIN_RUN for e in entries),
                sum(e.origin == ORIGIN_FOLDER for e in entries), sum(e.origin == ORIGIN_MACHINE for e in entries))
    return entries


def write_flag(origin: str, name: str, data: bytes | None) -> None:
    """Set the flag of the user's own startup entry ``name`` of ``origin`` (run or folder - never machine) to exactly
    ``data`` (1 to MAX_FLAG_BYTES bytes), or delete the flag value (``data`` None). ValueError ("refused by the last
    guard") for any other origin, a name that is not listed right now, or bytes that are not a flag; nothing under HKLM and
    nothing but this one value of the two StartupApproved keys is ever written."""
    import winreg

    if real_backend_blocked():
        raise RealBackendInTests("a startup flag is never written while the tests run")
    if origin not in APPROVED_KEYS or not _name_ok(name):
        raise ValueError("refused by the last guard")
    if data is not None and (not isinstance(data, bytes) or not 1 <= len(data) <= MAX_FLAG_BYTES):
        raise ValueError("refused by the last guard")
    if not any(entry.origin == origin and entry.name == name for entry in read_entries()):
        raise ValueError("refused by the last guard")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, APPROVED_KEYS[origin], 0, winreg.KEY_SET_VALUE) as key:
        if data is None:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(key, name, 0, winreg.REG_BINARY, data)


__all__ = ["MAX_ENTRIES", "MAX_FLAG_BYTES", "ORIGIN_FOLDER", "ORIGIN_MACHINE", "ORIGIN_RUN", "StartupEntry",
           "display_name", "flag_state", "name_key", "off_flag", "on_flag", "read_entries", "write_flag"]
