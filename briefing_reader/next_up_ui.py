"""The app's side of Later and Schedule on the board's NEXT UP rows (the "Next up" plan, part 3a; no Qt).

``NextUp`` is the controller the app holds as ``app.next_up``. The board's page asks (desk_ui checks the frame and the row, then
calls it); it does the rest:

    later(ref, word | at)        the row is hidden until then (next_up_time.LaterStore: next_up_later.json on this PC; Notion is
                                 never touched) and comes back first in its bucket, marked
    schedule(ref, title, link,   a Google Calendar block for the row, made the way every Ask card is: a Calendar card (source
             start, minutes)     Ask, no guests, notes = the row's Go link, its title = the row's title) goes into the app's cards
                                 (``app._take_ask_cards``), and the app's own "on its own" path (calendar_auto, [autonomy]
                                 calendar, owner_rules, the 10-minute Undo) carries it out - or leaves it waiting on a click in
                                 Approvals, and the row says so. Nothing here calls Google
    undo(token)                  the toast's Undo: a Later brought back at once, or the card's own Undo (``app.undo_action``)
    plan(hour24)                 next_up_time.Plan for one build of the frame (canvas_now)
    on_card_result(id, ok)       a card's call is in: the toast says it, or the row's mark goes when it failed

A toast goes to the page as the board's "toast" message (``desk.toast``). Logs: words and counts only, never a title or a link.
"""

from __future__ import annotations

import dataclasses
import logging
import secrets
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import actions, go_links, next_up_time

logger = logging.getLogger(__name__)

UNDO_TOKENS = 8                   # toasts' Undo tokens kept
UNDO_TOKEN_S = 300.0              # ... and for how long
TITLE_FALLBACK = "To-do"
NOT_OFFERED = "That time isn't offered now"
PASSED = "That time has passed"
TAKEN = "That time was taken - pick another"
HANDLED = "That block was handled already - pick another time"
WAITING = "Waiting for your OK in Approvals"
ADDED = "Added to Google Calendar"
FAILED = "Couldn't add it to Google Calendar"
BUSY = "Jarvis is busy - try again"


@dataclasses.dataclass(frozen=True)
class Outcome:
    """What a press did: whether it was taken, the toast's words and the token of its Undo ("" none)."""

    ok: bool
    text: str
    undo: str = ""


