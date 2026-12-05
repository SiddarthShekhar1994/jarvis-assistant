"""The MEETING screen's frames (live meeting helper part 4; PLAN-meeting "The cards", "During the call" and "What happens
to the transcript afterwards"): a MeetingScreen - the call as the pipeline of part 5 will hand it over - as the board's
"meeting" frame (board.protocol's ``_meeting_body``), which the page draws round the canvas's own orb. Qt-free and pure:
no file, no log, no network, no clock of its own (the caller gives ``now`` or the seconds); nothing here raises for odd data
(only a frame id that is not one raises ValueError: the caller's mistake).

    from_live(state, *, now=None, frame_id=FRAME_ID) -> dict      the frame message (BoardView.apply takes it)
        the call as it stands: its phase (idle - the list of meetings; live - the captions, the orb's two halves, the
        running notes and the cards; ending / done - the summary streaming in, then whole; saved - the list again), the
        clock against the booked time, what the speech add-on is doing, the newest caption lines (a line a card came from
        is flagged), the cards found (the waiting ones are never the ones cut), the timeline's markers, the running
        notes, the keep state of the transcript, the recent meetings, and the buttons that work in that phase
    orb_state(state) -> str          the canvas orb's state word while the screen shows: needs (a card waits), listening
                                      (live), thinking (the summary is being written), idle
    frame_meta(state) -> str         the frame's meta words ("Listening", "Call ended", "Saved")

Every string goes through board.frames.clean (secrets redacted, control and bidi characters shown as "<U+202E>", cut to its
cap as the page counts it), and every list and number is held to the protocol's caps, so what this makes always passes
board.protocol's check - the size too: the message's JSON is ASCII (a letter outside it is six bytes), so a frame that would
be over the message cap is built again with every cap and list cut down until it fits (a call in another script keeps its
cards and its newest words, never goes dark). Nothing here keeps, adds, sends, undoes or deletes anything: the buttons the frame carries are the
page's own words for keys the app answers itself, and voice never sends one. Never a log line from here: the caller logs
ids, kinds, counts, durations and statuses, never a caption, a title, a name or a date the owner said.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from .board import protocol
from .board.frames import _check_id, _frame, clean

FRAME_ID = "meeting"
UNTITLED = "Meeting"

PHASES = protocol.MEETING_PHASES
LISTENING = protocol.MEETING_LISTENING
KINDS = protocol.MEETING_CARD_KINDS
STATUSES = protocol.MEETING_STATUSES

_SPEAKERS = {"you": "you", "others": "others", "room": "room"}
_META = {"idle": "No call", "live": "Listening", "ending": "Call ended", "done": "Call ended", "saved": "Saved"}
# The buttons of each phase (the page puts each where its phase wants it).
_ACTS = {"idle": ("start", "open_meetings"), "live": ("end_call", "stop_listening"), "ending": (),
         "done": ("open_transcript", "delete_transcript"), "saved": ("keep_transcript", "open_meetings")}


@dataclass(frozen=True)
class ScreenLine:
    """One caption line. ``n``: its number in the call (the page tells a new line by it). ``speaker``: You, Others or Room
    (any case). ``start``: seconds into the call. ``flag``: todo / calendar / email when a card came from it."""

    n: int
    speaker: str
    text: str = field(repr=False)
    start: float = 0.0
    flag: str = ""
    partial: bool = False

    def __repr__(self) -> str:
        return f"ScreenLine(n={self.n}, {self.speaker}, partial={self.partial})"


@dataclass(frozen=True)
class ScreenCard:
    """One card found in the call (meeting_cards.MeetingCard, as the screen shows it). ``detail``: the due day or the words
    under the title; ``quote``: the owner's words it came from; ``line``: the number of the caption line it came from (-1:
    none); ``undo``: Undo is open (10 minutes after a to-do or event, the hold of an email). A calendar card: ``day``,
    ``start_min`` / ``end_min`` (minutes of the day), ``strip`` (the afternoon's range, minutes of the day), ``busy`` (its busy
    times), ``clash`` (the title of what it clashes with, "" when the owner is free), ``guest`` (the first name on the
    "Invite <name> too" tick, "" none) and ``invite`` (the tick). An email card: ``to`` (the names), ``tag`` (emailed_before
    / new_recipient / ""), ``subject``, ``body`` and ``send_name`` ("Send to <name>")."""

    id: str
    kind: str
    status: str = "waiting"
    title: str = field(default="", repr=False)
    detail: str = field(default="", repr=False)
    quote: str = field(default="", repr=False)
    line: int = -1
    call_at: float = 0.0
    undo: bool = False
    note: str = field(default="", repr=False)
    day: str = field(default="", repr=False)
    start_min: int = 0
    end_min: int = 0
    strip: tuple[int, int] = (0, 0)
    busy: tuple[tuple[int, int], ...] = ()
    clash: str = field(default="", repr=False)
    guest: str = field(default="", repr=False)
    invite: bool = False
    to: str = field(default="", repr=False)
    tag: str = ""
    subject: str = field(default="", repr=False)
    body: str = field(default="", repr=False)
    send_name: str = field(default="", repr=False)

    def __repr__(self) -> str:
        return f"ScreenCard({self.id}, {self.kind}, {self.status})"


@dataclass(frozen=True)
class ScreenMarker:
    """A mark on the call's timeline: ``kind`` todo / calendar / email / notes, ``status`` waiting / kept / "" ."""

    at: float
    kind: str
    status: str = ""


