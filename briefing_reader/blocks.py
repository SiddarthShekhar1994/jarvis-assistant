"""The briefing blocks (PLAN-blocks part A): the rundown as one block per part, and which block a spoken sentence is in.

Qt-free; standard library and the rundown's own data only. The BRIEFING screen shows these blocks (board/blocks_view.py
is the web page, blocks_ui.py the app's side); this module is what both agree on:

    build_parts(rundown, today, ...) -> list[BlockPart]
        One part for each of: the top items, the next 7 days' deadlines, the opportunities, the quick questions and the
        newsletters. A part with nothing to show is left out; each title counts what is really there ("Five things
        today", "Two opportunities").
    map_sentences(sentences, parts) -> list[Spot | None]
        Which (part, row) each spoken sentence is about, by the words it shares with the rows (row words first: a title,
        an organisation, a source; the part's own name second: "deadlines", "newsletters"). A sentence that matches
        nothing opens nothing. Works alone: no model output is needed.
    messages (``msg_*``) and ``encode``
        What Python sends the page (load, open, fill, acts, rest, amp, motion), each a small dict with a "type", sent
        as one JSON text.
    ``check_request(kind, payload, known)``
        What the page may ask back (ready, act, full, close, size), checked: a part and row that were sent, an act on the
        list (board.protocol.BRIEFING_ACTS and "open_week"), and the row's own token. Anything else raises Refused.

Part B (the desktop HUD): the same page in a column over the desktop. ``msg_layout("hud")`` switches the page to that look
(blocks folded to one line as they are read, the question and the top items open at the end, a close control); "close" is the
page's Close button or Esc there, and "size" its content height (header and blocks), which the column's window is fitted to.

Logs (blocks_ui): counts, part ids and reason words only; never a row's words.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .board import protocol
from .briefing_prefs import VERDICT_DONE, VERDICT_IMPORTANT, VERDICT_NOT_IMPORTANT
from .persona import count_words
from .rundown import Rundown, RundownItem

PART_ITEMS, PART_WEEK, PART_OPPS, PART_ASK, PART_NEWS = "items", "week", "opps", "ask", "news"
PART_IDS = (PART_ITEMS, PART_WEEK, PART_OPPS, PART_ASK, PART_NEWS)
PART_NAMES = {PART_ITEMS: "Top items", PART_WEEK: "This week", PART_OPPS: "Opportunities", PART_ASK: "Question",
              PART_NEWS: "Newsletters"}
FRAME_PREFIX = "blocks:"            # a part's frame id for rundown_ui.on_request ("blocks:items")
ACT_OPEN_WEEK = "open_week"         # a part's own button: the Day view (nothing the rundown decides)
ACTS = (*protocol.BRIEFING_ACTS, ACT_OPEN_WEEK)
DAYS = 7                            # the week strip: today and the six days after it
MAX_ROWS = 8                        # rows a part shows (the rundown's own caps are lower)
LINE_CAP = 160
SUB_CAP = 220
MAX_MESSAGE = 60_000                # a message to the page, in characters
TOKEN_RE = protocol.BRIEFING_TOKEN_RE
MIN_FILL_MS = 900
MS_PER_WORD = 380                   # the fill time of a sentence whose audio length is not known
TONE_CYAN, TONE_AMBER, TONE_GREEN = "c", "a", "g"
LAYOUT_TAB, LAYOUT_HUD = "tab", "hud"       # the page's look: over the BRIEFING screen, or as a column over the desktop
LAYOUTS = (LAYOUT_TAB, LAYOUT_HUD)
# A question's answer words (the same as rundown_ui.QUESTION_ACTS).
QUESTION_ACTS = {VERDICT_IMPORTANT: "yes", VERDICT_DONE: "already_done", VERDICT_NOT_IMPORTANT: "not_important"}
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_WORD_RE = re.compile(r"[a-z0-9]+")
_STOP = frozenset("""a about above after again all also am an and any are as at be because been before being below between
both but by can could did do does doing down during each few for from further had has have having he her here hers him his
how i if in into is it its just me more most my no nor not now of off on once only or other our out over own same she should
so some such than that the their them then there these they this those through to too under until up us very was we were what
when where which while who whom why will with would you your yours sir morning evening afternoon today tomorrow also first
next last one two three four five six seven eight nine ten""".split())


class Refused(Exception):
    """A request of the page that is not on the list (``reason``: a fixed word)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# --------------------------------------------------------------------------
