"""The real disk and registry of Undo (pcjob.undo; PLAN-full-access section 5): ``WinFiles`` and ``WinRegistry``. Constructing either
raises RealBackendInTests while the test guard is on; the tests run the module functions on files made in a temp folder, and use a
pretend registry (tests/pc_undo_fakes.py: FakeRegistry) - nothing in the tests ever writes the real registry. Logs: nothing here
logs a path, a key, a name or a value.

A file is opened as itself, never through a link: FILE_FLAG_OPEN_REPARSE_POINT (a link is not followed, and is refused), a folder, a
device, a file on a network or removable drive, an online-only file (reading it would download it), a file with more than one hard
link (the same bytes under another name, perhaps a closed place's) and a file whose final path is not the path that was judged (a
junction changed after the judgement) all raise FileRefused, and nothing is read or written through them.

Putting a file's bytes back: the folder it is in is opened as itself and HELD (no FILE_SHARE_DELETE: neither it nor a folder above it
can be renamed or swapped for a junction while it is held) after its final path was compared with the judged one; only then is the
temporary file made in it. A file that is there is replaced with ReplaceFileW, which keeps its other streams (the mark of the web),
its attributes, its access rights and its creation time; when nothing is there the temporary file is renamed into place. A change
that a timed-out Undo had not made yet is not made (``undo.cancelled``): the seams look just before the one call that changes.

The registry is HKCU only, in the 64-bit view (KEY_WOW64_64KEY). Every key on the way is opened as itself (REG_OPTION_OPEN_LINK),
one that is a registry link is refused, and a value is read with its exact type: a type that can't be put back exactly (REG_LINK,
a resource list ...) is refused.
"""

from __future__ import annotations

import ctypes
import msvcrt
import ntpath
import os
import secrets
from ctypes import wintypes
from typing import Any

from ..desktop.backend import RealBackendInTests, real_backend_blocked
from . import look_win as lw
from .undo import Facts, FileRefused, RegData, RegistryRefused, Seams, TimedOut, cancelled

_TEMP_SUFFIX = ".jarvis-tmp"
_SHARE_NO_DELETE = 0x3                         # FILE_SHARE_READ | FILE_SHARE_WRITE: nobody can rename or delete what is held
_ERROR_NOT_FOUND = (2, 3)                      # ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND


def _blocked() -> None:
    if real_backend_blocked():
        raise RealBackendInTests("the real disk and registry of Undo never run while the tests run")


# ---- files ---------------------------------------------------------------------------------------------------------------

def _open(path: str, share: int = lw._SHARE_ALL) -> tuple[int, Facts]:
    """The item at ``path`` opened as itself: a file descriptor (it owns the handle; the caller closes it) and its facts - the
    volume, the file id, the size and the time of last change are the ones the desktop backend reports (``os.fstat``), so an
    identity made from them is the Recycle Bin's own. FileRefused for what is not a plain local item (see the module doc), OSError
    (FileNotFoundError ...) when it can't be opened."""
    kernel = lw._kernel()
    handle = kernel.CreateFileW(path, lw._GENERIC_READ, share, None, lw._OPEN_EXISTING,
                                lw._FILE_FLAG_OPEN_REPARSE_POINT | lw._FILE_FLAG_BACKUP_SEMANTICS, None)
    if handle is None or handle == lw._INVALID_HANDLE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY)          # the descriptor owns the handle from here
    except OSError:
        kernel.CloseHandle(handle)
        raise
    try:
        if kernel.GetFileType(handle) != lw._FILE_TYPE_DISK:
            raise FileRefused("device")
        info = lw._ByHandleInfo()
        if not kernel.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if info.attributes & lw._FILE_ATTRIBUTE_REPARSE_POINT:
            raise FileRefused("link")
        if info.attributes & (lw._FILE_ATTRIBUTE_OFFLINE | lw._FILE_ATTRIBUTE_RECALL_ON_OPEN | lw._FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS):
            raise FileRefused("cloud")
        is_dir = bool(info.attributes & lw._FILE_ATTRIBUTE_DIRECTORY)
        if info.links > 1 and not is_dir:
            raise FileRefused("hardlink")
        buffer = ctypes.create_unicode_buffer(32768)
        got = kernel.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
        if not 0 < got < len(buffer) or not lw._same_path(buffer.value, path):
            raise FileRefused("not_that_file")
        opened = buffer.value[4:] if buffer.value.startswith("\\\\?\\") else buffer.value
        if len(opened) < 3 or opened[1] != ":" or kernel.GetDriveTypeW(opened[:3]) != lw._DRIVE_FIXED:
            raise FileRefused("drive")
        stat_ = os.fstat(descriptor)
        facts = Facts(is_dir, 0 if is_dir else (int(info.size_high) << 32) | int(info.size_low), int(stat_.st_mtime_ns),
                      int(stat_.st_dev), int(stat_.st_ino))
        return descriptor, facts
    except BaseException:
        os.close(descriptor)
        raise


