"""Paths and registry keys of a PC job's commands, resolved the way Windows reads them, and the places that matter
(PLAN-full-access section 3b "paths"). Pure but for ``Disk``: the seam that asks the real disk whether a path exists, how big
it is, where a junction leads and what an 8.3 name stands for (tests give a fake).

    normalize_fs(text, ...) -> Fs           a full path: provider prefixes, ``\\\\?\\``, ``..``, ``/``, ``~``, quotes already gone,
                                            trailing dots and spaces, 8.3 names and junctions followed; PathProblem otherwise
    normalize_reg(text) -> Reg              a registry key: ``HKCU:\\...``, ``Registry::HKEY_...``, ``Microsoft.PowerShell.Core\\Registry::``
    looks_registry(text) / looks_path(text)
    Places(environ, jarvis_dirs, folder)    what a place is: Jarvis's own, code that runs later, needs admin

A path that cannot be resolved raises ``PathProblem(reason)`` (a fixed word): the policy refuses it, whatever it names.
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from ..desktop import guard
from . import limits

MAX_PATH_CHARS = 1024


class PathProblem(Exception):
    """A path or key that cannot be read plainly. ``reason`` is a fixed word."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# --------------------------------------------------------------------------
# The disk seam
# --------------------------------------------------------------------------

class Disk:
    """What the policy asks of the real disk. Tests pass a fake with the same methods."""

    def exists(self, path: str) -> bool:
        try:
            return os.path.lexists(path)
        except (OSError, ValueError):
            return False

    def isdir(self, path: str) -> bool:
        try:
            return os.path.isdir(path)
        except (OSError, ValueError):
            return False

    def size(self, path: str) -> int | None:
        """The size of a file in bytes, None when it can't be read (a directory, no access)."""
        try:
            return os.path.getsize(path) if os.path.isfile(path) else None
        except (OSError, ValueError):
            return None

    def realpath(self, path: str) -> str:
        try:
            return os.path.realpath(path)
        except (OSError, ValueError):
            return path

    def plain_drive(self, drive: str) -> bool:
        """``drive`` ("C:") is a fixed local disk that is a real volume: not a network drive, a USB stick, a subst drive."""
        if sys.platform != "win32":
            return False
        try:
            kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
            if kernel.GetDriveTypeW(drive + "\\") != 3:
                return False
            buffer = ctypes.create_unicode_buffer(1024)
            return bool(kernel.QueryDosDeviceW(drive, buffer, len(buffer))) and buffer.value.startswith("\\Device\\Harddisk")
        except (OSError, AttributeError, ValueError):
            return False

    def long_path(self, path: str) -> str | None:
        """``path`` with its 8.3 names written out (Windows' GetLongPathNameW), None when that can't be done."""
        if sys.platform != "win32":
            return None
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            got = ctypes.windll.kernel32.GetLongPathNameW(path, buffer, len(buffer))  # type: ignore[attr-defined]
        except (OSError, AttributeError, ValueError):
            return None
        return buffer.value if 0 < got < len(buffer) else None


# --------------------------------------------------------------------------
# File-system paths
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Fs:
    drive: str                  # "C:"
    parts: tuple[str, ...]      # the names below the drive, as typed (case kept), no "." or ".."
    wildcard: bool              # a ``*``, ``?`` or ``[`` in it: a pattern, not a path
    real_parts: tuple[str, ...] # where it leads once a junction or link is followed (equal to parts when none)
    real_drive: str = ""

    @property
    def full(self) -> str:
        return self.drive + "\\" + "\\".join(self.parts)

    @property
    def real_full(self) -> str:
        return (self.real_drive or self.drive) + "\\" + "\\".join(self.real_parts)

    @property
    def leaf(self) -> str:
        return self.parts[-1] if self.parts else ""

    def __repr__(self) -> str:
        return "Fs()"


