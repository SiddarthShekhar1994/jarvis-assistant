"""The board's frames from what Jarvis already knows (the new look, part 4; PLAN section 4, DESIGN-SPEC 3.3).

Qt-free and pure: no file, no log, no network, no clock (the caller gives ``now``). The one exception: a page picture that
is not already a JPEG within the board's caps is re-encoded with QImage, imported only then. Each builder turns Jarvis's
typed data into the messages BoardView.apply takes (board.protocol.check_message passes every one of them) and never
raises for odd data; only a frame id that is not one raises ValueError (the caller's mistake):

    from_picture(picture, *, frame_id, now, hour24=False, title="")
        a LIVE picture (pictures.Picture; every string in it is cleaned already, and is cleaned again here):
        KIND_EMAIL -> mail_thread (the sender, the time, the text); KIND_OUTGOING -> mail_thread whose reply waits on
        Approvals (the frame's amber chip: "waits" set); KIND_DAY -> calendar (the day bar, the now-line horizon when
        today is shown, rows with time running down and free gaps of 30 min or more); KIND_WEEK -> calendar (one row
        per day: label, first titles, count); KIND_PAGE -> a picture frame and its picture message (the JPEG as a
        data: URL: as it is when it already is a JPEG of at most PICTURE_WIDTH px and protocol.PICTURE_BYTES, else
        re-encoded; when even that does not fit, no picture message, the frame says so and ``refused`` counts it);
        KIND_SEARCH -> text (the query as the title, the results as rows: title and host). A picture that is not ready
        -> the frame in its failed (unavailable: its warning; "retry" - the page's Try again - only when the page
        picture says one may work) or empty (on its way, not kept) state, with the picture's own note, and Built's
        ``not_ready`` set.
    from_research(answer, *, frame_id, title="")
        a web research answer (ask.research.ResearchAnswer): the answer as text, its sources as rows (title and host,
        never a link)
    from_local(answer, *, frame_id)
        an answer made on this PC by the simpler model (local_llm): its words as text, titled "On this PC" with
        "simpler model" as the meta (its label on the board)
    from_todos(actions, deadlines, *, frame_id, now, statuses=None, done_keys=(), as_of=None, hour24=False,
               notion=(), note="")
        to-dos: each Todo card (actions.ProposedAction, kind "todo") - it waits while it still waits on the owner's OK,
        is done when ``statuses`` (action id -> actions.STATUS_*, as actions.ActionStore keeps them) says so, else open;
        a dismissed one is left out - and each deadline (agenda.Deadline) not already one of them, open (done when its
        agenda.deadline_key is in ``done_keys``, todo_done's list); due words from agenda.due_label; done ones last.
        Each open or done row carries a ``key`` (the card's id, the deadline's key) for its tick; ``notion`` (PLAN-todo
        part 2) adds the rows of the owner's Notion to-do database (key "nt-" and the page's 32 hex), a card of the
        same day and words giving way to its row, and ``note`` is the code of the line under the list
    from_capture(summary, *, frame_id)
        what a capture found (capture.Summary, build plan item 3): "Capture · term.ics", a row per item - WAITS
        (amber: it waits on Approvals), ON YOUR CALENDAR, DECIDED, PAST or CAN'T ADD (with its reason) - the new
        ones first, the counts as the meta, the note ("Not checked against your calendar") and the amber chip
        "N wait on Approvals" (its go_approvals opens Approvals; it approves nothing)
    from_followups(items, *, frame_id, now=None)
        follow-ups (followups.FollowupItem) as a mail list: sender, subject, WAITING / OWED as the row's meta, the age
        ("20h", "3d": followups.age_words) as its time when ``now`` is given
    from_unread(alias, messages, *, frame_id, now=None)
        one account's unread mail (the Gmail metadata shape; an Outlook account's, outlook.OutlookMailReader.unread) as
        a mail list "Unread · <account>": sender's name, subject, age; never the snippet. Built() when none

    from_settings(view, *, frame_id)
        the settings card (plan "Jarvis changes Windows settings", part 3): ``view`` is the app's own plain data - a dict
        with "state" (protocol.SETTING_STATES), "title", "meta", "lead", "rows" ({"n", "what", "from", "to", "state",
        "why"}), "note" and "acts" ({"key", "words", "style", "disabled"}) - as settings_ui.SettingsUi.view() makes it.
        The frame is amber (the page's waits class) in the states that ask or run; every word cleaned and cut, a row
        or a button that is not one the checker takes left out. None of the owner's values is more than words here

Each returns Built: ``messages`` in order (the frame, then its picture when it has one) and ``refused`` (pictures left
out). Every string from outside goes through live.clean_line / clean_block (secrets redacted; control, bidi and invisible
characters shown as "<U+202E>"), then is cut to its cap as the page counts it (UTF-16 code units, never inside a
surrogate pair) with "…": title 60, meta 40, text 400, rows 8 (the last row "+N MORE" when more were cut). A host is cut
from its start, so its end ("….example.edu": whose site it is) always shows. Times are Jarvis's own: text_prep's clock,
pictures.time_range, agenda.due_label and its "in 19 min", followups.age_words.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from datetime import time as clock_time
from typing import Any, NamedTuple
from urllib.parse import urlsplit

from .. import actions, agenda, career, go_links, hackathons, live, persona, pictures, todo_notion
from ..followups import OWED, WAITING, age_words
from ..rundown import exam_title
from ..text_prep import clock_parts, format_time
from . import protocol

logger = logging.getLogger(__name__)

ELLIPSIS = "…"
DOT = " · "
MORE = "+{count} MORE"                  # the last row's meta when rows were cut (DESIGN-SPEC 3.5: rows 8)
WAITS_REPLY = "Reply waits on Approvals"
WAITS_EMAIL = "Email waits on Approvals"
RESEARCH_TITLE = "Web research"
TODOS_TITLE = "To-dos"
NEXT_UP_TITLE = protocol.NEXT_UP_TITLE  # the Now group's to-dos frame (the "Next up" plan, part 2)
TODOS_EMPTY = "No to-dos or deadlines."
FOLLOWUPS_TITLE = "Follow-ups"
FREE_TITLE = "Free"
FREE_MIN = 30                           # a free gap this long or longer is a "Free" row
SOON_MIN = 60                           # "in 19 min" up to this far ahead (agenda's rule)
PICTURE_WIDTH = 960                     # px: a page picture on the board is at most this wide ...
MAX_PIXELS = 16_000_000                 # ... and one bigger than this is never decoded to re-encode it
JPEG_QUALITIES = (85, 70, 55, 40)       # tried in turn until the JPEG is within protocol.PICTURE_BYTES
TOO_BIG = pictures.UNAVAILABLE_PREFIX + "too large to show on the board"
SENDER_UNKNOWN = "(sender not known)"
# The words of a calendar card's change, as LIVE's day picture tags its blocks (hud._pic_block_colors).
_ROLE_WORDS = {pictures.ROLE_NEW: "new", pictures.ROLE_AFTER: "new", pictures.ROLE_BEFORE: "was",
               pictures.ROLE_CANCEL: "cancel"}
_STRUCK = frozenset({pictures.ROLE_BEFORE, pictures.ROLE_CANCEL})
_KIND_FOR = {pictures.KIND_EMAIL: "mail_thread", pictures.KIND_OUTGOING: "mail_thread", pictures.KIND_DAY: "calendar",
             pictures.KIND_WEEK: "calendar", pictures.KIND_PAGE: "picture", pictures.KIND_SEARCH: "text"}
_EMPTY_BODIES: dict[str, dict[str, Any]] = {
    "mail_thread": {"sender": "", "time": "", "text": ""}, "calendar": {"rows": []}, "picture": {"caption": ""},
    "text": {"text": ""}, "todos": {"rows": []}, "mail_list": {"rows": []}, "capture": {"rows": [], "note": ""},
    "settings": {"state": "waits", "lead": "", "rows": [], "note": "", "acts": []},
}
CAPTURE_TITLE = "Capture"
CAPTURE_EMPTY = "Nothing to add: no events or to-dos found."
CAPTURE_WAITS = "{count} wait on Approvals"
CAPTURE_WAIT_ONE = "1 waits on Approvals"
_CAPTURE_ORDER = {"waits": 0, "cant_add": 1, "on_calendar": 2, "decided": 3, "past": 4}
_SURROGATE_RE = re.compile("[\ud800-\udfff]")
_PART_ESCAPE_RE = re.compile(r"<(?:U(?:\+[0-9A-F]{0,6})?)?$")    # the start of a "<U+202E>" a cut would split
_ADDRESSED_RE = re.compile(r"(.+?) <[^<>\s]+@[^<>\s]+>")


@dataclass(frozen=True, repr=False)
class Built:
    """What a builder made: ``messages`` for BoardView.apply in order (the frame first, then its picture when it has
    one), and ``refused``: pictures left out (too big for the board even re-encoded). ``not_ready`` (part 5c fixes,
    round 2): the frame stands for a LIVE picture that is not ready - on its way, failed or not kept - never a
    builder's own final state (an empty to-do list says "empty" and is ready): a board frame that shows a good one
    keeps it meanwhile (board.feed). repr: kinds and counts only."""

    messages: tuple[dict[str, Any], ...] = ()
    refused: int = 0
    not_ready: bool = False

    @property
    def frame(self) -> dict[str, Any] | None:
        return self.messages[0] if self.messages else None

    def __repr__(self) -> str:
        kinds = ", ".join(str(message.get("kind") or message.get("type")) for message in self.messages)
        return f"Built([{kinds}], refused={self.refused})"


# --------------------------------------------------------------------------
# Words: cleaned, then cut as the page counts them
# --------------------------------------------------------------------------

def _units(char: str) -> int:
    return 2 if ord(char) > 0xFFFF else 1


def cut(text: str, cap: int) -> str:
    """``text`` within ``cap`` UTF-16 code units: as it is, else cut (at a space near the end when there is one; never
    inside a surrogate pair, nor inside an escape such as "<U+202E>": a part of one would hide what it shows) and ended
    with "…"."""
    if protocol.units(text) <= cap:
        return text
    budget, used = max(0, cap - 1), 0
    kept: list[str] = []
    for char in text:
        size = _units(char)
        if used + size > budget:
            break
        kept.append(char)
        used += size
    head = _PART_ESCAPE_RE.sub("", "".join(kept))
    space = head.rfind(" ")
    if space >= len(head) * 2 // 3:     # a word ends close to the cut: cut there instead
        head = head[:space]
    return head.rstrip() + ELLIPSIS


def cut_host(text: str, cap: int) -> str:
    """A host within ``cap`` units, cut from its start ("…cs.example.edu"): the end says whose site it is."""
    if protocol.units(text) <= cap:
        return text
    budget, used = max(0, cap - 1), 0
    kept: list[str] = []
    for char in reversed(text):
        size = _units(char)
        if used + size > budget:
            break
        kept.append(char)
        used += size
    return ELLIPSIS + "".join(reversed(kept)).lstrip(" .")


def _escape(text: str) -> str:
    """Lone surrogates (never text) shown as live does its escapes: "<U+D800>"."""
    return _SURROGATE_RE.sub(lambda match: f"<U+{ord(match.group(0)):04X}>", text)


def clean(value: Any, cap: int = 0) -> str:
    """One line from outside: live.clean_line (secrets redacted, line breaks as " ↵ ", control / bidi / invisible
    characters as "<U+202E>"), lone surrogates escaped too, then cut to ``cap`` units ("…"; 0 = not cut)."""
    text = _escape(live.clean_line(value, 0))
    return cut(text, cap) if cap > 0 else text


def clean_text(value: Any, cap: int) -> str:
    """A block from outside as one paragraph (a mail's text): live.clean_block, its breaks as spaces, cut to ``cap``."""
    text = _escape(" ".join(live.clean_block(value, 0)[0].split()))
    return cut(text, cap)


def _check_id(frame_id: Any) -> str:
    if not protocol.is_frame_id(frame_id):
        raise ValueError("frame_id is not a frame id (1 to 40 letters, digits, '-' or '_')")
    return frame_id


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _wall(now: Any) -> datetime:
    """``now`` as a naive wall time (an aware one in its own zone: the app's clock is this PC's)."""
    if isinstance(now, datetime):
        return now.replace(tzinfo=None)
    if isinstance(now, date):
        return datetime.combine(now, clock_time())
    return datetime(2000, 1, 1)


def _frame(frame_id: str, kind: str, title: str, *, meta: str = "", body: dict[str, Any] | None = None,
           status: str = "ok", status_text: str = "", status_meta: str = "", waits: str = "") -> dict[str, Any]:
    return {"type": "frame", "id": frame_id, "kind": kind, "title": cut(title, protocol.TITLE_CAP),
            "meta": cut(meta, protocol.META_CAP), "body": body if body is not None else dict(_EMPTY_BODIES[kind]),
            "status": status, "status_text": cut(status_text, protocol.WORDS_CAP),
            "status_meta": cut(status_meta, protocol.META_CAP), "waits": cut(waits, protocol.WAITS_CAP)}


def _capped(rows: list[dict[str, Any]], more: Callable[[int], dict[str, Any]], hidden: int = 0) -> list[dict[str, Any]]:
    """At most ROWS_CAP rows; when rows were cut (or ``hidden`` ones were never given), the last one is the "+N MORE"
    row ``more(N)`` (only its meta shows)."""
    hidden = max(0, int(hidden or 0))
    if len(rows) <= protocol.ROWS_CAP and not hidden:
        return rows
    keep = min(len(rows), protocol.ROWS_CAP - 1)
    return rows[:keep] + [more(len(rows) - keep + hidden)]


def _more_words(count: int) -> str:
    return MORE.format(count=count)


def _text_more(count: int) -> dict[str, Any]:
    return {"lead": "", "text": "", "meta": _more_words(count)}


def _calendar_more(count: int) -> dict[str, Any]:
    return {"time": "", "title": "", "meta": _more_words(count), "state": ""}


def _todo_more(count: int) -> dict[str, Any]:
    return {"text": "", "meta": _more_words(count), "state": "open", "key": ""}


def _mail_more(count: int) -> dict[str, Any]:
    return {"sender": "", "time": "", "subject": "", "meta": _more_words(count), "unread": False}


# --------------------------------------------------------------------------
# LIVE's pictures
# --------------------------------------------------------------------------

def from_picture(picture: Any, *, frame_id: str, now: datetime, hour24: bool = False, title: str = "") -> Built:
    """A LIVE picture as the board's frame (and the picture message of a page picture): see the module doc. ``title``
    overrides the frame's title (else the subject, the headline, the query or the caption). Built() for a picture the
    board does not show."""
    frame_id = _check_id(frame_id)
    kind = _KIND_FOR.get(getattr(picture, "kind", ""))
    if kind is None:
        return Built()
    state = getattr(picture, "state", "")
    if state != live.PICTURE_READY or _data_of(picture) is None:
        return Built((_not_ready(picture, kind, frame_id, title),), not_ready=True)
    builder = {pictures.KIND_EMAIL: _mail, pictures.KIND_OUTGOING: _mail, pictures.KIND_DAY: _day,
               pictures.KIND_WEEK: _week, pictures.KIND_SEARCH: _search}.get(picture.kind)
    if builder is not None:
        return Built((builder(picture, frame_id, now, title),))
    return _page(picture, frame_id, now, bool(hour24), title)


def _data_of(picture: Any) -> Any:
    name = {pictures.KIND_EMAIL: "mail", pictures.KIND_OUTGOING: "mail", pictures.KIND_DAY: "day",
            pictures.KIND_WEEK: "week", pictures.KIND_PAGE: "page", pictures.KIND_SEARCH: "search"}[picture.kind]
    return getattr(picture, name, None)


def _title_of(picture: Any, title: str) -> str:
    shown = clean(title, protocol.TITLE_CAP)
    if shown:
        return shown
    data = _data_of(picture)
    if picture.kind in (pictures.KIND_EMAIL, pictures.KIND_OUTGOING) and data is not None:
        shown = clean(data.head.subject or pictures.NO_SUBJECT, protocol.TITLE_CAP)
    elif picture.kind == pictures.KIND_DAY and data is not None:
        shown = clean(data.headline, protocol.TITLE_CAP)
    elif picture.kind == pictures.KIND_SEARCH and data is not None:
        shown = clean(data.query, protocol.TITLE_CAP)
    return shown or clean(getattr(picture, "caption", ""), protocol.TITLE_CAP)


_STATE_WORDS = {live.PICTURE_UNAVAILABLE: "Picture unavailable", live.PICTURE_DROPPED: "Picture not kept",
                live.PICTURE_PENDING: pictures.NOTE_OPENING}


def _not_ready(picture: Any, kind: str, frame_id: str, title: str) -> dict[str, Any]:
    """The frame in its failed (unavailable) or empty (on its way, not kept) state, saying the picture's own note. A
    failed page picture the snapshotter can take again (its ``retry``: a passing failure, not tried again yet) has
    "retry": the page offers Try again; any other failure keeps its words with no button."""
    state = getattr(picture, "state", "")
    note = clean(getattr(picture, "note", "") or _STATE_WORDS.get(state, "Picture unavailable"), protocol.WORDS_CAP)
    body = dict(_EMPTY_BODIES[kind])
    page = getattr(picture, "page", None)
    if kind == "picture" and page is not None:
        body["caption"] = _caption(page)
    frame = _frame(frame_id, kind, _title_of(picture, title), body=body,
                   status="failed" if state == live.PICTURE_UNAVAILABLE else "empty", status_text=note)
    if state == live.PICTURE_UNAVAILABLE and kind == "picture" and getattr(page, "retry", False) is True:
        frame["retry"] = True                  # the page's Try again (its request: board.protocol "retry")
    return frame


def _name_of(sender: str) -> str:
    """"Ana Lima" of "Ana Lima <ana@example.com>"; the address when there is no name."""
    found = _ADDRESSED_RE.fullmatch(sender)
    return found.group(1).strip() if found else sender


def _mail_time(when: str, now: datetime) -> str:
    """A mail's time as its picture says it ("Fri Oct 9 2026, 2:41 PM": pictures' own words), the clock alone when the
    mail is today's."""
    today = _wall(now).date()
    prefix = f"{pictures.day_label(today)} {today.year}, "
    return when[len(prefix):] if when.startswith(prefix) else when


def _mail(picture: Any, frame_id: str, now: datetime, title: str) -> dict[str, Any]:
    mail = picture.mail
    head = mail.head
    account = clean(mail.account, protocol.META_CAP)
    text = clean_text(mail.body, protocol.TEXT_CAP) if mail.body_kept else ""
    if mail.outgoing:      # what a Reply / Email card sends: it waits on the owner's OK, on Approvals only
        body = {"sender": clean(f"To {head.to}" if head.to else "", protocol.TITLE_CAP), "time": "", "text": text}
        waits = WAITS_REPLY if str(mail.reply_line).startswith("Reply") else WAITS_EMAIL
        return _frame(frame_id, "mail_thread", _title_of(picture, title), meta=account, body=body, waits=waits)
    when = _mail_time(clean(head.when), now)
    body = {"sender": clean(_name_of(clean(head.sender)) or SENDER_UNKNOWN, protocol.TITLE_CAP),
            "time": cut(when, protocol.META_CAP), "text": text}
    return _frame(frame_id, "mail_thread", _title_of(picture, title), meta=DOT.join(p for p in (account, when) if p),
                  body=body)


def _range(start_min: int, end_min: int, hour24: bool) -> str:
    """"10:00-10:30 AM" / "10:00-10:30" (pictures.time_range) of minutes after midnight."""
    base = datetime(2000, 1, 1)
    return pictures.time_range(base + timedelta(minutes=start_min), base + timedelta(minutes=end_min), hour24)


def _length(minutes: int) -> str:
    """A free gap's length: "45 min", "1 h 30", "2 h"."""
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest:02d}" if rest else f"{hours} h"


