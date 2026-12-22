"""The real reader of the look tool (PLAN-full-access section 2): ``Win32Look`` reads this PC with winreg, ctypes, pywin32 and the
readers the desktop feature already has (the startup list, the monitors' brightness, the file associations). It starts no shell and
no process, and it only READS. Constructing it, and every method, raise RealBackendInTests while the test guard is on; the tests use
FakeLook (tests/pc_look_fakes.py). Logs: nothing here logs a path, a key, a name or a text.

What it never gives: a process's command line (the process list is names and memory only), a file's bytes past the first 4 KB it
was asked for, an uninstall command, a Run value's command, a task's actions.

``read_head`` opens the very file the look judged (the real path): a file that is a link (opened with FILE_FLAG_OPEN_REPARSE_POINT, so
a link is not followed), a folder, a device, a file on a network or removable drive, a cloud placeholder (reading it would download
it), or a file whose final path is not the judged one (a junction changed after the judgement) raises LookRefused, and nothing is read.
``read_key`` opens a registry key one name at a time without following links, in the 64-bit view, and refuses a key that is a link.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from typing import Any

from ..desktop import settings_startup
from ..desktop.backend import RealBackendInTests, real_backend_blocked
from .look import MAX_SCAN, SCAN_CHARS, SCAN_ITEMS, Display, LookRefused, Monitor, RawEntry, RegKey, RegValue

_FILE_ATTRIBUTE_DIRECTORY = 0x10
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_FILE_ATTRIBUTE_OFFLINE = 0x1000
_FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
_FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
_NOT_PLAIN = (_FILE_ATTRIBUTE_DIRECTORY | _FILE_ATTRIBUTE_REPARSE_POINT | _FILE_ATTRIBUTE_OFFLINE | _FILE_ATTRIBUTE_RECALL_ON_OPEN
              | _FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS)
_GENERIC_READ, _SHARE_ALL, _OPEN_EXISTING = 0x80000000, 0x7, 3
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000        # needed to open a folder
_SHARE_READ_WRITE = 0x3                         # not delete: a folder being listed cannot be renamed or swapped
_FILE_TYPE_DISK, _DRIVE_FIXED = 1, 3
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_REG_OPTION_OPEN_LINK = 0x8
_SYSTEM32_ONLY = 0x800                  # a DLL is only ever loaded from System32

_SERVICE_STATES = {1: "stopped", 2: "starting", 3: "stopping", 4: "running", 5: "continuing", 6: "pausing", 7: "paused"}
_TASK_STATES = {1: "disabled", 2: "queued", 3: "ready", 4: "running"}


def _blocked() -> None:
    if real_backend_blocked():
        raise RealBackendInTests("the real look reader never runs while the tests run")


class _ByHandleInfo(ctypes.Structure):
    _fields_ = [("attributes", wintypes.DWORD), ("created", wintypes.FILETIME), ("accessed", wintypes.FILETIME),
                ("written", wintypes.FILETIME), ("volume", wintypes.DWORD), ("size_high", wintypes.DWORD),
                ("size_low", wintypes.DWORD), ("links", wintypes.DWORD), ("index_high", wintypes.DWORD),
                ("index_low", wintypes.DWORD)]


def _kernel() -> Any:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                   wintypes.DWORD, ctypes.c_void_p]
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes, kernel.CloseHandle.restype = [ctypes.c_void_p], wintypes.BOOL
    kernel.GetFileType.argtypes, kernel.GetFileType.restype = [ctypes.c_void_p], wintypes.DWORD
    kernel.GetFileInformationByHandle.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ByHandleInfo)]
    kernel.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel.GetFinalPathNameByHandleW.argtypes = [ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    kernel.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    kernel.GetDriveTypeW.argtypes, kernel.GetDriveTypeW.restype = [wintypes.LPCWSTR], wintypes.UINT
    kernel.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    kernel.ReadFile.restype = wintypes.BOOL
    return kernel


def _cut(data: Any) -> Any:
    """What a registry value gives is cut when it is read: a text to a few KB, a list to its first items (a binary keeps its length)."""
    if isinstance(data, str):
        return data[:SCAN_CHARS]
    if isinstance(data, list):
        return [str(each)[:SCAN_CHARS] for each in data[:SCAN_ITEMS]]
    return data


def _same_path(opened: str, judged: str) -> bool:
    plain = opened[4:] if opened.startswith("\\\\?\\") else opened
    if plain.upper().startswith("UNC\\"):
        return False
    return os.path.normcase(plain.rstrip("\\")) == os.path.normcase(judged.replace("/", "\\").rstrip("\\"))


def read_head_of(path: str, size: int) -> bytes:
    """The first ``size`` bytes of the file ``path`` (the real path a look judged), or LookRefused. See the module docs."""
    kernel = _kernel()
    handle = kernel.CreateFileW(path, _GENERIC_READ, _SHARE_ALL, None, _OPEN_EXISTING, _FILE_FLAG_OPEN_REPARSE_POINT, None)
    if handle is None or handle == _INVALID_HANDLE:
        raise OSError(ctypes.get_last_error(), "the file could not be opened")
    try:
        if kernel.GetFileType(handle) != _FILE_TYPE_DISK:
            raise LookRefused("device")
        info = _ByHandleInfo()
        if not kernel.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise OSError(ctypes.get_last_error(), "the file could not be asked")
        if info.attributes & _NOT_PLAIN:
            raise LookRefused("link" if info.attributes & _FILE_ATTRIBUTE_REPARSE_POINT else "cloud")
        if info.links > 1:
            raise LookRefused("link")                    # a hard link: the same file as another name, perhaps a closed place's
        buffer = ctypes.create_unicode_buffer(32768)
        got = kernel.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
        if not 0 < got < len(buffer):
            raise LookRefused("not_that_file")
        opened = buffer.value
        if not _same_path(opened, path):
            raise LookRefused("not_that_file")
        root = (opened[4:] if opened.startswith("\\\\?\\") else opened)[:3]
        if len(root) < 3 or root[1] != ":" or kernel.GetDriveTypeW(root) != _DRIVE_FIXED:
            raise LookRefused("drive")
        data = ctypes.create_string_buffer(size)
        count = wintypes.DWORD(0)
        if not kernel.ReadFile(handle, data, size, ctypes.byref(count), None):
            raise OSError(ctypes.get_last_error(), "the file could not be read")
        return data.raw[:count.value]
    finally:
        kernel.CloseHandle(handle)


def list_folder_of(path: str) -> list[RawEntry]:
    """The entries of the folder ``path`` (the real path a look judged), or LookRefused. The folder itself is opened first, without
    following a link, and its final path must be the judged one: a folder swapped for a junction after the judgement is refused.
    The handle stays open while it is listed, and is shared without delete, so it cannot be renamed or replaced meanwhile."""
    kernel = _kernel()
    handle = kernel.CreateFileW(path, 0x81, _SHARE_READ_WRITE, None, _OPEN_EXISTING,
                                _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT, None)   # 0x81: list the folder, read its attributes (a handle for attributes only is ignored by sharing)
    if handle is None or handle == _INVALID_HANDLE:
        raise OSError(ctypes.get_last_error(), "the folder could not be opened")
    try:
        info = _ByHandleInfo()
        if not kernel.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise OSError(ctypes.get_last_error(), "the folder could not be asked")
        if info.attributes & _FILE_ATTRIBUTE_REPARSE_POINT or not info.attributes & _FILE_ATTRIBUTE_DIRECTORY:
            raise LookRefused("link")
        buffer = ctypes.create_unicode_buffer(32768)
        got = kernel.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
        if not 0 < got < len(buffer) or not _same_path(buffer.value, path):
            raise LookRefused("not_that_file")
        opened = buffer.value[4:] if buffer.value.startswith("\\\\?\\") else buffer.value
        if len(opened) < 3 or opened[1] != ":" or kernel.GetDriveTypeW(opened[:3]) != _DRIVE_FIXED:
            raise LookRefused("drive")
        return _scan(path)
    finally:
        kernel.CloseHandle(handle)


def _scan(path: str) -> list[RawEntry]:
    found: list[RawEntry] = []
    with os.scandir(path) as listing:                         # nothing in it is opened; a link is never followed
        for entry in listing:
            try:
                link = _link_entry(entry)
                stat = entry.stat(follow_symlinks=False)
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            found.append(RawEntry(entry.name, is_dir, link, 0 if is_dir or link else int(stat.st_size), float(stat.st_mtime)))
            if len(found) >= MAX_SCAN:
                break
    return found


def _link_entry(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_symlink() or entry.is_junction()
    except OSError:
        return True


class Win32Look:
    """The real reader (Windows); see the module docs."""

    def __init__(self) -> None:
        _blocked()

    # ---- files ---------------------------------------------------------------------------------------------------------

    def list_folder(self, path: str) -> list[RawEntry]:
        _blocked()
        return list_folder_of(path)

    def read_head(self, path: str, size: int) -> bytes:
        _blocked()
        return read_head_of(path, int(size))

    # ---- the registry --------------------------------------------------------------------------------------------------

    def read_key(self, hive: str, parts: tuple[str, ...]) -> RegKey:
        """One key's values and subkey names (64-bit view). Every key on the way is opened as itself (never through a link) and one
        that is a registry link is refused."""
        _blocked()
        import winreg

        root = {"HKCU": winreg.HKEY_CURRENT_USER, "HKLM": winreg.HKEY_LOCAL_MACHINE}.get(hive)
        if root is None:
            raise LookRefused("hive")
        access = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
        kinds = {winreg.REG_SZ: "string", winreg.REG_EXPAND_SZ: "expand_string", winreg.REG_MULTI_SZ: "multi_string",
                 winreg.REG_DWORD: "dword", winreg.REG_QWORD: "qword", winreg.REG_BINARY: "binary"}
        opened: list[Any] = []
        try:
            current = root
            for part in parts:
                nxt = winreg.OpenKey(current, part, _REG_OPTION_OPEN_LINK, access)
                opened.append(nxt)
                try:
                    winreg.QueryValueEx(nxt, "SymbolicLinkValue")
                except FileNotFoundError:
                    pass
                else:
                    raise LookRefused("link")
                current = nxt
            values: list[RegValue] = []
            index = 0
            while len(values) < MAX_SCAN:
                try:
                    name, data, kind = winreg.EnumValue(current, index)
                except OSError:
                    break
                index += 1
                values.append(RegValue(name, kinds.get(kind, "other"), _cut(data)))
            subkeys: list[str] = []
            index = 0
            while len(subkeys) < MAX_SCAN:
                try:
                    subkeys.append(winreg.EnumKey(current, index))
                except OSError:
                    break
                index += 1
            return RegKey(tuple(values), tuple(subkeys))
        finally:
            for key in reversed(opened):
                key.Close()

    # ---- what is running and what is installed -----------------------------------------------------------------------------

    def services(self) -> list[tuple[str, str]]:
        _blocked()
        import win32service

        manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_ENUMERATE_SERVICE)
        try:
            found = win32service.EnumServicesStatus(manager, win32service.SERVICE_WIN32, win32service.SERVICE_STATE_ALL)
        finally:
            win32service.CloseServiceHandle(manager)
        return [(str(name), _SERVICE_STATES.get(int(status[1]), "unknown")) for name, _display, status in found[:MAX_SCAN]]

    def processes(self) -> list[tuple[str, int | None]]:
        """Each process's executable NAME and memory (its working set). Nothing else is asked of a process: never a command line."""
        _blocked()
        return _processes()

    def startup(self) -> list[tuple[str, str, bool]]:
        _blocked()
        return [(settings_startup.display_name(entry), entry.origin, entry.state != "off")
                for entry in settings_startup.read_entries()]

    def installed_apps(self) -> list[tuple[str, str]]:
        _blocked()
        import winreg

        base = "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall"
        places = ((winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY), (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
                  (winreg.HKEY_CURRENT_USER, winreg.KEY_WOW64_64KEY))
        seen: dict[str, str] = {}
        for hive, view in places:
            try:
                parent = winreg.OpenKey(hive, base, 0, winreg.KEY_READ | view)
            except OSError:
                continue
            with parent:
                for index in range(MAX_SCAN):
                    try:
                        sub = winreg.EnumKey(parent, index)
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(parent, sub, 0, winreg.KEY_READ | view) as key:
                            name = _string(key, "DisplayName")
                            if not name or _number(key, "SystemComponent") == 1 or _string(key, "ParentKeyName"):
                                continue
                            seen.setdefault(name.casefold(), name + "\x00" + _string(key, "DisplayVersion"))
                    except OSError:
                        continue
        return [(item.partition("\x00")[0], item.partition("\x00")[2]) for item in seen.values()]

    def scheduled_tasks(self) -> list[tuple[str, str]]:
        """The tasks' paths and states (Task Scheduler's COM interface), never what a task does."""
        _blocked()
        import gc

        import pythoncom

        pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
        try:
            return _tasks()
        finally:
            gc.collect()                                        # every COM object is let go before COM is shut down
            pythoncom.CoUninitialize()

    # ---- settings ------------------------------------------------------------------------------------------------------------

    def display(self) -> Display:
        _blocked()
        import win32api
        import win32con

        from ..desktop import settings_display
        from ..desktop.settings_recipes import Win32Settings

        levels = settings_display.read_levels()
        monitors: list[Monitor] = []
        for number, (handle, _dc, _rect) in enumerate(win32api.EnumDisplayMonitors(), 1):
            info = win32api.GetMonitorInfo(handle)
            mode = win32api.EnumDisplaySettings(info.get("Device"), win32con.ENUM_CURRENT_SETTINGS)
            monitors.append(Monitor(int(mode.PelsWidth), int(mode.PelsHeight), int(mode.DisplayFrequency),
                                    bool(int(info.get("Flags", 0)) & 1), levels[number - 1] if number <= len(levels) else None))
        theme = Win32Settings().app_theme()
        return Display(tuple(monitors), "unknown" if theme is None else "light" if theme else "dark")

    def power_plan(self) -> str:
        _blocked()
        powrprof = ctypes.WinDLL("powrprof", winmode=_SYSTEM32_ONLY)
        kernel = ctypes.WinDLL("kernel32")
        scheme = ctypes.c_void_p()
        powrprof.PowerGetActiveScheme.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        powrprof.PowerGetActiveScheme.restype = wintypes.DWORD
        powrprof.PowerReadFriendlyName.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                                   ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
        powrprof.PowerReadFriendlyName.restype = wintypes.DWORD
        kernel.LocalFree.argtypes, kernel.LocalFree.restype = [ctypes.c_void_p], ctypes.c_void_p
        if powrprof.PowerGetActiveScheme(None, ctypes.byref(scheme)) != 0:
            raise OSError(0, "no power plan")
        try:
            buffer = ctypes.create_unicode_buffer(256)
            size = wintypes.DWORD(ctypes.sizeof(buffer))
            if powrprof.PowerReadFriendlyName(None, scheme, None, None, buffer, ctypes.byref(size)) != 0:
                raise OSError(0, "no power plan name")
            return buffer.value
        finally:
            kernel.LocalFree(scheme)

    def default_app(self, kind: str) -> str:
        _blocked()
        from ..desktop.backend import Win32Backend

        found = Win32Backend().app_for(kind)
        return found.name if found is not None else ""


# ---- small readers ---------------------------------------------------------------------------------------------------------

def _tasks() -> list[tuple[str, str]]:
    import win32com.client

    service = win32com.client.Dispatch("Schedule.Service")
    service.Connect()
    found: list[tuple[str, str]] = []
    pending = [service.GetFolder("\\")]
    while pending and len(found) < MAX_SCAN:
        folder = pending.pop()
        try:
            for task in folder.GetTasks(1):                    # TASK_ENUM_HIDDEN
                found.append((str(task.Path), _TASK_STATES.get(int(task.State), "unknown")))
                if len(found) >= MAX_SCAN:
                    break
        except Exception:  # noqa: BLE001 - a folder this user may not read
            pass
        try:
            pending.extend(folder.GetFolders(0))
        except Exception:  # noqa: BLE001
            pass
    return found


def _string(key: Any, name: str) -> str:
    import winreg

    try:
        value, kind = winreg.QueryValueEx(key, name)
    except OSError:
        return ""
    return value.strip() if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) and isinstance(value, str) else ""


