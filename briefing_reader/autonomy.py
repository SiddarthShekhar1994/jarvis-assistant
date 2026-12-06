"""What Jarvis may do at once, without a card (the "less friction" work; no Qt, standard library only).

The owner's rule (2026-12-03): anything that touches only their own things and can be undone, Jarvis does at once and
says so, with an Undo. Anything that reaches other people, or cannot be undone, stays a card with a click.

``[autonomy]`` in config.toml (config.AutonomyConfig) switches each kind on or off, all ON by default:

    enabled   the master switch; false = every kind below behaves as it did before (a card waits for a click)
    todos     a to-do goes into the Notion to-do database at once (todo_auto.py)
    calendar  a Calendar-event card, a to-do's block, a day plan's block and a Move of an event with no other guests are
              carried out at once, for cards of Ask and the briefing only (calendar_auto.py)
    rsvp      an RSVP answer (Accept / Decline / Maybe) is sent at once, for cards of Ask and the briefing only
    settings  a PC setting asked for in words (dark mode, animations, file extensions, hidden items, keep awake, monitor
              brightness) is carried out at once, and Windows switching animations off again is put back by itself
              (settings_ui.py); Startup apps and Clear Temp keep their card and click
    meetings  a call's to-dos and own-calendar holds (never an invite to guests) are kept as they are found, with a
              10-minute Undo; the start card remembers its three ticks and starts with one "Everyone knows - start"
              button (the click is the consent, good for 5 minutes as ever; voice never presses it); Add block after a
              call is one step (meeting_cards.py, meetings_view.py, ui.py)
    capture   a file or text dropped on capture is read at once, and the Calendar events without guests and the to-do
              blocks it finds are added at once (capture_ui.py, calendar_auto.py); a link is still fetched on Read it
    docs      a change Jarvis proposes in a document or sheet is kept at once, after a version of it is saved, and its
              notice offers Restore (docs_ui.py); a change marked "Changed since Jarvis read it" keeps its own Keep

    trust     earned trust (trust.py, not a kind of card): after five approvals in a row of a card that still waits for a
              click, Jarvis asks once whether to do those on its own, and stops suggesting a kind that is always declined;
              ``trust.active(cfg)`` asks it. Reply, Email, Cancel, Unsubscribe, Share, Slack, held cards, a Move and
              anything with guests never take part.

    The chief-of-staff build (part E) adds more lines to the same table, none of them a "kind" (so none is in ``KINDS``;
    each is shown in Settings > On and off like the lines above and read by its own part):
    rules     a sentence like "never book my mornings" becomes a saved rule at once (owner_rules.py; ``owner_rules.active``)
    digest, digest_times        the one "needs you" digest, and the 1..6 times of day it is said
    prep, prep_ahead_minutes, prep_ahead_per_day     a meeting's prep made ahead (60..240 minutes before; 0..10 a day)
    inbox, inbox_file, inbox_drafts, inbox_time, inbox_max_file     the morning inbox run: the run, its filing, its reply
              drafts, its time of day and the most it files in one run (0..200)
    defaults, defaults_at       a card nobody answered is settled with its default, at that time of day

``allowed(cfg, "todos")`` is the one question every later part asks. A config without the section (a test's stub) is
the defaults. Nothing here reads a file or logs.
"""

from __future__ import annotations

from typing import Any

TODOS = "todos"
CALENDAR = "calendar"
RSVP = "rsvp"
SETTINGS = "settings"
MEETINGS = "meetings"
CAPTURE = "capture"
DOCS = "docs"
KINDS = (TODOS, CALENDAR, RSVP, SETTINGS, MEETINGS, CAPTURE, DOCS)


def allowed(cfg: Any, kind: str) -> bool:
    """True when Jarvis may do ``kind`` (one of KINDS) at once: the master switch and that kind's own switch are both on.
    An unknown kind is never allowed. ``cfg`` is the app's Config (or anything with an ``autonomy`` table); one without
    it gets the defaults (on)."""
    if kind not in KINDS:
        return False
    table = getattr(cfg, "autonomy", None)
    if table is None:
        return True
    return bool(getattr(table, "enabled", True)) and bool(getattr(table, kind, True))
