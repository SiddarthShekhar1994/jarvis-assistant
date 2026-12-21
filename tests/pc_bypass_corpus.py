"""The bypass corpus of tests/test_pc_policy.py: PowerShell commands (only PARSED, never run) with the decision each must get.

tests/fixtures/pc_bypass.txt holds the commands. A line ``### id kind [risk=...] [undo=...] [wrap]`` starts one: ``kind`` is one
of the decision kinds (``card`` or a refusal), ``risk`` is plain / unchecked / install (for a card; plain when left out), ``undo``
is the undo shape a card must name, and ``wrap`` asks for the wrapped variants (``wrapped``) of a refused command to be recorded
and checked too. ``<U+XXXX>`` stands for that character, so a Unicode dash or quote shows as ASCII. The paths are made up
(C:\\Users\\me\\...); the attack-shaped commands are harmless stand-ins with the same shape.

tests/fixtures/pc_bypass_parse.json.gz holds PowerShell's own parse of each command, recorded once by tests/record_pc_bypass.py (the
real parser, guard unset) and served here by ``RecordedParser``. This module also holds the made-up PC the tests run on: the job's
environment and the fake disk. Imported by tests/test_pc_policy.py and tests/record_pc_bypass.py (which must run without the tests
package: importing that sets the test guard).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parent / "fixtures"
BYPASS_FILE = FIXTURES / "pc_bypass.txt"
BYPASS_PARSE_FILE = FIXTURES / "pc_bypass_parse.json.gz"


def read_parse_data() -> dict[str, Any]:
    """The recorded parses: {"script_sha256": ..., "entries": {name: {"sha256": ..., "json" or "problem": ...}}}."""
    with gzip.open(BYPASS_PARSE_FILE, "rb") as handle:
        return json.loads(handle.read().decode("ascii"))


def write_parse_data(body: str) -> None:
    """Gzip with mtime 0 and no file name, so recording the same commands again gives the same bytes."""
    raw = body.encode("ascii")
    with open(BYPASS_PARSE_FILE, "wb") as out:
        with gzip.GzipFile(filename="", mode="wb", fileobj=out, compresslevel=9, mtime=0) as handle:
            handle.write(raw)

_MARK_RE = re.compile(r"<U\+([0-9A-Fa-f]{4,6})>")
_ID_RE = re.compile(r"[a-z0-9_]+")
KINDS = ("card", "refused_limit1", "refused_limit2", "refused_limit3", "refused_unreadable", "off_limits", "runs_later",
         "jarvis_self", "needs_admin", "refused_input", "refused_tool")
RISKS = ("plain", "unchecked", "install")


@dataclass(frozen=True)
class Row:
    id: str
    kind: str
    risk: str
    undo: str | None
    wrap: bool
    command: str


def read_bypass(path: Path = BYPASS_FILE) -> list[Row]:
    rows: list[Row] = []
    seen: set[str] = set()
    current: list[str] | None = None
    header: list[str] = []
    lines = path.read_text(encoding="ascii").split("\n")
    if lines and lines[-1] == "":
        lines.pop()

    def finish() -> None:
        if current is None:
            return
        name, kind, *extra = header
        risk, undo, wrap = "plain", None, False
        for word in extra:
            if word == "wrap":
                wrap = True
            elif word.startswith("risk="):
                risk = word[5:]
            elif word.startswith("undo="):
                undo = word[5:]
            else:
                raise ValueError(f"unknown header word {word!r} in {name}")
        if kind not in KINDS or risk not in RISKS:
            raise ValueError(f"bad header for {name}")
        command = _MARK_RE.sub(lambda match: chr(int(match.group(1), 16)), "\n".join(current))
        rows.append(Row(name, kind, risk, undo, wrap, command))

    for line in lines:
        if line.startswith("# ----"):
            continue                                         # a section divider, not part of a command
        if line.startswith("### "):
            finish()
            header = line[4:].split()
            if len(header) < 2 or not _ID_RE.fullmatch(header[0]) or header[0] in seen:
                raise ValueError(f"bad or repeated id: {line!r}")
            seen.add(header[0])
            current = []
        elif current is not None:
            current.append(line)
    finish()
    return rows


def sha(command: str) -> str:
    return hashlib.sha256(command.encode("utf-8")).hexdigest()


# What a refused command is wrapped in: a pipeline after, a pipeline before, parentheses, an argument, a script block, a first
# statement. None of them may turn a refusal into a card.
WRAPS = (
    "Get-Date | {c}",
    "{c} | Out-String",
    "({c})",
    "Write-Output ({c})",
    "Get-ChildItem C:\\Users\\me | ForEach-Object {{ {c} }}",
    "Get-Date; {c}",
    "{c}; Get-Date",
    "if ($true) {{ {c} }}",
)


def wrapped(command: str) -> list[tuple[str, str]]:
    """[(suffix, wrapped command)] for one command."""
    return [(f"w{index}", wrap.replace("{{", "\x00").replace("}}", "\x01").replace("{c}", command).replace("\x00", "{").replace("\x01", "}"))
            for index, wrap in enumerate(WRAPS, 1)]


def all_commands() -> dict[str, str]:
    """{key: command}: every row, and the wrapped variants of every row that asks for them."""
    out: dict[str, str] = {}
    for row in read_bypass():
        out[row.id] = row.command
        if row.wrap and row.kind != "card":
            for suffix, command in wrapped(row.command):
                out[f"{row.id}__{suffix}"] = command
    return out


class RecordedParser:
    """Serves the recorded parse of a command (found by its sha256): the real PowerShell parser is never started."""

    def __init__(self, entries: dict[str, dict[str, Any]]) -> None:
        self._by_sha = {entry["sha256"]: entry for entry in entries.values()}

    def parse(self, command: str):
        from briefing_reader.pcjob import parse
        entry = self._by_sha.get(sha(command))
        if entry is None:
            raise AssertionError("a command that was never recorded: run tests/record_pc_bypass.py")
        if "problem" in entry:
            raise parse.ParseProblem(entry["problem"])
        return parse.load(json.dumps(entry["json"]))

    def __repr__(self) -> str:
        return "RecordedParser()"


# ---- the made-up PC ---------------------------------------------------------------------------------------------------------

ENVIRON = {
    "USERPROFILE": "C:\\Users\\me", "APPDATA": "C:\\Users\\me\\AppData\\Roaming", "LOCALAPPDATA": "C:\\Users\\me\\AppData\\Local",
    "TEMP": "C:\\Users\\me\\AppData\\Local\\Temp", "PUBLIC": "C:\\Users\\Public", "SystemRoot": "C:\\Windows",
    "ProgramFiles": "C:\\Program Files", "ProgramData": "C:\\ProgramData", "SystemDrive": "C:",
}
JARVIS_DIRS = ("C:\\JarvisApp", "C:\\Users\\me\\AppData\\Local\\briefing-reader")
JOB_FOLDER = "C:\\Users\\me\\AppData\\Local\\briefing-reader\\pc-jobs\\job1"
FILES = {
    "C:\\Users\\me\\notes.txt": 2_000, "C:\\Users\\me\\Documents\\report.docx": 40_000, "C:\\Users\\me\\Documents\\macro.docm": 40_000,
    "C:\\Users\\me\\big.iso": 60 * 1024 * 1024, "C:\\Users\\me\\Documents\\old.txt": 10, "C:\\Users\\me\\Documents\\copy-me.txt": 10,
    "C:\\Users\\me\\Downloads\\app.msi": 5_000_000, "C:\\Users\\me\\Documents\\a.txt": 10, "C:\\Users\\me\\Documents\\b.txt": 10,
    "C:\\Users\\me\\Documents\\tool.exe": 1_000, "C:\\Users\\me\\Documents\\readme.md": 100,
}
DIRS = (
    "C:\\Users\\me", "C:\\Users\\me\\Documents", "C:\\Users\\me\\Downloads", "C:\\Users\\me\\Desktop", "C:\\Users\\me\\Backup",
    "C:\\Users\\me\\Documents\\Stuff", "C:\\Users\\me\\AppData", "C:\\Users\\me\\AppData\\Roaming", "C:\\Users\\me\\AppData\\Local",
    "C:\\Users\\me\\.ssh", "C:\\JarvisApp", "C:\\Users\\me\\project", "C:\\Users\\me\\Documents\\WindowsPowerShell",
)
JUNCTIONS = {"C:\\Users\\me\\jlink": "C:\\JarvisApp", "C:\\Users\\me\\sshlink": "C:\\Users\\me\\.ssh"}
SHORT_NAMES = {"C:\\PROGRA~1": "C:\\Program Files", "C:\\Users\\me\\DOCUME~1": "C:\\Users\\me\\Documents",
               "C:\\Users\\me\\AppData\\Local\\BRIEFI~1": "C:\\Users\\me\\AppData\\Local\\briefing-reader"}


class FakeDisk:
    """The made-up PC's disk: what exists, how big it is, where a junction leads, what an 8.3 name stands for."""

    def __init__(self) -> None:
        self.files = {_key(path): size for path, size in FILES.items()}
        self.dirs = {_key(path) for path in DIRS}
        self.junctions = {_key(path): target for path, target in JUNCTIONS.items()}

    def exists(self, path: str) -> bool:
        return _key(path) in self.files or _key(path) in self.dirs or _key(path) in self.junctions

    def isdir(self, path: str) -> bool:
        return _key(path) in self.dirs or _key(path) in self.junctions

    def size(self, path: str):
        return self.files.get(_key(path))

    def realpath(self, path: str) -> str:
        low = _key(path)
        for link, target in self.junctions.items():
            if low == link or low.startswith(link + "\\"):
                return target + path[len(link):]
        return path

    def plain_drive(self, drive: str) -> bool:
        return drive.upper() in ("C:", "D:")                  # the made-up PC has two real disks; X:, Z: ... are subst or network

    def long_path(self, path: str):
        for short, long in SHORT_NAMES.items():
            if path.casefold().startswith(short.casefold()):
                return long + path[len(short):]
        return None


def _key(path: str) -> str:
    return path.replace("/", "\\").rstrip("\\").casefold()
