"""The no-repeat guard: a task that makes the same call again and again is told so once, then stopped. No Qt, no model,
nothing logged.

    RepeatGuard(goal)                its words count for one thing: how many times the owner asked for something
        before(tool, args, ctx)  -> (key, verdict)   right before a call is made. HOLD: a change made too often already is not
                                     made, and the model hears why; STOP: it was told, and asked again
        after(key, tool, result) -> verdict          what the call came to. TELL: the result goes back with TELL_TEXT under
                                     it; STOP: the task ends as partly done
        dropped(key)                 the call was not made after all (held, or it waits for the owner's click)
        owner_spoke(words)           the owner clicked, answered or typed: every count starts again
    call_key(tool, args, ctx)        what makes two calls the same: spaces, capitals, order, a spoken line and a page's number
                                     or address aside

Two rules, for what a call does.

READING (a search, a page, a list, a file; and the plan and spoken lines). Never refused here. A call is NEWS when this
run has not had that very result from that very call before; news clears the counts. So reading on, a page that is still
changing and something polled that really changes never count, whatever they are asked. With no news between, the same
result a third time tells the model, and a fifth ends it: one call, two calls in turn, or a round of any length, for
only the news counts, not the order. A page that says it is still loading gets more of both.

CHANGING (a click, typing, a choice, a press, a card, an open, a PC control, a file written). Stricter: it counts by the
call alone, whatever it came back with, and nothing read elsewhere clears it. Twice is allowed; the third is not made
until the page has been looked at and showed something else, and then twice more, CHANGED_LIMIT in all. A page where only
a clock or a counter moves is "something else" but not a new page: only NEW_WORDS new words on it start the count again.
As often as the owner's own words ask ("click it six times") is always allowed; a plain number of theirs ("8 tickets",
"skip three songs") lifts CHANGED_LIMIT and counts for the PC's controls. A look counts for the controls of that page
alone. A control is known by its page, its role
and its name, so a page that renumbers its controls each time hides nothing; two controls of one name in one list are
told apart by their ref.

The honest limit: a page that invents new words at every click looks new each time; the task's own caps (turns, minutes,
page actions) ask the owner then. The idea (say so once, then stop) is Open Ultron's loop guard's; no code of it is here.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections import Counter
from collections.abc import Mapping
from typing import Any

from ..ask.research import normalize_url
from ..format_chars import drop_invisible
from . import drive
from .tools import (ADDRESS_FIELDS, BAD_INPUT, TIER_CARD, TIER_DRIVE, TIER_END, TIER_INSTANT, TIER_SHOW, TIER_WAIT, RunContext,
                    Tool, ToolResult)

GO, TELL, HOLD, STOP = "", "tell", "hold", "stop"
READ_TELL, READ_STOP = 2, 4           # repeats after the first with no news between: told at the third, ended at the fifth
LOADING_MORE = 4                      # ... and this many more of each while the page says it is still loading
CHANGE_LIMIT = 2                      # one change this often with nothing seen to come of it; the next is not made
CHANGED_LIMIT = 5                     # ... in all, with the page seen to change a little in between
OWNER_TIMES_MAX = 30                  # ... or as often as the owner asked, up to this
NEW_WORDS = 3                         # words this run had not seen on a page: that is a new page
MAX_TELLS = 2                         # a task is told this often in all (one loop, then another); the next one ends it

# Changes by their name; the rest of a drive tool's calls only look or move about.
_DRIVE_CHANGES = frozenset({"type_text", "choose", "click", "press"})
_DRIVE_LOOKS = frozenset({"list_controls", "look_at_page", "read_more"})      # what shows whether a click did anything
_ADDRESS_RE = re.compile(r"^Address: (\S+)", re.MULTILINE)                     # the page a look was of (tools' own row)
_SEARCHES = {"web_search": "query", "mail_search": "words", "files_find": "words"}    # words in any order
_MARK_ID_RE = re.compile(r' id="[0-9a-f]{8}"')                                # untrusted()'s random mark
_BLOCK_RE = re.compile(r'<untrusted source="[^"]*" id="([0-9a-f]{8})">\n(.*?)\n</untrusted id="\1">', re.DOTALL)
_WORD_RE = re.compile(r"[^\W\d_]{2,}")
_DIGITS_RE = re.compile(r"\d+")
_NUMBERS = {word: number for number, word in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), start=1)}
_NUMBER_RE = re.compile(rf"(?<![:.$\w])(\d{{1,3}}|{'|'.join(_NUMBERS)})\b(?![:.]\d)", re.IGNORECASE)
_TIMES_RE = re.compile(rf"\b(\d{{1,3}}|{'|'.join(_NUMBERS)})\s*(?:more\s+)?(?:times|clicks|x)\b", re.IGNORECASE)

TELL_TEXT = ("(Jarvis: you have made this same call several times and nothing new came of it. Do not make it again. Try "
             "something different, or call finish and say honestly how far you got: partial or failed is a fine answer.)")
HOLD_TEXT = ("That call was not made: you have made it several times already and Jarvis has seen nothing new come of it. "
             "Look at what is there now, try something different, or call finish and say honestly how far you got: partial or "
             "failed is a fine answer. Asked for again just the same, the task ends.")
STOP_TEXT = ("The task is stopping: it kept repeating the same step. Call finish now with outcome partial: what you did, "
             "what you produced and what is left. Call nothing else.")
STOP_AT_A_WAIT_TEXT = ("That call was not made: it repeats what you have done already, and the owner has something on their "
                       "screen. End your turn now with one short sentence; what they decide is your next message.")


def untrusted_text(text: str) -> str:
    """Only what others wrote in a tool's result: the insides of its untrusted blocks."""
    return "\n".join(match[2] for match in _BLOCK_RE.finditer(text or ""))


