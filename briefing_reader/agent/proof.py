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
       they typed. Read from the request alone, a clause at a time, and only when it opens with the verb and names where
       it goes ("on my calendar"). A clause with a condition or a "don't" in its sentence asks for nothing here, nor does
       anything they pasted (_spoken), nor any of it once the owner typed more.
    3. What the report says Jarvis did has a record of its kind: "I sent the reply", "Moved the letter to Documents",
       "I saved it in x.md". Only a deed of his own with its object right after it: "Ordered by price", "Sent by Sam" and
       "I haven't sent it" say no such thing. Its links: one of them at least was seen or opened.
    4. What was read or written is about what they asked: a word of the request stands in it. A file may share its words
       with what was read instead. A real file about something else proves nothing.

The honest limit: this matches words and kinds, not meaning. It can't tell a wrong answer from a right one, nor two of
three things done from three. It errs to letting an honest report by: a rule that isn't sure asks for nothing, and what
can be written with no source (a poem, an explanation, a summary of a text they pasted) needs none.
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
    "calendar_find": "calendar meeting event schedule agenda diary appointment free busy tomorrow today week"
                     " have doing anything something plan",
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
monday tuesday wednesday thursday friday saturday sunday weekend january february march april may june july august
september october november december morning afternoon evening night tonight yesterday week month year hour minute date
markdown text csv json folder sure able way ways time times day days today tomorrow well known include including plus
""".split())
_WORD_RE = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)?")
_LINK_RE = re.compile(r"https?://[^\s<>\"'|)\]]+", re.IGNORECASE)
_KINDS = r"(?:md|txt|csv|tsv|json|html?|css|svg|xml|ya?ml|log)"
_NAME_RE = re.compile(rf"(?<![\w-])[\w-]{{1,100}}\.{_KINDS}\b(?!\.\w)", re.IGNORECASE)      # (bounded: a long run costs no time)
_LINK_TAIL = ".,;:!?*`_'\"\u2019\u201d"
TEXT_READ_CAP = 100_000               # characters of one result looked at
STEM_CAP = 7

_SENTENCE_RE = re.compile(r"(?<=[.!?;:])\s+|\n+")
_CLAUSE_RE = re.compile(r",\s*|\s+(?:and\s+then|and|then|plus)\s+|\s+-\s+", re.IGNORECASE)
_LEAD_RE = re.compile(r"^(?:(?:please|then|and|also|next|finally|now|jarvis|ok|okay|hey|can you|could you|would you|will you|"
                      r"i want you to|i'd like you to|i need you to|go and|kindly)\b[\s,]*)+", re.IGNORECASE)
_UNSURE_RE = re.compile(r"\b(?:if|unless|otherwise|in case|maybe|perhaps|don'?t|do not|never|without|instead|except|avoid|"
                        r"rather than|or)\b", re.IGNORECASE)

_FILE_NOUN = r"(?:file|csv|html|markdown|spreadsheet|document|web\s?page|webpage)"
_PREPS = r"(?:and|or|of|for|from|about|to|with|in|on|copy|zip|what|that|which)"
_GAP = rf"(?:(?!{_PREPS}\b)[\w'\u2019-]+\s+){{0,4}}"             # up to four words of a noun's own: "a short polite"
_BETWEEN = r"(?:(?!\b(?:of|about|from|what|what's|is|are)\b).)*?"      # ... the file named after these is one to read
_WRITES = r"(?:write|create|make|save|build|export|produce|generate|compile)"      # ("Summarise a file" reads one)
_PUTS = r"(?:write|save|put|store|export|compile|collect)"
_FILE_ASK_RE = re.compile(rf"^{_WRITES}\s+(?:me\s+|us\s+|up\s+)*an?\s+{_GAP}{_FILE_NOUN}\b(?!\s+(?:summary|list|review)\b)"
                          rf"|^(?:{_WRITES}|{_PUTS})\b.*\b(?:in|as|into|to)\s+an?\s+{_GAP}{_FILE_NOUN}(?=$|\s+(?:called|named|with|for)\b)"
                          rf"|^{_PUTS}\b{_BETWEEN}\b(?:in|as|into|to)\s+(?:an?\s+{_GAP}{_FILE_NOUN}\b|[\w-]+\.{_KINDS}\b)"
                          rf"|^(?:{_WRITES}|compare|summari[sz]e|list|turn)\b{_BETWEEN}\b(?:as|into|to|called|named)\s+"
                          rf"(?:an?\s+{_GAP}{_FILE_NOUN}\b|[\w-]+\.{_KINDS}\b)", re.IGNORECASE)
_MINE = r"(?:my|the|our|your)\s+(?:[\w-]+\s+)?"
_MEETING = r"(?:meeting|call|appointment|event)\b(?!\s+(?:notes?|minutes|files?|agenda|recordings?|documents?|slides)\b)"
_ASKS = (          # (a draft may be a file of the task's own)
    (re.compile(rf"^(?:draft|write|send|compose|prepare)\s+{_GAP}(?:reply|response|e-?mail|mail)\b"
                rf"(?!\s+(?:summary|list|report)\b)|^(?:reply|respond)\s+to\b", re.IGNORECASE), _MAIL | {_SENT, "file"},
     M_MAIL),
    (re.compile(r"^(?:move|rename|zip|delete|bin|recycle)\b.*\b(?:files?|folders?|downloads|documents|desktop)\b",
                re.IGNORECASE), frozenset({_FILES}), M_FILES),
    (re.compile(rf"^(?:add|put|schedule|block)\b(?!\s+(?:together|what)\b)(?!.*\b(?:table|list|file|summary|report)\b).*"
                rf"\b(?:to|on|in|into)\s+{_MINE}(?:calendar|diary)\b", re.IGNORECASE), _EVENT, M_EVENT),
    (re.compile(rf"^(?:add|put)\b.*\b(?:to|on)\s+{_MINE}to-?dos?\b|^(?:add|create|make|set)\s+(?:me\s+)?(?:an?|the)\s+"
                rf"{_GAP}(?:to-?do|reminder)\b(?!\s+list)|^remind\s+me\b", re.IGNORECASE), _TODO | {_PC}, M_TODO),
    (re.compile(r"^(?:(?:accept|decline)\b.*\b(?:invite|invitation|meeting|event)|rsvp)\b", re.IGNORECASE), _RSVP, M_RSVP),
    (re.compile(rf"^(?:move|reschedule|cancel|postpone)\s+{_GAP}{_MEETING}", re.IGNORECASE), _MOVE, M_MOVE),
)
# "Email Sam that ...": a verb only where a sentence opens with it ("check my calendar and email for ..." does not).
_EMAIL_THEM_RE = re.compile(r"^e-?mail\s+(?!(?:threads?|from|about|for|to|in|on|with|inbox|summary|address\w*)\b)[\w.@+'\u2019-]+\s+"
                            r"(?:that|about|to|saying|asking|the|an?|my)\b(?!.*\bsent\b)", re.IGNORECASE)
# What needs no source: it is made up, or worked out from the words themselves.
_FROM_ITSELF_RE = re.compile(r"\b(?:poem|story|song|haiku|limerick|joke|toast|speech|slogan|caption|lyrics|riddle|essay|ideas?|"
                             r"translat\w+|rewrit\w+|rephras\w+|proofread\w*|brainstorm\w*|calculat\w+|explain|why|"
                             r"how\s+(?:do|does|to)|difference\s+between|tips|advice)\b", re.IGNORECASE)
_POINTS_AT_RE = re.compile(r"\b(?:this|these|the\s+following|below)\b", re.IGNORECASE)
PASTE_WORDS = 5                       # a text they gave with the request is this long at least
_READS_RE = re.compile(r"\b(?:open|read|visit|go|check|look|see|summari[sz]e|compare|find|get|tell|what|use)\b", re.IGNORECASE)
_PASTE_RE = re.compile(r"\n|:(?=\s)|\b(?:this|the following|below)\s+(?:e-?mail|mail|message|text|note|letter|post)\b"
                       r"|\b(?:hi|hello|dear)\s+(?!jarvis\b)\w+\s*,", re.IGNORECASE)
# What a report says Jarvis did: "I sent the reply", "I read it and sent the reply", or a sentence that opens so ("Sent the
# reply to Sam."). Its object comes right after the verb, so what only looks like one ("Ordered by price") is none.
_ADVERB = r"(?:(?:also|then|just|now|already|successfully|finally|even|since)\s+)*"
_I = rf"\bI(?:'ve|\u2019ve|\s+have)?\s+(?:[^.!?;\n]{{1,120}}?\band\s+)?{_ADVERB}"
_DID = rf"(?:^|{_I})"
_OBJECT = r"(?:the|your|a|an|it|them|him|her|this|that|these|those|both|all|\d+|one|two|three|four|five)\b"
_CLAIMS = (
    (re.compile(rf"{_DID}(?:sent|e-?mailed|submitted)\s+(?:off\s+)?{_OBJECT}|{_I}(?:booked|bought|posted)\s+{_OBJECT}",
                re.IGNORECASE), frozenset({_SENT}), M_SENT),
    (re.compile(rf"{_DID}(?:moved|renamed|deleted|recycled|binned|zipped)\s+{_OBJECT}", re.IGNORECASE),
     frozenset({_FILES, "file"}) | _MOVE, M_FILES),
    (re.compile(rf"{_I}(?:set|turned|muted|unmuted|paused|started|lowered|raised)\s+(?:up\s+|down\s+|off\s+|on\s+)?"
                rf"(?:the|your|a)\s+{_GAP}(?:volume|sound|timer|music|focus mode)\b(?!\s+quality)", re.IGNORECASE),
     frozenset({_PC}), M_PC),
    (re.compile(rf"{_DID}(?:drafted|prepared|proposed|written|wrote)\s+(?:an?|the|your|him|her|them)\s+{_GAP}"
                r"(?:reply|response|e-?mail)\b(?!\s+(?:summary|list|report)\b)", re.IGNORECASE), _MAIL | {"file", _SENT}, M_MAIL),
    (re.compile(rf"{_DID}(?:added|created|set|made)\s+(?:an?|the|your)\s+{_GAP}(?:to-?do|reminder)\b(?!\s+list)"
                rf"|{_DID}(?:added|put)\s+{_OBJECT}[^.!?\n]{{0,80}}?\b(?:to|on)\s+{_MINE}to-?dos?\b", re.IGNORECASE),
     _TODO | {_PC, "file"}, M_TODO),
    (re.compile(rf"{_DID}(?:added|put)\s+{_OBJECT}[^.!?\n]{{0,80}}?\b(?:to|on|in)\s+{_MINE}calendar\b(?!.*\b(?:table|list)\b)",
                re.IGNORECASE), _EVENT | {"file"}, M_EVENT),
    (re.compile(rf"{_DID}(?:saved|wrote|written|created|made)\s+(?:an?|the|your)\s+{_GAP}(?:file|spreadsheet|document)\b"
                rf"|{_DID}(?:saved|put)\s+{_OBJECT}[^.!?\n]{{0,60}}?\b(?:in|as|to|into)\s+an?\s+{_GAP}(?:file|spreadsheet|document)\b",
                re.IGNORECASE), frozenset({"file", _FILES}), M_FILE),
    (re.compile(rf"{_DID}opened\s+[^.!?\n]{{1,80}}?\bin\s+your\s+(?:own\s+)?(?:browser|chrome)\b", re.IGNORECASE),
     frozenset({_OPENED}), M_OPEN),
)
# "The reply has been sent": said of a mail someone else wrote as often, so it counts only where a reply was asked or made.
_REPLY_SENT_RE = re.compile(r"\b(?:reply|response|e-?mail)\s+(?:(?:is|was|has been)\s+)?(?:now\s+|already\s+|successfully\s+)?sent\b"
                            r"(?!\s+(?:on|at|from|in|last|this|by)\b)", re.IGNORECASE)
_WROTE_RE = re.compile(rf"{_DID}(?:saved|wrote|written|created|made|put)\b", re.IGNORECASE)
# Before the deed in its sentence: it is no deed yet, or someone else's words.
_NOT_YET_RE = re.compile(r"\b(?:if|once|until|when|whether|unless|after|before|not|nothing|never|no|say|says|said|as though|would)\b",
                         re.IGNORECASE)
_QUOTED_RE = re.compile(r"\"[^\"\n]{0,400}\"|\u201c[^\u201d\n]{0,400}\u201d")


def _claims(pattern: re.Pattern[str], sentence: str) -> bool:
    found = pattern.search(sentence)
    return found is not None and not _NOT_YET_RE.search(sentence[:found.end()])


def _spoken(goal: str) -> str:
    """The request without what the owner pasted under it: to its first line break, or a ':' or a greeting that brings a
    text in. What is cut asks for nothing, so a request cut too short only asks for less."""
    text = (goal or "").strip()
    found = _PASTE_RE.search(text)
    return text[:found.start()] if found else text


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
        host = link_host(link.rstrip(_LINK_TAIL))
        if host:
            found.add(site_of(host) or host.casefold())
    return found


def _near(words: set[str], others: set[str], least: int = 1) -> bool:
    """``least`` of ``words`` stand in ``others`` too, or as many as there are."""
    return len(words & others) >= min(least, len(words))


def _latin(text: str) -> bool:
    """Its words can be told apart and matched: most of its letters are ASCII."""
    letters = [char for char in text if char.isalpha()]
    return bool(letters) and sum(char.isascii() for char in letters) * 2 > len(letters)


def asks_of(goal: str) -> list[tuple[frozenset[str], str]]:
    """What the request plainly asks to be made or changed: (the records any one of which shows it, its words)."""
    found: list[tuple[frozenset[str], str]] = []
    for sentence in _SENTENCE_RE.split(_spoken(goal)):
        if _UNSURE_RE.search(sentence):
            continue
        for place, clause in enumerate(_CLAUSE_RE.split(sentence)):
            clause = _LEAD_RE.sub("", clause.strip()).strip(" .!?;:")
            if place == 0 and _EMAIL_THEM_RE.search(clause):
                found.append((_MAIL | {_SENT, "file"}, M_MAIL))
                continue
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
    for sentence in re.split(r"(?<=[.!?;])\s+", _spoken(goal)):
        if _READS_RE.search(sentence) and not _UNSURE_RE.search(sentence):
            for address in owner_addresses(sentence):
                found |= _hosts(address)
    return found


def _brings_its_text(goal: str) -> bool:
    """"Summarise this email: ...": what the request is about came with it."""
    text = (goal or "").strip()
    found = _PASTE_RE.search(text)
    return bool(found and _POINTS_AT_RE.search(text[:found.end()]) and len(text[found.end():].split()) >= PASTE_WORDS)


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
        read, seen = _stems(body) | _stems(said), _hosts(body[:TEXT_READ_CAP])
        names = {found.casefold() for found in _NAME_RE.findall(body[:TEXT_READ_CAP])}
        with self._lock:
            self._worked += 1
            if name == "pc_control":
                self._made.add(_PC)
                self._pc.add(str(args.get("kind", "")))
                return
            self._read |= read
            self._seen |= seen
            self._names |= names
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
        stems = _stems(name) | _stems(text)
        with self._lock:
            self._worked += 1
            self._written[name] = stems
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
                return () if self._needs_none() and not self._claimed(summary, set(), set()) else (M_NOTHING,)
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

    def _needs_none(self) -> bool:
        """A poem, an explanation, a text they gave to sum up: the answer is the whole work, and nothing else was asked
        for."""
        words = self._words()
        return (bool(_FROM_ITSELF_RE.search(words)) or _brings_its_text(self._goal)) and not asks_of(self._goal) and not _sites_asked(self._goal)

    def _claimed(self, summary: str, made: set[str], files: set[str]) -> list[str]:
        found = []
        known = files | self._names | {name.casefold() for name in _NAME_RE.findall(self._words())}
        text = _QUOTED_RE.sub(" ", (summary or "")[:TEXT_READ_CAP])
        a_reply = bool(made & _MAIL) or any(words == M_MAIL for _kinds, words in asks_of(self._goal))
        for sentence in _SENTENCE_RE.split(text):
            sentence = sentence.strip(" -*'\u2022")
            found += [words for pattern, kinds, words in _CLAIMS if not kinds & made and _claims(pattern, sentence)]
            if a_reply and _SENT not in made and _claims(_REPLY_SENT_RE, sentence):
                found.append(M_SENT)
            if _FILES not in made and _claims(_WROTE_RE, sentence):      # (a file card's new names are its own)
                found += [M_NAMED_FILE for name in _NAME_RE.findall(_LINK_RE.sub(" ", sentence))
                          if not any(whole.endswith(name.casefold()) for whole in known)]
        named = _hosts(text)
        if named and not named & (self._seen | self._reached | _hosts(self._words())):
            found.append(M_SOURCE)
        return found

    def _about(self, outputs: Sequence[str], full: set[str]) -> list[str]:
        """What was read or written holds some of the request's own words. What the owner's own words let through (the PC,
        an open, their files, a Send) and the places they named are about it already."""
        words = self._words()
        asked = _stems(words) if _latin(words) else set()
        if not asked or _FROM_ITSELF_RE.search(words) or _brings_its_text(self._goal):
            return []
        if outputs or any("file" in kinds for kinds, needed in asks_of(self._goal) if needed == M_FILE):
            held = set().union(*(self._written[name] for name in full)) if full else set()
            if not full or _near(asked, held) or (self._read and _near(held, self._read, 3)):
                return []
            return [M_ABOUT]
        if self._made:
            return []
        plain = {_stem(word) for word in _WORD_RE.findall(words)}
        if any(plain & {_stem(word) for word in _PLACES.get(name, "").split()} for name in self._places):
            return []
        return [] if _near(asked, self._read.union(*self._written.values())) else [M_ABOUT]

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