_PROVIDER_RE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9_.]*[\\/])?([A-Za-z]+)::(.*)$", re.DOTALL)
_SHORT_NAME_RE = re.compile(r"^[^.\\]{1,8}~\d{1,6}(?:\.[^.\\]{0,3})?$")
_BAD_NAME_CHARS = frozenset('<>"|')
_SPLIT_RE = re.compile(r"[\\/]+")
_DRIVE_RE = re.compile(r"^([A-Za-z]):(.*)$", re.DOTALL)
_PS_DRIVE_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_.]+):(.*)$", re.DOTALL)


def provider_split(text: str) -> tuple[str, str]:
    """("filesystem" | "registry" | other provider | "", the rest): ``Microsoft.PowerShell.Core\\FileSystem::C:\\x`` ->
    ("filesystem", "C:\\x"). A text with no provider prefix is ("", text)."""
    match = _PROVIDER_RE.match(text.strip())
    if not match:
        return "", text
    return match.group(1).casefold(), match.group(2)


def looks_registry(text: str) -> bool:
    """The text reads as a registry key: a Registry:: provider path, an ``HKCU:`` / ``HKLM:`` drive, or a ``HKEY_...`` /
    ``HKLM\\...`` root."""
    plain = text.strip()
    provider, rest = provider_split(plain)
    if provider == "registry":
        return True
    return bool(re.match(r"(?i)^(?:hk(?:cu|lm|cr|u|cc|pd)|hkey_[a-z_]+)(?:[:\\/]|$)", plain))


def looks_path(text: str) -> bool:
    """The text may be a file path: a drive, a rooted or relative path, ``~``, a ``..``, a provider prefix, or a name with a
    dot extension and no spaces. A plain word is not."""
    plain = text.strip()
    if not plain or len(plain) > MAX_PATH_CHARS:
        return False
    if re.match(r"^(?:[A-Za-z]:|\\|/|~|\.{1,2}[\\/]|\.{1,2}$)", plain) or "\\" in plain or "/" in plain:
        return True
    provider, _ = provider_split(plain)
    return bool(provider) or ("::" in plain)


def _clean_component(part: str) -> str | None:
    """A path component: None for "" and ".", ".." stays. PathProblem for a trailing dot or space (Windows would trim it
    silently), a name made of dots only (``...``), a stream (``a:b``) or a character Windows can't have."""
    if part in ("", "."):
        return None
    if part == "..":
        return ".."
    if part != part.rstrip(". "):
        raise PathProblem("trailing")                      # Windows trims it: "x.txt." is "x.txt", so it is not accepted as typed
    stripped = part
    if set(stripped) <= {"."}:
        raise PathProblem("dots")
    if ":" in stripped:
        raise PathProblem("stream")
    if any(char in _BAD_NAME_CHARS or ord(char) < 32 for char in stripped):
        raise PathProblem("bad_character")
    return stripped


def _fold(parts: Sequence[str]) -> list[str]:
    out: list[str] = []
    for part in parts:
        cleaned = _clean_component(part)
        if cleaned is None:
            continue
        if cleaned == "..":
            if out:
                out.pop()
            continue
        out.append(cleaned)
    return out


def _drive_of(text: str) -> str:
    return text[:2].upper() if len(text) >= 2 and text[1] == ":" and text[0].isascii() and text[0].isalpha() else ""


_DEVICE_NAME_RE = re.compile(r"^(con|prn|aux|nul|conin\$|conout\$|(com|lpt)[0-9\u00b9\u00b2\u00b3])([. ].*)?$", re.IGNORECASE)