@dataclass(frozen=True)
class ScreenNotes:
    """The running notes: the topics, what was decided, the to-dos ((words, kept) - a kept one shows "in to-dos"), the open
    questions, how far into the call they reach (``upto``, seconds) and a counter that grows with each update."""

    topics: tuple[str, ...] = field(default=(), repr=False)
    decisions: tuple[str, ...] = field(default=(), repr=False)
    todos: tuple[tuple[str, bool], ...] = field(default=(), repr=False)
    questions: tuple[str, ...] = field(default=(), repr=False)
    upto: float = 0.0
    version: int = 0


@dataclass(frozen=True)
class ScreenSummary:
    """The summary as it streams in: the overview's words so far, each other part once it is whole (the ``..._done``
    flags), the action items as (words, who and when, tag: todo / calendar / waiting / ""), and the stopwatch: ``since_ms``
    (ms since End call), ``first_ms`` (the first words: 0 until they came) and ``full_ms`` (0 until it is whole)."""

    overview: str = field(default="", repr=False)
    overview_done: bool = False
    decisions: tuple[str, ...] = field(default=(), repr=False)
    decisions_done: bool = False
    actions: tuple[tuple[str, str, str], ...] = field(default=(), repr=False)
    actions_done: bool = False
    questions: tuple[str, ...] = field(default=(), repr=False)
    questions_done: bool = False
    since_ms: int = 0
    first_ms: int = 0
    full_ms: int = 0


@dataclass(frozen=True)
class ScreenMeeting:
    """One row of the list of meetings: the day and time as words, the minutes, the tags as (words, tone ok / am / "")
    and whether it is the one that was just saved (it slides in)."""

    id: str
    day: str = field(default="", repr=False)
    time: str = field(default="", repr=False)
    title: str = field(default="", repr=False)
    minutes: int = 0
    tags: tuple[tuple[str, str], ...] = field(default=(), repr=False)
    new: bool = False