def _number(key: Any, name: str) -> int | None:
    import winreg

    try:
        value, kind = winreg.QueryValueEx(key, name)
    except OSError:
        return None
    return value if kind == winreg.REG_DWORD and isinstance(value, int) else None


class _ProcessEntry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                ("module", wintypes.DWORD), ("threads", wintypes.DWORD), ("parent", wintypes.DWORD),
                ("priority", ctypes.c_long), ("flags", wintypes.DWORD), ("name", wintypes.WCHAR * 260)]


class _MemoryCounters(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("page_faults", wintypes.DWORD), ("peak_working_set", ctypes.c_size_t),
                ("working_set", ctypes.c_size_t), ("quota_peak_paged", ctypes.c_size_t), ("quota_paged", ctypes.c_size_t),
                ("quota_peak_nonpaged", ctypes.c_size_t), ("quota_nonpaged", ctypes.c_size_t),
                ("pagefile", ctypes.c_size_t), ("peak_pagefile", ctypes.c_size_t)]


def _processes() -> list[tuple[str, int | None]]:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ProcessEntry)]
    kernel.Process32FirstW.restype = wintypes.BOOL
    kernel.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ProcessEntry)]
    kernel.Process32NextW.restype = wintypes.BOOL
    kernel.OpenProcess.argtypes, kernel.OpenProcess.restype = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], ctypes.c_void_p
    kernel.CloseHandle.argtypes, kernel.CloseHandle.restype = [ctypes.c_void_p], wintypes.BOOL
    kernel.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MemoryCounters), wintypes.DWORD]
    kernel.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)                         # TH32CS_SNAPPROCESS
    if snapshot is None or snapshot == _INVALID_HANDLE:
        raise OSError(ctypes.get_last_error(), "no process list")
    found: list[tuple[str, int | None]] = []
    try:
        entry = _ProcessEntry()
        entry.size = ctypes.sizeof(entry)
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more and len(found) < MAX_SCAN:
            memory: int | None = None
            process = kernel.OpenProcess(0x1000, False, entry.pid)               # PROCESS_QUERY_LIMITED_INFORMATION
            if process:
                try:
                    counters = _MemoryCounters()
                    counters.size = ctypes.sizeof(counters)
                    if kernel.K32GetProcessMemoryInfo(process, ctypes.byref(counters), counters.size):
                        memory = int(counters.working_set)
                finally:
                    kernel.CloseHandle(process)
            found.append((str(entry.name), memory))
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return found