def normalize_fs(text: str, *, home: str, base: str, disk: Disk, literal: bool = False) -> Fs:
    """``text`` as a full file path. ``home`` is where ``~`` leads (USERPROFILE), ``base`` where a relative path starts (the job's
    folder). Raises PathProblem for a path that is not a plain file path: another provider, a device or network path, a
    stream, a drive-relative path, or an 8.3 name that can't be written out."""
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_PATH_CHARS or "\x00" in text:
        raise PathProblem("empty")
    provider, rest = provider_split(text)
    if provider and provider != "filesystem":
        raise PathProblem("provider")
    raw = rest if provider else text
    raw = raw.strip("\t\r\n")
    path = raw.replace("/", "\\")
    if path.startswith(("\\\\?\\", "\\\\.\\", "\\??\\")):
        tail = path[4:]
        if not _drive_of(tail) or (len(tail) > 2 and tail[2] != "\\"):
            raise PathProblem("device")                    # \\?\UNC\..., \\.\PhysicalDrive0, \\?\Volume{...}
        path = tail
    elif path.startswith("\\\\"):
        raise PathProblem("network")                       # a share: \\server\share
    drive = ""
    if _drive_of(path):
        drive, path = path[:2].upper(), path[2:]
        if not path.startswith("\\"):
            raise PathProblem("drive_relative")            # C: or C:file
    elif _PS_DRIVE_RE.match(path.lstrip()):
        raise PathProblem("provider")                      # HKCU:\..., Env:\..., Cert:\...
    elif path == "~" or path.startswith("~\\"):
        base_drive = _drive_of(home)
        if not base_drive:
            raise PathProblem("home")
        drive, path = base_drive.upper(), home[2:] + "\\" + path[1:]
    else:
        raise PathProblem("relative")                      # we don't know that the tool's folder stays put between calls
    pieces = _SPLIT_RE.split(path)
    parts = _fold(pieces)
    if any(_DEVICE_NAME_RE.match(part) for part in parts):
        raise PathProblem("device")                        # CON, NUL, COM1, LPT1.txt: not a file
    wildcard = any(char in part for part in parts for char in ("*", "?")) or (not literal and any(
        "[" in part or "]" in part for part in parts))
    if any(_SHORT_NAME_RE.match(part) for part in parts):
        longer = disk.long_path(drive + "\\" + "\\".join(parts))
        if not longer or _drive_of(longer) != drive:
            raise PathProblem("short_name")
        parts = _fold(_SPLIT_RE.split(longer[2:]))
        if any(_SHORT_NAME_RE.match(part) for part in parts):
            raise PathProblem("short_name")
    full = drive + "\\" + "\\".join(parts)
    real_drive, real_parts = drive, parts
    if not wildcard:
        seen = disk.realpath(full)
        if seen.startswith("\\\\?\\"):
            seen = seen[4:]
        if _drive_of(seen):
            real_drive = seen[:2].upper()
            try:
                real_parts = _fold(_SPLIT_RE.split(seen[2:]))
            except PathProblem:
                real_parts = parts
        elif seen:
            raise PathProblem("real_path")
    return Fs(drive=drive, parts=tuple(parts), wildcard=wildcard, real_parts=tuple(real_parts), real_drive=real_drive)


def short_name(part: str) -> bool:
    """The part looks like an 8.3 short name (PROGRA~1)."""
    return bool(_SHORT_NAME_RE.match(part))


# --------------------------------------------------------------------------
# Registry keys
# --------------------------------------------------------------------------

HIVES = {"hkcu": "HKCU", "hkey_current_user": "HKCU", "hklm": "HKLM", "hkey_local_machine": "HKLM", "hkcr": "HKCR",
         "hkey_classes_root": "HKCR", "hku": "HKU", "hkey_users": "HKU", "hkcc": "HKCC", "hkey_current_config": "HKCC",
         "hkpd": "HKPD", "hkey_performance_data": "HKPD"}


@dataclass(frozen=True)
class Reg:
    hive: str                   # HKCU, HKLM, HKCR, HKU, HKCC
    parts: tuple[str, ...]      # the key's names below the hive, as typed
    wildcard: bool

    @property
    def key(self) -> str:
        return self.hive + ("\\" + "\\".join(self.parts) if self.parts else "")

    def __repr__(self) -> str:
        return "Reg()"