def inspect_of(path: str) -> Facts | None:
    """The facts of what is at ``path`` (the real path that was judged); None when nothing is there. See the module doc."""
    try:
        descriptor, facts = _open(path)
    except FileNotFoundError:
        return None
    os.close(descriptor)
    return facts


def read_of(path: str, cap: int) -> tuple[Facts, bytes]:
    """The facts and the whole content of the file at ``path`` (one open: what is read is what was asked about)."""
    descriptor, facts = _open(path)
    if facts.is_dir or facts.size > cap:
        os.close(descriptor)
        raise FileRefused("folder" if facts.is_dir else "too_big")
    with os.fdopen(descriptor, "rb") as opened:
        data = opened.read(cap + 1)
    if len(data) > cap:
        raise FileRefused("too_big")
    return facts, data


def names_of(path: str, limit: int) -> list[str] | None:
    """The names directly in the folder ``path`` (the folder itself is opened as itself first); None when there are more than ``limit``."""
    descriptor, facts = _open(path)
    os.close(descriptor)
    if not facts.is_dir:
        raise FileRefused("folder")
    found: list[str] = []
    with os.scandir(path) as listing:
        for entry in listing:
            found.append(entry.name)
            if len(found) > limit:
                return None
    return found


def tree_of(path: str, limit: int) -> list[tuple[str, int, int]] | None:
    """Everything under the folder ``path`` as (name relative to it, size, time of last change): a folder's size and time are 0, a
    link is -1 and is not entered. None when there are more than ``limit`` entries. The folder itself is opened as itself first."""
    descriptor, facts = _open(path)
    os.close(descriptor)
    if not facts.is_dir:
        raise FileRefused("folder")
    rows: list[tuple[str, int, int]] = []
    pending = [("", path)]
    while pending:
        prefix, folder = pending.pop()
        with os.scandir(folder) as listing:
            for entry in listing:
                name = prefix + entry.name
                if entry.is_symlink() or entry.is_junction():
                    rows.append((name, -1, 0))
                elif entry.is_dir(follow_symlinks=False):
                    rows.append((name + "\\", 0, 0))
                    pending.append((name + "\\", entry.path))
                else:
                    info = entry.stat(follow_symlinks=False)
                    rows.append((name, int(info.st_size), int(info.st_mtime_ns)))
                if len(rows) > limit:
                    return None
    return rows


