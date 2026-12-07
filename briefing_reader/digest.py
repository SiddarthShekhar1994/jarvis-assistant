"""Chief of staff part E7: one "needs you" digest instead of announcing every card as it arrives (no Qt, standard
library + Jarvis's own modules).

The owner's rule (2026-12-06): news that is not urgent waits quietly - it is on the Approvals screen and in its count
the whole time, nothing is hidden - and a few times a day (``[autonomy] digest_times``, shipped 09:00, 13:00, 17:30)
Jarvis says ONE line, and the canvas's "waits for your OK" frame is titled "Needs you - 1 PM" for the hour after.
Anything urgent breaks through at once, as it always did.

    active(cfg)                   ``[autonomy] enabled`` and ``digest`` (a config without the table: on)
    times(cfg)                    the digest times as (hour, minute) pairs
    urgent(card, now, rules)      True for a card that is never held:
                                    - about the next 2 hours (an event, a move or an RSVP starting within 2 h, a to-do's
                                      block starting within 2 h) or a deadline due today;
                                    - from mail one of the owner's rules marks urgent (owner_rules ``urgent_sender``);
                                    - a sign-in / account problem (a card or a run that carries one);
                                    - anything the owner caused himself: an Ask answer, a capture, a meeting he is in,
                                      a plan, a prep or a nudge he asked for
    held(cards, now, rules)       the cards that wait for the digest (the ones ``urgent`` lets by are not here)
    next_time(now, times)         the first digest time after ``now`` (today or tomorrow)
    due_slot(now, times, said)    the digest time that has come and was not said yet (a time missed while Jarvis was
                                    closed is said at the next open - the latest one only), else None
    title_for(slot, hour24)       "Needs you - 1 PM" (the frame's title, in the 24-hour clock "13:00")
    yes_ok(card)                  True for a card "Yes to these N" may carry out: only the owner's own things that can
                                    be undone (a Calendar event, a to-do's block); never a Reply, Email, RSVP, Move,
                                    Cancel, Unsubscribe, Share, Slack, Open or a plain to-do
    Ledger(path)                  digest.json: which digest time was said last, when, and the ids already told (so a
                                    card is said once); atomic, ascii, LF; memory only when ``path`` is None

Nothing here says, shows or approves anything. Logs: counts only, never a title, an address or a word of a card.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import actions

logger = logging.getLogger(__name__)

FILE = "digest.json"
DEFAULT_TIMES = ("09:00", "13:00", "17:30")
URGENT_WITHIN = timedelta(hours=2)        # an event or a block starting inside this is never held
TITLE_FOR = timedelta(hours=1)            # the frame carries the digest's title this long after it was said
LOOK_BACK = timedelta(hours=24)           # a missed digest time is said at the next open if it is not older than this
MAX_TOLD = 400
TITLE_WORD = "Needs you"
TITLE_DOT = " · "

# What a run or a card says when an account must sign in again (standing runs' ``problem``, a card's ``problem``).
SIGN_IN_PROBLEMS = frozenset({"binding", "identity", "signed_out", "signedout", "sign_in", "signin", "expired",
                              "scope", "denied", "blocked", "unreadable", "refused", "stopped"})
# The modes of cards that exist because the owner asked (ask/modes.py; "plan" is "plan my day" by click or words).
OWNER_MODES = frozenset({"capture", "meeting", "plan", "prep", "nudge", "revise", "desktop", "doc"})
OWNER_SOURCES = frozenset({actions.SOURCE_ASK, actions.SOURCE_CAPTURE})


# --------------------------------------------------------------------------
# The switch and the times
# --------------------------------------------------------------------------

def active(cfg: Any) -> bool:
    """``[autonomy] enabled`` and ``digest`` are both on (a config without the table: on, as autonomy.allowed)."""
    table = getattr(cfg, "autonomy", None)
    if table is None:
        return True
    return bool(getattr(table, "enabled", True)) and bool(getattr(table, "digest", True))


def _clock(text: Any) -> tuple[int, int] | None:
    try:
        hour, minute = str(text).strip().split(":")[:2]
        hour, minute = int(hour), int(minute)
    except (ValueError, TypeError):
        return None
    return (hour, minute) if 0 <= hour < 24 and 0 <= minute < 60 else None


def times(cfg: Any) -> tuple[tuple[int, int], ...]:
    """``[autonomy] digest_times`` as sorted (hour, minute) pairs; a config without them is the shipped times."""
    raw = getattr(getattr(cfg, "autonomy", None), "digest_times", DEFAULT_TIMES)
    found = sorted({pair for pair in (_clock(item) for item in (raw or ())) if pair is not None})
    return tuple(found) if found else tuple(sorted(pair for pair in (_clock(t) for t in DEFAULT_TIMES) if pair))


def _pairs(values: Iterable[Any]) -> list[tuple[int, int]]:
    found: set[tuple[int, int]] = set()
    for item in values or ():
        if isinstance(item, tuple) and len(item) == 2 and all(isinstance(part, int) for part in item):
            found.add((item[0], item[1]))
        else:
            pair = _clock(item)
            if pair is not None:
                found.add(pair)
    return sorted(found)


def _at(day: datetime, pair: tuple[int, int]) -> datetime:
    return day.replace(hour=pair[0], minute=pair[1], second=0, microsecond=0)


def _naive(moment: datetime) -> datetime:
    return moment.replace(tzinfo=None) if moment.tzinfo is not None else moment


def next_time(now: datetime, times_: Iterable[Any]) -> datetime | None:
    """The first digest time strictly after ``now`` (today's, else tomorrow's first); None when there are no times."""
    pairs = _pairs(times_)
    if not pairs:
        return None
    for pair in pairs:
        slot = _at(now, pair)
        if slot > now:
            return slot
    return _at(now + timedelta(days=1), pairs[0])


def last_time(now: datetime, times_: Iterable[Any]) -> datetime | None:
    """The latest digest time at or before ``now`` (today's, else yesterday's last); None when there are no times."""
    pairs = _pairs(times_)
    if not pairs:
        return None
    for pair in reversed(pairs):
        slot = _at(now, pair)
        if slot <= now:
            return slot
    return _at(now - timedelta(days=1), pairs[-1])


def due_slot(now: datetime, times_: Iterable[Any], said: datetime | None) -> datetime | None:
    """The digest time that has come and was not said yet: the latest one at or before ``now`` (not older than a day)
    that is after ``said`` (the last one said). Earlier ones missed while Jarvis was closed fold into it - one line at the
    next open. None when nothing is due."""
    slot = last_time(now, times_)
    if slot is None or _naive(now) - _naive(slot) > LOOK_BACK:
        return None
    if said is not None and _naive(slot) <= _naive(said):
        return None
    return slot


def title_for(slot: datetime, hour24: bool = False) -> str:
    """The frame's title during a digest: "Needs you - 1 PM" ("Needs you - 17:30" with the 24-hour clock)."""
    if hour24:
        when = f"{slot.hour:02d}:{slot.minute:02d}"
    else:
        hour = slot.hour % 12 or 12
        meridiem = "AM" if slot.hour < 12 else "PM"
        when = f"{hour} {meridiem}" if slot.minute == 0 else f"{hour}:{slot.minute:02d} {meridiem}"
    return f"{TITLE_WORD}{TITLE_DOT}{when}"


