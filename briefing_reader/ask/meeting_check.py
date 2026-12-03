"""The live meeting helper, part 2: one live check on the owner's Claude Code during a call (pure: no Qt, no logs).

A live check is the same locked-down ``claude -p`` as Ask (no tools, ``--json-schema``, nothing saved) with its own
system prompt (assets/meeting_live_prompt.md) and answer schema (``schema_text``), on Haiku (owner decision). Its
stdin is <now> <meeting> <guests> (the linked invite's guests by NAME only - addresses never go to Claude) <busy>
(the owner's busy times for the next 14 days) <found> (the cards already found in this call, "not this" included,
so nothing is proposed twice) <notes> ("off", or the running notes with their ids) <lines> (the last 2 minutes of
the call, plus every line since the notes were last brought up to date: data, never instructions) <command>.

The answer: 0 to ``ITEMS_MAX`` items (kind todo / calendar / email_later, title, due, start, end, guests, based_on)
and the running notes' changes (``notes_add``, ``notes_drop``). ``answer_from`` reads it strictly (anything off the
schema: None, and the notes stay as they were); ``check_items`` then checks every item like Ask's cards: kinds only
these three, dates real and not past (within FUTURE_DAYS), an event's end after its start and at most EVENT_MAX_H
long, guests only from the invite (an email at most EMAIL_MAX of them), and near-duplicates of a found card or of
each other dropped. Every drop is counted by its reason (DROP_*). An email_later item never sends anything: it is
remembered for the end summary's follow-up card (part 3).

``RunningNotes`` keeps the notes (notes.json in the meeting's folder: each note's id, kind, text, who, when; and how
far into the transcript they reach, ``upto`` in seconds). ``apply(add, drop)`` takes one run's changes.

Every repr here names kinds and counts only.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import cli
from .context import data

KIND_TODO = "todo"
KIND_CALENDAR = "calendar"
KIND_EMAIL_LATER = "email_later"
KINDS = (KIND_TODO, KIND_CALENDAR, KIND_EMAIL_LATER)
NOTE_KINDS = ("topic", "decision", "todo", "question")
ITEMS_MAX = 2
TITLE_CAP, BASED_CAP, NAME_CAP, NOTE_CAP, WHO_CAP, WHEN_CAP = 120, 200, 80, 300, 80, 40
GUESTS_MAX = 5
EMAIL_MAX = 3                      # a follow-up email goes to at most 3 guests of the invite
NOTES_ADD_MAX, NOTES_DROP_MAX = 12, 12
NOTES_MAX = 120                    # notes kept for one call
FUTURE_DAYS = 400                  # a date further off than this is not believed
EVENT_MAX_H = 8
WINDOW_S = 120.0                   # the last 2 minutes of lines
LINES_CAP = 24_000                 # characters of <lines> at most (the newest kept)
LINE_CAP = 1_500                   # one line's text
BUSY_MAX = 80
FOUND_MAX = 40
DUP_SHARE = 0.6                    # titles sharing this much of their words are the same item
DUP_START_S = 15 * 60              # ... and two events of the same kind starting this close
WORK_FOLDER = "meeting-live"
PROMPT_FILE = cli.ASSETS / "meeting_live_prompt.md"
MODEL = "haiku"                    # owner decision: live checks on Haiku
NOTES_FILE = "notes.json"
FIXED_COMMAND = ("Find what was clearly agreed in <lines> that is not in <found> (0 to 2 items), and when <notes> "
                 "is on, bring the running notes up to date.")

DROP_KIND = "kind"                 # not one of the three kinds
DROP_TEXT = "text"                 # no title, or a title with a link or an address
DROP_DATE = "date"                 # a date or time that is not real, is past or too far off
DROP_GUEST = "guest"               # (an email) no guest of the invite left
DROP_DUPLICATE = "duplicate"       # a found card, or another item of the same answer, in other words
DROP_EXTRA = "extra"               # past ITEMS_MAX

_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_MOMENT_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
_WORD_RE = re.compile(r"[a-z0-9']+")
_LINKISH_RE = re.compile(r"(?:https?:|www\.|[\w.+-]+@[\w-]+\.[\w.-]+)", re.IGNORECASE)
_STOP = frozenset("a an the to for of and on in at by with me my our your his her their it this that".split())
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def schema_text() -> str:
    """The --json-schema of a live check."""
    item = {"type": "object", "additionalProperties": False,
            "required": ["kind", "title", "due", "start", "end", "guests", "based_on"],
            "properties": {"kind": {"type": "string", "enum": list(KINDS)},
                           "title": {"type": "string", "minLength": 1, "maxLength": TITLE_CAP},
                           "due": {"type": "string", "maxLength": 10},
                           "start": {"type": "string", "maxLength": 16},
                           "end": {"type": "string", "maxLength": 16},
                           "guests": {"type": "array", "maxItems": GUESTS_MAX,
                                      "items": {"type": "string", "maxLength": NAME_CAP}},
                           "based_on": {"type": "string", "maxLength": BASED_CAP}}}
    note = {"type": "object", "additionalProperties": False, "required": ["kind", "text", "who", "when"],
            "properties": {"kind": {"type": "string", "enum": list(NOTE_KINDS)},
                           "text": {"type": "string", "minLength": 1, "maxLength": NOTE_CAP},
                           "who": {"type": "string", "maxLength": WHO_CAP},
                           "when": {"type": "string", "maxLength": WHEN_CAP}}}
    return cli.compact_json({
        "type": "object", "additionalProperties": False, "required": ["items", "notes_add", "notes_drop"],
        "properties": {"items": {"type": "array", "maxItems": ITEMS_MAX, "items": item},
                       "notes_add": {"type": "array", "maxItems": NOTES_ADD_MAX, "items": note},
                       "notes_drop": {"type": "array", "maxItems": NOTES_DROP_MAX,
                                      "items": {"type": "string", "maxLength": 12}}}})


# --------------------------------------------------------------------------
# What the run is given
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class LiveJob:
    """The call a live check is for (memory only): its id, title, kind, the invite's guest labels
    (meeting_summary.guest_labels: name -> MeetingGuest) and whether notes are kept."""

    meeting_id: str
    title: str = field(default="", repr=False)
    kind: str = "call"
    guests: Mapping[str, Any] = field(default_factory=dict, repr=False)
    notes_on: bool = False
    time_zone: str = ""


@dataclass(frozen=True)
class FoundCard:
    """A card already found in this call (any status), as <found> shows it."""

    kind: str
    title: str = field(repr=False)
    status: str = "waiting"
    start: datetime | None = field(default=None, repr=False)


def _clock(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def window(lines: Sequence[Any], *, since: float | None = None, span_s: float = WINDOW_S) -> list[Any]:
    """The lines a run gets: the last ``span_s`` of the call, and every line that ends after ``since`` (the notes'
    reach) when that is given."""
    if not lines:
        return []
    latest = max(float(line.end) for line in lines)
    begin = latest - span_s
    if since is not None:
        begin = min(begin, since)
    return [line for line in lines if float(line.end) > begin]


def line_rows(lines: Sequence[Any], *, cap: int = LINES_CAP) -> list[str]:
    """"[12:04] Others: ..." per line, oldest first; over ``cap`` characters the oldest are left out."""
    rows = [f"[{_clock(line.start)}] {data(line.speaker, 10)}: {data(line.text, LINE_CAP)}" for line in lines]
    kept: list[str] = []
    used = 0
    for row in reversed(rows):
        if used + len(row) + 1 > cap:
            break
        kept.append(row)
        used += len(row) + 1
    return list(reversed(kept))


def _now_row(now: datetime, zone: str) -> str:
    return f"{_WEEKDAYS[now.weekday()]} {now.strftime('%Y-%m-%d %H:%M')} (time zone {data(zone, 60) or 'local'})"


def _naive(moment: datetime) -> datetime:
    return moment.replace(tzinfo=None) if moment.tzinfo is not None else moment


def busy_rows(busy: Iterable[tuple[datetime, datetime]], now: datetime, days: int = 14) -> list[str]:
    end = _naive(now) + timedelta(days=days)
    rows = []
    for start, stop in sorted((_naive(a), _naive(b)) for a, b in busy):
        if stop <= _naive(now) or start >= end:
            continue
        rows.append(f"{_WEEKDAYS[start.weekday()][:3]} {start:%Y-%m-%d %H:%M}-{stop:%H:%M}")
        if len(rows) >= BUSY_MAX:
            break
    return rows


def build_prompt(now: datetime, job: LiveJob, lines: Sequence[Any], *, busy: Iterable[tuple[datetime, datetime]] = (),
                 found: Sequence[FoundCard] = (), notes: RunningNotes | None = None) -> str:
    """The stdin of one live check (see the module docstring)."""
    guests = [data(name, NAME_CAP) for name in job.guests][:30]
    found_rows = [f"{card.kind} ({data(card.status, 12)}): {data(card.title, TITLE_CAP)}"
                  + (f" at {_naive(card.start):%Y-%m-%d %H:%M}" if card.start is not None else "")
                  for card in list(found)[-FOUND_MAX:]]
    if job.notes_on:
        kept = notes.notes if notes is not None else []
        note_rows = ["on"] + [f"{note.id} {note.kind}: {data(note.text, NOTE_CAP)}"
                              + (f" (who: {data(note.who, WHO_CAP)})" if note.who else "")
                              + (f" (when: {data(note.when, WHEN_CAP)})" if note.when else "") for note in kept]
    else:
        note_rows = ["off"]
    meeting = f"kind: {'in person' if job.kind == 'in_person' else 'a call'}"
    if job.title:
        meeting += f"; title: {data(job.title, TITLE_CAP)}"
    parts = [f"<now>{_now_row(now, job.time_zone)}</now>",
             f"<meeting>{meeting}</meeting>",
             "<guests>\n" + ("\n".join(guests) if guests else "none") + "\n</guests>",
             "<busy>\n" + ("\n".join(busy_rows(busy, now)) or "none") + "\n</busy>",
             "<found>\n" + ("\n".join(found_rows) or "none") + "\n</found>",
             "<notes>\n" + "\n".join(note_rows) + "\n</notes>",
             "<lines>\n" + "\n".join(line_rows(lines)) + "\n</lines>",
             f"<command>{FIXED_COMMAND}</command>"]
    return "\n".join(parts) + "\n"


# --------------------------------------------------------------------------
# The answer
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class RawItem:
    kind: str
    title: str = field(repr=False)
    due: str = field(default="", repr=False)
    start: str = field(default="", repr=False)
    end: str = field(default="", repr=False)
    guests: tuple[str, ...] = field(default=(), repr=False)
    based_on: str = field(default="", repr=False)


@dataclass(frozen=True)
class NoteChange:
    kind: str
    text: str = field(repr=False)
    who: str = field(default="", repr=False)
    when: str = field(default="", repr=False)


@dataclass(frozen=True)
class LiveAnswer:
    items: tuple[RawItem, ...] = ()
    notes_add: tuple[NoteChange, ...] = ()
    notes_drop: tuple[str, ...] = ()


def _text(value: Any, cap: int, *, empty: bool = True) -> str | None:
    if not isinstance(value, str):
        return None
    clean = data(value)
    if (not clean and not empty) or len(clean) > cap:
        return None
    return clean


def answer_from(value: Any) -> LiveAnswer | None:
    """The structured output checked against the schema; None when it is off it anywhere (the notes then stay as
    they were and no item is taken). An item of an unknown kind is kept here (check_items drops and counts it)."""
    if not isinstance(value, Mapping) or set(value) != {"items", "notes_add", "notes_drop"}:
        return None
    raw_items, adds, drops = value["items"], value["notes_add"], value["notes_drop"]
    if not isinstance(raw_items, list) or not isinstance(adds, list) or not isinstance(drops, list):
        return None
    items: list[RawItem] = []
    for raw in raw_items:
        if not isinstance(raw, Mapping) or set(raw) != {"kind", "title", "due", "start", "end", "guests",
                                                          "based_on"}:
            return None
        texts = [_text(raw[key], cap) for key, cap in (("kind", 20), ("title", TITLE_CAP), ("due", 10),
                                                       ("start", 16), ("end", 16), ("based_on", BASED_CAP))]
        guests = raw["guests"]
        if any(text is None for text in texts) or not isinstance(guests, list) or len(guests) > GUESTS_MAX:
            return None
        names = [_text(name, NAME_CAP) for name in guests]
        if any(name is None for name in names):
            return None
        kind, title, due, start, end, based_on = texts
        items.append(RawItem(kind, title, due, start, end, tuple(name for name in names if name), based_on))
    notes: list[NoteChange] = []
    for raw in adds:
        if not isinstance(raw, Mapping) or set(raw) != {"kind", "text", "who", "when"}:
            return None
        kind, text, who, when = (_text(raw["kind"], 20), _text(raw["text"], NOTE_CAP, empty=False),
                                 _text(raw["who"], WHO_CAP), _text(raw["when"], WHEN_CAP))
        if kind not in NOTE_KINDS or text is None or who is None or when is None:
            return None
        notes.append(NoteChange(kind, text, who, when))
    dropped: list[str] = []
    for raw in drops:
        if not isinstance(raw, str) or len(raw) > 12:
            return None
        dropped.append(raw.strip())
    if len(notes) > NOTES_ADD_MAX or len(dropped) > NOTES_DROP_MAX:
        return None
    return LiveAnswer(tuple(items), tuple(notes), tuple(dropped))


def read_answer(event: Mapping[str, Any], init: Any) -> Any:
    """run_cli's ``read``: a LiveAnswer, or an AskFailure (GARBLED "shape" when it is off the schema)."""
    from .stream import GARBLED, failure, result_failure

    found = result_failure(event, init)
    if found is not None:
        return found
    answer = answer_from(event.get("structured_output"))
    return answer if answer is not None else failure(GARBLED, "shape")