def normalize_reg(text: str) -> Reg:
    """``text`` as a registry key. PathProblem for anything that is not one (a remote machine, a ``..``, an unknown hive)."""
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_PATH_CHARS or "\x00" in text:
        raise PathProblem("empty")
    provider, rest = provider_split(text)
    plain = (rest if provider else text).strip().replace("/", "\\")
    if plain.startswith("\\\\"):
        raise PathProblem("remote")
    plain = plain.lstrip("\\")
    match = re.match(r"^([A-Za-z_]+):?(.*)$", plain, re.DOTALL)
    if not match or match.group(1).casefold() not in HIVES:
        raise PathProblem("hive")
    hive = HIVES[match.group(1).casefold()]
    if hive == "HKPD":
        raise PathProblem("hive")
    parts = []
    for piece in match.group(2).split("\\"):
        if piece == "":
            continue
        if set(piece.strip()) <= {"."}:
            raise PathProblem("dots")
        parts.append(piece)
    wildcard = any(char in piece for piece in parts for char in ("*", "?", "[", "]"))
    return Reg(hive=hive, parts=tuple(parts), wildcard=wildcard)


# --------------------------------------------------------------------------
# Places
# --------------------------------------------------------------------------

# Names that mean Jarvis or Claude Code, wherever they stand in a path.
JARVIS_PARTS = frozenset({
    ".claude", ".claude-code", ".claude.json", "@anthropic-ai", "anthropicclaude", "briefing-reader",
    "briefing_reader", "claude", "claude-code", "claude-code.exe", "claude.exe", "jarvis", "jarvis-assistant",
    "jarvis.exe", "pc-jobs",
})
JARVIS_PROCESSES = frozenset({
    "anthropic", "briefing-reader", "briefing_reader", "claude", "claude-code", "claudecode", "conhost", "electron",
    "git", "jarvis", "jarvis-assistant", "node", "nodejs", "npm", "npx", "openconsole", "powershell", "pwsh", "py",
    "python", "pythonw", "uv", "uvx", "windowsterminal", "wt",
})

# Folders (casefolded parts in a row) whose files run later or without the owner asking.
RUNS_LATER_PATH_RUNS = (
    ("start menu", "programs", "startup"), ("documents", "windowspowershell"), ("documents", "powershell"),
    ("program files", "windowspowershell"), ("program files", "powershell"), ("program files (x86)", "windowspowershell"),
    ("system32", "windowspowershell"), ("syswow64", "windowspowershell"), ("windows", "system32", "tasks"),
    ("windows", "tasks"), ("system32", "grouppolicy"), ("system32", "drivers"), ("system32", "wbem"),
    ("microsoft", "word", "startup"), ("microsoft", "excel", "xlstart"), ("microsoft", "addins"),
    ("microsoft", "templates"), ("microsoft", "windows", "start menu", "programs", "startup"),
    ("nativemessaginghosts",), ("microsoft", "windows", "sendto"), ("program files", "windowsapps"),
    ("code", "user"), ("cursor", "user"), (".github", "workflows"), ("localstate", "settings.json"),
    ("appdata", "local", "programs"), ("microsoft", "windowsapps"), ("appdata", "roaming", "npm"), ("appdata", "roaming", "python"),
)
RUNS_LATER_PARTS = frozenset({
    ".bash_login", ".bash_logout", ".bash_profile", ".bashrc", ".bowerrc", ".condarc", ".devcontainer", ".emacs",
    ".git", ".gitattributes", ".gitconfig", ".gitmodules", ".husky", ".inputrc", ".pre-commit-config.yaml",
    ".profile", ".vimrc", ".vscode", ".wslconfig", ".yarnrc", ".yarnrc.yml", ".zprofile", ".zshenv", ".zshrc",
    "_vimrc", "autoexec", "build.gradle", "cmakelists.txt", "compose.yaml", "conftest.py", "desktop.ini",
    "docker-compose.yaml", "docker-compose.yml", "dockerfile", "gruntfile.js", "gulpfile.js", "justfile", "makefile",
    "microsoft.powershell_profile.ps1", "nativemessaginghosts", "node_modules", "normal.dotm", "normal.dotx",
    "noxfile.py", "package.json", "personal.xlsb", "pip.conf", "pip.ini", "pom.xml", "profile.ps1", "pyproject.toml",
    "rakefile", "setup.cfg", "setup.py", "site-packages", "sitecustomize.py", "startup", "tox.ini",
    "usercustomize.py", "webpack.config.js", "windowspowershell", "xlstart",
})
BROWSER_FOLDERS = frozenset({
    "brave-browser", "bravesoftware", "chrome", "chromium", "edge", "firefox", "google", "opera software",
    "opera stable", "profiles", "user data", "vivaldi",
})
# File types that are programs, scripts or shortcuts: nothing may be written under such a name.
WRITE_BLOCKED_TYPES = frozenset(guard.BLOCKED_TYPES | guard.NEVER_CREATE_TYPES | guard.SCRIPT_CAPABLE_TYPES | {
    "cpl", "dll", "ocx", "sys", "drv", "ax", "xll", "wll", "theme", "themepack", "sh", "bash", "pyc", "pyd", "jnlp", "ps2", "cmdline",
    "ade", "adp", "mde", "mda", "vsto", "lnk", "url", "xpi", "crx", "efi", "bin", "run", "command", "action", "workflow",
    "gadget", "asar", "node", "pth", "ps1", "psm1", "psd1", "ps1xml", "pssc", "psrc", "cdxml", "mof", "xaml", "xbap", "website", "diagpkg",
    "ahk", "au3", "iqy", "oqy", "rdp", "rqy", "slk"})


