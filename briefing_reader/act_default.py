"""Act if no answer: "I'll do this at 5 PM unless you say no" (chief of staff part E5; no Qt, standard library + Jarvis's
own modules).

A card that touches only the owner's own things, can be undone and still waits for a click may carry a default: at a set
time Jarvis carries it out itself, through the very path the "on my own" kinds use (ui.py: approve_action(auto=True)), so
it lands in autonomy_log and "Done on my own today" with its usual Undo. The owner's buttons on such a card read
"Do it now" and "No" (a decline ends it like any decline). Voice never says yes for it (it is already a default).

WHICH CARDS (by shape, like trust.group): an own-calendar Calendar event or a to-do's block (never guests: an own-calendar
insert sends none) of a standing agent or rule, or of a capture whose ``[autonomy] capture`` switch is on. A card of
Ask or the briefing whose own switch is off does not get one (off means off), and NEVER: a Reply, Email, RSVP, Cancel,
Unsubscribe, a guest invitation, Share, Slack, a Move (the event may have guests), a card with an error, a warning or a web
link, a held card, a to-do without a block, a PC setting, the coder, the web firewall, the recording consent.

THE DEADLINE (all times are wall times in the calendar's zone, as the cards' own times are):

    * ``[autonomy] defaults_at`` on the day the card was first shown (default 17:00), or 3 hours after it was first SHOWN
      (autonomy_log ``seen``), whichever is later; a deadline Jarvis missed by more than 12 hours (it was closed) is dropped:
      the card just waits, as before;
    * never inside the quiet hours ([productivity] quiet_from / quiet_until): then ``quiet_until``;
    * never past the card itself: a block that starts at or before the deadline gets no default (an all-day card whose
      day is before the deadline's day, neither);
    * a card not shown yet has no time to count from, so its deadline is 3 hours from now and moves with now: it never falls
      due unseen. A card the "needs you" digest told counts as shown (the app passes the digest's time then).

DUE: the deadline has passed AND the card was shown at least 1 hour before it (``SEEN_BEFORE``). The deadline above is
always 3 hours after the card was shown at the earliest, so the 1-hour rule can only fail for a card with no shown time:
it then waits, its deadline moving to a later time ("shown + 1 hour + ...").

NOT DONE (the card keeps waiting, with a line why): the owner's calendar rule blocks it, its slot is taken now, its time
has started, it is no longer waiting. ``why`` words are here; ui.py shows them.

``[autonomy] defaults`` (and the master switch) off: no card has a default and nothing changes anywhere. Nothing here
reads a file, logs or changes anything.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from . import actions, autonomy, calendar_auto, trust

DEFAULT_AT = "17:00"
AFTER_SHOWN = timedelta(hours=3)         # a deadline is at least this long after the card was first shown
SEEN_BEFORE = timedelta(hours=1)         # a card must have been shown this long before its deadline to be done by itself
LATE = timedelta(hours=12)               # a deadline missed by more than this (Jarvis was closed) is dropped: the card waits

LINE = "I'll do this at {when} unless you say no"
SHORT_LINE = "At {when} unless you say no"          # the canvas rows' meta is cut at 40 characters
APPROVE_TEXT = "Do it now"
DENY_TEXT = "No"

WHY_TAKEN = "Not done on my own: that time is taken now"
WHY_STARTED = "Not done on my own: that time has started"
WHY_GONE = "Not done on my own: it changed"


class Due(NamedTuple):
    action: Any
    deadline: datetime


def active(cfg: Any) -> bool:
    """``[autonomy] enabled`` and ``defaults`` are both on (a config without the table: on, as autonomy.allowed)."""
    table = getattr(cfg, "autonomy", None)
    if table is None:
        return True
    return bool(getattr(table, "enabled", True)) and bool(getattr(table, "defaults", True))


def covered(action: Any, cfg: Any = None) -> bool:
    """True for a card of a shape that may carry a default (see the module doc)."""
    source = getattr(action, "source", "")
    if source == actions.SOURCE_CAPTURE:
        if cfg is not None and not autonomy.allowed(cfg, autonomy.CAPTURE):
            return False
    elif source != actions.SOURCE_STANDING:
        return False
    if getattr(action, "kind", "") not in (actions.CALENDAR, actions.TODO):
        return False
    grp = trust.group(action)
    return grp is not None and grp.kind == "calendar"


def _naive(moment: datetime) -> datetime:
    return moment.replace(tzinfo=None) if moment.tzinfo is not None else moment


def _clock(text: Any, fallback: str) -> tuple[int, int]:
    for value in (text, fallback):
        try:
            hour, minute = str(value).strip().split(":")[:2]
            hour, minute = int(hour), int(minute)
        except (ValueError, TypeError):
            continue
        if 0 <= hour < 24 and 0 <= minute < 60:
            return hour, minute
    return 17, 0


def _after_quiet(moment: datetime, cfg: Any) -> datetime:
    """``moment``, or the next ``quiet_until`` when it falls inside the quiet hours."""
    from .ask.offers import in_quiet_hours

    settings = getattr(cfg, "productivity", None)
    start, end = getattr(settings, "quiet_from", "22:00"), getattr(settings, "quiet_until", "08:00")
    if not in_quiet_hours(moment, start, end):
        return moment
    hour, minute = _clock(end, "08:00")
    wake = moment.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return wake if wake > moment else wake + timedelta(days=1)


def deadline_at(cfg: Any, now: datetime, seen_at: datetime | None) -> datetime:
    """The time a default would be carried out for a card first shown at ``seen_at`` (None: not shown yet), seen from
    ``now``: ``defaults_at`` on the day it was shown or 3 hours after it was shown, whichever is later, then out of the quiet hours."""
    now = _naive(now)
    shown = _naive(seen_at) if seen_at is not None else now
    hour, minute = _clock(getattr(getattr(cfg, "autonomy", None), "defaults_at", DEFAULT_AT), DEFAULT_AT)
    day = shown.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return _after_quiet(max(day, shown + AFTER_SHOWN), cfg)


def _before_card(action: Any, deadline: datetime) -> bool:
    """The card's own time starts at or before ``deadline``: it would be added to the past."""
    event = action.block_event() if getattr(action, "kind", "") == actions.TODO else action
    if event is None:
        return True
    start = getattr(event, "start", None)
    if start is not None:
        return _naive(start) <= deadline
    first = getattr(event, "all_day_start", None)
    return first is not None and first < deadline.date()


