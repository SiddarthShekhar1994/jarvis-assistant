"""A record of every run (quick fixes 2026-12-06, from the OpenJarvis compare): one JSON line per Ask planner run,
agent task or standing run, so a slow or failed run is easy to find after the fact.

Each line holds only what is safe to keep: when (local time, to the second), ``kind`` ("ask", "agent", "standing"),
``what`` (a fixed code: the run's slot, mode or standing kind), ``ms``, ``turns``, ``tools`` (tool *names* the run had,
e.g. "WebSearch", or a count of tool calls for an agent task), ``tokens_in`` / ``tokens_out``, ``result`` ("ok" or the
outcome code) and ``error`` (the failure kind, "" when none). Never a prompt, an answer, a name, an address, a title
or any text the owner or a page wrote: callers pass codes and numbers only, and :func:`record` keeps only those
fields, cut to short code-like strings.

Files: ``<data dir>/traces/traces-YYYY-MM-DD.jsonl``, appended with config.open_for_append (several processes write
at once and lose nothing); files older than KEEP_DAYS (30) are deleted the first time a process writes. Nothing is
written until :func:`configure` names the data folder (the app's start does; tests never do), and a record never
raises: a run's outcome never depends on its trace.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

FOLDER = "traces"
KEEP_DAYS = 30
KINDS = ("ask", "agent", "standing")
_CODE_RE = re.compile(r"[^A-Za-z0-9_.:\-]")
_CODE_MAX = 40
_TOOLS_MAX = 40

_lock = threading.Lock()
_folder: Path | None = None
_pruned = False


def configure(data_dir: Path | None) -> None:
    """Where the traces go (``data_dir``/traces); None turns them off."""
    global _folder, _pruned
    with _lock:
        _folder = None if data_dir is None else Path(data_dir) / FOLDER
        _pruned = False


def folder() -> Path | None:
    return _folder


def _code(value: Any) -> str:
    """A short code: letters, digits and _.:- only (anything else is dropped), at most _CODE_MAX characters."""
    return _CODE_RE.sub("", str(value or ""))[:_CODE_MAX]


def _count(value: Any) -> int:
    try:
        number = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, number)


def _tools(tools: Iterable[Any] | int | None) -> list[str] | int:
    if isinstance(tools, bool) or tools is None:
        return []
    if isinstance(tools, int):
        return max(0, tools)
    names = sorted({_code(name) for name in tools if _code(name)})
    return names[:_TOOLS_MAX]


def file_for(directory: Path, day: str) -> Path:
    return Path(directory) / f"traces-{day}.jsonl"


def record(kind: str, what: str = "", *, ms: float | int = 0, turns: int = 0,
           tools: Iterable[Any] | int | None = None, tokens_in: int = 0, tokens_out: int = 0, result: str = "ok",
           error: str = "", now: float | None = None) -> bool:
    """Appends one run's line (see the module docstring). True when it was written."""
    where = _folder
    if where is None or kind not in KINDS:
        return False
    at = time.time() if now is None else now
    row = {"at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(at)), "kind": kind, "what": _code(what),
           "ms": _count(ms), "turns": _count(turns), "tools": _tools(tools), "tokens_in": _count(tokens_in),
           "tokens_out": _count(tokens_out), "result": _code(result) or "ok", "error": _code(error)}
    try:
        from .config import open_for_append

        where.mkdir(parents=True, exist_ok=True)
        _prune_once(where, at)
        with open_for_append(file_for(where, row["at"][:10])) as out:
            out.write(json.dumps(row, separators=(",", ":")) + "\n")
        return True
    except Exception as exc:  # noqa: BLE001 - a trace never changes a run
        logger.debug("Traces: a row was not written (%s)", type(exc).__name__)
        return False


def _prune_once(where: Path, now: float) -> None:
    global _pruned
    with _lock:
        if _pruned:
            return
        _pruned = True
    prune(where, now=now)


def prune(where: Path, *, keep_days: int = KEEP_DAYS, now: float | None = None) -> int:
    """Deletes trace files last written more than ``keep_days`` ago; returns how many went."""
    cutoff = (time.time() if now is None else now) - keep_days * 86400.0
    gone = 0
    for path in Path(where).glob("traces-*.jsonl"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                gone += 1
        except OSError:
            continue
    return gone


def read(where: Path | None = None, days: int = KEEP_DAYS) -> list[dict]:
    """The rows of the last ``days`` days, oldest first (for a later Activity row or an audit)."""
    where = where if where is not None else _folder
    if where is None:
        return []
    rows: list[dict] = []
    for path in sorted(Path(where).glob("traces-*.jsonl"))[-days:]:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


__all__ = ["FOLDER", "KEEP_DAYS", "KINDS", "configure", "file_for", "folder", "prune", "read", "record"]
