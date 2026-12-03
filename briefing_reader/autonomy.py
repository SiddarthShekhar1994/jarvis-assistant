"""What Jarvis may do at once, without a card (the "less friction" work; no Qt, standard library only).

The owner's rule (2026-12-03): anything that touches only their own things and can be undone, Jarvis does at once and
says so, with an Undo. Anything that reaches other people, or cannot be undone, stays a card with a click.

``[autonomy]`` in config.toml (config.AutonomyConfig) switches each kind on or off, both ON by default:

    enabled   the master switch; false = every kind below behaves as it did before (a card waits for a click)
    todos     a to-do goes into the Notion to-do database at once (todo_auto.py)
    calendar  a Calendar-event card, a to-do's block, a day plan's block and a Move of an event with no other guests are
              carried out at once, for cards of Ask and the briefing only (calendar_auto.py)
    rsvp      an RSVP answer (Accept / Decline / Maybe) is sent at once, for cards of Ask and the briefing only
    settings  a PC setting asked for in words (dark mode, animations, file extensions, hidden items, keep awake, monitor
              brightness) is carried out at once, and Windows switching animations off again is put back by itself
              (settings_ui.py); Startup apps and Clear Temp keep their card and click

``allowed(cfg, "todos")`` is the one question every later part asks. A config without the section (a test's stub) is
the defaults. Nothing here reads a file or logs.
"""

from __future__ import annotations

from typing import Any

TODOS = "todos"
CALENDAR = "calendar"
RSVP = "rsvp"
SETTINGS = "settings"
KINDS = (TODOS, CALENDAR, RSVP, SETTINGS)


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
