"""The recycle tool of a PC job (PLAN-full-access sections 4 and 5; BRIEF pc-6 item 4): ``mcp__jarvis__recycle`` with
``{"paths": [...]}`` is how Claude deletes. A PC job never deletes for good (``Remove-Item`` is refused, a hard limit); this tool
moves files and folders to the Recycle Bin, and Jarvis makes the card itself inside the call: the owner sees every path and has
one button for the lot, with the same queue, the same one-command-at-a-time rule, the same answer words and the same time-out as
a command's card (pcjob.runner).

    listing()               the MCP tool: one tool, ``paths`` a list of 1 to 20 full paths
    parse(args)             the paths, or None for anything that is not exactly that
    decision(paths, shown)  the card's Decision (undo shape "recycle"; ``targets`` Claude's own texts, ``detail`` the paths as Jarvis
                            judged them, one to a line)

Judging, saving what is needed to undo it, and the move itself are pcjob.undo's ``Recycle`` shape: every path is judged by the
policy's write rules (a folder as a moved folder) and by the Recycle Bin's own checks, one bad path refuses the whole call, the
identity of each is taken when the card is made and checked again at the click and by the bin right before its call. The answers
Claude gets are the fixed sentences below (a count at most, never a path); a log carries counts and fixed words only.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from ..ask.cli import AGENT_TOOL_PREFIX
from . import decision as dec
from .undo import MAX_RECYCLE

TOOL_NAME = "recycle"
TOOL = f"{AGENT_TOOL_PREFIX}{TOOL_NAME}"
MAX_PATHS = MAX_RECYCLE
MAX_PATH_CHARS = 1024
DESCRIPTION = ("Move files or folders to the Recycle Bin. Use it for every delete: a PC job never deletes for good and Remove-Item is "
               "refused. Give full paths, 1 to 20, of files or folders that exist. The owner is asked first, sees every path, and can "
               "undo it. One path Jarvis cannot move refuses the whole call and nothing is moved.")

BAD_INPUT_TEXT = ("Jarvis didn't understand that. Send {\"paths\": [...]}: one to 20 full paths of files or folders, nothing else.")
REFUSED_TEXT = ("Jarvis can't move one of those to the Recycle Bin (it is not a full path of a file or folder that is there, or it is a "
                "place, a link or a type Jarvis never touches, or the Recycle Bin is off, too small or not on that drive). Nothing was "
                "moved. Don't try another way.")
JOURNAL_TEXT = "Jarvis couldn't save what it needs to undo this, so nothing was moved."
ENDED_TEXT = "The job was stopped."


def listing() -> dict[str, Any]:
    """The MCP tool."""
    return {"name": TOOL_NAME, "description": DESCRIPTION,
            "inputSchema": {"type": "object",
                            "properties": {"paths": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": MAX_PATHS}},
                            "required": ["paths"], "additionalProperties": False}}


def parse(args: Any) -> tuple[str, ...] | None:
    """The paths of a call: exactly ``{"paths": [text, ...]}`` with 1 to 20 non-empty texts of at most 1024 characters, each given once
    (any other shape is None)."""
    if not isinstance(args, Mapping) or set(args) != {"paths"}:
        return None
    paths = args["paths"]
    if not isinstance(paths, (list, tuple)) or not 1 <= len(paths) <= MAX_PATHS:
        return None
    if not all(isinstance(each, str) and each.strip() and len(each) <= MAX_PATH_CHARS for each in paths):
        return None
    if len({each.casefold() for each in paths}) != len(paths):
        return None
    return tuple(paths)


def draft(paths: tuple[str, ...]) -> dec.Decision:
    """The call as a Decision, before anything is judged (what ``PcUndo.prepare`` reads: the shape and the targets)."""
    return dec.Decision(verdict=dec.CARD, kind=dec.K_CARD, risk=dec.RISK_PLAIN, what="", detail="", undo_shape=dec.U_RECYCLE,
                        targets=tuple(paths))


def decision(paths: tuple[str, ...], shown: tuple[str, ...]) -> dec.Decision:
    """The card's Decision: Jarvis's own line, and every path as Jarvis judged it (``shown``), one to a line."""
    count = len(shown)
    what = f"Moves {count} item{'s' if count != 1 else ''} to the Recycle Bin (nothing is deleted for good)"
    return replace(draft(paths), what=what, detail="\n".join(shown))


def moved_text(count: int) -> str:
    return f"Moved {count} item{'s' if count != 1 else ''} to the Recycle Bin. The owner can undo it."


def stopped_text(done: int, total: int, reason: str) -> str:
    if reason == "not_recycled":                     # the shell finished the call with no new item in the bin: it may have deleted it
        return (f"Moved {done} of {total} items to the Recycle Bin. One item could not be put in the Recycle Bin and may be gone for "
                "good: Jarvis cannot bring it back. The rest were not moved. Don't try another way.")
    word = reason if reason.replace("_", "").isalnum() else "other"
    return (f"Moved {done} of {total} items to the Recycle Bin, then stopped ({word}). The rest were not moved. Don't try another "
            "way.")


def still_moving_text(done: int, total: int) -> str:
    """The time ran out with one call to the Recycle Bin still going: Claude is told so, and that nothing more will be moved."""
    return (f"Moved {done} of {total} items to the Recycle Bin so far. The time ran out while one item was still being moved, and it may "
            "still end up in the Recycle Bin. Nothing more will be moved. Don't try another way.")
