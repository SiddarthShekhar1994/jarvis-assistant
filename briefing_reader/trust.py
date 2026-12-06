"""Earned trust: after five approvals in a row Jarvis asks once whether to do such cards on its own (the "less friction"
work, part 5; no Qt, standard library + Jarvis's own modules).

The owner's rule (autonomy.py): own stuff + undoable = done at once, with Undo. Some cards still wait for a click after
parts 1-4 (a standing agent's calendar block, a capture's, any card of a switch the owner turned off), and the owner
approves nearly all of them. So Jarvis counts, per "kind group", the owner's own decisions:

    approve   a click on the card that went through            (five in a row, no Undo between: Jarvis asks, once)
    Undo      an approved card taken back                        (the streak starts again; an allowance is dropped)
    decline   Deny / Skip / Not this                             (the streak starts again; an allowance is dropped)

The question, "Do these on your own from now?", has two answers: "Yes, on my own" (an ALLOWANCE: the next cards of that
group are carried out at once through the same path as parts 1-2, in autonomy_log, with Undo) and "Keep asking" (never
asked again). An Undo or a decline of a card under an allowance drops it: back to asking, the streak restarts, and
five more approvals may ask again. A group declined five times in a row, with no approval between, is STOPPED: its
cards are left out of the shown list (not marked, not declined), one ACTIVITY line says so, and "Suggest again" on the
Approvals list (or an approval of one that shows anyway) brings it back. A card left alone is not a decision.

A KIND GROUP is a card's source and kind, and for a standing agent or rule that agent or rule too (the real data: a study
agent's calendar blocks, declined 15 of 15, are one group of their own). Covered, because they are owner-only and
undoable: a Calendar event, a to-do's block (both are "calendar blocks": an own-calendar insert never carries guests)
and an RSVP answer, from the briefing, Ask, capture, a standing agent or rule - in practice the cards still waiting
for a click: a standing agent's or rule's, a capture's RSVP, and any whose ``[autonomy]`` switch is off. A card an
``[autonomy]`` switch already carries out is not a group (no question about what already happens).

NEVER covered, by shape (``group`` is None, so nothing is counted, asked, hidden or done): Reply, Email, anything that
sends mail or is held, Cancel event, Unsubscribe, Share, Slack, a Move (an event that may have guests), an Open or a
to-do without a block, a card with an error, a warning or a web link, a form, a password, money, the recording consent.
Startup apps and Clear Temp are not approval cards at all (settings_ui.py keeps their own card). Voice never answers
the question: only a click on its button does (the app never speaks it).

``trust.json`` in the app's data folder: {"version": 1, "keys": {key: {"what", "who", "streak", "declines", "state",
"at"}}}, written whole and atomically (LF, ascii). ``who`` holds an agent's name; the file is the owner's own. Logs hold
key hashes, kinds and counts only, never a name, a title or an address. ``[autonomy] trust`` (and the master switch)
off: no question, no hiding, nothing by itself (``active``).

The owner's own rules (owner_rules.py, ``[autonomy] rules``) sit above all of this and only narrow it: a calendar rule
("never book my mornings") stops an allowance carrying out a card it blocks (``rule_blocks``), and a "don't suggest ..."
rule leaves a matching card out of the shown list like a STOPPED group does (``rule_stops``).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from . import actions, atomic

logger = logging.getLogger(__name__)

FILE = "trust.json"
VERSION = 1
ASK_AFTER = 5            # approvals in a row, no Undo, before the one question
STOP_AFTER = 5           # declines in a row, no approval, before the cards stop being shown
MAX_KEYS = 200

# A group's state.
COUNTING = ""            # counting the owner's decisions
PENDING = "pending"      # the question waits for its answer
ALLOWED = "allowed"      # "Yes, on my own"
KEEP = "keep"            # "Keep asking": never asked again
STOPPED = "stopped"      # declined so often that the cards are no longer shown

# What a decision did (``Trust.approved`` / ``undone`` / ``declined``).
NOTHING, ASK, STOP, DROPPED = "", "ask", "stop", "dropped"

QUESTION = "Do these on your own from now?"
YES_TEXT = "Yes, on my own"
KEEP_TEXT = "Keep asking"
STOP_TEXT = "Stop"
AGAIN_TEXT = "Suggest again"


class Group(NamedTuple):
    key: str                 # "source:what:hash of the agent" (no name in it)
    what: str                # "calendar blocks" / "invitation answers"
    who: str                 # "your study agent", "Ask", "the briefing", "your captures"
    kind: str                # the autonomy kind it is logged under ("calendar" / "rsvp")


def active(cfg: Any) -> bool:
    """``[autonomy] trust`` and the master switch are both on (a config without the table: on)."""
    table = getattr(cfg, "autonomy", None)
    if table is None:
        return True
    return bool(getattr(table, "enabled", True)) and bool(getattr(table, "trust", True))


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:10]


def _shape(action: Any) -> str | None:
    """"calendar" or "rsvp" for a card of a covered shape, else None (see the module docstring for what never is)."""
    if getattr(action, "web", False) or getattr(action, "error", "") or getattr(action, "warnings", ()):
        return None
    if not action.decidable or not action.actionable or action.held or action.sends_mail:
        return None
    if action.kind == actions.CALENDAR or (action.kind == actions.TODO and action.block_event() is not None):
        return "calendar"
    if action.kind == actions.RSVP:
        return "rsvp"
    return None


def group(action: Any, job: tuple[str, str] | None = None) -> Group | None:
    """The kind group of ``action`` (``job``: a standing card's (job id, name), when known), or None for a card that is
    never counted, asked about, hidden or done by itself."""
    shape = _shape(action)
    source = getattr(action, "source", "")
    if shape is None or source not in (actions.SOURCE_BRIEFING, actions.SOURCE_ASK, actions.SOURCE_CAPTURE,
                                       actions.SOURCE_STANDING):
        return None
    what = "calendar blocks" if shape == "calendar" else "invitation answers"
    scope = ""
    if source == actions.SOURCE_STANDING:
        rule = getattr(action, "mode", "") == actions.MODE_STANDING_RULE
        job_id, name = job if job is not None else ("", "")
        name = " ".join(str(name or "").split())[:60]
        noun = "rule" if rule else "agent"
        who = f"your {name} {noun}" if name else f"your standing {noun}"
        scope = _hash(f"{noun}:{job_id or name}")
    else:
        who = {actions.SOURCE_ASK: "Ask", actions.SOURCE_BRIEFING: "the briefing",
               actions.SOURCE_CAPTURE: "your captures"}[source]
    return Group(f"{source}:{shape}:{scope}", what, who, shape)


def rule_blocks(action: Any, rules: Any) -> Any:
    """The owner's calendar rule (owner_rules.py) a card runs into, else None. An allowance ("Yes, on my own") never
    carries out such a card: it waits for a click, with the rule's line (calendar_auto.blocked_by)."""
    from . import calendar_auto

    return calendar_auto.blocked_by(action, rules)


def rule_stops(action: Any, rules: Any) -> Any:
    """The owner's "don't suggest ..." rule a card of a covered shape (a calendar block or an invitation answer) matches
    by its title, else None. Such a card is left out of the shown list exactly like one of a STOPPED group: not marked,
    not declined."""
    if rules is None or _shape(action) is None:
        return None
    return rules.stops(getattr(action, "title", ""))


class _Rec:
    __slots__ =("what", "who", "streak", "declines", "state", "at")

    def __init__(self, what: str, who: str) -> None:
        self.what, self.who = what, who
        self.streak = 0
        self.declines = 0
        self.state = COUNTING
        self.at = ""


class Trust:
    """The file above, kept in memory. Used on the app's thread only."""

    def __init__(self, directory: Path) -> None:
        self.path = Path(directory) / FILE
        self.keys: dict[str, _Rec] = {}
        self._load()

    # ---- questions ---------------------------------------------------------------------------------

    def state(self, key: str) -> str:
        rec = self.keys.get(key)
        return rec.state if rec is not None else COUNTING

    def allowed(self, key: str) -> bool:
        return self.state(key) == ALLOWED

    def stopped(self, key: str) -> bool:
        return self.state(key) == STOPPED

    def any_allowed(self) -> bool:
        return any(rec.state == ALLOWED for rec in self.keys.values())

    def declines(self, key: str) -> int:
        rec = self.keys.get(key)
        return rec.declines if rec is not None else 0

    def listed(self, state: str) -> list[tuple[str, str, str]]:
        """(key, what, who) of every group in ``state``, in the order they were made."""
        return [(key, rec.what, rec.who) for key, rec in self.keys.items() if rec.state == state]

    # ---- the owner's decisions ---------------------------------------------------------------------

    def approved(self, grp: Group, now: datetime) -> str:
        """A click on a card of ``grp`` went through. ASK when this is the fifth in a row (the question is now PENDING)."""
        rec = self._rec(grp)
        if rec.state in (ALLOWED, STOPPED):
            return NOTHING                      # (a stopped group's card that showed anyway: a click does not count)
        rec.streak += 1
        rec.declines = 0
        event = NOTHING
        if rec.state == COUNTING and rec.streak >= ASK_AFTER:
            rec.state, event = PENDING, ASK
        self._touch(rec, now)
        return event

    def undone(self, grp: Group, now: datetime) -> str:
        """An approved card of ``grp`` was taken back. DROPPED when it was under an allowance."""
        rec = self._rec(grp)
        dropped = rec.state == ALLOWED
        if dropped or rec.state == PENDING:
            rec.state = COUNTING
        rec.streak = 0
        self._touch(rec, now)
        return DROPPED if dropped else NOTHING

    def declined(self, grp: Group, now: datetime) -> str:
        """A card of ``grp`` was declined. DROPPED when it was under an allowance; STOP at the fifth in a row."""
        rec = self._rec(grp)
        rec.streak = 0
        rec.declines += 1
        event = NOTHING
        if rec.state == ALLOWED:
            rec.state, event = COUNTING, DROPPED
        elif rec.state == PENDING:
            rec.state = COUNTING
        if rec.state in (COUNTING, KEEP) and rec.declines >= STOP_AFTER:
            rec.state, event = STOPPED, STOP
        self._touch(rec, now)
        return event

    def answer(self, key: str, yes: bool, now: datetime) -> bool:
        """The owner's answer to the pending question: "Yes, on my own" (an allowance) or "Keep asking" (never again)."""
        rec = self.keys.get(key)
        if rec is None or rec.state != PENDING:
            return False
        rec.state = ALLOWED if yes else KEEP
        rec.streak = 0
        self._touch(rec, now)
        return True

    def revoke(self, key: str, now: datetime) -> bool:
        """Stop an allowance, or suggest a stopped group again: back to asking, counted from nothing."""
        rec = self.keys.get(key)
        if rec is None or rec.state not in (ALLOWED, STOPPED):
            return False
        rec.state, rec.streak, rec.declines = COUNTING, 0, 0
        self._touch(rec, now)
        return True

    # ---- the file ----------------------------------------------------------------------------------

    def _rec(self, grp: Group) -> _Rec:
        rec = self.keys.get(grp.key)
        if rec is None:
            rec = self.keys[grp.key] = _Rec(grp.what, grp.who)
        else:
            rec.what, rec.who = grp.what, grp.who      # (an agent renamed)
        return rec

    def _touch(self, rec: _Rec, now: datetime) -> None:
        rec.at = now.isoformat(timespec="seconds")
        if len(self.keys) > MAX_KEYS:                  # the oldest groups that hold nothing go
            idle = sorted((key for key, item in self.keys.items() if item.state == COUNTING),
                          key=lambda key: self.keys[key].at)
            for key in idle[:len(self.keys) - MAX_KEYS]:
                del self.keys[key]
        self._save()

    def _load(self) -> None:
        try:
            text = self.path.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            return
        except (OSError, UnicodeError) as exc:
            logger.warning("Could not read %s (%s); it is ignored", FILE, type(exc).__name__)
            return
        try:
            data = json.loads(text)
        except (ValueError, RecursionError, MemoryError):
            logger.warning("%s is not valid JSON; it is ignored", FILE)
            return
        if not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("keys"), Mapping):
            logger.warning("%s is not a file of this version; it is ignored", FILE)
            return
        for key, item in data["keys"].items():
            if not isinstance(key, str) or not isinstance(item, Mapping):
                continue
            rec = _Rec(str(item.get("what") or "")[:80], str(item.get("who") or "")[:100])
            for name in ("streak", "declines"):
                value = item.get(name)
                setattr(rec, name, value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0)
            state = item.get("state")
            rec.state = state if state in (PENDING, ALLOWED, KEEP, STOPPED) else COUNTING
            rec.at = str(item.get("at") or "")[:40]
            self.keys[key] = rec

    def _save(self) -> bool:
        body = {key: {"what": rec.what, "who": rec.who, "streak": rec.streak, "declines": rec.declines,
                      "state": rec.state, "at": rec.at} for key, rec in self.keys.items()}
        text = json.dumps({"version": VERSION, "keys": body}, ensure_ascii=True, indent=1, sort_keys=True) + "\n"
        part: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, part = tempfile.mkstemp(prefix=f"{self.path.name}.", suffix=".tmp", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="ascii", newline="\n") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            atomic.replace(part, self.path)
            part = None
            return True
        except OSError as exc:
            logger.warning("Could not save %s (%s); it is kept for this run only", FILE,
                           exc.strerror or type(exc).__name__)
            return False
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass
