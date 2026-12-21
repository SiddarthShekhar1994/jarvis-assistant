"""Proof of done: a task may say "done" only when Jarvis's own records of it show so. No Qt, no model, nothing logged.

    Proof(goal)                      one task's records, kept in memory while it runs
        owner_said(words)            the owner typed something more: their task may have changed
        ran(tool, args, result, asked=)   what a call came to; ``asked``: the firewall stopped it, on a card or for good
        files_changed(count)         the owner clicked a file card and its batch did this many rows
        sent()                       the owner clicked Send and the page went
        missing(summary, outputs, folder)   what the records don't show, in Jarvis's fixed words; () when they bear it out

Called for outcome "done" alone: "partial" and "failed" are honest ends and pass untouched (agent.runner). A "done" that
is not borne out goes back to the model once with what is missing (SENT_BACK); a second one ends as partly done, with
Jarvis's words before the report's (MARKED_PARTIAL).

What counts is what Jarvis did or saw: a tool that came back without an error, a page that is no captcha or consent wall,
a file that is in the folder with something in it, a card that was made, a click's batch, a send that went. Not the plan,
not a spoken line, not a question. The model's report is read only for what it claims, never as a sign that it is so.

    1. Something was done at all.
    2. What the owner's request plainly asks for was made: a file; a reply, an event, a to-do, an answer to an
       invitation or a moved meeting on a card; files moved; the PC's volume, timer and so on; a page at each address
       they typed. Read from the request alone, a clause at a time, and only when it opens with the verb: a clause with a
       condition or a "don't" in its sentence asks for nothing here, and neither does any once the owner typed more.
    3. What the report says was done has a record of its kind ("I sent ...", "I moved ...", "I saved it in x.md"), but in
       a sentence that says it was not, or that it waits for the owner. A file or an address it names was seen.
    4. What was read or written is about what they asked: some of the request's own words stand in it. A real file about
       something else proves nothing.

The honest limit: this matches words and kinds, not meaning. It can't tell a wrong answer from a right one, nor two of
three things done from three. It errs to letting an honest report by: a rule that isn't sure asks for nothing.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .. import actions
from ..actions import link_host
from .repeats import untrusted_text
from .sites import site_of
from .tools import TIER_END, TIER_SHOW, TIER_WAIT, Tool, ToolResult
from .web import WALL_NOTE, owner_addresses

# What the records don't show, in words both the model and the owner read.
M_NOTHING = "anything done in this task"
M_FILE = "a file written for this"
M_EMPTY_FILE = "anything in the file it names"
M_NAMED_FILE = "a file the report names"
M_MAIL = "an email or a reply put on a card"
M_EVENT = "an event put on a card"
M_TODO = "a to-do or a reminder"
M_RSVP = "an answer to an invitation put on a card"
M_MOVE = "a meeting's change put on a card"
M_FILES = "any of your files changed"
M_PC = "that change on the PC"
M_OPEN = "anything opened"
M_SITE = "the site you named being read or opened"
M_SENT = "anything sent"
M_SOURCE = "a page at an address the report names"
M_ABOUT = "anything read or written that matches the request"
MISSING_MAX = 4                       # named at most

SENT_BACK = ("Not recorded as done: Jarvis's own records of this task don't show {what}. If it was not done, or could not "
             "be, call finish again with outcome partial or failed and say so plainly: that is a good answer. If the report "
             "says something was done that was not, correct it. Only if there is real work left that you can still do, do it "
             "first. Never make a file, a card or a visit just to have something to show.")
MARKED_PARTIAL = "I've marked this as partly done, because my records don't show {what}. Its own report: "

_MAIL = frozenset({actions.REPLY, actions.EMAIL})
_EVENT = frozenset({actions.CALENDAR, actions.MOVE})
_TODO = frozenset({actions.TODO, actions.CALENDAR})
_RSVP = frozenset({actions.RSVP})
_MOVE = frozenset({actions.MOVE, actions.CANCEL, actions.CALENDAR})
_PC, _OPENED, _FILES, _SENT = "pc", "opened", "files", "sent"       # records that are no card's kind

# The words of a request that say where to look: that place was looked in, whatever it held ("Nothing on Tuesday").
_PLACES = {
    "calendar_find": "calendar meeting event schedule agenda diary appointment free busy tomorrow today week",
    "contacts_find": "contact address who person people",
    "memory_read": "note remember memory preference",
    "conversation_read": "said discussed conversation talked that earlier",
    "mail_search": "mail email inbox message thread", "mail_read": "mail email inbox message thread",
    "files_find": "file folder download document desktop", "files_list": "file folder download document desktop",
    "file_read": "file folder download document desktop"}
# Words of any request: they say what to do or how, not what it is about.
_GENERIC = frozenset("""
the and for are was were been has have had this that these those with without from into onto your you our their they them
his her him she its it's who whom what when where which why how can could would should will shall may might must not but
all any each every some many much more most other another same such than then there here now also just only very too out
off over under about after before again between both through during against while because until per via
please jarvis want need like make made find look search check see show tell give get read write create draft send save put
add set use using compare list summarise summarize summary explain describe research report file files page pages document
table short brief quick simple nice good best top new latest recent current one two three four five six seven eight nine
ten first second third few several number name names named word words line lines thing things something anything everything
website site www com org net web online internet link links source sources fact facts info information detail details result results answer
question let know help work working task job done finish open close start stop turn keep into called format section html
markdown text csv json folder sure able way ways time times day days today tomorrow well known include including plus
""".split())
_WORD_RE = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)?")
_LINK_RE = re.compile(r"https?://[^\s<>\"'|)\]]+", re.IGNORECASE)
_KINDS = r"(?:md|txt|csv|tsv|json|html?|css|svg|xml|ya?ml|log)"
_NAME_RE = re.compile(rf"[\w-]+\.{_KINDS}\b(?!\.\w)", re.IGNORECASE)
TEXT_READ_CAP = 200_000               # characters of one result looked at
STEM_CAP = 7

_SENTENCE_RE = re.compile(r"(?<=[.!?;:])\s+|\n+")
_CLAUSE_RE = re.compile(r",\s*|\s+(?:and\s+then|and|then|plus)\s+|\s+-\s+", re.IGNORECASE)
_LEAD_RE = re.compile(r"^(?:(?:please|then|and|also|next|finally|now|jarvis|ok|okay|hey|can you|could you|would you|will you|"
                      r"i want you to|i'd like you to|i need you to|go and|kindly)\b[\s,]*)+", re.IGNORECASE)
_UNSURE_RE = re.compile(r"\b(?:if|unless|otherwise|in case|maybe|perhaps|don'?t|do not|never|without|instead|except|avoid|"
                        r"rather than|or)\b", re.IGNORECASE)

_THING = r"(?:(?:an?|the|my|our|his|her|their|him|them|me|us|back|to|short|quick|polite|new|[\w-]+'s)\s+){0,4}"
_FILE_NOUN = r"(?:file|csv|html|markdown|spreadsheet|document|web\s?page|webpage)"
_GAP = r"(?:(?!(?:and|or|of|for|from|about|to|with|in|copy|zip)\b)[\w-]+\s+){0,4}"
_WRITES = r"(?:write|create|make|save|build|export|produce|generate|compile)"      # ("Summarise a file" reads one)
_MAKES = r"(?:write|create|make|save|build|put|export|produce|generate|compile|compare|summari[sz]e|list|collect|turn)"
_FILE_ASK_RE = re.compile(rf"^{_WRITES}\s+(?:me\s+|us\s+|up\s+)*an?\s+{_GAP}{_FILE_NOUN}\b"
                          rf"|^{_MAKES}\b.*\b(?:in|as|into|to)\s+an?\s+{_GAP}{_FILE_NOUN}\b"
                          rf"|^{_MAKES}\b.*\b(?:in|as|into|to|called|named)\s+[\w-]+\.{_KINDS}\b", re.IGNORECASE)
_ASKS = (          # (a draft may be a file of the task's own)
    (re.compile(rf"^(?:draft|write|send|compose|prepare)\s+{_THING}(?:reply|response|e-?mail|mail)\b"
                r"|^(?:reply|respond)\s+to\b|^e-?mail\s+[\w.+-]+", re.IGNORECASE), _MAIL | {_SENT, "file"}, M_MAIL),
    (re.compile(r"^(?:add|put|create|schedule|block)\b.*\b(?:calendar|diary)\b", re.IGNORECASE), _EVENT, M_EVENT),
    (re.compile(r"^(?:add|put|create|make)\b.*\b(?:to-?do|reminder)\b|^remind\s+me\b", re.IGNORECASE), _TODO | {_PC}, M_TODO),
    (re.compile(r"^(?:(?:accept|decline)\b.*\b(?:invite|invitation|meeting|event)|rsvp)\b", re.IGNORECASE), _RSVP, M_RSVP),
    (re.compile(r"^(?:move|reschedule|cancel|postpone)\b.*\b(?:meeting|event|call|appointment)\b", re.IGNORECASE), _MOVE,
     M_MOVE),
    (re.compile(r"^(?:move|copy|rename|zip|delete|bin|recycle)\b.*\b(?:files?|folders?|downloads|documents|desktop)\b",
                re.IGNORECASE), frozenset({_FILES}), M_FILES),
)
# What a report says the task did: the first person, or a sentence that opens with the deed ("Sent the reply.").
_DID = r"(?:^|\bi(?:'ve|\u2019ve| have)?\s+(?:also\s+|then\s+|just\s+|now\s+|already\s+)*|^i\b.*\band\s+)"
_CLAIMS = (
    (re.compile(rf"{_DID}(?:sent|e-?mailed|submitted|posted|booked|ordered|paid)\b", re.IGNORECASE), frozenset({_SENT}),
     M_SENT),
    (re.compile(rf"{_DID}(?:moved|renamed|deleted|recycled|binned|zipped)\b", re.IGNORECASE), frozenset({_FILES}), M_FILES),
    (re.compile(rf"{_DID}(?:set|turned|muted|unmuted|paused|started|lowered|raised)\b.*\b(?:volume|sound|timer|music|focus mode)\b",
                re.IGNORECASE), frozenset({_PC}), M_PC),
    (re.compile(rf"{_DID}(?:drafted|prepared|proposed)\b.*\b(?:reply|response|e-?mail)\b", re.IGNORECASE),
     _MAIL | {"file"}, M_MAIL),
    (re.compile(rf"{_DID}(?:added|put|created|proposed)\b.*\b(?:to-?do|reminder)\b", re.IGNORECASE),
     _TODO | {_PC, "file"}, M_TODO),
    (re.compile(rf"{_DID}(?:added|put|created|proposed)\b.*\bcalendar\b", re.IGNORECASE), _EVENT | {"file"}, M_EVENT),
    (re.compile(rf"{_DID}(?:saved|wrote|written|created|made)\b.*\b(?:file|spreadsheet|document)\b", re.IGNORECASE),
     frozenset({"file", _FILES}), M_FILE),
    (re.compile(rf"{_DID}opened\b.*\b(?:your|the owner's)\s+(?:own\s+)?(?:browser|chrome)\b", re.IGNORECASE),
     frozenset({_OPENED}), M_OPEN),
)
# A sentence that says it was not done, or not yet: it claims nothing.
_NOT_DONE_RE = re.compile(r"\b(?:not|never|nothing|no|none|can'?t|cannot|couldn'?t|didn'?t|wasn'?t|weren'?t|hasn'?t|haven'?t|"
                          r"isn'?t|won'?t|unable|failed|declined|refused|wait|waits|waiting|approve|approval|approvals|"
                          r"card|cards|your ok|your click|would|if|once|until)\b", re.IGNORECASE)


def _stem(word: str) -> str:
    word = re.sub(r"['\u2019]s?$", "", word.casefold())
    for ends in ((("ies", "y"), ("es", "e"), ("s", "")), (("ing", ""), ("ed", ""))):      # "meetings", then "meeting"
        for end, put in ends:
            if word.endswith(end) and len(word) - len(end) >= 3 and not word.endswith("ss"):
                word = word[:-len(end)] + put
                break
    return word.rstrip("e")[:STEM_CAP] or word


_GENERIC_STEMS = frozenset(_stem(word) for word in _GENERIC)


def _stems(text: Any) -> set[str]:
    """What ``text`` is about: its words by their stems, but the ones any request holds."""
    if not isinstance(text, str):
        return set()
    found = {_stem(word) for word in _WORD_RE.findall(text[:TEXT_READ_CAP]) if len(word) >= 3}
    return found - _GENERIC_STEMS


def _said(value: Any) -> Iterable[str]:
    """Every text of a call's input."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for inner in value.values():
            yield from _said(inner)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            yield from _said(inner)


