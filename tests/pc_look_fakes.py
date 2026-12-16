"""A made-up PC for the look tool's tests (tests/test_pc_look.py, tests/test_pc_runner.py): ``FakeLook`` is the reader seam
(pcjob.look.LookReader) over plain tables. It records what it was asked (``calls``: the method and its argument, tests only), can
refuse, raise, or hang until released, and never touches the real PC. Every name is invented."""

from __future__ import annotations

import threading
from typing import Any

from briefing_reader.pcjob.look import Display, LookRefused, Monitor, RawEntry, RegKey, RegValue


def key_of(path: str) -> str:
    return path.replace("/", "\\").rstrip("\\").casefold()


class FakeLook:
    def __init__(self) -> None:
        self.folders: dict[str, list[RawEntry]] = {}
        self.files: dict[str, bytes] = {}
        self.keys: dict[tuple[str, tuple[str, ...]], RegKey] = {}
        self.service_rows: list[tuple[str, str]] = [("Spooler", "running"), ("Updater", "stopped")]
        self.process_rows: list[tuple[str, int | None]] = [("app.exe", 100 * 1024 * 1024), ("app.exe", 50 * 1024 * 1024),
                                                           ("tool.exe", None)]
        self.startup_rows: list[tuple[str, str, bool]] = [("Sync", "run", True), ("Helper", "folder", False)]
        self.app_rows: list[tuple[str, str]] = [("Editor", "1.2"), ("Browser", "")]
        self.task_rows: list[tuple[str, str]] = [("\\Microsoft\\Windows\\Thing", "ready"), ("\\Backup", "disabled")]
        self.display_value = Display((Monitor(1920, 1080, 60, True, 40), Monitor(1280, 720, 60, False, None)), "dark")
        self.plan = "Balanced"
        self.apps: dict[str, str] = {".pdf": "Reader", ".txt": "Notes"}
        self.refuse: dict[str, str] = {}         # a path (casefolded) a read refuses with this LookRefused reason
        self.fail = False                        # every read raises OSError
        self.garbage = False                     # every read answers with something that is not what it should be
        self.hang = threading.Event()            # when set, every read waits for ``gate``
        self.gate = threading.Event()
        self.calls: list[tuple[str, Any]] = []
        self.inside: list[Any] = []              # what ``watch`` saw while a read ran
        self.watch: Any = None                   # a callable run inside each read (a test checks a lock from there)
        self._lock = threading.Lock()

    def add_folder(self, path: str, *entries: RawEntry) -> None:
        self.folders[key_of(path)] = list(entries)

    def _enter(self, method: str, arg: Any = None) -> None:
        with self._lock:
            self.calls.append((method, arg))
        if self.watch is not None:
            self.inside.append(self.watch())
        if self.hang.is_set():
            self.gate.wait(60)
        if self.fail:
            raise OSError("a read failed")

    def count(self, method: str) -> int:
        with self._lock:
            return sum(1 for name, _ in self.calls if name == method)

    # ---- the seam ---------------------------------------------------------------------------------------------------------

    def list_folder(self, path: str) -> list[RawEntry]:
        self._enter("list_folder", path)
        return "garbage" if self.garbage else list(self.folders[key_of(path)])        # type: ignore[return-value]

    def read_head(self, path: str, size: int) -> bytes:
        self._enter("read_head", (path, size))
        if key_of(path) in self.refuse:
            raise LookRefused(self.refuse[key_of(path)])
        return "garbage" if self.garbage else self.files[key_of(path)][:size]        # type: ignore[return-value]

    def read_key(self, hive: str, parts: tuple[str, ...]) -> RegKey:
        self._enter("read_key", (hive, parts))
        return "garbage" if self.garbage else self.keys[(hive, tuple(part.casefold() for part in parts))]       # type: ignore[return-value]

    def services(self) -> list[tuple[str, str]]:
        self._enter("services")
        return list(self.service_rows)

    def processes(self) -> list[tuple[str, int | None]]:
        self._enter("processes")
        return list(self.process_rows)

    def startup(self) -> list[tuple[str, str, bool]]:
        self._enter("startup")
        return list(self.startup_rows)

    def installed_apps(self) -> list[tuple[str, str]]:
        self._enter("installed_apps")
        return list(self.app_rows)

    def scheduled_tasks(self) -> list[tuple[str, str]]:
        self._enter("scheduled_tasks")
        return list(self.task_rows)

    def display(self) -> Display:
        self._enter("display")
        return "garbage" if self.garbage else self.display_value                    # type: ignore[return-value]

    def power_plan(self) -> str:
        self._enter("power_plan")
        return self.plan

    def default_app(self, kind: str) -> str:
        self._enter("default_app", kind)
        return self.apps.get(kind, "")


def entry(name: str, *, folder: bool = False, link: bool = False, size: int = 10, modified: float = 1_700_000_000.0) -> RawEntry:
    return RawEntry(name, folder, link, 0 if folder or link else size, modified)


def value(name: str, data: Any, kind: str = "") -> RegValue:
    kind = kind or ("dword" if isinstance(data, int) else "binary" if isinstance(data, bytes) else
                    "multi_string" if isinstance(data, list) else "string")
    return RegValue(name, kind, data)