def write_type_blocked(name: str) -> bool:
    """A file name of a type that runs: nothing is created, renamed or copied to such a name."""
    return guard.suffix(name) in WRITE_BLOCKED_TYPES or guard.blocked_type(name) or not guard.may_create_type(name)


def _is_python_folder(part: str) -> bool:
    """A Python install folder: "python", "python3", "python313"."""
    return part.startswith("python") and (part[6:] == "" or part[6:].isdigit())


_OWN_STARTS = ("claude-", "claude_", "claude.", "anthropic", "jarvis-", "jarvis_")
_OWN_NAMES = frozenset({"claude", ".claude", "anthropic", "jarvis", "claude code"})


def own_name(part: str, *, in_appdata: bool = False) -> bool:
    """A (casefolded) part of a path that is Claude's, Anthropic's or Jarvis's own folder or file: its exact name, a name that
    starts as theirs do ("claude-data", "claude_x", "jarvis-move"), and under AppData any name that holds claude or anthropic. An
    ordinary name with a space ("claude projects") is the owner's own."""
    return (part in JARVIS_PARTS or part in _OWN_NAMES or part.startswith(".claude") or part.startswith(_OWN_STARTS)
            or (in_appdata and ("claude" in part or "anthropic" in part)))


def own_parts(parts: Sequence[str]) -> bool:
    """Any part of the (casefolded) path is one of their own names (``own_name``)."""
    seen_appdata = False
    for part in parts:
        if own_name(part, in_appdata=seen_appdata):
            return True
        seen_appdata = seen_appdata or part == "appdata"
    return False


def _lower_parts(parts: Iterable[str]) -> tuple[str, ...]:
    return tuple(part.casefold() for part in parts)


def _starts(parts: tuple[str, ...], base: tuple[str, ...]) -> bool:
    return bool(base) and parts[:len(base)] == base


def _contains(parts: Sequence[str], run: Sequence[str]) -> bool:
    size = len(run)
    return any(tuple(parts[i:i + size]) == tuple(run) for i in range(len(parts) - size + 1))