def _hosts(text: str) -> set[str]:
    found = set()
    for link in _LINK_RE.findall(text or ""):
        host = link_host(link)
        if host:
            found.add(site_of(host) or host.casefold())
    return found


def _enough(asked: set[str], held: set[str]) -> bool:
    """Some of the request's own words stand in what was read or written: one of up to three, two of more."""
    return len(asked & held) >= (0 if not asked else 1 if len(asked) <= 3 else 2)


def _latin(text: str) -> bool:
    """Its words can be told apart and matched: most of its letters are ASCII."""
    letters = [char for char in text if char.isalpha()]
    return bool(letters) and sum(char.isascii() for char in letters) * 2 > len(letters)


def asks_of(goal: str) -> list[tuple[frozenset[str], str]]:
    """What the request plainly asks to be made or changed: (the records any one of which shows it, its words)."""
    found: list[tuple[frozenset[str], str]] = []
    for sentence in _SENTENCE_RE.split(goal or ""):
        if _UNSURE_RE.search(sentence):
            continue
        for clause in _CLAUSE_RE.split(sentence):
            clause = _LEAD_RE.sub("", clause.strip()).strip(" .!?;:")
            if _FILE_ASK_RE.search(clause):
                found.append((frozenset({"file", _FILES}), M_FILE))
                continue
            found += [(kinds, words) for pattern, kinds, words in _ASKS if pattern.search(clause)][:1]
    return found