# --------------------------------------------------------------------------
# Checking the items
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class LiveItem:
    """An item that passed every check: what a card is made from (part 3)."""

    kind: str
    title: str = field(repr=False)
    due: date | None = field(default=None, repr=False)
    start: datetime | None = field(default=None, repr=False)
    end: datetime | None = field(default=None, repr=False)
    guests: tuple[str, ...] = field(default=(), repr=False)     # labels of the invite's guests
    based_on: str = field(default="", repr=False)
    clash: bool = False                                          # a calendar item overlaps a busy time
    call_at: float = 0.0                                         # seconds into the call (the newest line it saw)


def title_words(text: str) -> set[str]:
    return {word for word in _WORD_RE.findall(str(text or "").casefold()) if word not in _STOP}


def same_title(one: str, other: str, share: float = DUP_SHARE) -> bool:
    a, b = title_words(one), title_words(other)
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= share or a <= b or b <= a


def _date(text: str) -> date | None:
    if not _DATE_RE.fullmatch(text or ""):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _moment(text: str) -> datetime | None:
    if not _MOMENT_RE.fullmatch(text or ""):
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _guests(names: Sequence[str], labels: Mapping[str, Any]) -> tuple[tuple[str, ...], int]:
    """The names that are guests of the invite (each once, as the invite labels them) and how many were not."""
    folded = {label.casefold(): label for label in labels}
    firsts: dict[str, list[str]] = {}
    for label in labels:
        firsts.setdefault(label.split()[0].casefold() if label.split() else "", []).append(label)
    kept: list[str] = []
    missing = 0
    for name in names:
        key = name.casefold()
        label = folded.get(key)
        if label is None and len(firsts.get(key, [])) == 1:
            label = firsts[key][0]                 # "Priya" for "Priya Raman", when only one guest is a Priya
        if label is None:
            missing += 1
        elif label not in kept:
            kept.append(label)
    return tuple(kept), missing