# The parts
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class BlockRow:
    """One row of a part. ``token``: rundown_ui.row_token of what the row is about (a button press must carry it)."""

    line: str = field(repr=False)
    src: str = field(default="", repr=False)
    sub: str = field(default="", repr=False)
    chip: str = field(default="", repr=False)
    tone: str = TONE_CYAN
    tags: tuple[str, ...] = field(default=(), repr=False)
    acts: tuple[str, ...] = ()
    host: str = field(default="", repr=False)
    token: str = ""
    what: str = ""                    # "item" / "question" / "opportunity" / "deadline" / "newsletter"
    key: str = field(default="", repr=False)
    day: int = -1                     # the week strip's column of a deadline row
    match: tuple[str, ...] = field(default=(), repr=False)       # words a spoken sentence may share with the row ...
    match_low: tuple[str, ...] = field(default=(), repr=False)   # ... and weaker ones (its second line)


@dataclass(frozen=True)
class BlockDay:
    name: str
    today: bool = False
    count: int = 0
    mark: str = field(default="", repr=False)
    hot: bool = False


@dataclass(frozen=True)
class BlockPart:
    id: str
    kick: str                         # "01 // Top items"
    title: str = field(repr=False)    # "Five things today"
    rows: tuple[BlockRow, ...] = ()
    foot: tuple[str, ...] = ()        # the part's own buttons ("open_all", "open_week"), sent with row 0's token
    amber: bool = False               # the question block
    days: tuple[BlockDay, ...] = ()   # the week strip
    count: int = 0                    # the big number of the week block
    words: tuple[str, ...] = field(default=(), repr=False)       # what a sentence says of the part itself

    @property
    def frame_id(self) -> str:
        return FRAME_PREFIX + self.id


def _cut(text: Any, cap: int) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= cap else flat[:cap - 1].rstrip() + "…"


def stem(word: str) -> str:
    """A word as the matching compares it: lower case, plurals folded ("opportunities" and "opportunity" meet)."""
    word = word.casefold()
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def words_of(*texts: Any) -> tuple[str, ...]:
    """The words of ``texts`` worth matching (no stop words, no one-letter words), stemmed, once each, in order."""
    found: dict[str, None] = {}
    for text in texts:
        for word in _WORD_RE.findall(str(text or "").casefold()):
            if len(word) < 2 or word in _STOP:
                continue
            found.setdefault(stem(word), None)
    return tuple(found)


def _default_token(what: str, key: str) -> str:
    """rundown_ui.row_token (the same hash; tests keep them equal): a short hash of what the row is about."""
    return hashlib.sha256(f"{what}\n{key}".encode("utf-8", "surrogatepass")).hexdigest()[:protocol.BRIEFING_TOKEN_LEN]


def _count_title(count: int, one: str, many: str) -> str:
    number = count_words(count)
    return f"{number[0].upper()}{number[1:]} {one if count == 1 else many}"