class Places:
    """Where things are on this PC, from the job's environment: who may touch them. ``jarvis_dirs`` are Jarvis's own folders
    (code, data, config, journal, jobs); ``folder`` is the job's own working folder."""

    def __init__(self, environ: Mapping[str, str], jarvis_dirs: Iterable[str] = (), folder: str = "") -> None:
        self._env = {str(key).casefold(): str(value) for key, value in environ.items()}
        self.profile = self._get("userprofile")
        self.folder = folder
        self._jarvis: list[tuple[str, tuple[str, ...]]] = []
        for each in jarvis_dirs:
            self._add(self._jarvis, each)
        for leaf in (".claude", ".claude.json"):
            if self.profile:
                self._add(self._jarvis, self.profile + "\\" + leaf)
        self._admin: list[tuple[str, tuple[str, ...]]] = []
        for name in ("systemroot", "windir", "programfiles", "programfiles(x86)", "programw6432", "programdata",
                     "allusersprofile"):
            self._add(self._admin, self._get(name))
        self._users: tuple[str, tuple[str, ...]] | None = None
        self._own: tuple[str, tuple[str, ...]] | None = None
        if self.profile and _drive_of(self.profile):
            drive = self.profile[:2].upper()
            own = _lower_parts(_fold(_SPLIT_RE.split(self.profile[2:].replace("/", "\\"))))
            if own:
                self._own = (drive, own)
                self._users = (drive, own[:-1])
        self._folder = self._split(folder) if folder else None
        self._system_root = self._split(self._get("systemroot") or self._get("windir"))

    def _get(self, name: str) -> str:
        return self._env.get(name, "").strip()

    @staticmethod
    def _split(path: str) -> tuple[str, tuple[str, ...]] | None:
        text = path.strip().replace("/", "\\")
        if not _drive_of(text):
            return None
        try:
            return text[:2].upper(), _lower_parts(_fold(_SPLIT_RE.split(text[2:])))
        except PathProblem:
            return None

    def _add(self, into: list[tuple[str, tuple[str, ...]]], path: str) -> None:
        item = self._split(path) if path else None
        if item and item[1]:
            into.append(item)

    def env_value(self, name: str) -> str | None:
        """The value of one of the environment names a command may use (``$env:TEMP``), None when the job has none."""
        value = self._get(name.casefold())
        return value or None

    def _in(self, drive: str, parts: tuple[str, ...], places: Iterable[tuple[str, tuple[str, ...]]]) -> bool:
        return any(drive == base_drive and _starts(parts, base) for base_drive, base in places)

    def is_system32(self, folder: str) -> bool:
        """``folder`` is the Windows System32 (or SysWOW64, or the PowerShell 5.1 folder) of this PC."""
        item = self._split(folder)
        if not item or not self._system_root:
            return False
        drive, parts = item
        root_drive, root = self._system_root
        return drive == root_drive and parts in (root + ("system32",), root + ("syswow64",), root + ("sysnative",),
                                                 root + ("system32", "windowspowershell", "v1.0"), root + ("system32", "wbem"))

    def tags(self, fs: Fs, *, write: bool) -> frozenset[str]:
        """What a path is: "jarvis" (Jarvis, Claude Code, or a PC job's folder), "runs_later" (a startup folder, a PowerShell
        profile or module folder, a browser extension folder ...), "admin" (Windows, Program Files, another user's folder:
        only for a write). The credential stores and Defender's folders are limits (limits.path_limit), not tags."""
        found: set[str] = set()
        for drive, parts in ((fs.drive, _lower_parts(fs.parts)), (fs.real_drive or fs.drive, _lower_parts(fs.real_parts))):
            own_job = self._folder is not None and drive == self._folder[0] and _starts(parts, self._folder[1])
            if self._in(drive, parts, self._jarvis) or own_parts(parts):
                if not (own_job and not write):
                    found.add("jarvis")
            if own_job and write:
                found.add("jarvis")
            if write:
                if self._in(drive, parts, self._admin):
                    found.add("admin")
                if self._users and drive == self._users[0] and _starts(parts, self._users[1]) and len(parts) > len(
                        self._users[1]) and self._own and not _starts(parts, self._own[1]) and parts[len(self._users[1])] != "public":
                    found.add("admin")
                if len(parts) >= 1 and parts[0] in ("$recycle.bin", "system volume information", "recovery", "boot"):
                    found.add("admin")
            if write and (any(_contains(parts, run) for run in RUNS_LATER_PATH_RUNS)
                          or any(part in RUNS_LATER_PARTS or _is_python_folder(part) for part in parts)
                          or ("extensions" in parts and any(part in BROWSER_FOLDERS for part in parts))):
                found.add("runs_later")
        return frozenset(found)

    def read_tags(self, fs: Fs) -> frozenset[str]:
        """What a path is when it is only read: Jarvis's own, and nothing else (a startup folder may be listed)."""
        return self.tags(fs, write=False) & {"jarvis"}