class NextUp:
    """See the module doc. ``app``: the application (its clock, calendar events, cards and Undo); ``directory``: the data folder."""

    def __init__(self, app: Any, directory: Path | str, *, clock: Callable[[], float] | None = None) -> None:
        import time

        self.app = app
        self._clock = clock or time.monotonic
        self.store = next_up_time.LaterStore(directory)       # (what is past goes at the first plan(): the app is not all built yet)
        self._tokens: OrderedDict[str, tuple[str, str, float]] = OrderedDict()   # token -> (what, ref or card id, when)
        self._titles: dict[str, str] = {}

    # ---- the clock and the calendar ----

    def _wall(self) -> datetime:
        return self.app._plan_now_wall()  # noqa: SLF001 - the app's own: now as a wall time in the calendar's zone

    def _events(self) -> list[Any] | None:
        """The calendar events the window has read, when they cover the days Schedule offers; None when they were not read (or are
        Outlook's alone: Google not set up or signed out)."""
        app = self.app
        events = getattr(app, "_agenda_events", None)
        if events is None or getattr(app, "_agenda_status", "") != "ok":
            return None
        span = getattr(app, "_agenda_range", None)
        try:
            if span is not None and span[1] < app._now() + timedelta(days=2):  # noqa: SLF001
                return None                     # the read does not reach the day after tomorrow: offer no free time at all
        except TypeError:                       # (aware and naive times mixed: take it as read)
            pass
        return list(events)

    def _own(self) -> tuple[str, ...]:
        return ()

    def card_state(self, card_id: str) -> str:
        """A block's card as the board's row should say it: STATE_ADDED once the event was made, STATE_WAITS while it waits for the
        owner (or is being made: nothing wrong yet), "" for anything else (refused, undone by the owner, failed, gone)."""
        app = self.app
        record = app._store.get(card_id) or {}  # noqa: SLF001
        status = str(record.get("status", ""))
        if status in (actions.STATUS_CREATED, actions.STATUS_EXISTS):
            return next_up_time.STATE_ADDED
        if status in (actions.STATUS_DENIED, actions.STATUS_FAILED, actions.STATUS_UNKNOWN, actions.STATUS_DONE):
            return ""
        if card_id in app._jobs or any(card.id == card_id for card in app._actions):  # noqa: SLF001
            return next_up_time.STATE_WAITS
        return ""

    def plan(self, hour24: bool = False) -> next_up_time.Plan:
        """What one build of the NEXT UP frame needs (the store as of now; blocks whose card is gone are forgotten first)."""
        now = self._wall()
        self.store.purge(now)
        for ref, entry in list(self._blocks().items()):
            if self.store.block_of(ref, now) is not None and not self.card_state(entry["card"]):
                self.store.unblock(ref)
        zone = ""
        try:
            zone = self.app._plan_zone()  # noqa: SLF001
        except Exception:  # noqa: BLE001 - this PC's zone
            zone = ""
        found = next_up_time.Plan(self.store, now, hour24=hour24, events=self._events(), zone=zone, own=self._own(),
                                  card_state=self.card_state)
        self._titles = found.titles                 # (filled as the frame is built: a block is titled by its row's whole words)
        return found

    def _blocks(self) -> dict[str, dict[str, str]]:
        return dict(self.store._blocks)  # noqa: SLF001

    # ---- Later ----

    def later(self, ref: str, *, word: str = "", at: datetime | None = None) -> Outcome:
        """Put the row off: to a choice the frame offered (``word``) or a picked time (``at``). Never writes Notion."""
        now = self._wall()
        if word:
            choice = next_up_time.choice_for(word, now)
            if choice is None:
                return Outcome(False, NOT_OFFERED)
            until, label = choice.at, choice.text
        else:
            if at is None or not next_up_time.valid_pick(at, now):
                return Outcome(False, PASSED)
            until, label = at, next_up_time.when_words(at, now, self._hour24())
        if not self.store.hide(ref, until, label, now):
            return Outcome(False, PASSED)
        logger.info("Next up: a row was put off to later")
        return Outcome(True, f"Later: {label}", self._token("later", ref))

    # ---- Schedule ----

    def is_free(self, start: datetime, minutes: int) -> bool:
        """The whole of [start, start + minutes) is free on the calendar the window read now (an offered slot may be old)."""
        events = self._events()
        if events is None:
            return False
        return next_up_time.span_is_free(events, start, minutes, zone=self._zone(), own=self._own())

    def _zone(self) -> str:
        try:
            return self.app._plan_zone()  # noqa: SLF001
        except Exception:  # noqa: BLE001
            return ""

    def _hour24(self) -> bool:
        try:
            return bool(self.app.config.display.hour24)
        except Exception:  # noqa: BLE001
            return False

    def schedule(self, ref: str, title: str, link: str, start: datetime, minutes: int, *, offered: bool) -> Outcome:
        """Ask for a Google Calendar block of ``minutes`` at ``start`` for the row. ``offered``: a slot the frame offered (it must
        still be free and to come); else a picker time (it must be inside the picker's window; the owner chose it, so a busy
        time is allowed). The block is a Calendar card of source Ask put into the app's cards: the app's own rules decide whether it
        goes at once (with the 10-minute Undo) or waits for a click."""
        app = self.app
        now = self._wall()
        minutes = max(next_up_time.STEP_MIN, min(int(minutes), 180))
        if offered:
            if start < now + timedelta(minutes=next_up_time.START_MARGIN_MIN):
                return Outcome(False, PASSED)
            if not self.is_free(start, minutes):
                return Outcome(False, TAKEN)
        elif not next_up_time.valid_pick(start, now):
            return Outcome(False, PASSED)
        end = start + timedelta(minutes=minutes)
        notes = link if go_links.public_https(link) else ""
        title = self._titles.get(ref) if self._titles.get(ref, "")[:40] == str(title or "")[:40] else title
        card = dataclasses.replace(actions.make_calendar(" ".join(str(title or "").split())[:200] or TITLE_FALLBACK, start=start,
                                                         end=end, notes=notes), source=actions.SOURCE_ASK)
        if not card.decidable or app._store.is_decided(card.id):  # noqa: SLF001
            return Outcome(False, HANDLED)
        label = next_up_time.when_words(start, now, self._hour24())
        app._take_ask_cards([card])  # noqa: SLF001 - the app's own way in for a card of Ask: its rules take it from here
        if not self.store.block(ref, card.id, start, end, label):
            logger.info("Next up: the block's mark was not kept")
        logger.info("Next up: a calendar block was asked for")
        waits = app._ca_kind(card) is None  # noqa: SLF001 - the card waits for a click (a rule, or [autonomy] calendar is off)
        return Outcome(True, f"{WAITING}: {label}" if waits else f"Adding to Google Calendar: {label}")

    # ---- the toast's Undo ----

    def _token(self, what: str, key: str) -> str:
        token = "u" + secrets.token_hex(6)
        self._tokens[token] = (what, key, self._clock())
        while len(self._tokens) > UNDO_TOKENS:
            self._tokens.popitem(last=False)
        return token

    def undo(self, token: str) -> bool:
        """The toast's Undo. A Later: the row is back at once. A block: the card's own Undo (the one on Approvals, 10 minutes).
        False for a token that is unknown, old or already used."""
        item = self._tokens.pop(token, None)
        if item is None or self._clock() - item[2] > UNDO_TOKEN_S:
            return False
        what, key = item[0], item[1]
        if what == "later":
            released = self.store.release(key)
            logger.info("Next up: a row put off was brought back%s", "" if released else " (it was not put off any more)")
            return released
        if what == "card":
            offer = self.app._undos.get(key)  # noqa: SLF001
            if offer is None:
                return False
            self.app.undo_action(key)
            return True
        return False

    # ---- a card's result ----

    def on_card_result(self, card_id: str, ok: bool) -> Outcome | None:
        """A calendar card's call is in. For a block Schedule asked for: ok - the toast says it, with the card's Undo; failed -
        the row's mark goes and the toast says so. None for any other card."""
        ref = self.store.ref_of_card(card_id)
        if not ref:
            return None
        entry = self.store.block_of(ref, self._wall())
        if not ok:
            self.store.unblock(ref)
            return Outcome(False, FAILED)
        label = entry["label"] if entry else ""
        offered = card_id in self.app._undos  # noqa: SLF001
        return Outcome(True, f"{ADDED}: {label}" if label else ADDED, self._token("card", card_id) if offered else "")


__all__ = ["NextUp", "Outcome"]