def build_parts(rundown: Rundown, today: date, *,
                item_view: Callable[[RundownItem], tuple[tuple[str, ...], str, str]] | None = None,
                token: Callable[[str, str], str] | None = None,
                link_host: Callable[[str | None], str] | None = None) -> list[BlockPart]:
    """The rundown as parts (see the module docs).

    ``item_view(item) -> (acts, second line, host)`` lets the app say an item's buttons (a drafted reply's Send and Edit,
    from its proposed action); without it an item has Done and Not important (and Open when it has a link).
    ``token(what, key)`` is the row's token (rundown_ui.row_token); ``link_host(link)`` the host an Open shows.
    """
    make_token = token or _default_token
    host_of = link_host or (lambda link: "")
    parts: list[BlockPart] = []

    def number() -> str:
        return f"{len(parts) + 1:02d}"

    if rundown.items:
        rows: list[BlockRow] = []
        for item in list(rundown.items)[:MAX_ROWS]:
            if item_view is not None:
                acts, sub, host = item_view(item)
            else:
                acts = (("plan_tomorrow", "done") if item.is_day else ("done",) if item.is_group
                        else (("open",) if item.link else ()) + ("done", "not_important"))
                sub, host = item.why, host_of(item.link) if item.link else ""
            due = item.when if item.when and not item.is_day else ""
            rows.append(BlockRow(
                line=_cut(item.title, LINE_CAP), src=item.kind.upper(), sub=_cut(sub, SUB_CAP), chip=_cut(due, 24),
                tone=TONE_AMBER if due else TONE_CYAN, acts=tuple(a for a in acts if a in protocol.BRIEFING_ROW_ACTS),
                host=_cut(host, 80), token=make_token("item", item.key), what="item", key=item.key,
                match=words_of(item.title, item.kind), match_low=words_of(item.why, *item.lines)))
        title = f"{_count_title(len(rows), 'thing', 'things')} today"
        parts.append(BlockPart(PART_ITEMS, f"{number()} // Top items", title, tuple(rows),
                               words=words_of("things thing top items")))
    days_window = [row for row in rundown.deadlines if today <= row.date < today + timedelta(days=DAYS)]
    if days_window:
        per_day: dict[int, list[Any]] = {}
        for row in days_window:
            per_day.setdefault((row.date - today).days, []).append(row)
        busiest = max(len(rows_) for rows_ in per_day.values())
        hot_day = min(index for index, rows_ in per_day.items() if len(rows_) == busiest) if busiest >= 2 else -1
        days = []
        for index in range(DAYS):
            day = today + timedelta(days=index)
            here = per_day.get(index, [])
            mark = _cut(here[0].label, 28) + (f" +{len(here) - 1}" if len(here) > 1 else "") if here else ""
            days.append(BlockDay(_WEEKDAYS[day.weekday()], today=index == 0, count=len(here), mark=mark,
                                 hot=index == hot_day))
        rows = [BlockRow(
            line=_cut(row.label, LINE_CAP), src=_WEEKDAYS[row.date.weekday()] + (f" {row.time}" if row.time else ""),
            what="deadline", key=row.key, day=(row.date - today).days, token=make_token("deadline", row.key),
            match=words_of(row.label)) for row in sorted(days_window, key=lambda r: (r.date, r.label))[:MAX_ROWS]]
        count = len(days_window)
        parts.append(BlockPart(PART_WEEK, f"{number()} // This week",
                               _count_title(count, "deadline", "deadlines") + ("" if count > 1 else " this week"),
                               tuple(rows), foot=(ACT_OPEN_WEEK,), days=tuple(days), count=count,
                               words=words_of("week deadlines deadline due")))
    if rundown.opportunities:
        rows = []
        for opportunity in list(rundown.opportunities)[:MAX_ROWS]:
            line = opportunity.role or opportunity.org or opportunity.note
            src = opportunity.org if opportunity.role else ""
            sub = opportunity.note if opportunity.note and opportunity.note != line else ""
            rows.append(BlockRow(
                line=_cut(line, LINE_CAP), src=_cut(src, 80), sub=_cut(sub, SUB_CAP),
                tags=(_cut(opportunity.place, 40),) if opportunity.place else (),
                acts=("open",) if opportunity.link else (), host=_cut(host_of(opportunity.link), 80),
                token=make_token("opportunity", opportunity.key), what="opportunity", key=opportunity.key,
                match=words_of(opportunity.org, opportunity.role, opportunity.place),
                match_low=words_of(opportunity.note)))
        foot = ("open_all",) if sum(1 for o in rundown.opportunities if o.link) > 1 else ()
        count = len(rows)
        parts.append(BlockPart(PART_OPPS, f"{number()} // Opportunities",
                               _count_title(count, "opportunity", "opportunities"), tuple(rows), foot=foot,
                               words=words_of("opportunity opportunities internship internships fellowship job jobs "
                                              "role roles")))
    if rundown.questions:
        rows = []
        for question in list(rundown.questions)[:MAX_ROWS]:
            acts = tuple(QUESTION_ACTS[c] for c in question.choices if c in QUESTION_ACTS) or ("yes", "not_important")
            rows.append(BlockRow(line=_cut(question.text, LINE_CAP), acts=acts[:4],
                                 token=make_token("question", question.key), what="question", key=question.key,
                                 match=words_of(question.text)))
        count = len(rows)
        parts.append(BlockPart(PART_ASK, f"{number()} // {'A question' if count == 1 else 'Questions'}",
                               "Is this important?", tuple(rows), amber=True,
                               words=words_of("question questions important sure")))
    if rundown.newsletters:
        rows = [BlockRow(line=_cut(letter.line, LINE_CAP), src=_cut(letter.source, 80), what="newsletter",
                         key=letter.source, match=words_of(letter.source), match_low=words_of(letter.line))
                for letter in list(rundown.newsletters)[:MAX_ROWS]]
        parts.append(BlockPart(PART_NEWS, f"{number()} // Newsletters", "Newsletters, in short", tuple(rows),
                               words=words_of("newsletter newsletters letter letters")))
    return parts