def owner_times(words: str) -> int:
    """How many times the owner asked for something ("five times", "12 clicks"): the largest named, 0 for none."""
    named = [int(found) if found.isdecimal() else _NUMBERS[found.casefold()] for found in _TIMES_RE.findall(words or "")]
    return min(max(named, default=0), OWNER_TIMES_MAX)


def owner_number(words: str) -> int:
    """The largest plain number of theirs up to OWNER_TIMES_MAX (no time of day, no price): 0 for none."""
    named = (int(found) if found.isdecimal() else _NUMBERS[found.casefold()] for found in _NUMBER_RE.findall(words or ""))
    return max((number for number in named if number <= OWNER_TIMES_MAX), default=0)


def _changes(tool: Tool) -> bool:
    if tool.tier == TIER_DRIVE:
        return tool.name in _DRIVE_CHANGES
    return tool.tier in (TIER_CARD, TIER_INSTANT) or tool.name == "write_file"


def _plain(value: Any) -> Any:
    """``value`` with nothing in it that is only a way of writing it: spaces, capitals, what no one can see, the order
    of a list."""
    if isinstance(value, str):
        return " ".join(drop_invisible(value).split()).casefold()
    if isinstance(value, Mapping):
        return {str(name): _plain(inner) for name, inner in value.items()}
    if isinstance(value, (list, tuple)):
        return sorted((_plain(inner) for inner in value), key=lambda inner: json.dumps(inner, sort_keys=True, default=str))
    return value


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode("utf-8", "replace")).hexdigest()


def _page(args: Any, ctx: RunContext) -> str:
    """The address of the page a drive call's control is on, "" when it is not known."""
    session = ctx.web if isinstance(ctx.web, drive.DriveSession) else None
    ref = args.get("ref") if isinstance(args, Mapping) else None
    address = session.known_as(ref)[0] if session is not None else ""
    return normalize_url(address) if address else ""


def _control(ref: Any, ctx: RunContext) -> list[Any]:
    """The control ``ref`` is, as a person would know it: its page, role and name; and its ref when others there share
    both. The ref alone when it is not in the list."""
    session = ctx.web if isinstance(ctx.web, drive.DriveSession) else None
    address, role, name, alone = session.known_as(ref) if session is not None else ("", "", "", False)
    if not role:
        return ["ref", _plain(ref)]
    return [normalize_url(address), role, _plain(name), "" if alone and name else _plain(ref)]


def call_key(tool: Tool, args: Any, ctx: RunContext) -> str:
    """See the module docs. A digest: it holds none of the call's words."""
    if not isinstance(args, Mapping):
        return _digest([tool.name, _plain(args)])
    # A spoken line is no part of what it does, and what is left at nothing is as good as not there.
    rest = {name: value for name, value in args.items() if name != "line" and value not in (None, False, "")}
    field = ADDRESS_FIELDS.get(tool.name)
    if tool.name == "open_page" and "number" in rest and ctx.web is not None:
        rest["url"] = ctx.web.book.address(rest.pop("number")) or args["number"]
    if field in rest and isinstance(rest[field], str):
        rest[field] = normalize_url(drop_invisible(rest[field]))
    words = _SEARCHES.get(tool.name)
    if words in rest and isinstance(rest[words], str):
        rest[words] = sorted(re.findall(r"\w+", _plain(rest[words])))
    if tool.tier == TIER_DRIVE and "ref" in rest:
        rest["ref"] = _control(rest["ref"], ctx)
    if tool.name == "write_file" and isinstance(rest.get("text"), str):       # its spaces may be the point (YAML, CSV)
        rest["text"] = _digest([line.rstrip() for line in rest["text"].splitlines()])
    return _digest([tool.name, _plain(rest)])


def _outcome(result: ToolResult) -> str:
    """What a call came to, its random marks aside; in Jarvis's own refusals a number of seconds is no news."""
    text = _MARK_ID_RE.sub("", result.text or "")
    if result.is_error:
        text = _DIGITS_RE.sub("#", text)
    return _digest([result.is_error, result.code, text, [body for body, _kind in result.pictures]])


class _Change:
    """One change, by its call: how often it was made, and what was seen of it since."""

    def __init__(self, page: str | None) -> None:
        self.page = page                  # the page its control is on; None: it is no page's (a card, a file, the PC)
        self.made = 0
        self.unseen = 0                   # ... since the page was last seen to change
        self.told = False