@dataclass(frozen=True)
class MeetingScreen:
    """The whole call, as part 5's pipeline fills it. ``phase``: idle, live, ending, done or saved. ``seconds``: the call's
    clock (None: from ``started_at`` and ``now``). ``booked``: the calendar event's length in seconds (0: none).
    ``listening``: starting / listening / speech_missing / failing. ``mic`` / ``call``: the two levels, 0 to 1. ``device``:
    gpu or cpu. ``audio_kept``: the 7-day audio tick. ``kept`` / ``delete_on``: the transcript's keep state (kept, or the
    day it deletes itself, as words). ``disabled``: buttons that are offered but cannot work now."""

    phase: str = "idle"
    meeting_id: str = ""
    title: str = field(default="", repr=False)
    seconds: float | None = None
    started_at: float | None = None
    booked: float = 0.0
    listening: str = "listening"
    lag_ms: int = 0
    mic: float = 0.0
    call: float = 0.0
    device: str = "gpu"
    audio_kept: bool = False
    lines: Sequence[ScreenLine] = field(default=(), repr=False)
    cards: Sequence[ScreenCard] = field(default=(), repr=False)
    markers: Sequence[ScreenMarker] = field(default=(), repr=False)
    notes: ScreenNotes = field(default_factory=ScreenNotes)
    summary: ScreenSummary | None = None
    kept: bool = False
    delete_on: str = field(default="", repr=False)
    recent: Sequence[ScreenMeeting] = field(default=(), repr=False)
    disabled: frozenset[str] = frozenset()

    def __repr__(self) -> str:
        return (f"MeetingScreen({self.phase}, {len(self.lines)} lines, {len(self.cards)} cards, "
                f"{len(self.recent)} recent)")


# --------------------------------------------------------------------------
# Small helpers: nothing raises for odd data
# --------------------------------------------------------------------------