def _replace_file(path: str, temporary: str) -> None:
    """``temporary`` over the file ``path`` with ReplaceFileW: the file keeps its other streams, attributes, access rights and
    creation time. OSError (with the Windows error) when it can't; FileNotFoundError when ``path`` is not there."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.ReplaceFileW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p,
                                    ctypes.c_void_p]
    kernel.ReplaceFileW.restype = wintypes.BOOL
    if not kernel.ReplaceFileW(path, temporary, None, 0, None, None):
        error = ctypes.get_last_error()
        if error in _ERROR_NOT_FOUND and not os.path.lexists(path):
            raise FileNotFoundError(2, "not there", path)
        raise ctypes.WinError(error)


def _stop_if_cancelled() -> None:
    if cancelled():
        raise TimedOut()


def replace_bytes_of(path: str, data: bytes) -> None:
    """``path`` made to hold ``data`` (see the module doc): the folder it is in is opened as itself, compared with the judged
    one and held; the bytes are written to a temporary file in it and flushed to disk; then the file that is there is replaced
    with ReplaceFileW (its streams, attributes and access rights stay), or - when nothing is there - the temporary file is
    renamed into place. The temporary file is removed when anything fails. TimedOut when the Undo was cancelled meanwhile."""
    held, _facts = _open(ntpath.dirname(path), _SHARE_NO_DELETE)
    try:
        temporary = f"{path}.{secrets.token_hex(4)}{_TEMP_SUFFIX}"
        try:
            with open(temporary, "xb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            _stop_if_cancelled()
            try:
                _replace_file(path, temporary)
            except FileNotFoundError:
                os.replace(temporary, path)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
    finally:
        os.close(held)


def rename_of(source: str, target: str) -> None:
    """Move ``source`` to ``target``: Windows' rename, which never goes over anything (FileExistsError). TimedOut when the Undo was
    cancelled meanwhile."""
    _stop_if_cancelled()
    os.rename(source, target)


class WinFiles:
    """The real disk (see the module docs)."""

    def __init__(self) -> None:
        _blocked()

    def inspect(self, path: str) -> Facts | None:
        _blocked()
        return inspect_of(path)

    def read(self, path: str, cap: int) -> tuple[Facts, bytes]:
        _blocked()
        return read_of(path, int(cap))

    def names(self, path: str, limit: int) -> list[str] | None:
        _blocked()
        return names_of(path, int(limit))

    def replace_bytes(self, path: str, data: bytes) -> None:
        _blocked()
        replace_bytes_of(path, data)

    def rename(self, source: str, target: str) -> None:
        _blocked()
        rename_of(source, target)

    def tree(self, path: str, limit: int) -> list[tuple[str, int, int]] | None:
        _blocked()
        return tree_of(path, int(limit))


# ---- the registry --------------------------------------------------------------------------------------------------------

def _kinds() -> dict[int, str]:
    import winreg

    return {winreg.REG_SZ: "string", winreg.REG_EXPAND_SZ: "expand_string", winreg.REG_MULTI_SZ: "multi_string",
            winreg.REG_DWORD: "dword", winreg.REG_QWORD: "qword", winreg.REG_BINARY: "binary", winreg.REG_NONE: "none"}


def data_of(kind: int, data: Any) -> RegData:
    """A value as winreg read it (its type number and data) in Undo's words; RegistryRefused for a type that can't be put back exactly."""
    word = _kinds().get(kind)
    if word is None:
        raise RegistryRefused("type")
    if word in ("binary", "none"):
        return RegData(word, b"" if data is None else bytes(data))
    if word == "multi_string":
        return RegData(word, [] if data is None else list(data))
    return RegData(word, data)


def _opened(parts: tuple[str, ...], write: bool, create: bool) -> list[Any]:
    """The keys down to ``parts`` in HKCU (64-bit view), each opened as itself; the last is the key. FileNotFoundError when a key is
    not there (and ``create`` is off); RegistryRefused for a key that is a link. The caller closes them all."""
    import winreg

    access = winreg.KEY_READ | winreg.KEY_WOW64_64KEY | (winreg.KEY_WRITE if write else 0)
    opened: list[Any] = []
    try:
        current: Any = winreg.HKEY_CURRENT_USER
        for part in parts or ("",):
            try:
                nxt = winreg.OpenKey(current, part, lw._REG_OPTION_OPEN_LINK, access)
            except FileNotFoundError:
                if not create:
                    raise
                nxt = winreg.CreateKeyEx(current, part, 0, access)
            opened.append(nxt)
            try:
                winreg.QueryValueEx(nxt, "SymbolicLinkValue")
            except FileNotFoundError:
                pass
            else:
                raise RegistryRefused("link")
            current = nxt
        return opened
    except BaseException:
        for key in reversed(opened):
            key.Close()
        raise


class WinRegistry:
    """HKCU in the 64-bit view (see the module docs)."""

    def __init__(self) -> None:
        _blocked()

    def key_exists(self, parts: tuple[str, ...]) -> bool:
        _blocked()
        try:
            opened = _opened(parts, False, False)
        except FileNotFoundError:
            return False
        for key in reversed(opened):
            key.Close()
        return True

    def read_value(self, parts: tuple[str, ...], name: str) -> RegData | None:
        _blocked()
        import winreg

        opened = _opened(parts, False, False)
        try:
            try:
                data, kind = winreg.QueryValueEx(opened[-1], name)
            except FileNotFoundError:
                return None
            return data_of(kind, data)
        finally:
            for key in reversed(opened):
                key.Close()

    def write_value(self, parts: tuple[str, ...], name: str, value: RegData) -> None:
        _blocked()
        import winreg

        number = next((each for each, word in _kinds().items() if word == value.kind), None)
        if number is None:
            raise RegistryRefused("type")
        opened = _opened(parts, True, True)
        try:
            _stop_if_cancelled()
            winreg.SetValueEx(opened[-1], name, 0, number, value.data)
        finally:
            for key in reversed(opened):
                key.Close()

    def delete_value(self, parts: tuple[str, ...], name: str) -> None:
        _blocked()
        import winreg

        opened = _opened(parts, True, False)
        try:
            _stop_if_cancelled()
            try:
                winreg.DeleteValue(opened[-1], name)
            except FileNotFoundError:
                pass
        finally:
            for key in reversed(opened):
                key.Close()


# ---- all of it ------------------------------------------------------------------------------------------------------------

def real_seams() -> Seams:
    """The app's seams: the real disk, the real registry and the real Recycle Bin (desktop.recycle over the real desktop backend).
    RealBackendInTests while the tests run: a test passes its own pretend ones."""
    from ..desktop.backend import Win32Backend
    from ..desktop.recycle import RecycleBin, Win32RecycleBin

    files, registry = WinFiles(), WinRegistry()
    return Seams(files, registry, RecycleBin(Win32Backend(), Win32RecycleBin()))