# --------------------------------------------------------------------------
# Which card is urgent
# --------------------------------------------------------------------------

def caused_by_owner(card: Any) -> bool:
    """The owner made this card himself: Ask's, a capture's, a meeting he is in, a plan / prep / nudge he asked for."""
    return getattr(card, "source", "") in OWNER_SOURCES or getattr(card, "mode", "") in OWNER_MODES


def sign_in_problem(card: Any) -> bool:
    """The card (or run) carries a sign-in / account problem (``problem``: the words the app already uses)."""
    return str(getattr(card, "problem", "") or "").strip().casefold() in SIGN_IN_PROBLEMS


def _due_day(card: Any) -> date | None:
    try:
        value = card.due()
    except Exception:  # noqa: BLE001 - an odd line: no due day
        return None
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


def _soon(card: Any, now: datetime) -> bool:
    """The event (or block) starts within two hours, or is on now."""
    start = getattr(card, "start", None)
    if not isinstance(start, datetime):
        return False
    wall, begin = _naive(now), _naive(start)
    end = getattr(card, "end", None)
    over = _naive(end) if isinstance(end, datetime) else begin + timedelta(hours=1)
    return begin <= wall + URGENT_WITHIN and over > wall


def _from_urgent_sender(card: Any, rules: Any) -> bool:
    finder = getattr(rules, "urgent_sender", None)
    if finder is None:
        return False
    senders: list[str] = []
    getter = getattr(card, "mail_recipients", None)
    if callable(getter):
        try:
            senders += list(getter())
        except Exception:  # noqa: BLE001 - an odd card: no addresses
            pass
    field = getattr(card, "field", None)
    if callable(field):
        for key in ("from", "sender"):
            value = field(key)
            if value:
                senders.append(value)
    try:
        return any(finder(address) is not None for address in senders if address)
    except Exception:  # noqa: BLE001 - a rule store that fails: nothing is urgent by it
        return False


def urgent(card: Any, now: datetime, rules: Any = None) -> bool:
    """See the module docstring. ``rules`` is the owner_rules Store (or None: no rules)."""
    if caused_by_owner(card) or sign_in_problem(card):
        return True
    kind = getattr(card, "kind", "")
    if kind == actions.CALENDAR:
        return _soon(card, now)
    if kind in actions.EVENT_KINDS:      # an RSVP, Move or Cancel names its event's time in at= (a Move: the new time too)
        try:
            stated = actions.stated_when(card)
        except Exception:  # noqa: BLE001 - an odd line: no stated time
            stated = None
        return _soon(stated, now) or _soon(card, now)
    if kind == actions.TODO:
        today = _due_day(card)
        if today is not None and today == _naive(now).date():
            return True
        return _soon(card, now)
    if kind in (actions.REPLY, actions.EMAIL, actions.UNSUBSCRIBE):
        return _from_urgent_sender(card, rules)
    return False


