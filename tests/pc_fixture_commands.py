"""Reads tests/fixtures/pc_commands.txt (the PowerShell commands the pcjob tests only PARSE, never run).

Format: a line ``### id`` starts a command; the lines up to the next header are the command (no line break after
its last line). ``<U+XXXX>`` stands for that character, so a Unicode dash or quote, a CR or a tab shows in the file as ASCII.
Lines before the first header are notes. Imported by tests/test_pc_parse.py and by tests/record_pc_parse.py (which
must run without the tests package: importing it sets the test guard).
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures"
COMMANDS_FILE = FIXTURES / "pc_commands.txt"
PARSE_FILE = FIXTURES / "pc_parse.json"

_MARK_RE = re.compile(r"<U\+([0-9A-Fa-f]{4,6})>")
_ID_RE = re.compile(r"[a-z0-9_]+")


def read_commands(path: Path = COMMANDS_FILE) -> dict[str, str]:
    """{id: command}, in file order."""
    commands: dict[str, list[str]] = {}
    current: list[str] | None = None
    lines_in_file = path.read_text(encoding="ascii").split("\n")
    if lines_in_file and lines_in_file[-1] == "":
        lines_in_file.pop()                   # the file's last line break
    for line in lines_in_file:
        if line.startswith("### "):
            name = line[4:].strip()
            if not _ID_RE.fullmatch(name) or name in commands:
                raise ValueError(f"bad or repeated fixture id: {name!r}")
            current = commands[name] = []
        elif current is not None:
            current.append(line)
    out = {}
    for name, lines in commands.items():
        out[name] = _MARK_RE.sub(lambda match: chr(int(match.group(1), 16)), "\n".join(lines))
    return out


def command_sha256(command: str) -> str:
    return hashlib.sha256(command.encode("utf-8")).hexdigest()