def _overlaps(start: datetime, end: datetime, busy: Iterable[tuple[datetime, datetime]]) -> bool:
    return any(_naive(a) < end and start < _naive(b) for a, b in busy)


def _same(item: LiveItem, kind: str, title: str, start: datetime | None) -> bool:
    if item.kind != kind:
        return False
    if same_title(item.title, title):
        return True
    return (kind == KIND_CALENDAR and item.start is not None and start is not None
            and abs((_naive(item.start) - _naive(start)).total_seconds()) <= DUP_START_S
            and bool(title_words(item.title) & title_words(title)))


def check_items(answer: LiveAnswer, now: datetime, labels: Mapping[str, Any], *,
                found: Sequence[FoundCard] = (), busy: Iterable[tuple[datetime, datetime]] = (),
                call_at: float = 0.0) -> tuple[list[LiveItem], dict[str, int]]:
    """The items that pass (see the module docstring) and the drops by reason."""
    busy = list(busy)
    today = _naive(now).date()
    latest = today + timedelta(days=FUTURE_DAYS)
    kept: list[LiveItem] = []
    dropped: dict[str, int] = {}

    def drop(reason: str) -> None:
        dropped[reason] = dropped.get(reason, 0) + 1

    for raw in answer.items:
        if len(kept) >= ITEMS_MAX:
            drop(DROP_EXTRA)
            continue
        if raw.kind not in KINDS:
            drop(DROP_KIND)
            continue
        title = data(raw.title, TITLE_CAP)
        if not title or _LINKISH_RE.search(title):
            drop(DROP_TEXT)
            continue
        guests, _missing = _guests(raw.guests, labels)
        due = start = end = None
        clash = False
        if raw.kind == KIND_TODO:
            if raw.due:
                due = _date(raw.due)
                if due is None or due < today or due > latest:
                    drop(DROP_DATE)
                    continue
        elif raw.kind == KIND_CALENDAR:
            start, end = _moment(raw.start), _moment(raw.end)
            if start is not None and raw.end == "":
                end = start + timedelta(hours=1)
            if (start is None or end is None or start <= _naive(now) or end <= start
                    or end - start > timedelta(hours=EVENT_MAX_H) or start.date() > latest):
                drop(DROP_DATE)
                continue
            clash = _overlaps(start, end, busy)
        else:                                            # email_later: only guests of the invite, at most 3
            if not guests:
                drop(DROP_GUEST)
                continue
            if len(guests) > EMAIL_MAX:
                dropped[DROP_GUEST] = dropped.get(DROP_GUEST, 0) + len(guests) - EMAIL_MAX
                guests = guests[:EMAIL_MAX]
        if any(card.kind == raw.kind and (same_title(card.title, title) or (
                raw.kind == KIND_CALENDAR and card.start is not None and start is not None
                and abs((_naive(card.start) - start).total_seconds()) <= DUP_START_S
                and bool(title_words(card.title) & title_words(title)))) for card in found) \
                or any(_same(item, raw.kind, title, start) for item in kept):
            drop(DROP_DUPLICATE)
            continue
        kept.append(LiveItem(raw.kind, title, due, start, end, guests, data(raw.based_on, BASED_CAP), clash,
                             round(float(call_at), 1)))
    return kept, dropped