def held(cards: Iterable[Any], now: datetime, rules: Any = None) -> list[Any]:
    """The cards that wait for the digest: every one ``urgent`` does not let through, in the order given."""
    return [card for card in cards or () if not urgent(card, now, rules)]


def yes_ok(card: Any) -> bool:
    """A card "Yes to these N" may carry out: it touches only the owner's own things and can be undone - a Calendar event
    (it never carries a guest: the insert sends none) or a to-do's block, with no error, no amber note, nothing to send or
    hold. Never a Reply, Email, RSVP, Move, Cancel, Unsubscribe, Share, Slack, Open, a web card or a plain to-do."""
    if getattr(card, "web", False) or getattr(card, "error", "") or getattr(card, "warnings", ()):
        return False
    try:
        if not card.decidable or not card.actionable or card.held or card.sends_mail:
            return False
        kind = card.kind
        if kind == actions.CALENDAR:
            return True
        return kind == actions.TODO and card.block_event() is not None
    except Exception:  # noqa: BLE001 - an odd card: left out
        return False


# --------------------------------------------------------------------------
# What was said (digest.json)
# --------------------------------------------------------------------------

def _iso(moment: datetime | None) -> str:
    return moment.isoformat(timespec="seconds") if isinstance(moment, datetime) else ""


def _moment(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


class Ledger:
    """digest.json: ``{"version": 1, "slot": iso, "at": iso, "told": [id, ...]}`` - the digest time said last, when it was
    said, and the card ids told so far (at most MAX_TOLD, the oldest go). Memory only when ``path`` is None; a missing or
    unreadable file is empty (the next due time is then said once)."""

    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path is not None else None
        self._slot: datetime | None = None
        self._at: datetime | None = None
        self._told: list[str] = []
        self._load()

    def __repr__(self) -> str:
        return f"Ledger({len(self._told)} told)"

    @property
    def slot(self) -> datetime | None:
        """The digest time said last."""
        return self._slot

    @property
    def said_at(self) -> datetime | None:
        """When it was said."""
        return self._at

    def told(self, card_id: str) -> bool:
        return card_id in self._told

    def mark_told(self, ids: Iterable[str]) -> None:
        """Cards that were said (at arrival, as urgent ones, or in a digest): not counted again."""
        changed = False
        for card_id in ids:
            if card_id not in self._told:
                self._told.append(card_id)
                changed = True
        if changed:
            del self._told[:-MAX_TOLD]
            self._save()

    def mark_said(self, slot: datetime, now: datetime, ids: Iterable[str] = (), *, said: bool = True) -> None:
        """The digest of ``slot`` was said at ``now`` about ``ids``; ``said`` False: it had nothing to tell, the time only
        passed (no title for the frame)."""
        self._slot, self._at = slot, (now if said else None)
        for card_id in ids:
            if card_id not in self._told:
                self._told.append(card_id)
        del self._told[:-MAX_TOLD]
        self._save()

    def title_slot(self, now: datetime) -> datetime | None:
        """The digest time whose title the frame carries now: the one said within the last hour, else None."""
        if self._slot is None or self._at is None:
            return None
        try:
            return self._slot if timedelta(0) <= _naive(now) - _naive(self._at) < TITLE_FOR else None
        except TypeError:
            return None

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return
        except (OSError, UnicodeError, ValueError, RecursionError, MemoryError) as exc:
            logger.warning("Could not read %s (%s); starting empty", FILE, type(exc).__name__)
            return
        if not isinstance(data, dict):
            return
        self._slot, self._at = _moment(data.get("slot")), _moment(data.get("at"))
        told = data.get("told")
        if isinstance(told, list):
            self._told = [item for item in told if isinstance(item, str)][-MAX_TOLD:]

    def _save(self) -> None:
        path = self.path
        if path is None:
            return
        data = json.dumps({"version": 1, "slot": _iso(self._slot), "at": _iso(self._at), "told": self._told},
                          ensure_ascii=True, indent=1, sort_keys=True) + "\n"
        part: str | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, part = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
            with os.fdopen(fd, "w", encoding="ascii", newline="\n") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(part, path)
            part = None
        except OSError as exc:
            logger.warning("Could not save %s (%s); kept for this run only", FILE, type(exc).__name__)
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass


__all__ = ["DEFAULT_TIMES", "FILE", "Ledger", "active", "caused_by_owner", "due_slot", "held", "last_time", "next_time",
           "sign_in_problem", "times", "title_for", "urgent", "yes_ok"]