def _count(value: Any, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return low
    return max(low, min(high, number))


def _seconds(value: Any, high: int = protocol.TASK_SECONDS_MAX) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    if number != number:                             # NaN
        return 0
    return max(0, min(high, int(number)))


def _level(value: Any) -> int:
    """A level 0 to 1 as a whole percent."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    if number != number:
        return 0
    return max(0, min(protocol.LEVEL_MAX, round(number * protocol.LEVEL_MAX)))


def _safe_id(value: Any, fallback: str = "") -> str:
    text = re.sub(r"[^A-Za-z0-9_-]", "", str(value or ""))[: protocol.ID_CAP]
    return text or fallback


def _choice(value: Any, choices: Iterable[str], fallback: str) -> str:
    return value if isinstance(value, str) and value in tuple(choices) else fallback


def _words(items: Iterable[Any] | None, cap: int, size: int) -> list[str]:
    out: list[str] = []
    for item in items or ():
        text = clean(item, cap)
        if text:
            out.append(text)
        if len(out) >= size:
            break
    return out


def _seconds_of(state: MeetingScreen, now: Any) -> int:
    if state.seconds is not None:
        return _seconds(state.seconds)
    if isinstance(now, (int, float)) and not isinstance(now, bool) and isinstance(state.started_at, (int, float)):
        return _seconds(now - state.started_at)
    return 0


# --------------------------------------------------------------------------
# The parts
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class _Fit:
    """How much of every cap the frame may use (``k`` 1: all of it). The frame's JSON is ASCII, so a letter outside it
    costs six bytes: a call in another script has to be cut smaller to stay under the message cap (``_fitted``)."""

    k: float = 1.0

    def c(self, cap: int) -> int:
        """A word's cap, in the page's characters."""
        return max(4, int(cap * self.k))

    def n(self, size: int) -> int:
        """A list's size."""
        return max(1, int(size * self.k + 0.5))


def _lines(state: MeetingScreen, fit: _Fit) -> list[dict[str, Any]]:
    seen: dict[int, ScreenLine] = {}
    for line in state.lines or ():
        if isinstance(line, ScreenLine):
            seen[_count(line.n, 0, protocol.MEETING_LINE_N_MAX)] = line
    rows: list[dict[str, Any]] = []
    for n in sorted(seen):
        line = seen[n]
        text = clean(line.text, fit.c(protocol.MEETING_LINE_CAP))
        if not text:
            continue
        rows.append({"n": n, "who": _SPEAKERS.get(str(line.speaker).lower(), "others"), "text": text,
                     "at": _seconds(line.start), "flag": _choice(line.flag, protocol.MEETING_FLAGS, ""),
                     "partial": line.partial is True})
    return rows[-fit.n(protocol.MEETING_LINES_CAP):]


def _strip(card: ScreenCard) -> tuple[int, int]:
    first, last = _count(card.strip[0], 0, protocol.DAY_MINUTES), _count(card.strip[1], 0, protocol.DAY_MINUTES)
    if last > first:
        return first, last
    start = _count(card.start_min, 0, protocol.DAY_MINUTES)
    first = max(0, (start // 60 - 1) * 60)                     # (no strip given: the hour before and four after)
    return first, min(protocol.DAY_MINUTES, first + 300)


def _cal(card: ScreenCard) -> dict[str, Any]:
    first, last = _strip(card)
    start = _count(card.start_min, 0, protocol.DAY_MINUTES)
    end = max(start, _count(card.end_min, 0, protocol.DAY_MINUTES))
    busy = []
    for item in list(card.busy or ())[: protocol.MEETING_BUSY_CAP]:
        try:
            lo, hi = _count(item[0], first, last), _count(item[1], first, last)
        except (TypeError, IndexError, KeyError):
            continue
        if hi > lo:
            busy.append({"start": lo, "end": hi})
    guest = clean(card.guest, protocol.MEETING_GUEST_CAP)
    return {"day": clean(card.day, protocol.WHEN_CAP), "start": start, "end": end, "from": first, "to": last,
            "busy": busy, "clash": clean(card.clash, protocol.TITLE_CAP), "guest": guest,
            "invite": card.invite is True and bool(guest)}


def _mail(card: ScreenCard, fit: _Fit) -> dict[str, Any]:
    return {"to": clean(card.to, fit.c(protocol.MEETING_MAIL_TO_CAP)),
            "tag": _choice(card.tag, protocol.MEETING_MAIL_TAGS, ""),
            "subject": clean(card.subject, fit.c(protocol.MEETING_MAIL_SUBJECT_CAP)),
            "body": clean(card.body, fit.c(protocol.MEETING_MAIL_BODY_CAP)),
            "name": clean(card.send_name, protocol.MEETING_GUEST_CAP)}


def _cards(state: MeetingScreen, fit: _Fit) -> list[dict[str, Any]]:
    """The cards: each id once (the last word on it wins), at most MEETING_CARDS_CAP - the ones waiting for the owner are
    never the ones cut - in the order they were found."""
    by_id: dict[str, ScreenCard] = {}
    for card in state.cards or ():
        if not isinstance(card, ScreenCard) or card.kind not in KINDS:
            continue
        key = _safe_id(card.id)
        if key and clean(card.title, protocol.TITLE_CAP):
            by_id[key] = card
    order = list(by_id)
    limit = fit.n(protocol.MEETING_CARDS_CAP)
    if len(order) > limit:
        waiting = [key for key in order if by_id[key].status in ("waiting", "failed")]
        rest = [key for key in order if key not in waiting]
        room = max(0, limit - len(waiting))
        chosen = set(waiting[-limit:]) | set(rest[len(rest) - room:] if room else ())
        order = [key for key in order if key in chosen]
    rows = []
    for key in order:
        card = by_id[key]
        rows.append({
            "id": key, "kind": card.kind, "status": _choice(card.status, STATUSES, "waiting"),
            "title": clean(card.title, protocol.TITLE_CAP),
            "detail": clean(card.detail, fit.c(protocol.MEETING_DETAIL_CAP)),
            "quote": clean(card.quote, fit.c(protocol.MEETING_QUOTE_CAP)),
            "line": _count(card.line, -1, protocol.MEETING_LINE_N_MAX), "at": _seconds(card.call_at),
            "undo": card.undo is True, "note": clean(card.note, fit.c(protocol.MEETING_NOTE_CAP)),
            "cal": _cal(card) if card.kind == "calendar" else None,
            "mail": _mail(card, fit) if card.kind == "email" else None})
    return rows


def _markers(state: MeetingScreen, fit: _Fit) -> list[dict[str, Any]]:
    rows = []
    for mark in list(state.markers or ())[-fit.n(protocol.MEETING_MARKERS_CAP):]:
        if not isinstance(mark, ScreenMarker):
            continue
        rows.append({"at": _seconds(mark.at), "kind": _choice(mark.kind, protocol.MEETING_MARK_KINDS, "notes"),
                     "status": _choice(mark.status, protocol.MEETING_MARK_STATUSES, "")})
    return rows


def _notes(state: MeetingScreen, fit: _Fit) -> dict[str, Any]:
    notes = state.notes if isinstance(state.notes, ScreenNotes) else ScreenNotes()
    cap, size = fit.c(protocol.MEETING_NOTE_TEXT_CAP), fit.n(protocol.MEETING_NOTES_CAP)
    todos = []
    for item in list(notes.todos or ())[-size:]:
        try:
            text, kept = item
        except (TypeError, ValueError):
            continue
        text = clean(text, cap)
        if text:
            todos.append({"text": text, "kept": kept is True})
    return {"topics": _words(notes.topics, cap, size), "decided": _words(notes.decisions, cap, size), "todos": todos,
            "open": _words(notes.questions, cap, size), "upto": _seconds(notes.upto),
            "version": _count(notes.version, 0, protocol.MEETING_VERSION_MAX)}


def _summary(state: MeetingScreen, fit: _Fit) -> dict[str, Any] | None:
    if state.phase not in protocol.MEETING_SUMMARY_PHASES:
        return None
    summary = state.summary if isinstance(state.summary, ScreenSummary) else ScreenSummary()
    actions = []
    for item in list(summary.actions or ())[: fit.n(protocol.MEETING_ACTIONS_CAP)]:
        try:
            text, meta, tag = item
        except (TypeError, ValueError):
            continue
        text = clean(text, fit.c(protocol.MEETING_ACTION_CAP))
        if text:
            actions.append({"text": text, "meta": clean(meta, fit.c(protocol.MEETING_ACTION_META_CAP)),
                            "tag": _choice(tag, protocol.MEETING_ACTION_TAGS, "")})
    ms = protocol.MEETING_MS_MAX
    size, cap = fit.n(protocol.MEETING_NOTES_CAP), fit.c(protocol.MEETING_ITEM_CAP)
    return {"overview": clean(summary.overview, fit.c(protocol.MEETING_OVERVIEW_CAP)),
            "overview_done": summary.overview_done is True,
            "decided": _words(summary.decisions, cap, size),
            "decided_done": summary.decisions_done is True, "actions": actions, "actions_done": summary.actions_done is True,
            "open": _words(summary.questions, cap, size),
            "open_done": summary.questions_done is True, "since_ms": _count(summary.since_ms, 0, ms),
            "first_ms": _count(summary.first_ms, 0, ms), "full_ms": _count(summary.full_ms, 0, ms)}


def _recent(state: MeetingScreen, fit: _Fit) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    new = False
    limit = fit.n(protocol.MEETING_RECENT_CAP)
    for item in state.recent or ():
        if not isinstance(item, ScreenMeeting) or len(rows) >= limit:
            continue
        key = _safe_id(item.id)
        if not key or key in seen:
            continue
        seen.add(key)
        tags = []
        for words, tone in list(item.tags or ())[: fit.n(protocol.MEETING_ROW_TAGS_CAP)]:
            text = clean(words, protocol.MEETING_TAG_CAP)
            if text:
                tags.append({"words": text, "tone": _choice(tone, protocol.MEETING_TAG_TONES, "")})
        is_new = item.new is True and not new
        new = new or is_new
        rows.append({"id": key, "day": clean(item.day, protocol.MEETING_DATE_CAP),
                     "time": clean(item.time, protocol.MEETING_DATE_CAP),
                     "title": clean(item.title, protocol.TITLE_CAP) or UNTITLED,
                     "minutes": _count(item.minutes, 0, protocol.MEETING_MINUTES_MAX), "tags": tags, "new": is_new})
    return rows


def _acts(state: MeetingScreen) -> list[dict[str, Any]]:
    return [{"key": key, "disabled": key in (state.disabled or ())} for key in _ACTS.get(state.phase, ())]


def _phase(state: MeetingScreen) -> str:
    return _choice(state.phase, PHASES, "idle")


def orb_state(state: MeetingScreen) -> str:
    """The canvas orb's state word (protocol.ORB_STATES) while the MEETING screen shows: ``needs`` (amber) while a card
    waits for the owner, ``listening`` while the call is live, ``thinking`` while the summary is written, else ``idle``."""
    phase = _phase(state)
    if any(isinstance(card, ScreenCard) and card.status == "waiting" for card in state.cards or ()) and phase == "live":
        return "needs"
    if phase == "live":
        return "listening"
    return "thinking" if phase == "ending" else "idle"


def frame_meta(state: MeetingScreen) -> str:
    """The frame's own meta words (the page says every label of its own; this is what a plain tile says)."""
    return _META[_phase(state)]


def _build(state: MeetingScreen, now: Any, frame_id: str, fit: _Fit) -> dict[str, Any]:
    phase = _phase(state)
    shown = replace(state, phase=phase)
    title = clean(state.title, protocol.TITLE_CAP) or UNTITLED
    live = phase == "live"
    body = {
        "phase": phase, "meeting": _safe_id(state.meeting_id), "title": title, "seconds": _seconds_of(shown, now),
        "booked": _seconds(state.booked), "listening": _choice(state.listening, LISTENING, "listening"),
        "lag_ms": _count(state.lag_ms, 0, protocol.MEETING_LAG_MAX), "mic": _level(state.mic) if live else 0,
        "call": _level(state.call) if live else 0, "device": _choice(state.device, protocol.MEETING_DEVICES, "gpu"),
        "audio_kept": state.audio_kept is True, "lines": _lines(shown, fit), "cards": _cards(shown, fit),
        "markers": _markers(shown, fit), "notes": _notes(shown, fit), "summary": _summary(shown, fit),
        "kept": state.kept is True, "delete_on": clean(state.delete_on, protocol.MEETING_DATE_CAP),
        "recent": _recent(shown, fit), "acts": _acts(shown),
    }
    return _frame(frame_id, "meeting", title, meta=_META[phase], body=body)


def _size(message: dict[str, Any]) -> int:
    """The message as the check counts it (ASCII JSON: a letter outside ASCII is six bytes)."""
    return len(json.dumps(message, ensure_ascii=True, allow_nan=False, separators=(",", ":")))


def from_live(state: MeetingScreen, *, now: Any = None, frame_id: str = FRAME_ID) -> dict[str, Any]:
    """The call as a "meeting" frame (see the module doc). A frame that would be over the message cap (a call in a script
    that is not ASCII) is built again with every cap and list cut down, until it fits: the screen never goes dark."""
    frame_id = _check_id(frame_id)
    message: dict[str, Any] = {}
    for k in _FITS:
        message = _build(state, now, frame_id, _Fit(k))
        if _size(message) <= protocol.MESSAGE_CAP - _SLACK:
            break
    return message


_FITS = (1.0, 0.7, 0.5, 0.35, 0.25, 0.15, 0.08)
_SLACK = 512                                                   # (room for what the check adds: nothing, but not to the byte)


__all__ = ["FRAME_ID", "MeetingScreen", "ScreenCard", "ScreenLine", "ScreenMarker", "ScreenMeeting", "ScreenNotes",
           "ScreenSummary", "frame_meta", "from_live", "orb_state"]