class RepeatGuard:
    """See the module docs. Thread-safe: tool calls may come side by side, and two of one kind count as two."""

    def __init__(self, goal: str = "") -> None:
        self._lock = threading.Lock()
        self._times, self._number = owner_times(goal), owner_number(goal)
        self._had: set[tuple[str, str]] = set()          # every (call, what it came to) of this run
        self._stale: Counter[tuple[str, str]] = Counter()     # ... had again since the last news
        self._streak_told = False
        self._changes: dict[str, _Change] = {}
        self._page_words: set[str] = set()
        self._shown: dict[tuple[str, str], str] = {}     # what each way of looking at each page showed last
        self._tells = 0

    def __repr__(self) -> str:            # counts only
        return f"RepeatGuard({len(self._had)} results, told {self._tells})"

    def before(self, tool: Tool, args: Any, ctx: RunContext) -> tuple[str, str]:
        key = call_key(tool, args, ctx)
        if not _changes(tool):
            return key, GO
        page = _page(args, ctx) if tool.tier == TIER_DRIVE else None
        with self._lock:
            change = self._changes.setdefault(key, _Change(page))
            asked = max(self._times, self._number if tool.name == "pc_control" else 0)
            if change.made < asked or (change.unseen < CHANGE_LIMIT and change.made < self._most()):
                change.made += 1          # taken before it is made: two at once are two
                change.unseen += 1
                return key, GO
            if change.told or self._tells >= MAX_TELLS:
                return key, STOP
            change.told = True
            self._tells += 1
            return key, HOLD

    def _most(self) -> int:
        return max(CHANGED_LIMIT, self._number + 1)      # (one over: they may count from what is there)

    def dropped(self, key: str) -> None:
        with self._lock:
            change = self._changes.get(key)
            if change is not None and change.made > 0:
                change.made -= 1
                change.unseen = max(0, change.unseen - 1)

    def after(self, key: str, tool: Tool, result: ToolResult) -> str:
        if tool.tier in (TIER_WAIT, TIER_END) and not result.is_error:
            return GO                     # the owner's answer, or the end, comes next
        # Input that does not fit is one mistake however it is dressed: known by what Jarvis said of it.
        call = _digest([tool.name, BAD_INPUT]) if result.code == BAD_INPUT else key
        this = (call, _outcome(result))
        with self._lock:
            self._look(tool, result)
            if this not in self._had:
                self._had.add(this)
                if tool.tier != TIER_SHOW:    # a new plan or a new spoken line is no news of the work
                    self._stale.clear()
                    self._streak_told = False
                return GO
            self._stale[this] += 1
            if _changes(tool) and result.code != BAD_INPUT:
                return GO                 # before() is its rule
            more = LOADING_MORE if any(label == "Still loading" for label, _value in result.fields) else 0
            again = self._stale[this]
            if again >= READ_STOP + more:
                return STOP
            if again < READ_TELL + more or self._streak_told:
                return GO
            if self._tells >= MAX_TELLS:
                return STOP
            self._streak_told = True
            self._tells += 1
            return TELL

    def _look(self, tool: Tool, result: ToolResult) -> None:
        """What a look at the page, or a click's own new page, showed: whether anything there moved, or it is a new one."""
        if tool.name not in _DRIVE_LOOKS and tool.name != "click":
            return
        if result.is_error:
            return
        body = untrusted_text(result.text) + "".join(_digest(picture) for picture, _kind in result.pictures)
        if not body:
            return
        words = {word.casefold() for word in _WORD_RE.findall(untrusted_text(result.text))}
        fresh = len(words - self._page_words) >= NEW_WORDS
        self._page_words |= words
        found = _ADDRESS_RE.search(result.text)
        page = normalize_url(found[1]) if found else ""         # "" (a picture): the page on show, whichever that is
        this = (tool.name, page)
        now, before = _digest(body), self._shown.get(this)
        self._shown[this] = now
        # A click's own page says what it opened, not what came of the click before it: only new words count there.
        moved = tool.name != "click" and before is not None and now != before
        for change in self._changes.values():
            if change.page is None or (page and change.page and change.page != page):
                continue
            if fresh:
                change.made = 0
            if not (moved or fresh or (before is None and change.told)):      # (a first look is no change, but it looked)
                continue
            change.unseen = 0
            if change.told and change.made < self._most():        # it looked, as it was told to, and there was something
                change.told = False
                self._tells -= 1

    def owner_spoke(self, words: str = "") -> None:
        with self._lock:
            self._times = max(self._times, owner_times(words))
            self._number = max(self._number, owner_number(words))
            self._had.clear()
            self._stale.clear()
            self._streak_told = False
            self._changes.clear()


__all__ = ["GO", "HOLD", "HOLD_TEXT", "RepeatGuard", "STOP", "STOP_AT_A_WAIT_TEXT", "STOP_TEXT", "TELL", "TELL_TEXT",
           "call_key", "owner_number", "owner_times", "untrusted_text"]
