"""A made-up registry and disk for Undo's tests (tests/test_pc_undo.py): ``FakeRegistry`` is pcjob.undo.Registry over plain tables (it
never touches the real registry), ``PretendFiles`` is pcjob.undo.Files over a FakeDesktopBackend's pretend disk: pretend paths
("C:\\Users\\me\\Documents\\a.txt") become real ones inside the backend's temporary folder, and the REAL file code of
pcjob.undo_win runs on them there (a file opened as itself, hard links, junctions, the temporary file and the rename). Every call is
recorded, and either can be made to fail or hang. Every name is invented."""

from __future__ import annotations

import threading
from typing import Any

from briefing_reader.pcjob import undo_win
from briefing_reader.pcjob.undo import Facts, RegData, RegistryRefused, TimedOut, cancelled


def _key(parts: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(part.casefold() for part in parts)


class FakeRegistry:
    """HKCU, in tables: ``keys`` (casefolded names), ``values`` ((key, name casefolded) -> RegData), ``links`` (a key that is a registry
    link), ``unknown`` ((key, name) of a value of a type that can't be put back)."""

    def __init__(self) -> None:
        self.keys: set[tuple[str, ...]] = set()
        self.values: dict[tuple[tuple[str, ...], str], RegData] = {}
        self.links: set[tuple[str, ...]] = set()
        self.unknown: set[tuple[tuple[str, ...], str]] = set()
        self.calls: list[tuple[str, Any]] = []
        self.fail_write: BaseException | None = None
        self.hang = threading.Event()
        self.gate = threading.Event()

    # ---- a test's own setup ---------------------------------------------------------------------------------------

    def add_key(self, *parts: str) -> None:
        for size in range(1, len(parts) + 1):
            self.keys.add(_key(parts[:size]))

    def put(self, parts: tuple[str, ...], name: str, kind: str, data: Any) -> None:
        self.add_key(*parts)
        self.values[(_key(parts), name.casefold())] = RegData(kind, data)

    def get(self, parts: tuple[str, ...], name: str) -> RegData | None:
        return self.values.get((_key(parts), name.casefold()))

    # ---- pcjob.undo.Registry --------------------------------------------------------------------------------------

    def _enter(self, method: str, parts: tuple[str, ...], name: str | None = None) -> None:
        self.calls.append((method, (parts, name)))
        if self.hang.is_set():
            self.gate.wait(60)
        key = _key(parts)
        if any(key[:size] in self.links for size in range(1, len(key) + 1)):
            raise RegistryRefused("link")

    def key_exists(self, parts: tuple[str, ...]) -> bool:
        self._enter("key_exists", parts)
        return _key(parts) in self.keys or not parts

    def read_value(self, parts: tuple[str, ...], name: str) -> RegData | None:
        self._enter("read_value", parts, name)
        if (_key(parts), name.casefold()) in self.unknown:
            raise RegistryRefused("type")
        return self.values.get((_key(parts), name.casefold()))

    def write_value(self, parts: tuple[str, ...], name: str, value: RegData) -> None:
        self._enter("write_value", parts, name)
        if cancelled():                          # as the real seam: a timed-out Undo changes nothing more
            raise TimedOut()
        if self.fail_write is not None:
            raise self.fail_write
        self.add_key(*parts)
        self.values[(_key(parts), name.casefold())] = value

    def delete_value(self, parts: tuple[str, ...], name: str) -> None:
        self._enter("delete_value", parts, name)
        if cancelled():
            raise TimedOut()
        if self.fail_write is not None:
            raise self.fail_write
        self.values.pop((_key(parts), name.casefold()), None)

    def count(self, method: str) -> int:
        return sum(1 for each, _ in self.calls if each == method)


class PretendFiles:
    """pcjob.undo.Files over the pretend disk of ``fake`` (a tests.desktop_fakes.FakeDesktopBackend)."""

    def __init__(self, fake: Any) -> None:
        self.fake = fake
        self.calls: list[tuple[str, str]] = []
        self.fail_replace: BaseException | None = None
        self.fail_rename: BaseException | None = None
        self.hang = threading.Event()
        self.gate = threading.Event()
        self.on_call: Any = None                 # a test's hook, run before each call (a swap while the card waits)

    def _enter(self, method: str, path: str) -> str:
        self.calls.append((method, path))
        if self.on_call is not None:
            self.on_call(method, path)
        if self.hang.is_set():
            self.gate.wait(60)
        return self.fake.real(path)

    def inspect(self, path: str) -> Facts | None:
        return undo_win.inspect_of(self._enter("inspect", path))

    def read(self, path: str, cap: int) -> tuple[Facts, bytes]:
        return undo_win.read_of(self._enter("read", path), cap)

    def names(self, path: str, limit: int) -> list[str] | None:
        return undo_win.names_of(self._enter("names", path), limit)

    def tree(self, path: str, limit: int) -> list[tuple[str, int, int]] | None:
        return undo_win.tree_of(self._enter("tree", path), limit)

    def replace_bytes(self, path: str, data: bytes) -> None:
        real = self._enter("replace_bytes", path)
        if self.fail_replace is not None:
            raise self.fail_replace
        undo_win.replace_bytes_of(real, data)

    def rename(self, source: str, target: str) -> None:
        real = self._enter("rename", source)
        if self.fail_rename is not None:
            raise self.fail_rename
        undo_win.rename_of(real, self.fake.real(target))

    def count(self, method: str) -> int:
        return sum(1 for each, _ in self.calls if each == method)