# --------------------------------------------------------------------------
# Which block a sentence is in
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Spot:
    """A sentence's place: the part's index in the parts list and its row (-1: the part itself, no row)."""

    part: int
    row: int = -1


def map_sentences(sentences: Sequence[str], parts: Sequence[BlockPart]) -> list[Spot | None]:
    """The (part, row) of each sentence, by the words it shares with the parts (see the module docs).

    A row's own words (title, organisation, source) count 1 each, the words of its second line 0.5 each; at least 1 is
    needed. Else the words a part is named by ("deadlines", "newsletters") place the sentence at that part, no row. The
    best score wins; a tie goes to the spot at or after the previous sentence's, then to the earlier one: Jarvis reads
    the blocks in order, so a word two rows share is the next row's, not an earlier one."""
    found: list[Spot | None] = []
    last = (-1, -1)
    for sentence in sentences:
        said = set(words_of(sentence))
        best_key: tuple[float, int, int, int] | None = None
        best_spot: Spot | None = None
        for p, part in enumerate(parts):
            for r, row in enumerate(part.rows):
                score = (len(said.intersection(row.match))
                         + 0.5 * len(said.intersection(row.match_low).difference(row.match)))
                key = (score, 1 if (p, r) >= last else 0, -p, -r)
                if score >= 1.0 and (best_key is None or key > best_key):
                    best_key, best_spot = key, Spot(p, r)
            if said.intersection(part.words):
                key = (0.9, 1 if (p, -1) >= last else 0, -p, 1)      # below any row's least score (1.0)
                if best_key is None or key > best_key:
                    best_key, best_spot = key, Spot(p, -1)
        found.append(best_spot)
        if best_spot is not None:
            keep = last[1] if last[0] == best_spot.part else -1
            last = (best_spot.part, best_spot.row if best_spot.row >= 0 else keep)
    return found


def fill_ms(text: str, known_ms: int = 0) -> int:
    """How long a sentence's row takes to fill: its audio's length when it is known, else about its words' pace."""
    if known_ms > 0:
        return int(known_ms)
    return max(MIN_FILL_MS, len(str(text or "").split()) * MS_PER_WORD)


# --------------------------------------------------------------------------
# What the page is sent
# --------------------------------------------------------------------------

def part_payload(part: BlockPart) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": part.id, "kick": part.kick, "title": part.title, "amber": part.amber, "foot": list(part.foot),
        "rows": [{"line": row.line, "src": row.src, "sub": row.sub, "chip": row.chip, "tone": row.tone,
                  "tags": list(row.tags), "acts": list(row.acts), "host": row.host, "token": row.token,
                  "day": row.day} for row in part.rows]}
    if part.days:
        payload["count"] = part.count
        payload["days"] = [{"name": day.name, "today": day.today, "n": day.count, "mark": day.mark, "hot": day.hot}
                           for day in part.days]
    return payload


