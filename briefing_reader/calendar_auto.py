"""Ask's and the briefing's own-calendar cards, and RSVP answers, are carried out at once (the "less friction" work, part 2;
no Qt, standard library + Jarvis's own modules).

The owner's rule (autonomy.py): anything that touches only their own things and can be undone, Jarvis does at once and
says so, with Undo. The owner approved 34 of 34 to-do, Open and RSVP cards of a real week, so these cards no longer wait
for a click, under ``[autonomy] calendar`` and ``[autonomy] rsvp``:

    calendar  a Calendar-event card (it never carries guests: the insert sends none), a to-do's block ("Add block"), a day
              plan's block, and a Move of an event Google says has no guest but the owner
    rsvp      an RSVP answer (Accept / Decline / Maybe)

Only cards of the briefing (SOURCE_BRIEFING) and of Ask (SOURCE_ASK, no planner mode but a day plan) go this way: never a
standing agent's or rule's card (the owner declined agent calendar blocks 15 of 15) or a web research card. Two more
shapes go, each under a switch of its own and only when ``kind_of`` is given the config (less friction part 4): a
capture's own-calendar card (a Calendar event, which never carries guests, or a to-do's block; never an RSVP, a Move or
anything that sends) under ``[autonomy] capture``, and the Calendar card a meeting's "Add block" proposes
(MODE_MEETING) under ``[autonomy] meetings``. A Cancel, Reply, Email, Unsubscribe, Share, Slack card and anything held
or that sends mail is not here: it keeps its one click.

The app (ui.py's ``_ca_*`` methods) approves such a card itself through the very path of a click (``approve_action`` ->
``_carry_out`` / ``_approve_event``), so its result card shows the same 10-minute Undo. It never signs in, never opens a
dialog (the account question, Edit, an RSVP's long note) and never answers a mismatch: a card whose way is not clear
waits for a click exactly as before. Each card is carried out at most once, ever (autonomy_log.py), and one that was
undone ends there: the owner did not want it (a decline, stamped UNDONE; it is not proposed again).

This module only says which cards may go, and in which words. Nothing here reads a file, logs or changes anything.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from . import actions, autonomy
from .batch import _passed as _event_started  # noqa: PLC2701 - the one rule for "this event already started"

BY_ASK_OR_BRIEFING = (actions.SOURCE_ASK, actions.SOURCE_BRIEFING)
PLANNER_MODES = ("", actions.MODE_PLAN)       # a plan's block is the only planner mode that goes by itself

# The ACTIVITY line: the verb for each kind of card, and its sub line.
WORDS = {
    actions.CALENDAR: "Added on my own",
    actions.TODO: "Added on my own",
    actions.MOVE: "Moved on my own",
    actions.RSVP: "Answered on my own",
}
UNDO_SUB = "Undo on its card"


def kind_of(action: Any, cfg: Any = None) -> str | None:
    """The ``[autonomy]`` kind (autonomy.CALENDAR or autonomy.RSVP) this card could be carried out under, or None when
    its shape never goes by itself (its source, mode, kind, a warning or an error on the line). With ``cfg`` (the app's
    Config) a capture's own-calendar card is autonomy.CAPTURE and a meeting's Add block card autonomy.MEETINGS, when that
    switch is on; without it those shapes are None, as they were."""
    source, mode = getattr(action, "source", ""), getattr(action, "mode", "")
    if getattr(action, "web", False) or getattr(action, "error", "") or getattr(action, "warnings", ()):
        return None
    if not action.decidable or not action.actionable or action.held or action.sends_mail:
        return None
    if cfg is not None and source == actions.SOURCE_CAPTURE and mode == actions.MODE_CAPTURE:
        return _owner_only(action, autonomy.CAPTURE, cfg)
    if cfg is not None and mode == actions.MODE_MEETING and action.kind == actions.CALENDAR:
        return _owner_only(action, autonomy.MEETINGS, cfg)
    if source not in BY_ASK_OR_BRIEFING or mode not in PLANNER_MODES:
        return None
    kind = action.kind
    if kind == actions.RSVP and not action.mode:
        return autonomy.RSVP
    if kind == actions.CALENDAR:
        return autonomy.CALENDAR
    if kind == actions.TODO and action.block_event() is not None and not action.mode:
        return autonomy.CALENDAR
    if kind == actions.MOVE and not action.mode:
        return autonomy.CALENDAR
    return None


def _owner_only(action: Any, kind: str, cfg: Any) -> str | None:
    """``kind`` for a card that touches only the owner's own calendar (a Calendar event, which never carries guests, or a
    to-do's block) when its switch is on; None for anything else (an RSVP, a Move, a Cancel, a message)."""
    if not autonomy.allowed(cfg, kind):
        return None
    if action.kind == actions.CALENDAR or (action.kind == actions.TODO and action.block_event() is not None):
        return kind
    return None


def alone(check: Any) -> bool:
    """Google's view of the event says it has no guest but the owner (``EventCheck.others`` is 0). Unknown is not alone."""
    return getattr(check, "others", None) == 0


def started(action: Any, now: datetime) -> bool:
    """The card's event (or block, or new time) starts before ``now`` (a naive wall time in the calendar's zone): adding
    it would be adding to the past, so it waits for a click. An RSVP is not about a time of its own."""
    if action.kind == actions.RSVP:
        return False
    return _event_started(action, now)


def words(action: Any) -> str:
    return WORDS.get(getattr(action, "kind", ""), "Done on my own")


def blocked_by(action: Any, rules: Any) -> Any:
    """The owner's calendar rule (owner_rules.py: "never book my mornings") a card Jarvis would carry out on its own runs
    into, else None. Only a card that puts something on the owner's own calendar has a time to check: a Calendar event, a
    to-do's block and a Move to a new time (an RSVP answers a meeting that is already there). ``rules`` is the owner_rules
    Store, or None (no rules: nothing is blocked). An all-day card is stopped only by a rule for whole days."""
    if rules is None:
        return None
    event = action.block_event() if getattr(action, "kind", "") == actions.TODO else action
    if event is None or getattr(event, "kind", "") not in (actions.CALENDAR, actions.TODO, actions.MOVE):
        return None
    if getattr(event, "start", None) is not None:
        return rules.blocks_calendar(event.start, event.end)
    first = getattr(event, "all_day_start", None)
    if first is not None:
        return rules.blocks_day(first, getattr(event, "all_day_end", None))
    return None


RULE_LINE_PREFIX = "Your rule: "


def rule_line(rule: Any) -> str:
    """The line a card that waits for a click carries when a rule stopped Jarvis doing it on its own."""
    return f"{RULE_LINE_PREFIX}{rule.short}"