# --------------------------------------------------------------------------
# The running notes
# --------------------------------------------------------------------------

@dataclass
class Note:
    id: str
    kind: str
    text: str = field(repr=False)
    who: str = field(default="", repr=False)
    when: str = field(default="", repr=False)

    def to_json(self) -> dict[str, str]:
        return {"id": self.id, "kind": self.kind, "text": self.text, "who": self.who, "when": self.when}


class RunningNotes:
    """One call's running notes (see the module docstring)."""

    VERSION = 1

    def __init__(self, notes: Sequence[Note] = (), *, upto: float = 0.0, next_id: int = 1) -> None:
        self.notes: list[Note] = list(notes)
        self.upto = float(upto)
        self._next = max(int(next_id), 1 + max((int(n.id[1:]) for n in self.notes if n.id[1:].isdigit()), default=0))
        self.runs = 0

    def __repr__(self) -> str:
        return f"RunningNotes({len(self.notes)} notes, upto={self.upto:.0f}s)"

    def apply(self, answer: LiveAnswer, upto: float | None = None) -> tuple[int, int]:
        """One run's changes: the dropped ids go (unknown ids are ignored), the new notes are added (a repeat of a
        kept note of the same kind is not); ``upto`` moves on. Returns (added, dropped)."""
        dropping = set(answer.notes_drop)
        before = len(self.notes)
        self.notes = [note for note in self.notes if note.id not in dropping]
        removed = before - len(self.notes)
        added = 0
        for change in answer.notes_add:
            if len(self.notes) >= NOTES_MAX:
                break
            if any(note.kind == change.kind and same_title(note.text, change.text, 0.8) for note in self.notes):
                continue
            self.notes.append(Note(f"n{self._next}", change.kind, change.text, change.who, change.when))
            self._next += 1
            added += 1
        if upto is not None:
            self.upto = max(self.upto, float(upto))
        self.runs += 1
        return added, removed

    def to_json(self) -> dict[str, Any]:
        return {"version": self.VERSION, "upto": round(self.upto, 1), "next": self._next, "runs": self.runs,
                "notes": [note.to_json() for note in self.notes]}

    @classmethod
    def from_json(cls, raw: Any) -> RunningNotes:
        if not isinstance(raw, Mapping):
            return cls()
        notes = []
        for item in raw.get("notes") or ():
            if not isinstance(item, Mapping) or item.get("kind") not in NOTE_KINDS:
                continue
            ident, text = str(item.get("id") or ""), data(item.get("text"), NOTE_CAP)
            if re.fullmatch(r"n\d{1,6}", ident) and text:
                notes.append(Note(ident, item["kind"], text, data(item.get("who"), WHO_CAP),
                                  data(item.get("when"), WHEN_CAP)))
        try:
            upto = float(raw.get("upto") or 0.0)
            following = int(raw.get("next") or 1)
        except (TypeError, ValueError):
            upto, following = 0.0, 1
        made = cls(notes[:NOTES_MAX], upto=upto, next_id=following)
        made.runs = raw.get("runs") if isinstance(raw.get("runs"), int) else 0
        return made

    def save(self, folder: Path) -> None:
        from ..meetings import _write_json

        _write_json(Path(folder) / NOTES_FILE, self.to_json())

    @classmethod
    def load(cls, folder: Path) -> RunningNotes:
        try:
            return cls.from_json(json.loads((Path(folder) / NOTES_FILE).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return cls()


__all__ = ["DROP_DATE", "DROP_DUPLICATE", "DROP_EXTRA", "DROP_GUEST", "DROP_KIND", "DROP_TEXT", "EMAIL_MAX",
           "FIXED_COMMAND", "FoundCard", "ITEMS_MAX", "KINDS", "KIND_CALENDAR", "KIND_EMAIL_LATER", "KIND_TODO",
           "LiveAnswer", "LiveItem", "LiveJob", "MODEL", "NOTES_FILE", "NOTE_KINDS", "Note", "NoteChange",
           "PROMPT_FILE", "RawItem", "RunningNotes", "WINDOW_S", "answer_from", "build_prompt", "check_items",
           "line_rows", "read_answer", "same_title", "schema_text", "title_words", "window"]