def msg_load(parts: Sequence[BlockPart], *, names: dict[str, str] | None = None) -> dict[str, Any]:
    """The whole list of parts, all at rest in the page's hidden state (nothing drawn until it is opened)."""
    return {"type": "load", "parts": [part_payload(part) for part in parts], "names": names or PART_NAMES}


def msg_open(part: str) -> dict[str, Any]:
    return {"type": "open", "part": part}


def msg_fill(part: str, row: int, ms: int) -> dict[str, Any]:
    return {"type": "fill", "part": part, "row": int(row), "ms": max(0, int(ms))}


def msg_acts(part: str) -> dict[str, Any]:
    return {"type": "acts", "part": part}


def msg_rest() -> dict[str, Any]:
    """Every block whole and at rest, with its buttons (a reading that ended, was stopped or skipped)."""
    return {"type": "rest"}


def msg_amp(level: float) -> dict[str, Any]:
    """The voice's level (0..1; -1: no timing: the page plays its own pulse); the orb and the Reading tag follow."""
    return {"type": "amp", "level": round(max(-1.0, min(1.0, float(level))), 2)}


def msg_motion(level: str) -> dict[str, Any]:
    return {"type": "motion", "level": level if level in protocol.MOTION_LEVELS else "lively"}


def msg_layout(mode: str) -> dict[str, Any]:
    """The page's look: "tab" (over the BRIEFING screen, the default) or "hud" (the column over the desktop)."""
    return {"type": "layout", "mode": mode if mode in LAYOUTS else LAYOUT_TAB}


def encode(message: dict[str, Any]) -> str:
    """One message as the JSON text the page's ``blocks.apply`` takes (at most MAX_MESSAGE characters)."""
    text = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
    if len(text) > MAX_MESSAGE:
        raise ValueError("a message to the blocks page is too long")
    return text


# --------------------------------------------------------------------------
# What the page may ask
# --------------------------------------------------------------------------

REQUEST_KINDS = ("ready", "act", "full", "close", "size")
MAX_HEIGHT = 20_000                 # a content height the page may report (the column's window is fitted to it)


@dataclass(frozen=True)
class Request:
    kind: str
    part: str = ""
    row: int = 0
    act: str = ""
    token: str = ""
    height: int = 0                   # "size": the page's content height in px


def check_request(kind: Any, payload: Any, known: dict[str, int]) -> Request:
    """A request of the page, checked. ``known``: the parts last sent (id -> its number of rows). Raises Refused."""
    if kind not in REQUEST_KINDS or not isinstance(payload, str) or len(payload) > 400:
        raise Refused("kind")
    try:
        value = json.loads(payload) if payload else {}
    except ValueError:
        raise Refused("json") from None
    if not isinstance(value, dict):
        raise Refused("shape")
    if kind == "size":
        height = value.get("h")
        if not isinstance(height, int) or isinstance(height, bool) or not 0 <= height <= MAX_HEIGHT:
            raise Refused("size")
        return Request("size", height=height)
    if kind != "act":
        return Request(kind)
    part, row, act, token = value.get("part"), value.get("row"), value.get("act"), value.get("token")
    if not isinstance(part, str) or part not in known:
        raise Refused("part")
    if not isinstance(row, int) or isinstance(row, bool) or not 0 <= row < max(1, known[part]):
        raise Refused("row")
    if act not in ACTS:
        raise Refused("act")
    if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
        raise Refused("token")
    return Request("act", part, row, act, token)


__all__ = ["ACTS", "ACT_OPEN_WEEK", "BlockDay", "BlockPart", "BlockRow", "FRAME_PREFIX", "LAYOUTS", "LAYOUT_HUD",
           "LAYOUT_TAB", "PART_IDS", "PART_NAMES", "Refused", "Request", "Spot", "build_parts", "check_request",
           "encode", "fill_ms", "map_sentences", "msg_acts", "msg_amp", "msg_fill", "msg_layout", "msg_load",
           "msg_motion", "msg_open", "msg_rest", "part_payload", "stem", "words_of"]
