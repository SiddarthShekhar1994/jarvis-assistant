"""Changing one true / false line of config.toml (Settings > On and off; no Qt, standard library only).

``read_bool(path, table, key)``
    The value config.toml gives ``table.key`` when it is a true / false, else None (the file, the table or the key is
    missing, or the file is not usable).

``set_bool(path, table, key, value)``
    Writes ``table.key = value`` and changes nothing else: the key's own line has only its value swapped (its indent, its
    comment and its line ending stay); a key the table lacks is added right under the table's header; a table the file
    lacks is added at the end. Every other byte of the file, comments and order included, stays as it was, so a file the
    owner edited by hand (a section removed and added again, one holding only ``enabled`` at the end) is handled as it is.
    The new text is parsed before it is written and must hold the one changed value and nothing else different; if not,
    nothing is written. The file is replaced atomically (a temporary file beside it, then ``atomic.replace``) and keeps
    its encoding (UTF-8, with or without a BOM) and its line endings; new lines end like the file's own. False when the
    file could not be changed (missing, not UTF-8, not valid TOML, a key line that is not a plain true / false, a write
    that failed); while the tests run, also when the file lies outside the temporary folder. No backup of any other
    file is made. Logs hold the table and key names and the outcome only.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
import tomllib
from pathlib import Path
from typing import Any

from . import atomic, overrides

logger = logging.getLogger(__name__)

_BOM = b"\xef\xbb\xbf"
_NAME = re.compile(r"[A-Za-z0-9_-]{1,40}")
_HEADER = re.compile(r"^[ \t]*(\[\[?)[ \t]*([^\[\]\r\n]*?)[ \t]*\]\]?[ \t]*(?:#.*)?\r?$")


def _parse(text: str) -> dict[str, Any] | None:
    try:
        return tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError):
        return None


def _load(path: Path) -> tuple[bytes, str] | None:
    """(the BOM bytes or b"", the file's text) when the file may be read here and is UTF-8, else None."""
    if not overrides.readable(path):
        return None
    try:
        data = path.read_bytes()
        bom = _BOM if data.startswith(_BOM) else b""
        return bom, data[len(bom):].decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def read_bool(path: Path | str, table: str, key: str) -> bool | None:
    """The true / false config.toml gives ``table.key``, or None (see the module docstring)."""
    found = _load(Path(path))
    doc = _parse(found[1]) if found is not None else None
    section = doc.get(table) if doc is not None else None
    value = section.get(key) if isinstance(section, dict) else None
    return value if isinstance(value, bool) else None


def _edit(text: str, table: str, key: str, value: bool) -> str | None:
    """``text`` with ``table.key`` set to ``value`` (see the module docstring), or None when the lines can't be placed."""
    word = "true" if value else "false"
    lines = text.split("\n")
    eol = "\r" if "\r\n" in text else ""
    start = end = -1                                  # the table's body: lines[start:end]
    for number, line in enumerate(lines):
        header = _HEADER.match(line)
        if header is None:
            continue
        if start >= 0:
            end = number
            break
        if header.group(1) == "[" and header.group(2) == table:
            start = number + 1
    if start >= 0:
        if end < 0:
            end = len(lines)
        pattern = re.compile(r"^([ \t]*" + re.escape(key) + r"[ \t]*=[ \t]*)(true|false)([ \t]*(?:#.*)?\r?)$")
        loose = re.compile(r"^[ \t]*" + re.escape(key) + r"[ \t]*=")
        for number in range(start, end):
            if loose.match(lines[number]):
                found = pattern.match(lines[number])
                if found is None:
                    return None                       # not a plain true / false: never guess
                lines[number] = f"{found.group(1)}{word}{found.group(3)}"
                return "\n".join(lines)
        lines.insert(start, f"{key} = {word}{eol}")   # right under the header
        return "\n".join(lines)
    if lines and lines[-1] == "":
        lines.pop()                                   # the final newline: put back below
    if lines:
        lines.append(eol)
    lines += [f"[{table}]{eol}", f"{key} = {word}{eol}", ""]
    return "\n".join(lines)


def _same_but(old: dict[str, Any], new: dict[str, Any], table: str, key: str, value: bool) -> bool:
    """``new`` is ``old`` with ``table.key`` = ``value`` and nothing else different."""
    section = new.get(table)
    if not isinstance(section, dict) or section.get(key) is not value:
        return False
    rest_old = {name: (dict(item) if isinstance(item, dict) else item) for name, item in old.items()}
    rest_new = {name: (dict(item) if isinstance(item, dict) else item) for name, item in new.items()}
    for rest in (rest_old, rest_new):
        if isinstance(rest.get(table), dict):
            rest[table].pop(key, None)
        elif table in rest:
            return False                              # [table] was something else: not ours to change
    if table in rest_new and not rest_new[table] and table not in rest_old:
        del rest_new[table]                           # (a table made just for this key)
    return rest_old == rest_new


def set_bool(path: Path | str, table: str, key: str, value: bool) -> bool:
    """Write ``table.key = value`` into config.toml at ``path`` (see the module docstring)."""
    path = Path(path)
    if not (_NAME.fullmatch(table) and _NAME.fullmatch(key)) or not isinstance(value, bool):
        return False
    found = _load(path)
    if found is None:
        logger.warning("Config: %s.%s was not changed (config.toml could not be read here)", table, key)
        return False
    bom, text = found
    old = _parse(text)
    new_text = _edit(text, table, key, value) if old is not None else None
    new = _parse(new_text) if new_text is not None else None
    if old is None or new_text is None or new is None or not _same_but(old, new, table, key, value):
        logger.warning("Config: %s.%s was not changed (config.toml was left as it is)", table, key)
        return False
    part: str | None = None
    try:
        fd, part = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
        with os.fdopen(fd, "wb") as fh:
            fh.write(bom + new_text.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        atomic.replace(part, path)
        part = None
    except OSError as exc:
        logger.warning("Config: %s.%s could not be saved (%s)", table, key, type(exc).__name__)
        return False
    finally:
        if part is not None:
            try:
                os.unlink(part)
            except OSError:
                pass
    logger.info("Config: %s.%s set to %s", table, key, "true" if value else "false")
    return True