def _tick_text(minute: int, hour24: bool) -> str:
    hour = (minute // 60) % 24
    return str(hour) if hour24 else str(hour % 12 or 12)


def _day(picture: Any, frame_id: str, now: datetime, title: str) -> dict[str, Any]:
    """A calendar card's change on its day, or a day as read: the bar from the first to the last hour (events, the
    next one bright, free gaps dashed, the now tick), the now-line horizon when today is shown, then the rows."""
    day = picture.day
    hour24 = bool(day.hour24)
    single = len(day.days) == 1
    today = single and day.now_column == 0
    wall = _wall(now)
    now_min = wall.hour * 60 + wall.minute if today else -1
    blocks = list(day.blocks)
    timed = sorted((block for block in blocks if not block.all_day and not block.timeless),
                   key=lambda block: (block.column, block.start_min, block.end_min))
    busy = [block for block in timed if block.role not in _STRUCK]
    upcoming = next((block for block in busy if block.start_min > now_min), None) if today else None
    rows: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for block in blocks:
        rows.append(((block.column, 0 if block.all_day else 1 if block.timeless else 2, block.start_min,
                      block.end_min), _block_row(block, day, today, now_min, upcoming, hour24)))
    gaps: list[tuple[int, int]] = []
    if single:
        reach = -1
        for block in busy:
            if reach >= 0 and block.start_min - reach >= FREE_MIN and not (today and block.start_min <= now_min):
                gaps.append((reach, block.start_min))
            reach = max(reach, block.end_min)
    for start, end in gaps:
        rows.append(((0, 2, start, start), {"time": _range(start, end, hour24), "title": FREE_TITLE,
                                            "meta": _length(end - start), "state": "free"}))
    rows.sort(key=lambda pair: pair[0])
    shown = [row for _key, row in rows]
    if len(shown) > protocol.ROWS_CAP:            # free gaps go first: they are the bar's too
        shown = [row for row in shown if row["state"] != "free"]
    body: dict[str, Any] = {"first": 0, "last": 0, "now_min": -1, "ticks": [], "spans": [], "now": "",
                            "rows": _capped(shown, _calendar_more, day.others_more)}
    if single and day.last_min > day.first_min:
        first, last = int(day.first_min), int(day.last_min)
        spans = [{"start": max(first, min(last, block.start_min)), "end": max(first, min(last, block.end_min)),
                  "kind": "next" if block is upcoming else "busy"} for block in busy]
        spans += [{"start": max(first, start), "end": min(last, end), "kind": "free"} for start, end in gaps]
        spans = [span for span in spans if span["end"] > span["start"]]
        spans.sort(key=lambda span: (span["start"], span["end"]))
        body.update(first=first, last=last, spans=spans[:protocol.SPANS_CAP],
                    ticks=[{"at": minute, "text": _tick_text(minute, hour24)}
                           for minute in range(first, last + 1, 120)][:protocol.TICKS_CAP],
                    now_min=now_min if today and first <= now_min <= last else -1)
    if today:
        body["now"] = cut(clock_parts(wall, hour24=hour24)[0], protocol.PILL_CAP)
    events = sum(1 for block in blocks if block.role != pictures.ROLE_BEFORE) + day.others_more   # a move is one
    meta = DOT.join([*(clean(label) for label in day.days), _plural(events, "event")])
    return _frame(frame_id, "calendar", _title_of(picture, title), meta=meta, body=body)


def _block_row(block: Any, day: Any, today: bool, now_min: int, upcoming: Any, hour24: bool) -> dict[str, Any]:
    if block.all_day:
        time_text = agenda.ALL_DAY_TEXT
    elif block.timeless:
        time_text = ""
    else:
        time_text = _range(block.start_min, block.end_min, hour24)
    words: list[str] = []
    state = ""
    if block.role in _ROLE_WORDS:
        state = "struck" if block.role in _STRUCK else "new"
        words.append(_ROLE_WORDS[block.role])
    elif block.chip:
        words.append(clean(block.chip))
    if today and not block.all_day and not block.timeless and block.role not in _STRUCK:
        if block.end_min <= now_min and not state:
            state = "past"
        elif block.start_min <= now_min < block.end_min:
            state = state or "now"
            words.insert(0, "now")
        elif block is upcoming:
            state = state or "next"
            minutes = block.start_min - now_min
            if minutes <= SOON_MIN:
                words.insert(0, f"in {minutes} min")
    if block.timeless:
        words.append(clean(block.time_text))
    if len(day.days) > 1 and 0 <= block.column < len(day.days):
        words.append(clean(day.days[block.column]))
    return {"time": cut(time_text, protocol.META_CAP), "title": clean(block.title or pictures.NO_TITLE,
                                                                       protocol.TITLE_CAP),
            "meta": cut(DOT.join(word for word in words if word), protocol.META_CAP), "state": state}


def _week(picture: Any, frame_id: str, now: datetime, title: str) -> dict[str, Any]:
    """The days of an Ask's calendar read: one row each (its label, its first titles, how many events)."""
    week = picture.week
    rows = [{"time": clean(column.label, protocol.META_CAP),
             "title": clean(DOT.join(column.titles), protocol.TITLE_CAP),
             "meta": _plural(int(column.count), "event"), "state": "today" if column.today else ""}
            for column in week.columns]
    body = {"first": 0, "last": 0, "now_min": -1, "ticks": [], "spans": [], "now": "",
            "rows": _capped(rows, _calendar_more)}
    return _frame(frame_id, "calendar", _title_of(picture, title), meta=_plural(int(week.total), "event"), body=body)


# A web search's frame is keyed by its query (desk_ui.picture_key: "search:" and the query folded): what made it, so the
# second screen leaves it out (its title is the model's query) without reading its words (part 7 fixes).
SEARCH_KEY = "search:"


def _search(picture: Any, frame_id: str, now: datetime, title: str) -> dict[str, Any]:
    """One web search: the query as the title, each result's title and host (words, never a link)."""
    search = picture.search
    rows = []
    for hit in search.hits:
        host = clean(hit.host)
        words = clean(hit.title)
        rows.append({"lead": "", "text": cut(words or host or "(no title)", protocol.TITLE_CAP),
                     "meta": cut_host(host, protocol.META_CAP) if words else ""})
    text = "" if rows else pictures.SEARCH_UNREAD if search.unread else pictures.SEARCH_EMPTY
    body = {"text": text, "rows": _capped(rows, _text_more, search.more)}
    return _frame(frame_id, "text", _title_of(picture, title), meta=clean(picture.caption, protocol.META_CAP),
                  body=body)


REDIRECTED = ", redirected to "


def _caption(page: Any) -> str:
    """A page picture's caption: its host as words, and where it was redirected to (each host cut from its start when
    both do not fit: "…example.org")."""
    host = clean(getattr(page, "host", ""))
    final = clean(getattr(page, "final_host", ""))
    if not final:
        return cut_host(host, protocol.TITLE_CAP)
    host = host or "?"
    room = protocol.TITLE_CAP - len(REDIRECTED)
    first = cut_host(host, max(room // 2, room - protocol.units(final)))
    return f"{first}{REDIRECTED}{cut_host(final, room - protocol.units(first))}"


def _page(picture: Any, frame_id: str, now: datetime, hour24: bool, title: str) -> Built:
    page = picture.page
    meta = format_time(_wall(now), hour24=hour24)
    jpeg = board_jpeg(getattr(page, "image", b""))
    if jpeg is not None:
        message = {"type": "picture", "id": frame_id,
                   "src": protocol.PICTURE_PREFIX + base64.b64encode(jpeg).decode("ascii")}
        try:
            protocol.check_message(message, {frame_id})
        except protocol.Refused:
            jpeg = None
    if jpeg is None:
        frame = _frame(frame_id, "picture", _title_of(picture, title), meta=meta, body={"caption": _caption(page)},
                       status="empty", status_text=TOO_BIG)
        return Built((frame,), refused=1)
    frame = _frame(frame_id, "picture", _title_of(picture, title), meta=meta, body={"caption": _caption(page)})
    return Built((frame, message))


# --------------------------------------------------------------------------
# A page picture's JPEG
# --------------------------------------------------------------------------

_SOF = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}    # frame headers (not DHT, JPG, DAC)


def jpeg_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) of a JPEG from its frame header, read without decoding it; None when ``data`` is not one."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    at = 2
    while at + 4 <= len(data):
        if data[at] != 0xFF:
            return None
        marker = data[at + 1]
        if marker == 0xFF:                               # a fill byte
            at += 1
            continue
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:     # no length
            at += 2
            continue
        if marker in (0xD9, 0xDA):                       # the end, or the scan, before any frame header
            return None
        length = int.from_bytes(data[at + 2:at + 4], "big")
        if length < 2:
            return None
        if marker in _SOF:
            if at + 9 > len(data):
                return None
            height = int.from_bytes(data[at + 5:at + 7], "big")
            width = int.from_bytes(data[at + 7:at + 9], "big")
            return (width, height) if width and height else None
        at += 2 + length
    return None


def board_jpeg(data: Any) -> bytes | None:
    """``data`` (a page picture's image) as a JPEG within the board's caps: as it is when it already is one of at most
    PICTURE_WIDTH px wide and protocol.PICTURE_BYTES; else re-encoded with QImage (scaled to PICTURE_WIDTH, the quality
    lowered step by step); None when even that does not fit (or it is no picture)."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        return None
    data = bytes(data)
    size = jpeg_size(data)
    if size is not None and size[0] <= PICTURE_WIDTH and len(data) <= protocol.PICTURE_BYTES:
        return data
    return _reencode(data)


def _reencode(data: bytes) -> bytes | None:
    try:
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt
        from PySide6.QtGui import QImage, QImageReader

        source = QBuffer()
        source.setData(QByteArray(data))
        source.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(source)
        size = reader.size()
        if not size.isValid() or size.width() <= 0 or size.height() <= 0 or \
                size.width() * size.height() > MAX_PIXELS:
            return None
        if size.width() > PICTURE_WIDTH:
            reader.setScaledSize(QSize(PICTURE_WIDTH, max(1, round(size.height() * PICTURE_WIDTH / size.width()))))
        image = reader.read()
        source.close()
        if image.isNull():
            return None
        if image.width() > PICTURE_WIDTH:              # a reader that does not scale while it reads
            image = image.scaledToWidth(PICTURE_WIDTH, Qt.TransformationMode.SmoothTransformation)
        image = image.convertToFormat(QImage.Format.Format_RGB32)
        for quality in JPEG_QUALITIES:
            out = QByteArray()
            buffer = QBuffer(out)
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            saved = image.save(buffer, "JPG", quality)
            buffer.close()
            if saved and 0 < out.size() <= protocol.PICTURE_BYTES:
                return bytes(out.data())
        return None
    except Exception:  # noqa: BLE001 - no picture rather than an error
        return None


# --------------------------------------------------------------------------
# Research, to-dos, follow-ups
# --------------------------------------------------------------------------

def from_research(answer: Any, *, frame_id: str, title: str = "") -> Built:
    """A web research answer: the answer as text, its sources as rows (each source's title and its host as words; never
    its address, never a link). ``title`` (Ask's topic) else "Web research"."""
    frame_id = _check_id(frame_id)
    rows: list[dict[str, Any]] = []
    for item in tuple(getattr(answer, "sources", ()) or ()):
        if not isinstance(item, (tuple, list)) or len(item) < 2:
            continue
        name, url = item[0], item[1]
        host = clean(actions.link_host(url) if isinstance(url, str) else "")
        words = clean(name) if isinstance(name, str) else ""
        if not words and not host:
            continue
        rows.append({"lead": "", "text": cut(words or host, protocol.TITLE_CAP),
                     "meta": cut_host(host, protocol.META_CAP) if words else ""})
    body = {"text": clean(getattr(answer, "answer", ""), protocol.TEXT_CAP), "rows": _capped(rows, _text_more)}
    return Built((_frame(frame_id, "text", clean(title, protocol.TITLE_CAP) or RESEARCH_TITLE,
                         meta=_plural(len(rows), "source"), body=body),))


LOCAL_TITLE = "On this PC"
LOCAL_META = "simpler model"


def from_local(answer: Any, *, frame_id: str) -> Built:
    """An answer made on this PC by the simpler model (local_llm): its words as text under "On this PC", "simpler
    model" as the meta - the label that it is not Claude's. Never rows, a link or a chip."""
    frame_id = _check_id(frame_id)
    body = {"text": clean(answer if isinstance(answer, str) else "", protocol.TEXT_CAP), "rows": []}
    return Built((_frame(frame_id, "text", LOCAL_TITLE, meta=LOCAL_META, body=body),))


def _due_point(due: Any, now: datetime) -> datetime | None:
    """A due date or time as a naive wall time to sort by (a date at its end, as agenda sorts deadlines)."""
    if isinstance(due, datetime):
        if due.utcoffset() is None:
            return due
        try:
            zone = now.tzinfo if isinstance(now, datetime) and now.utcoffset() is not None else None
            return (due.astimezone(zone) if zone is not None else due.astimezone()).replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            return due.replace(tzinfo=None)
    if isinstance(due, date):
        return datetime.combine(due, clock_time.max)
    return None


def _due_words(due: Any, now: datetime) -> str:
    if not isinstance(due, (date, datetime)):
        return ""
    try:
        return agenda.due_label(due, now)[0]
    except Exception:  # noqa: BLE001 - an odd date: no words
        return ""


def todo_key(value: Any) -> str:
    """A to-do row's key for its tick (the card's action id, a deadline's agenda.deadline_key); "" when it is not one the
    page may be sent."""
    return value if isinstance(value, str) and protocol.is_todo_key(value) else ""


@dataclass(frozen=True, repr=False)
class NextUpItem:
    """A briefing item that goes into the "Next up" list (from_todos' ``briefing``), given most important first: its exact
    ``title`` (the merge key), the ``why`` as the summary, ``when`` its due words, ``link`` its own https link (Go; "" none),
    ``acts`` its buttons (protocol.BRIEFING_ROW_ACTS words) with ``token`` the briefing row's token (rundown_ui.row_token)
    and ``action_id`` the card it acts on ("" none); ``due`` and the flags below place it in the list. repr: counts."""

    title: str
    key: str = ""
    why: str = ""
    when: str = ""
    link: str = ""
    acts: tuple[str, ...] = ()
    token: str = ""
    action_id: str = ""
    due: date | None = None             # the day its due words name (None: no day); with ``overdue``, ``exam`` (an exam due
    overdue: bool = False               # within a day: rundown.exam_soon) and ``career`` they place it in the list
    exam: bool = False
    career: bool = False

    def __repr__(self) -> str:
        return f"NextUpItem(acts={len(self.acts)})"


LOOKS_DONE_ASK = "Mark done?"     # the row's own tick is the one tap (Notion is written only by that tick)


def looks_done_words(day: str) -> str:
    """ "looks done (mail Dec 3) · Mark done?" for a row a mail shows done (career_done; at most 37 units, under
    META_CAP); "looks done (mail Dec 3)" if the question would not fit; "" for a day that does not parse."""
    try:
        when = date.fromisoformat(day)
    except (TypeError, ValueError):
        return ""
    words = f"looks done (mail {when.strftime('%b')} {when.day})"
    asked = f"{words}{DOT}{LOOKS_DONE_ASK}"
    return asked if protocol.units(asked) <= protocol.META_CAP else words


def _notion_meta(row: Any, now: datetime) -> str:
    """A Notion to-do's meta: its due words (the undated ones In progress say so), then its course code when both fit
    META_CAP. A code with no letter in it (a bare number such as a section's id) is never shown: the Notion row carries no
    course name, so there is nothing else to say."""
    due = getattr(row, "due", None)
    undated = "In progress" if getattr(row, "origin", "") == "In progress" else ""
    words = _due_words(due, now) if due is not None else undated
    looks_done = str(getattr(row, "looks_done", "") or "")
    if looks_done and not getattr(row, "done", False):
        words = looks_done_words(looks_done) or words     # a mail shows it done: his tick marks it (career_done)
    code = clean(getattr(row, "course_code", "") or "", protocol.META_CAP)
    if not any(char.isalpha() for char in code):
        code = ""                                         # a bare number ("12345": a section id) says nothing to the owner
    joined = f"{words}{DOT}{code}" if words and code else words or code
    return joined if code and protocol.units(joined) <= protocol.META_CAP else words


HOST_CAP = 60                           # the host shown by a Go (cut from its start: its end says whose site it is)
# Hosts whose Go says nothing: the sites Jarvis itself links to (a card's Open list, Notion and Google's own pages).
_QUIET_HOSTS = (*actions.BUILTIN_LINK_HOSTS, "notion.so", "*.notion.so", "mail.google.com", "calendar.google.com")


def host_note(link: Any, cap: int = HOST_CAP) -> str:
    """The host a link opens (cut from its start), with the IDN warning for an "xn--" host - the words the briefing rows show
    next to their Open; "" for no link or no host."""
    host = actions.link_host(link) if isinstance(link, str) and link else ""
    if not host:
        return ""
    shown = cut_host(host, cap)
    return f"{shown} - {actions.IDN_WARNING}" if actions.idn_host(link) else shown


def go_host(link: Any) -> str:
    """The host note of a Go's link - "" for a site of Jarvis's own (Gmail, Calendar, Notion, Docs, Drive, Meet, Slack, Canvas),
    where the row's own words already say where it goes: any other host is shown, so a Go never opens a place unseen."""
    if not isinstance(link, str) or not link:
        return ""
    host = actions.link_host(link).casefold()
    try:
        path = urlsplit(link).path
    except ValueError:
        path = ""
    if actions._host_listed(host, _QUIET_HOSTS) or (host == "www.google.com" and path.startswith("/calendar/")):  # noqa: SLF001
        return ""
    return host_note(link)


def _set_go(built: dict[str, Any], go: Any, token: str) -> None:
    """The row's Go token and the host it opens (when that host is not one of Jarvis's own)."""
    built["go"] = token
    try:
        host = go_host(go.links.resolve(token))
    except Exception:  # noqa: BLE001 - a Go with no host words
        host = ""
    if host:
        built["host"] = host


def _with_go(built: dict[str, Any], go: Any, method: str, source: Any) -> dict[str, Any]:
    """``built`` (a to-do row) with the one-line ``summary`` and the Go ``token`` that ``go.<method>(source)`` (go_links.TodoGo:
    a Target) gives; a row that is done keeps its summary and has no Go. Nothing when ``go`` is None or it fails."""
    if go is None:
        return built
    try:
        target = getattr(go, method)(source)
        summary = clean(getattr(target, "summary", "") or "", protocol.SUMMARY_CAP)
        token = getattr(target, "token", "") or ""
    except Exception as exc:  # noqa: BLE001 - a row without its summary and Go: the frame is still the list
        logger.debug("Board: a to-do row's Go was not made (%s)", type(exc).__name__)
        return built
    if summary and built.get("text"):
        built["summary"] = summary
    if token and built.get("text") and built.get("state") != "done" and protocol.GO_TOKEN_RE.fullmatch(token):
        _set_go(built, go, token)
    return built


class _Ref(NamedTuple):
    """What a to-do row is, for the "Next up" merge and order: its title, the card it is ("" none), its due point (None: no
    due), whether that has a time and whether it is a Career row."""

    title: str
    card: str
    point: datetime | None
    timed: bool
    career: bool = False


def _item_row(item: NextUpItem, go: Any) -> dict[str, Any]:
    """A briefing item with no row of its own yet, as a to-do row: open, no tick (it is not in Notion or a card: its own
    buttons settle it), its due words as the meta, its why as the summary and its Go."""
    title = str(item.title or "")
    built: dict[str, Any] = {"text": clean(agenda.strip_lead(title) or pictures.NO_TITLE, protocol.TITLE_CAP),
                             "meta": clean(item.when or "", protocol.META_CAP), "state": "open", "key": ""}
    why = clean(" ".join(str(item.why or "").split()), protocol.SUMMARY_CAP)
    if why:
        built["summary"] = why
    _with_go(built, go, "item", item)
    _item_acts(built, item)
    return built


def _merge_item(row: dict[str, Any], item: NextUpItem, go: Any) -> None:
    """The briefing ``item`` that is this row too: its why is the summary (when it has one), a row with no Go of its own
    takes the item's, and an open row takes the item's buttons - with Done left to the row's own tick when it has a box,
    and Open left to Go when it has one."""
    why = clean(" ".join(str(item.why or "").split()), protocol.SUMMARY_CAP)
    if why and row.get("text"):
        row["summary"] = why
    if "go" not in row and row.get("state") != "done":
        try:
            token = getattr(go.item(item), "token", "") if go is not None else ""
        except Exception:  # noqa: BLE001 - no Go then
            token = ""
        if token and protocol.GO_TOKEN_RE.fullmatch(token):
            _set_go(row, go, token)
    _item_acts(row, item)


def _item_acts(row: dict[str, Any], item: NextUpItem) -> None:
    """An open row takes the item's buttons and its token (nothing when none is left or the token is not one). One row, one
    way to mark it done: a row with a tick (a key) never has the briefing's Done button; one with none keeps it."""
    if row.get("state") not in ("open", "waits") or not row.get("text"):
        return
    acts = [act for act in item.acts if act in protocol.BRIEFING_ROW_ACTS
            and not (act == "done" and row.get("key")) and not (act == "open" and row.get("go"))]
    acts = list(dict.fromkeys(acts))[:protocol.BRIEFING_ROW_ACTS_CAP]
    if acts and protocol.BRIEFING_TOKEN_RE.fullmatch(item.token or ""):
        row["acts"], row["act_token"] = acts, item.token


def _with_plan(items: list[tuple[tuple[Any, ...], dict[str, Any], _Ref]], plan: Any
               ) -> tuple[list[tuple[tuple[Any, ...], dict[str, Any], _Ref]], int, set[int]]:
    """``items`` (the "Next up" rows before they are ordered) as ``plan`` says (see from_todos): the rows put off to later left
    out, every other open row given its ``ref``, slots, back mark and calendar mark. (the items, how many were left out, the
    ids of the rows that came back). The words of a left-out row go to ``plan.hidden_titles`` (the Briefing group must not draw
    what the list holds back)."""
    from .. import next_up_time

    kept: list[tuple[tuple[Any, ...], dict[str, Any], _Ref]] = []
    left_out = 0
    back: set[int] = set()
    for entry in items:
        row, ref_ = entry[1], entry[2]
        if row.get("state") != "open" or not row.get("text"):
            kept.append(entry)
            continue
        ref = next_up_time.ref_of(row.get("key", ""), ref_.title)
        if plan.hidden(ref):
            left_out += 1
            plan.hidden_titles.add(go_links.title_key(ref_.title))
            continue
        row["ref"] = ref
        plan.titles[ref] = agenda.strip_lead(str(ref_.title or ""))      # (the block's title: the row's words, not cut)
        mark = plan.mark(ref)
        if mark is not None:
            row["sched"], waiting = mark
            if waiting:
                row["sched_wait"] = True
        else:
            slots = plan.slots(row.get("text", ""), row.get("summary", ""))
            if slots:
                row["slots"] = [{"at": slot.at.isoformat(timespec="minutes"), "text": clean(slot.text, protocol.META_CAP)}
                                for slot in slots[:protocol.SLOTS_CAP]]
        if plan.back(ref):
            row["back"] = True
            back.add(id(row))
        kept.append(entry)
    return kept, left_out, back


def _plan_body(plan: Any) -> dict[str, Any]:
    """The frame's own words for the popovers: the Later choices and the picker's days (next_up_time.Plan)."""
    return {"later": [{"word": choice.word, "text": clean(choice.text, protocol.META_CAP)} for choice in plan.choices()],
            "pick": {"days": [{"day": day.day.isoformat(), "text": clean(day.text, protocol.PICK_DAY_CAP),
                               "from": day.first} for day in plan.pick_days()], "h24": bool(plan.hour24)}}


def _fold_notion(rows: Iterable[Any], now: datetime) -> list[Any]:
    """The Notion rows with each task once (NEXT UP only): rows of the same words (go_links.fold_key: lead word, case,
    punctuation and a last "only" aside), the same due day (or both none) and the same state (open or done) are one task.
    The one kept is the one due soonest, then the one with a course code, then the one with the longer title, then the
    first. A row with no usable key, or with no words, is never folded. Other rows keep their order."""
    rows = list(rows or ())
    groups: dict[tuple[str, date | None, bool], list[int]] = {}
    for index, row in enumerate(rows):
        words = go_links.fold_key(getattr(row, "title", ""))
        if not words or not todo_key(getattr(row, "key", "")):
            continue
        point = _due_point(getattr(row, "due", None), now)
        groups.setdefault((words, point.date() if point else None, bool(getattr(row, "done", False))), []).append(index)
    drop: set[int] = set()
    for members in groups.values():
        if len(members) < 2:
            continue

        def better(index: int) -> tuple[Any, ...]:
            row = rows[index]
            point = _due_point(getattr(row, "due", None), now)
            code = str(getattr(row, "course_code", "") or "")
            return (point or datetime.max, not any(char.isalpha() for char in code),
                    -len(str(getattr(row, "title", "") or "")), index)

        keep = min(members, key=better)
        drop.update(index for index in members if index != keep)
    if drop:
        logger.debug("Board: %d repeated Notion row(s) folded", len(drop))
    return [row for index, row in enumerate(rows) if index not in drop]


def from_todos(todos: Iterable[Any], deadlines: Iterable[Any], *, frame_id: str, now: datetime,
               statuses: Mapping[str, str] | None = None, done_keys: Collection[str] = (),
               as_of: datetime | None = None, hour24: bool = False, notion: Iterable[Any] = (),
               note: str = "", go: Any = None, briefing: Iterable[NextUpItem] = (), next_up: bool = False,
               plan: Any = None) -> Built:
    """To-dos (see the module doc): a waiting one an amber diamond and WAITS, a done one a check and DONE, an open one
    its due words; dated ones by their due, undated after them, done ones last. Every open or done row has a ``key`` -
    a card's action id, a deadline's agenda.deadline_key - for its tick, and keeps its due words as its meta in either
    state (an un-tick shows them again); a WAITS row has none. A deadline whose key is in ``done_keys`` (the owner
    ticked it: todo_done.TodoDoneStore.keys) is a done row. ``as_of`` (the time the sources were last read,
    todo_rescan.ReadStamps.as_of) ends the frame's meta with "as of 2:10 PM" (``hour24``: "14:10").
    ``notion`` (PLAN-todo part 2: todo_notion.NotionTodo rows - key "nt-" and 32 hex, title, due, course_code, done,
    unsaved) are rows of the owner's Notion to-do database: open or done, with a box; a done one that Notion has not
    taken yet (``unsaved``) says NOT SAVED. A card of the same day and words (agenda.same_title) is dropped in favour of
    its row. ``note`` is a code of protocol.TODO_NOTES (the line under the list); a note alone makes a frame of no
    rows. ``go`` (go_links.TodoGo, or None) gives each row its one-line ``summary`` and, when Jarvis knows where the task
    is done, a ``go`` token the page asks for by ("go_item"); the links stay in Python.

    ``briefing`` and ``next_up`` (the "Next up" plan: NextUpItem, most important first) make the list the one list, called
    NEXT UP. A briefing item that is a row - its title exactly a row's (go_links.title_key: lead word, case and punctuation
    aside; never fuzzy) when that title has words of its own (go_links.matchable), or, for a short or generic title, the same
    exact words and the same due day on both sides, or the item acts on the row's own card id - is that row: its why the
    summary, its buttons on the row (a Go of the row's own is kept), the row's tick kept (and then no Done button: one row,
    one way to mark it done). One with no row is a row of its own. It claims the first row that is it (Notion, then a card,
    then a deadline); a second row of the same words stays as it was. The order (``next_up``; other frames keep the old one):
    an exam due within a day; what is overdue or due today - the briefing's items first, in its order, then the rest (the
    Notion list's today-first order when it is the source, else by due time); career due in the next 2 days; everything else
    dated, by day, the briefing's items first within a day; the undated; done rows last.

    ``plan`` (next_up_time.Plan, or None; used only with ``next_up``) is what Later and Schedule need: an open row gets its
    ``ref`` (next_up_time.ref_of: its key, else a hash of its words), the free ``slots`` Schedule offers, the "BACK FROM LATER"
    mark and the words of the block already on the calendar (``sched``); a row the owner put off to later is left out (and
    counted in the frame's meta); one that came back goes to the top of its bucket of the order. The body also carries the
    ``later`` choices and the ``pick`` days. ``plan`` says only what to show: nothing here writes anything."""
    frame_id = _check_id(frame_id)
    title = NEXT_UP_TITLE if next_up else TODOS_TITLE
    decided = statuses if isinstance(statuses, Mapping) else {}
    ticked = done_keys if isinstance(done_keys, (set, frozenset, tuple, list)) else ()
    note = note if note in protocol.TODO_NOTES else ""
    items: list[tuple[tuple[Any, ...], dict[str, Any], _Ref]] = []   # (order, row, what it is)
    keys: list[tuple[Any, str]] = []
    ids: set[str] = set()
    for row in (_fold_notion(notion, now) if next_up else notion or ()):
        key = todo_key(getattr(row, "key", ""))
        title_ = str(getattr(row, "title", "") or "")
        due = getattr(row, "due", None)
        point = _due_point(due, now)
        if not key or key in ids:
            continue                            # one box per key
        ids.add(key)
        finished = bool(getattr(row, "done", False))
        built = {"text": clean(agenda.strip_lead(title_) or pictures.NO_TITLE, protocol.TITLE_CAP),
                 "meta": _notion_meta(row, now), "state": "done" if finished else "open", "key": key}
        if finished and getattr(row, "unsaved", False) is True:
            built["unsaved"] = True
        _with_go(built, go, "notion", row)
        items.append(((finished, point is None, point or datetime.max), built,
                      _Ref(title_, "", point, isinstance(due, datetime),
                           str(getattr(row, "kind", "") or "").casefold() == career.CAREER_TYPE)))
        keys.append((point.date() if point else None, title_))
    notion_keys = list(keys)
    for action in todos or ():
        if getattr(action, "kind", "") != actions.TODO:
            continue
        status = decided.get(getattr(action, "id", ""), "")
        if status == actions.STATUS_DENIED:
            continue
        if status == actions.STATUS_DONE:
            state = "done"
        elif status in actions.DECIDED_STATUSES:
            state = "open"                      # its block was added: the to-do itself is still to do
        elif getattr(action, "decidable", False):
            state = "waits"                     # it waits on the owner's OK (Approvals)
        else:
            continue
        try:
            due = action.due()
        except Exception:  # noqa: BLE001 - an odd line: no due
            due = None
        point = _due_point(due, now)
        title_ = getattr(action, "title", "")
        if any(day == (point.date() if point else None) and other and title_ and agenda.same_title(str(title_), other)
               for day, other in notion_keys):
            continue                            # the Notion row of the same day and words is the one shown
        key = "" if state == "waits" else todo_key(getattr(action, "id", ""))
        if key in ids:
            key = ""                            # one box per key: a repeat is not a button
        if key:
            ids.add(key)
        items.append(((state == "done", point is None, point or datetime.max),
                      _with_go({"text": clean(agenda.strip_lead(title_) or pictures.NO_TITLE, protocol.TITLE_CAP),
                                "meta": _due_words(due, now) if state != "waits" else "", "state": state, "key": key},
                               go, "card", action),
                      _Ref(str(title_ or ""), str(getattr(action, "id", "") or ""), point, isinstance(due, datetime))))
        keys.append((point.date() if point else None, str(title_ or "")))
    for deadline in deadlines or ():
        due = getattr(deadline, "due", None)
        point = _due_point(due, now)
        if point is None:
            continue
        title_ = str(getattr(deadline, "title", "") or "")
        if any(day == point.date() and other and title_ and agenda.same_title(title_, other) for day, other in keys):
            continue                            # the same to-do as a card's (or an earlier row's): shown once
        keys.append((point.date(), title_))
        key = todo_key(agenda.deadline_key(title_, due, now))
        if key in ids:
            continue                            # the same day and words: shown once
        ids.add(key)
        finished = key in ticked
        items.append(((finished, False, point),
                      _with_go({"text": clean(agenda.strip_lead(title_) or pictures.NO_TITLE, protocol.TITLE_CAP),
                                "meta": _due_words(due, now), "state": "done" if finished else "open", "key": key},
                               go, "deadline", deadline), _Ref(title_, "", point, isinstance(due, datetime))))
    # The briefing's items: each is a row above or a row of its own (see the doc).
    brief = [item for item in briefing or () if isinstance(item, NextUpItem) and go_links.title_key(item.title)]
    rank_of: dict[int, int] = {}                # id(row) -> its place in the briefing's order
    item_of: dict[int, NextUpItem] = {}         # id(row) -> the briefing item it is
    claimed: set[int] = set()
    for index, item in enumerate(brief):
        name = go_links.fold_key(item.title)              # (a last "only" aside: the Notion row's "X only" is the item "X")
        words_ok = go_links.matchable(item.title)         # (a title with no words of its own needs the same day too)
        page = go_links.notion_page_of(item.link)         # (an item that links a Notion row's own page is that row)

        def is_it(entry: tuple[tuple[Any, ...], dict[str, Any], _Ref]) -> bool:
            if id(entry[1]) in rank_of:
                return False
            ref = entry[2]
            if item.action_id and ref.card == item.action_id:
                return True
            if page and todo_notion.page_id_of(entry[1].get("key", "")) == page:
                return True
            if go_links.fold_key(ref.title) != name:
                return False
            return words_ok or (item.due is not None and ref.point is not None and ref.point.date() == item.due)

        found = next((entry for entry in items if is_it(entry)), None)
        if found is None:
            continue
        rank_of[id(found[1])], item_of[id(found[1])] = index, item
        claimed.add(index)
        _merge_item(found[1], item, go)
    for index, item in enumerate(brief):
        if index not in claimed:
            row = _item_row(item, go)
            rank_of[id(row)], item_of[id(row)] = index, item
            point = datetime.combine(item.due, clock_time.max) if item.due is not None else None
            items.append(((False, point is None, point or datetime.max), row, _Ref(str(item.title or ""), "", point, False)))
    later_count, back = 0, set()
    if next_up and plan is not None:
        try:
            items, later_count, back = _with_plan(items, plan)
        except Exception as exc:  # noqa: BLE001 - a frame with no Later and Schedule is still the list
            logger.debug("Board: Later and Schedule were not added (%s)", type(exc).__name__)
    today = _wall(now).date() if isinstance(now, datetime) else None
    wall = _wall(now) if isinstance(now, datetime) else None

    def place(entry: tuple[tuple[Any, ...], dict[str, Any], _Ref]) -> tuple[Any, ...]:
        (finished, undated, point), row, ref = entry
        if not next_up:
            if notion_keys:
                # the Notion list is the source: today's first, then the last week's overdue (newest first), then the
                # coming ones, then the undated (todo_notion.today_first, the owner's order); done rows still last
                return (finished, todo_notion.today_first(None if undated else point.date(), today) if today else (0, 0),
                        point)
            return (finished, undated, point)
        item = item_of.get(id(row))
        when = ref.point if ref.point is not None else (
            datetime.combine(item.due, clock_time.max) if item is not None and item.due is not None else None)
        day = when.date() if when is not None else None
        brief_first = (0, rank_of[id(row)]) if item is not None else (1, 0)
        rest = (todo_notion.today_first(day, today) if notion_keys and today else (0, 0), when or datetime.max)
        high = (item is not None and item.exam) or (ref.title and exam_title(ref.title) and when is not None and wall and (
            (ref.timed and wall <= when <= wall + timedelta(hours=24))
            or (not ref.timed and today <= day <= today + timedelta(days=1))))
        late = (day is not None and today is not None and day <= today) or (item is not None and item.overdue)
        soon_career = ((ref.career or (item is not None and item.career)) and day is not None and today is not None
                       and today < day <= today + timedelta(days=2))
        back_first = 0 if id(row) in back else 1          # a row back from Later is first in its bucket
        if high:
            return (finished, 0, back_first, date.min, 0, (0, 0), when or datetime.max)
        if late:
            return (finished, 1, back_first, date.min, brief_first[0], brief_first[1:] if item is not None else rest,
                    when or datetime.max)
        if soon_career:
            return (finished, 2, back_first, day, *brief_first, when or datetime.max)
        if day is not None:
            return (finished, 3, back_first, day, *brief_first, when or datetime.max)
        return (finished, 4, back_first, date.min, *brief_first, datetime.max)

    items.sort(key=place)
    if next_up and plan is not None and hasattr(plan, "due"):
        for _order, row, ref_ in items:            # the day each open row is due, for the Today strip's suggested blocks
            ref = row.get("ref")
            if not ref:
                continue
            item = item_of.get(id(row))
            when = ref_.point if ref_.point is not None else (
                datetime.combine(item.due, clock_time.max) if item is not None and item.due is not None else None)
            plan.due[ref] = (when.date() if when is not None else None, bool(item is not None and item.overdue))
    rows = [row for _order, row, _ref in items]
    if not rows and not note:
        return Built((_frame(frame_id, "todos", title, status="empty", status_text=TODOS_EMPTY),))
    waits = sum(1 for row in rows if row["state"] == "waits")
    meta = f"{len(rows)}{DOT}{waits} waits" if waits else str(len(rows)) if rows else ""
    if later_count:
        later = f"{later_count} later"
        meta = f"{meta}{DOT}{later}" if meta else later
    if isinstance(as_of, datetime):
        stamp = f"as of {format_time(_wall(as_of), hour24=bool(hour24))}"
        meta = f"{meta}{DOT}{stamp}" if meta else stamp
    body: dict[str, Any] = {"rows": _capped(rows, _todo_more)}
    if next_up and len(rows) > protocol.ROWS_CAP:
        rest = _todo_rest(rows[protocol.ROWS_CAP - 1:])
        if rest:
            body["rest"] = rest                 # (open big shows the whole list: the board-size frame keeps its cap)
    if note:
        body["note"] = note
    if next_up and plan is not None and any(row.get("ref") for row in rows):
        try:
            body.update(_plan_body(plan))
        except Exception as exc:  # noqa: BLE001 - no popovers' words: the buttons then have nothing to offer
            logger.debug("Board: Later's choices were not made (%s)", type(exc).__name__)
            for row in rows:
                for name in ("ref", "slots", "back", "sched", "sched_wait"):
                    row.pop(name, None)
    return Built((_frame(frame_id, "todos", title, meta=meta, body=body),))


TODO_REST_BYTES = 200 * 1024            # the "rest" of a to-do frame (its rows past the board's own, for open big) stays under this much JSON


def _todo_rest(hidden: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows past those the board-size frame shows (``hidden``: every row from the one the "+N MORE" row stands in for), at most
    protocol.TODO_REST_CAP of them and TODO_REST_BYTES of JSON: the rows open big adds below the rest. When even that leaves rows
    out, the last entry is a "+N MORE" row for them; [] when there is nothing to add."""
    kept: list[dict[str, Any]] = []
    size = 0
    for row in hidden:
        size += len(json.dumps(row, ensure_ascii=True, separators=(",", ":"))) + 1
        if len(kept) >= protocol.TODO_REST_CAP - 1 or size > TODO_REST_BYTES:
            break
        kept.append(row)
    if len(kept) < len(hidden):
        kept.append(_todo_more(len(hidden) - len(kept)))
    return kept


HACKATHONS_TITLE = protocol.HACKATHONS_TITLE


def from_hackathons(cards: Iterable[Any], *, total: int, later: int, frame_id: str, today: date, plan: Any,
                    token: Callable[[str], str]) -> Built:
    """The Hackathons frame (the "Next up" plan, part 6): a card for each of ``cards`` (hackathons.Card, at most HACK_CAP, the soonest
    apply-by first) - its name, its organizer, the apply-by day ("by": words after the page's own "Apply by", "" none), its one-line
    summary (left out when empty), the Go tokens of Apply (the Apply link, else the Link) and Details (the Link, left out when it is the
    same as Apply) from ``token`` (go_links.GoLinks.token_for: the links stay in Python), and the host Apply opens unless it is one of
    Jarvis's own sites - with the words of the Later popover (``plan``: next_up_time.Plan). ``total``: open cards not put off to
    later (the meta, "3 new"), ``later``: those put off. Built() when there is no card."""
    frame_id = _check_id(frame_id)
    rows: list[dict[str, Any]] = []
    for card in cards:
        name = clean(getattr(card, "name", ""), protocol.TITLE_CAP)
        ref = getattr(card, "ref", "")
        if not name or not protocol.is_todo_key(ref) or len(rows) >= protocol.HACK_CAP:
            continue
        row: dict[str, Any] = {"ref": ref, "name": name, "org": clean(getattr(card, "organizer", ""), protocol.META_CAP),
                               "by": clean(hackathons.by_words(getattr(card, "deadline", None), today), protocol.META_CAP)}
        summary = clean(getattr(card, "summary", ""), protocol.HACK_SUMMARY_CAP)
        if summary:
            row["summary"] = summary
        apply_link, details_link = getattr(card, "apply_link", ""), getattr(card, "details_link", "")
        for key, link in (("apply", apply_link), ("details", details_link)):
            made = token(link) if link else ""
            if made and protocol.GO_TOKEN_RE.fullmatch(made):
                row[key] = made
        host = go_host(apply_link) if "apply" in row else ""
        if host:
            row["host"] = host
        rows.append(row)
    if not rows:
        return Built()
    meta = f"{max(total, len(rows))} new"
    if later:
        meta = f"{meta}{DOT}{later} later"
    body: dict[str, Any] = {"rows": rows}
    body.update(_plan_body(plan))
    return Built((_frame(frame_id, "hackathons", HACKATHONS_TITLE, meta=meta, body=body),))


REVIEW_TITLE = protocol.REVIEW_TITLE
REVIEW_NOTES = {"signed_out": "Google Calendar is not signed in", "failed": "Google Calendar could not be read",
                "share": "Share the to-do database with Jarvis in Notion", "unread": "The to-dos could not be read"}
REVIEW_KINDS = (("meetings", "Meetings"), ("classes", "Classes"), ("blocks", "Jarvis blocks"), ("other", "Other"))
REVIEW_SCHEDULE_DAYS = 5                 # Schedule on a slipped row offers free times on the 5 days from next Monday
_WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _hours(minutes: int) -> str:
    """Whole minutes as hours, one decimal only when it is not whole: 510 -> "8.5", 780 -> "13"."""
    tenths = int(minutes / 6 + 0.5)
    return f"{tenths // 10}" if tenths % 10 == 0 else f"{tenths / 10:.1f}"


def _review_note(code: Any, fallback: str = "failed") -> str:
    return REVIEW_NOTES.get(str(code or ""), REVIEW_NOTES[fallback])


def _review_stats(review: Any) -> list[dict[str, Any]]:
    """The four numbers of the review (see protocol._review_stat); a section that could not be read has its note and no number."""
    def stat(key: str, figure: str = "", unit: str = "", note: str = "", bars: list[dict[str, Any]] | None = None,
             lines: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return {"key": key, "figure": figure, "unit": unit, "note": cut(note, protocol.REVIEW_NOTE_CAP),
                "bars": bars or [], "lines": lines or []}

    found: list[dict[str, Any]] = []
    # ---- time booked
    if review.time_read:
        total = int(review.total_min)
        bars = [{"name": name, "text": f"{_hours(getattr(review, f'{kind}_min'))} h",
                 "pct": min(100, int(100 * getattr(review, f"{kind}_min") / total + 0.5)) if total > 0 else 0}
                for kind, name in REVIEW_KINDS] if total > 0 else []
        if total <= 0:
            found.append(stat("time", "0", "h", "Nothing booked on the calendar"))
        elif total < 60:
            found.append(stat("time", str(total), "min", bars=bars))
        else:
            found.append(stat("time", _hours(total), "h", bars=bars))
    else:
        found.append(stat("time", note=_review_note(review.time_note)))
    # ---- done
    parts = ((review.done_ticks, "to-dos ticked"), (review.done_cards, "cards carried out"),
             (review.done_own, "done on its own"), (review.done_runs, "agent runs"))
    lines = [{"n": str(count), "text": words} for count, words in parts if count > 0]
    since = getattr(review, "done_since", None)
    note = ""
    if isinstance(since, datetime):
        note = f"Counted since {_MONTH_NAMES[since.month - 1]} {since.day}"
    elif not lines:
        note = "Nothing counted yet"
    found.append(stat("done", str(int(review.done)), note=note, lines=lines))
    # ---- slipped
    if review.todos_read:
        count = len(review.slipped)
        career_count = sum(1 for row in review.slipped if row.career)
        lines = []
        if career_count:
            lines.append({"n": str(career_count), "text": "career"})
        if count - career_count:
            lines.append({"n": str(count - career_count), "text": "other"})
        if count:
            found.append(stat("slipped", str(count), lines=lines,
                              note="Due so far this week, still open" if review.partial else "Due this week, still open"))
        else:
            found.append(stat("slipped", "0", note="All handled. Nothing left from this week"))
    else:
        found.append(stat("slipped", note=_review_note(review.todos_note, "unread")))
    # ---- next week
    if review.next_read:
        lines = []
        if review.todos_read and review.next_due:
            lines.append({"n": str(review.next_due), "text": "due"})
        if review.suggested:
            lines.append({"n": str(len(review.suggested)), "text": "blocks suggested" if len(review.suggested) != 1
                          else "block suggested"})
        if review.busiest_day is not None and review.busiest_min > 0:
            lines.append({"n": "", "text": f"Busiest day: {_WEEKDAY_NAMES[review.busiest_day.weekday()]}"})
        found.append(stat("next", str(review.next_events), "events" if review.next_events != 1 else "event", lines=lines))
    else:
        found.append(stat("next", note=_review_note(review.next_note)))
    return found


def from_review(review: Any, now: datetime, *, frame_id: str = "now-review", plan: Any = None, events: Iterable[Any] | None = None,
                hour24: bool = False, zone: str = "", own: Iterable[str] = (),
                token: Callable[[str], str] | None = None) -> Built:
    """The weekly review frame (weekly review part 3): "WEEK IN REVIEW" with the dates of the week as its meta ("Mon 7 - Sun 13 Dec", then
    "so far" while the week is not over). ``review``: weekly_review.Review (plain data; read by name only, so this module never
    imports it). The body (protocol._review_body) is the stat strip - time booked with its split by kind, done (and "Counted since
    Dec 13" when the ledger began inside the week), slipped and next week - the slipped rows (a NEXT UP row's fields: no box, Go,
    "Was Fri", "Career"; the Schedule popover's free times on the 5 days from next Monday from ``events``, the next week's calendar,
    and the picker's days from then; a row already carried says so (``later``) and one already scheduled shows its time) and next
    week's suggested blocks (dashed until Keep, then kept or waiting for the owner). A section that could not be read says so in its
    note instead of a number. ``plan``: next_up_time.Plan (the rows put off or booked, the picker's days); ``token``: a link -> its Go
    token (go_links.GoLinks.token_for; the links stay in Python). ``now``: the clock (a naive wall time in ``zone`` is best). Built()
    when ``review`` is None."""
    from .. import next_up_time

    if review is None:
        return Built()
    frame_id = _check_id(frame_id)
    wall = _wall(now)
    # ---- slipped rows
    first_monday = review.next_start
    held: list[dict[str, Any]] = []
    for item in review.slipped:
        title = clean(item.title, protocol.TITLE_CAP)
        if not title or not protocol.is_todo_key(item.ref):
            continue
        row: dict[str, Any] = {"text": title, "meta": "", "state": "open", "ref": item.ref}
        if item.due is not None:
            row["meta"] = f"Was {_WEEKDAY_NAMES[item.due.weekday()]}"
        notes = []
        if item.career:
            row["career"] = True
            notes.append("Career")
        if item.missed is not None:
            notes.append(f"Booked {_WEEKDAY_NAMES[item.missed.weekday()]} {next_up_time.clock_words(item.missed, hour24)}, it passed")
        if notes:
            row["summary"] = clean(" · ".join(notes), protocol.SUMMARY_CAP)
        link = getattr(item, "go", "") or ""
        made = token(link) if token is not None and link else ""
        if made and protocol.GO_TOKEN_RE.fullmatch(made):
            row["go"] = made
            host = go_host(link)
            if host:
                row["host"] = host
        if plan is not None:
            plan.titles.setdefault(item.ref, agenda.strip_lead(str(item.title or "")))
            if plan.hidden(item.ref):
                words = plan.store.label(item.ref) if getattr(plan, "store", None) is not None else ""
                row["later"] = clean(words or "Later", protocol.META_CAP)
            else:
                mark = plan.mark(item.ref)
                if mark is not None:
                    row["sched"], waiting = mark
                    if waiting:
                        row["sched_wait"] = True
        held.append(row)
    if events is not None and first_monday is not None:
        for row in held:
            if "later" in row or "sched" in row:
                continue
            minutes = next_up_time.block_minutes(row["text"], row.get("summary", ""))
            slots = next_up_time.offer_slots(events, wall, zone=zone, minutes=minutes, hour24=hour24, own=own,
                                             start_day=first_monday, days=REVIEW_SCHEDULE_DAYS)
            if slots:
                row["slots"] = [{"at": slot.at.isoformat(timespec="minutes"), "text": clean(slot.text, protocol.META_CAP)}
                                for slot in slots[:protocol.SLOTS_CAP]]
    shown, extra = held[:protocol.REVIEW_SLIPPED_CAP], max(0, len(held) - protocol.REVIEW_SLIPPED_CAP)
    slipped: dict[str, Any] = {"rows": shown, "more": min(999, extra),
                               "note": "" if review.todos_read else cut(_review_note(review.todos_note, "unread"), protocol.REVIEW_NOTE_CAP)}
    if plan is not None and shown and first_monday is not None:
        days = [{"day": item.day.isoformat(), "text": clean(item.text, protocol.PICK_DAY_CAP), "from": item.first}
                for item in plan.pick_days() if item.day >= first_monday]
        if days:
            slipped["pick"] = {"days": days, "h24": bool(plan.hour24)}
    # ---- next week
    blocks: list[dict[str, Any]] = []
    for item in review.suggested[:protocol.REVIEW_BLOCKS_CAP]:
        title = clean(item.title, protocol.TITLE_CAP)
        if not title or not protocol.is_todo_key(item.ref):
            continue
        state = "suggest"
        mark = plan.mark(item.ref) if plan is not None else None
        if mark is not None:
            state = "waits" if mark[1] else "kept"
        blocks.append({"ref": item.ref, "text": title, "when": next_up_time.carry_words(item.start, hour24), "state": state})
    lines = []
    if review.next_read and review.free_min >= 30:
        lines.append({"n": _hours(review.free_min), "text": "free hours, 8 AM to 10 PM" if not hour24 else "free hours, 08:00 to 22:00"})
    ahead = {"note": "" if review.next_read else cut(_review_note(review.next_note), protocol.REVIEW_NOTE_CAP),
             "lines": lines, "blocks": blocks if review.next_read else []}
    body = {"stats": _review_stats(review), "slipped": slipped, "next": ahead}
    first, last = review.week_start, review.week_end
    meta = f"{_WEEKDAY_NAMES[first.weekday()]} {first.day} - {_WEEKDAY_NAMES[last.weekday()]} {last.day} {_MONTH_NAMES[last.month - 1]}"
    if review.partial:
        meta = f"{meta}{DOT}so far"
    return Built((_frame(frame_id, "review", REVIEW_TITLE, meta=meta, body=body),))


def _capture_more(count: int) -> dict[str, Any]:
    return {"text": "", "meta": _more_words(count), "state": "past", "detail": ""}


def from_capture(summary: Any, *, frame_id: str) -> Built:
    """What a capture found (see the module doc). Every word is cleaned and cut; the rows keep the summary's order
    within each state, the new ones first."""
    frame_id = _check_id(frame_id)
    label = clean(getattr(summary, "label", "") or "", protocol.TITLE_CAP)
    title = f"{CAPTURE_TITLE}{DOT}{label}" if label else CAPTURE_TITLE
    rows: list[tuple[int, int, dict[str, Any]]] = []
    for index, row in enumerate(getattr(summary, "rows", ()) or ()):
        state = getattr(row, "status", "")
        if state not in protocol.CAPTURE_STATES:
            continue
        detail = getattr(row, "reason", "") if state == "cant_add" else getattr(row, "repeat", "")
        detail = clean(detail or "", protocol.WORDS_CAP)
        rows.append((_CAPTURE_ORDER[state], index,
                     {"text": clean(getattr(row, "title", "") or pictures.NO_TITLE, protocol.TITLE_CAP),
                      "meta": clean(getattr(row, "when", "") or "", protocol.META_CAP), "state": state,
                      "detail": detail}))
    rows.sort(key=lambda item: (item[0], item[1]))
    shown = [row for _order, _index, row in rows]
    counts = getattr(summary, "counts", {}) or {}
    note = clean(getattr(summary, "note", "") or "", protocol.WORDS_CAP)
    waits = sum(1 for row in shown if row["state"] == "waits")
    if not shown:
        return Built((_frame(frame_id, "capture", title, status="empty",
                             status_text=note or CAPTURE_EMPTY),))
    parts = [f"{counts.get('found', len(shown))} found"]
    if waits:
        parts.append(f"{waits} new")
    meta = DOT.join(parts)
    chip = (CAPTURE_WAIT_ONE if waits == 1 else CAPTURE_WAITS.format(count=waits)) if waits else ""
    return Built((_frame(frame_id, "capture", title, meta=meta, waits=chip,
                         body={"rows": _capped(shown, _capture_more), "note": note}),))


def from_followups(items: Iterable[Any], *, frame_id: str, now: datetime | None = None, first: str = "",
                   empty: str = "", cut_read: int = 0, incomplete: bool = False) -> Built:
    """Follow-ups as a mail list (see the module doc): the ``first`` kind's rows ahead (the waiting ones by default),
    each kind in the order given. More than the frame holds: its rows are split so both kinds stay in sight.
    ``empty``: why there is no row, in place of "Nothing waits on you" (a list not known to be empty).
    ``cut_read``: not 0 when more mail matched than was read (FollowupView.cut_read): neither the meta nor the empty
    words may sound complete. ``incomplete``: part of the mail was not read (FollowupView.incomplete): the meta then
    never says how many were."""
    frame_id = _check_id(frame_id)
    kinds: dict[str, list[dict[str, Any]]] = {WAITING: [], OWED: []}
    for item in items or ():
        kind = getattr(item, "kind", "")
        if kind not in kinds:
            continue
        age = ""
        since = getattr(item, "since", None)
        if isinstance(since, datetime) and isinstance(now, datetime):
            try:
                age = age_words(since, now)
            except (TypeError, ValueError, OverflowError):
                age = ""
        who = getattr(item, "who", "") or getattr(item, "who_address", "") or SENDER_UNKNOWN
        row = {"sender": clean(who, protocol.TITLE_CAP), "time": cut(age, protocol.META_CAP),
               "subject": clean(getattr(item, "subject", "") or pictures.NO_SUBJECT, protocol.TITLE_CAP),
               "meta": kind.upper(), "unread": False}
        ref = getattr(item, "row_id", "")
        if protocol.is_followup_ref(ref):        # the name a press on the row asks by
            row["ref"] = ref
        kinds[kind].append(row)
    ahead, behind = (kinds[OWED], kinds[WAITING]) if first == OWED else (kinds[WAITING], kinds[OWED])
    rows = ahead + behind
    if not rows:
        nobody = persona.followups_cut_empty(cut_read) if cut_read else persona.FOLLOWUPS_EMPTY
        return Built((_frame(frame_id, "mail_list", FOLLOWUPS_TITLE, status="empty",
                             status_text=clean(empty, protocol.WORDS_CAP) or nobody),))
    shown = rows
    if len(rows) > protocol.ROWS_CAP:
        slots = protocol.ROWS_CAP - 1                       # the last row says "+N MORE"
        take = min(len(ahead), max((slots + 1) // 2, slots - len(behind)))
        shown = ahead[:take] + behind[:slots - take]
    meta = persona.followups_meta(len(kinds[WAITING]), len(kinds[OWED]), cut_read, incomplete=incomplete)
    return Built((_frame(frame_id, "mail_list", FOLLOWUPS_TITLE, meta=meta,
                         body={"rows": _capped(shown, _mail_more, len(rows) - len(shown))}),))


UNREAD_TITLE = "Unread · {alias}"
UNREAD_META_ONE = "1 unread"
UNREAD_META = "{count} unread"


def _header(message: Mapping[str, Any], name: str) -> str:
    payload = message.get("payload") if isinstance(message.get("payload"), Mapping) else {}
    for item in payload.get("headers") or ():
        if isinstance(item, Mapping) and str(item.get("name", "")).casefold() == name.casefold():
            return str(item.get("value") or "")
    return ""


def from_unread(alias: str, messages: Iterable[Any], *, frame_id: str, now: datetime | None = None) -> Built:
    """One account's unread mail as a mail list (the canvas Now group's mail frame): messages in the Gmail metadata
    shape (outlook.message_from), newest first - the sender's name, the subject, the age as its time; never the
    snippet or an address beyond a sender who has no name. Built() when there is none."""
    frame_id = _check_id(frame_id)
    rows: list[dict[str, Any]] = []
    for message in messages or ():
        if not isinstance(message, Mapping):
            continue
        age = ""
        stamp = str(message.get("internalDate") or "")
        if stamp.isdigit() and isinstance(now, datetime):
            try:
                age = age_words(datetime.fromtimestamp(int(stamp) / 1000, tz=timezone.utc), now)
            except (TypeError, ValueError, OverflowError, OSError):
                age = ""
        sender = _name_of(_header(message, "From").strip()) or SENDER_UNKNOWN
        rows.append({"sender": clean(sender, protocol.TITLE_CAP), "time": cut(age, protocol.META_CAP),
                     "subject": clean(_header(message, "Subject") or pictures.NO_SUBJECT, protocol.TITLE_CAP),
                     "meta": "", "unread": True})
    if not rows:
        return Built()
    meta = UNREAD_META_ONE if len(rows) == 1 else UNREAD_META.format(count=len(rows))
    return Built((_frame(frame_id, "mail_list", UNREAD_TITLE.format(alias=clean(alias, 24)), meta=meta,
                         body={"rows": _capped(rows, _mail_more)}),))


# --------------------------------------------------------------------------
# Documents and datasheets (build plan item 5, part 3)
# --------------------------------------------------------------------------

DOC_WORD = "DOC"
SHEET_WORD = "SHEET"
NEW_WORD = "NEW"
CHANGED_WORD = "CHANGED"
DOC_EMPTY = "Nothing written yet."
SHEET_NO_COLUMNS = "No columns yet."
SHEET_NO_ROWS = "No rows yet."
CHANGE_WAITS_ONE = "Change waits on you"
CHANGES_WAIT = "{count} changes wait on you"
ROW_WAITS_ONE = "1 row waits on you"
ROWS_WAIT = "{count} rows wait on you"
NEW_SECTION = "New section"


def _count_words(count: int, one: str, many: str) -> str:
    return f"{count:,} {one if count == 1 else many}"


def _doc_waits(count: int) -> str:
    if count <= 0:
        return ""
    return CHANGE_WAITS_ONE if count == 1 else CHANGES_WAIT.format(count=count)


def from_doc(name: Any, text: Any, pending: Iterable[Any] = (), *, frame_id: str) -> Built:
    """A document as a text frame: its name, "DOC · 1,240 WORDS", the start of its text without markdown, its headings
    as rows (CHANGED where a change that waits names one, NEW for a section a change would add) and the amber chip
    "Change waits on you" while changes wait. Every word cleaned and cut."""
    from ..docs import model as doc_model

    frame_id = _check_id(frame_id)
    body_text = str(text or "") if isinstance(text, str) else ""
    words = doc_model.word_count(body_text)
    items = [item for item in pending or () if isinstance(item, dict)]
    changed = {doc_model.fold(item.get("heading", "")) for item in items if item.get("op") == "replace"}
    rows: list[dict[str, Any]] = []
    for heading in doc_model.headings(body_text):
        if heading.level > 2:
            continue
        rows.append({"lead": "", "text": clean(heading.title, protocol.TITLE_CAP),
                     "meta": CHANGED_WORD if heading.key in changed else ""})
    for item in items:
        if item.get("op") != "add":
            continue
        found = doc_model.headings(str(item.get("text") or ""))
        title = found[0].title if found else NEW_SECTION
        rows.append({"lead": "", "text": clean(title, protocol.TITLE_CAP), "meta": NEW_WORD})
    rows.sort(key=lambda row: 0 if row["meta"] else 1)
    plain = clean_text(doc_model.plain_text(body_text), protocol.TEXT_CAP)
    title = clean(name, protocol.TITLE_CAP) or "Document"
    meta = f"{DOC_WORD}{DOT}" + _count_words(words, "WORD", "WORDS")
    if not plain and not rows:
        return Built((_frame(frame_id, "text", title, meta=meta, waits=_doc_waits(len(items)),
                             body={"text": DOC_EMPTY}),))
    body: dict[str, Any] = {"text": plain or DOC_EMPTY}
    if rows:
        body["rows"] = _capped(rows, _text_more)
    return Built((_frame(frame_id, "text", title, meta=meta, waits=_doc_waits(len(items)), body=body),))


def _sheet_waits(items: list[dict[str, Any]]) -> str:
    counted = [item for item in items if item.get("kind") != "columns"]
    if not counted:
        return CHANGE_WAITS_ONE if items else ""
    if all(item.get("kind") == "row" for item in counted):
        return ROW_WAITS_ONE if len(counted) == 1 else ROWS_WAIT.format(count=len(counted))
    return _doc_waits(len(counted))


def from_sheet(name: Any, sheet: Any, *, frame_id: str) -> Built:
    """A sheet as a table frame: its first 6 columns, at most 12 rows - the rows that wait for Keep first - the source
    "SHEET · 42 ROWS" and the amber chip "3 rows wait on you" while rows wait (a sheet with no columns or rows yet: a
    text frame that says so). Every cell cleaned and cut."""
    from ..docs import model as doc_model

    frame_id = _check_id(frame_id)
    title = clean(name, protocol.TITLE_CAP) or "Sheet"
    kept = list(getattr(sheet, "rows", ()) or ())
    items = [item for item in getattr(sheet, "pending", ()) or () if isinstance(item, dict)]
    columns = list(getattr(sheet, "columns", ()) or ())
    for item in items:                               # a new sheet's columns wait with its first rows
        if item.get("kind") == "columns":
            for raw in item.get("columns") or ():
                column = doc_model.column_from(raw)
                if column is not None and column.id not in {c.id for c in columns}:
                    columns.append(column)
    source = f"{SHEET_WORD}{DOT}" + _count_words(len(kept), "ROW", "ROWS")
    waits = _sheet_waits(items)
    if not columns:
        return Built((_frame(frame_id, "text", title, meta=source, waits=waits, body={"text": SHEET_NO_COLUMNS}),))
    shown = columns[:protocol.TABLE_COLUMNS_CAP]
    cells_of = [dict(item.get("cells") or {}) for item in items if item.get("kind") == "row"]
    cells_of += [row.cells for row in kept]
    if not cells_of:
        return Built((_frame(frame_id, "text", title, meta=source, waits=waits, body={"text": SHEET_NO_ROWS}),))
    rows = [[clean(doc_model.show_value(column, cells.get(column.id)), protocol.CELL_CAP) for column in shown]
            for cells in cells_of[:protocol.TABLE_ROWS_CAP]]
    body = {"columns": [clean(column.name, protocol.COLUMN_CAP) or "-" for column in shown], "rows": rows,
            "unit": "", "changed": -1, "change": "", "source": cut(source, protocol.SOURCE_CAP)}
    return Built((_frame(frame_id, "table", title, meta=_count_words(len(kept), "row", "rows"), waits=waits,
                         body=body),))


# --------------------------------------------------------------------------
# The briefing rundown's group (PLAN-briefing part 3; rundown_ui gives the rows)
# --------------------------------------------------------------------------

@dataclass(frozen=True, repr=False)
class BriefingRow:
    """One row of a "briefing" frame: its kind chip and due chip, title, one line under it, a packed day's lines, its
    buttons (protocol.BRIEFING_ROW_ACTS words), ``waits`` (a drafted reply waits on Approvals), ``token`` (the
    row's protocol token: a short hash of what it is about, "" none) and ``host`` (the host its Open opens, with the
    IDN warning; "" none). repr: counts."""

    title: str
    chip: str = ""
    due: str = ""
    text: str = ""
    lines: tuple[str, ...] = ()
    acts: tuple[str, ...] = ()
    waits: bool = False
    token: str = ""
    host: str = ""

    def __repr__(self) -> str:
        return f"BriefingRow(acts={len(self.acts)}, lines={len(self.lines)})"


def from_briefing(style: str, rows: Iterable[BriefingRow], *, frame_id: str, title: str, meta: str = "",
                  foot: Iterable[str] = ()) -> Built:
    """A "briefing" frame (protocol: style items / questions / opportunities): every word cleaned and cut, the buttons
    only words of protocol.BRIEFING_ROW_ACTS (each once, at most BRIEFING_ROW_ACTS_CAP), at most ROWS_CAP rows (the
    first ones: the rundown keeps at most 5 items and 3 questions). Built() with no row."""
    frame_id = _check_id(frame_id)
    if style not in protocol.BRIEFING_STYLES:
        raise ValueError("not a briefing style")
    body_rows: list[dict[str, Any]] = []
    for row in list(rows)[:protocol.ROWS_CAP]:
        acts: list[str] = []
        for act in row.acts:
            if act in protocol.BRIEFING_ROW_ACTS and act not in acts and len(acts) < protocol.BRIEFING_ROW_ACTS_CAP:
                acts.append(act)
        body_rows.append({
            "chip": clean(row.chip, protocol.META_CAP), "due": clean(row.due, protocol.META_CAP),
            "title": clean(row.title, protocol.BRIEFING_TITLE_CAP) or pictures.NO_TITLE,
            "text": clean(row.text, protocol.BRIEFING_TEXT_CAP),
            "lines": [clean(line, protocol.BRIEFING_LINE_CAP) for line in row.lines][:protocol.BRIEFING_LINES_CAP],
            "acts": acts, "waits": bool(row.waits),
            "token": row.token if protocol.BRIEFING_TOKEN_RE.fullmatch(row.token or "") else "",
            "host": clean(row.host, protocol.BRIEFING_HOST_CAP)})
    if not body_rows:
        return Built()
    feet = [act for act in dict.fromkeys(foot) if act in protocol.BRIEFING_FOOT_ACTS][:2]
    return Built((_frame(frame_id, "briefing", title, meta=meta,
                         body={"style": style, "rows": body_rows, "foot": feet}),))


def from_briefing_list(rows: Iterable[tuple[str, str, str]], *, frame_id: str, title: str, note: str = "") -> Built:
    """A plain list of the rundown (the next 7 days, one line per newsletter) as a text frame: each (lead, text, meta),
    the note as its text ("Full list in the Day view."). A row's words are cut to protocol.TITLE_CAP (the text
    kind's row cap: longer, the whole frame would be refused). Built() with no row."""
    frame_id = _check_id(frame_id)
    listed = [{"lead": clean(lead, protocol.META_CAP), "text": clean(text, protocol.TITLE_CAP),
               "meta": clean(meta, protocol.META_CAP)} for lead, text, meta in rows if text]
    if not listed:
        return Built()
    return Built((_frame(frame_id, "text", title, body={"text": clean(note, protocol.TEXT_CAP),
                                                         "rows": _capped(listed, _text_more)}),))


def from_settings(view: Any, *, frame_id: str) -> Built:
    """The settings card as a "settings" frame (see the module doc). Built() when ``view`` is not a card."""
    frame_id = _check_id(frame_id)
    if not isinstance(view, Mapping) or view.get("state") not in protocol.SETTING_STATES:
        return Built()
    rows: list[dict[str, Any]] = []
    numbers: set[int] = set()
    for row in list(view.get("rows") or ())[:protocol.ROWS_CAP]:
        if not isinstance(row, Mapping) or row.get("state") not in protocol.SETTING_ROW_STATES:
            continue
        what = clean(row.get("what"), protocol.WORDS_CAP if row["state"] == "step" else protocol.SETTING_WORDS_CAP)
        number = row.get("n")
        if not isinstance(number, int) or isinstance(number, bool) or not 0 <= number <= protocol.SETTING_N_MAX                 or number in numbers or row["state"] not in ("ticked", "unticked"):
            number = 0
        if number:
            numbers.add(number)
        if what:
            rows.append({"n": number, "what": what, "from": clean(row.get("from"), protocol.SETTING_WORDS_CAP),
                         "to": clean(row.get("to"), protocol.SETTING_WORDS_CAP), "state": row["state"],
                         "why": clean(row.get("why"), protocol.WORDS_CAP)})
    acts: list[dict[str, Any]] = []
    for act in list(view.get("acts") or ()):
        if not isinstance(act, Mapping) or act.get("key") not in protocol.SETTING_ACTS or act.get("style") not in                 protocol.SETTING_STYLES or any(item["key"] == act["key"] for item in acts):
            continue
        words = clean(act.get("words"), protocol.SETTING_ACT_CAP)
        if words and len(acts) < protocol.SETTING_ACTS_CAP:
            acts.append({"key": act["key"], "words": words, "style": act["style"],
                         "disabled": act.get("disabled") is True})
    body = {"state": view["state"], "lead": clean(view.get("lead"), protocol.TEXT_CAP), "rows": rows,
            "note": clean(view.get("note"), protocol.TEXT_CAP), "acts": acts}
    return Built((_frame(frame_id, "settings", clean(view.get("title")), meta=clean(view.get("meta")), body=body),))


__all__ = ["BriefingRow", "Built", "DOT", "ELLIPSIS", "FOLLOWUPS_TITLE", "FREE_TITLE", "MORE", "PICTURE_WIDTH",
           "REDIRECTED", "RESEARCH_TITLE", "NEXT_UP_TITLE", "NextUpItem", "go_host", "host_note", "TODOS_EMPTY", "TODOS_TITLE", "TOO_BIG", "WAITS_EMAIL", "WAITS_REPLY",
           "board_jpeg", "clean", "clean_text", "cut", "cut_host", "from_briefing", "from_briefing_list",
           "from_capture", "from_doc", "from_followups", "from_hackathons", "from_picture", "from_research", "from_settings",
           "from_sheet", "from_todos", "HACKATHONS_TITLE",
           "jpeg_size"]