def default_for(action: Any, cfg: Any, now: datetime, seen_at: datetime | None, rules: Any = None) -> datetime | None:
    """The time Jarvis carries ``action`` out by itself unless the owner says no, or None when the card has no default:
    the switch is off, its shape is not covered, an owner rule blocks it (``rules``: the owner_rules Store, or None), or
    it starts before its deadline. ``seen_at``: when the card was first shown (None: not yet)."""
    if not active(cfg) or not covered(action, cfg):
        return None
    if rules is not None and calendar_auto.blocked_by(action, rules) is not None:
        return None
    deadline = deadline_at(cfg, now, seen_at)
    if _before_card(action, deadline) or _naive(now) - deadline > LATE:
        return None
    return deadline


def due(cards: Iterable[Any], now: datetime, cfg: Any, seen: Callable[[str], datetime | None]) -> list[Due]:
    """The cards whose deadline has passed and that were shown at least ``SEEN_BEFORE`` before it, in the order given.
    ``seen(card_id)``: when the card was first shown (or the digest told it), None when it never was. Owner rules are
    not asked here: the app checks them (and the slot) just before it acts, to say why a card was left."""
    now = _naive(now)
    found: list[Due] = []
    for action in cards:
        shown = seen(getattr(action, "id", ""))
        if shown is None:
            continue
        deadline = default_for(action, cfg, now, shown)
        if deadline is None or deadline > now or deadline - _naive(shown) < SEEN_BEFORE:
            continue
        found.append(Due(action, deadline))
    return found


def _when(deadline: datetime, now: datetime, hour24: bool) -> str:
    if hour24:
        text = f"{deadline:%H:%M}"
    else:
        hour = deadline.hour % 12 or 12
        text = f"{hour}{'' if deadline.minute == 0 else f':{deadline.minute:02d}'} {'PM' if deadline.hour >= 12 else 'AM'}"
    gap = (deadline.date() - _naive(now).date()).days
    if gap == 1:
        return f"{text} tomorrow"
    return f"{text} {deadline:%A}" if gap > 1 else text


def line(deadline: datetime, now: datetime, hour24: bool = False, *, short: bool = False) -> str:
    """"I'll do this at 5 PM unless you say no" (``short``: "At 5 PM unless you say no" for the canvas rows)."""
    return (SHORT_LINE if short else LINE).format(when=_when(_naive(deadline), now, hour24))


def slot_taken(action: Any, events: Iterable[Any], span: tuple[datetime, datetime] | None) -> bool:
    """A timed event the owner has (not declined, not marked free, not the same card already there) overlaps ``action``'s
    block. ``span``: the stretch of time ``events`` was read for; a block outside it is not known to be taken (False)."""
    event = action.block_event() if getattr(action, "kind", "") == actions.TODO else action
    start, end = getattr(event, "start", None), getattr(event, "end", None)
    if event is None or start is None or end is None or span is None:
        return False
    first, last = _naive(start), _naive(end)
    if first < _naive(span[0]) or last > _naive(span[1]):
        return False
    title = " ".join(str(getattr(action, "title", "")).split()).casefold()
    for other in events or ():
        if getattr(other, "start", None) is None or getattr(other, "end", None) is None:
            continue
        if getattr(other, "declined", False) or getattr(other, "free", False):
            continue
        begin, finish = _naive(other.start), _naive(other.end)
        if begin == first and " ".join(str(getattr(other, "title", "")).split()).casefold() == title:
            continue                                  # the card's own event, already there: adding it is the card's own check
        if begin < last and finish > first:
            return True
    return False