def registry_runs_later(hive: str, parts: Sequence[str], value: str | None) -> bool:
    """A registry key or value that makes something run later or somewhere else (section 3b)."""
    normal = limits.normal_key_parts(parts)
    if hive.upper() == "HKCR":
        return True                                     # HKCR\.ext, \CLSID, \shell\open\command: Software\Classes
    for run in REGISTRY_RUNS_LATER:
        if _contains(normal, run):
            return True
    if normal[:1] == ("environment",) or _contains(normal, ("session manager", "environment")):
        return True
    if normal[:2] == ("software", "classes") or _contains(normal, ("software", "classes")) or normal[:1] == ("classes",):
        return True
    if value is not None and limits.squash(value) in REGISTRY_RUNS_LATER_VALUES:
        return True
    if value is not None and limits.squash(value) == "scrnsaveexe" and _contains(normal, ("control panel", "desktop")):
        return True
    return False


REGISTRY_RUNS_LATER = (
    ("windows", "currentversion", "run"), ("windows", "currentversion", "runonce"), ("windows", "currentversion", "runonceex"),
    ("windows", "currentversion", "runservices"), ("windows", "currentversion", "runservicesonce"),
    ("windows", "currentversion", "policies"), ("windows nt", "currentversion", "winlogon"),
    ("windows nt", "currentversion", "image file execution options"), ("windows nt", "currentversion", "windows"),
    ("windows nt", "currentversion", "silentprocessexit"), ("windows nt", "currentversion", "schedule"),
    ("appcompatflags",), ("command processor",), ("policies",), ("browser helper objects",), ("shellexecutehooks",),
    ("shellserviceobjectdelayload",), ("shelliconoverlayidentifiers",), ("active setup", "installed components"),
    ("explorer", "shell folders"), ("explorer", "user shell folders"), ("explorer", "startupapproved"),
    ("terminal server", "wds"), ("session manager", "bootexecute"), ("windows", "currentversion", "app paths"),
    ("currentcontrolset", "services"), ("microsoft", "office", "outlook", "addins"), ("addins",),
    ("google", "chrome"), ("microsoft", "edge"), ("mozilla",), ("bravesoftware",), ("brave",), ("chromium",),
    ("opera software",), ("vivaldi",), ("contextmenuhandlers",), ("shellex",), ("clsid",), ("wow6432node", "clsid"),
    ("windows", "currentversion", "explorer", "fileexts"), ("authentication packages",), ("security packages",),
    ("lsa", "notification packages"), ("netsh",), ("wbem", "cimom"), ("control", "print", "monitors"),
    ("print", "monitors"), ("time providers",), ("winsock2",), ("nls", "codepage"), ("python", "pythoncore"),
    ("office test", "special", "perf"), ("software", "python"),
    ("currentversion", "uninstall"), ("ctf", "langbaraddin"), ("currentversion", "group policy"), ("windows script",),
)
REGISTRY_RUNS_LATER_VALUES = frozenset({
    "alternateshell", "appinitdlls", "autorun", "bootexecute", "debugger", "globalflag", "load", "loadappinitdlls",
    "run", "runonce", "scrnsaveexe", "shell", "startup", "taskman", "uiaccess", "userinit", "userinitmprlogonscript",
    "verifierdlls",
})