def _pc_asks(goal: str) -> set[str]:
    """The PC controls the request asks for at once, as agent.owner reads the owner's words before it lets one through."""
    from . import owner                   # (it brings the desktop's modules: only when a task ends)

    asks, _opens = owner._wanted([(goal, False)])
    return {asked.kind for _key, asked in asks}


def _sites_asked(goal: str) -> set[str]:
    """The sites whose addresses the owner typed, but in a sentence that may leave them out."""
    found = set()
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", goal or ""):
        if not _UNSURE_RE.search(sentence):
            for address in owner_addresses(sentence):
                found |= _hosts(address)
    return found


class Proof:
    """See the module docs. Thread-safe: tool calls may come side by side. Its repr holds counts only."""

    def __init__(self, goal: str) -> None:
        self._lock = threading.Lock()
        self._goal = goal or ""
        self._more: list[str] = []        # what the owner typed after it
        self._made: set[str] = set()      # what was made or changed: a card's kind, or _PC, _OPENED, _FILES, _SENT
        self._pc: set[str] = set()        # the PC controls that were carried out
        self._read: set[str] = set()      # the stems of what was read, looked for or put on a card
        self._written: dict[str, set[str]] = {}    # a file's folded name -> the stems of its name and text
        self._empty: set[str] = set()     # files with nothing in them
        self._reached: set[str] = set()   # the sites whose pages were read or opened
        self._seen: set[str] = set()      # every site named in what was read
        self._names: set[str] = set()     # every file name in what was read
        self._places: set[str] = set()    # where it looked (_PLACES)
        self._worked = 0

    def __repr__(self) -> str:
        return f"Proof({self._worked} call(s), {len(self._written)} file(s), {len(self._made)} kind(s) made)"

    # ---- the records ------------------------------------------------------------------------------------

    def owner_said(self, words: str) -> None:
        with self._lock:
            self._more.append(words or "")

    def files_changed(self, count: int) -> None:
        with self._lock:
            if count > 0:
                self._worked += 1
                self._made.add(_FILES)

    def sent(self) -> None:
        with self._lock:
            self._worked += 1
            self._made.add(_SENT)

    def ran(self, tool: Tool | None, args: Any, result: ToolResult, *, asked: bool = False) -> None:
        if tool is None or asked or result.is_error or tool.tier in (TIER_SHOW, TIER_WAIT, TIER_END):
            return
        args = args if isinstance(args, Mapping) else {}
        name = tool.name
        if name == "write_file":
            self._wrote(args, result)
            return
        if result.code and not (name in ("propose_action", "open_thing") and result.code == "waiting"):
            return                        # held, or it waits for a click: files_changed and sent tell of those
        if WALL_NOTE in result.text:
            return                        # a captcha or a consent wall is no page that was reached
        body = untrusted_text(result.text)
        said = " ".join(_said({key: value for key, value in args.items() if key != "line"}))
        with self._lock:
            self._worked += 1
            if name == "pc_control":
                self._made.add(_PC)
                self._pc.add(str(args.get("kind", "")))
                return
            self._read |= _stems(body) | _stems(said)
            self._seen |= _hosts(body)
            self._names |= {found.casefold() for found in _NAME_RE.findall(body)}
            self._places.add(name)
            if name == "propose_action":
                self._made |= set(result.made)
                self._seen |= _hosts(said)
                self._reached |= _hosts(said)     # a card that opens or links that page is what was asked for
            elif name == "open_thing":
                self._made.add(_OPENED)
                self._reached |= _hosts(said)
            elif name in ("open_page", "fetch_text", "click"):
                self._reached |= _hosts(said) | _address(body)

    def _wrote(self, args: Mapping[str, Any], result: ToolResult) -> None:
        name = next((value for label, value in result.fields if label == "File"), str(args.get("name", ""))).casefold()
        text = args.get("text")
        with self._lock:
            self._worked += 1
            self._written[name] = _stems(name) | _stems(text)
            self._empty.discard(name)
            if not (isinstance(text, str) and text.strip()):
                self._empty.add(name)

    # ---- the question ------------------------------------------------------------------------------------

    def missing(self, summary: str, outputs: Sequence[str], folder: Any) -> tuple[str, ...]:
        """See the module docs. The same words once each, MISSING_MAX at most."""
        with self._lock:
            files = {name for name in self._written if folder is not None and folder.exists(name)}
            full = files - self._empty
            found: list[str] = []
            if not self._worked:
                return (M_NOTHING,)
            if any(str(name).replace("\\", "/").casefold() in self._empty for name in outputs):
                found.append(M_EMPTY_FILE)
            made = self._made | ({"file"} if full else set())
            if not self._more:            # (what they typed since may have taken any of it back)
                found += [words for kinds, words in asks_of(self._goal) if not kinds & made]
                if _pc_asks(self._goal) - self._pc:
                    found.append(M_PC)
                if _sites_asked(self._goal) - self._reached:
                    found.append(M_SITE)
            found += self._claimed(summary, made, files)
            found += self._about(outputs, full)
            return tuple(dict.fromkeys(found))[:MISSING_MAX]

    def _claimed(self, summary: str, made: set[str], files: set[str]) -> list[str]:
        found = []
        known = files | self._names | {name.casefold() for name in _NAME_RE.findall(self._words())}
        theirs = self._seen | self._reached | _hosts(self._words())
        for sentence in _SENTENCE_RE.split(summary or ""):
            sentence = sentence.strip(" -*\"'\u201c\u201d")
            if _NOT_DONE_RE.search(sentence):
                continue
            found += [words for pattern, kinds, words in _CLAIMS if pattern.search(sentence) and not kinds & made]
            for name in _NAME_RE.findall(_LINK_RE.sub(" ", sentence)):
                if not any(whole.endswith(name.casefold()) for whole in known):
                    found.append(M_NAMED_FILE)
            if _hosts(sentence) - theirs:
                found.append(M_SOURCE)
        return found

    def _about(self, outputs: Sequence[str], full: set[str]) -> list[str]:
        """What was read or written holds some of the request's own words. What the owner's own words let through (the PC,
        an open, their files, a Send) and the places they named are about it already."""
        words = self._words()
        asked = _stems(words) if _latin(words) else set()
        if outputs or any(kinds >= {"file"} for kinds, _words in asks_of(self._goal)):
            held = set().union(*(self._written[name] for name in full)) if full else set()
            return [] if not full or _enough(asked, held) else [M_ABOUT]
        if self._made & {_PC, _OPENED, _FILES, _SENT}:
            return []
        plain = {_stem(word) for word in _WORD_RE.findall(words)}
        if any(plain & {_stem(word) for word in _PLACES.get(name, "").split()} for name in self._places):
            return []
        return [] if _enough(asked, self._read.union(*self._written.values())) else [M_ABOUT]

    def _words(self) -> str:
        return " ".join([self._goal, *self._more])


def _address(body: str) -> set[str]:
    """The site of the page a call ended on (tools._opened_text's "Address:" row)."""
    match = re.search(r"^Address: (\S+)", body, re.MULTILINE)
    return _hosts(match[1]) if match else set()


def what_is_missing(missing: Sequence[str]) -> str:
    """"a", "a or b", "a, b or c"."""
    return " or ".join([", ".join(missing[:-1]), missing[-1]]) if len(missing) > 1 else "".join(missing)


__all__ = ["MARKED_PARTIAL", "Proof", "SENT_BACK", "asks_of", "what_is_missing"]
