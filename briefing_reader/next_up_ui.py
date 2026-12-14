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
    say(text, rows, spoken)      typed or said Later / Schedule / undo (part 3b, next_up_say): the one open row the words name, acted on
                                 by the two calls above, one short line back; None for anything that is not that (an ordinary Ask)
    undo(token)                  the toast's Undo: a Later brought back at once, or the card's own Undo (``app.undo_action``)
    plan(hour24)                 next_up_time.Plan for one build of the frame (canvas_now)
    on_card_result(id, ok)       a card's call is in: the toast says it, or the row's mark goes when it failed
    on_card_undone(id)           a card's Undo went through (the block is not counted by the weekly review any more)

Each block asked for, added, undone, failed or dropped is also noted in the weekly review's ledger (week_ledger.py): a few lines,
never able to break the block (``week_ledger.note``).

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

from . import actions, go_links, next_up_say, next_up_time, week_ledger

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
    waits: bool = False           # a Schedule whose card waits for the owner's click (Approvals)


@dataclasses.dataclass(frozen=True)
class Reply:
    """What a typed or said request came to: the one line to show and say, the board's toast words ("" none) and the toast's Undo."""

    text: str
    toast: str = ""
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
        self._last_say: tuple[str, str, str, str, float] | None = None   # (what, ref, card id, title, when) of the last typed one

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
                week_ledger.note(self._ledger(), "block_status", entry["card"], week_ledger.STATUS_DROPPED)   # refused or gone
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

    def later(self, ref: str, *, word: str = "", at: datetime | None = None, label: str = "",
              reach: int = next_up_time.PICK_DAYS) -> Outcome:
        """Put the row off: to a choice the frame offered (``word``) or a picked time (``at``). Never writes Notion. ``label`` and
        ``reach`` (the weekly review's Carry): the words the toast and the row say ("Mon 9 AM" for a Sunday's tomorrow) and how many
        days ahead the time may be."""
        now = self._wall()
        if word:
            choice = next_up_time.choice_for(word, now)
            if choice is None:
                return Outcome(False, NOT_OFFERED)
            until, label = choice.at, choice.text
        else:
            if at is None or not next_up_time.valid_pick(at, now, reach):
                return Outcome(False, PASSED)
            until, label = at, label or next_up_time.when_words(at, now, self._hour24())
        if not self.store.hide(ref, until, label, now):
            return Outcome(False, PASSED)
        logger.info("Next up: a row was put off to later")
        return Outcome(True, f"Later: {label}", self._token("later", ref))

    def carry(self, refs: list[str]) -> Outcome:
        """The weekly review's Carry to Mon (one row) and Carry all to Mon (several): each row is put off to the first Monday 9 AM
        (next_up_time.carry_monday) - the same Later, so nothing is written to Notion - and ONE toast says so, with one Undo that
        brings every one of them back. A row already put off is left as it is. False (and the PASSED words) when none was put off."""
        now = self._wall()
        at = next_up_time.carry_monday(now)
        label = next_up_time.carry_words(at, self._hour24())
        done: list[str] = []
        for ref in refs:
            if self.store.hidden(ref, now):
                continue
            outcome = self.later(ref, at=at, label=label, reach=next_up_time.CARRY_DAYS)
            if outcome.ok:
                self._tokens.pop(outcome.undo, None)      # (one token for the whole carry, below)
                done.append(ref)
        if not done:
            return Outcome(False, PASSED)
        logger.info("Next up: %d row(s) were carried to Monday", len(done))
        return Outcome(True, f"Later: {label}", self._token("later", "\n".join(done)))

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
        goes at once (with the 10-minute Undo) or waits for a click. This is the board's own call (NEXT UP's Schedule, a Keep on the
        Today strip or the week view, all through desk_ui and week_ui): the window stays where it is while the card is carried out
        (the toast says it), instead of switching to LIVE's steps as for other actions. Typed or said words (``say``) do not."""
        return self._schedule(ref, title, link, start, minutes, offered=offered, board=True)

    def _schedule(self, ref: str, title: str, link: str, start: datetime, minutes: int, *, offered: bool, board: bool) -> Outcome:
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
        if board:
            stay = getattr(app, "_board_cards", None)
            if isinstance(stay, set):
                if len(stay) >= 64:
                    stay.clear()
                stay.add(card.id)
        app._take_ask_cards([card])  # noqa: SLF001 - the app's own way in for a card of Ask: its rules take it from here
        week_ledger.note(self._ledger(), "block_made", card.id, ref, card.title, start, end)    # the weekly review's count
        if not self.store.block(ref, card.id, start, end, label):
            logger.info("Next up: the block's mark was not kept")
        logger.info("Next up: a calendar block was asked for")
        waits = app._ca_kind(card) is None  # noqa: SLF001 - the card waits for a click (a rule, or [autonomy] calendar is off)
        return Outcome(True, f"{WAITING}: {label}" if waits else f"Adding to Google Calendar: {label}", waits=waits)

    # ---- typed or said (part 3b) ----

    def say(self, text: str, rows: Callable[[], list[dict[str, Any]]], *, spoken: bool = False) -> Reply | None:
        """"I'll do the survey tonight at 8", "postpone the lab write-up to tomorrow", "undo" (next_up_say): the one open NEXT UP row
        the words name gets what the board's button would give it - the same ``schedule`` (an hour, 30 minutes for a form, a survey
        or a reply; the app's own cards and rules decide whether it goes at once or waits for a click) or ``later`` - and one short
        line says so. ``rows``: the open rows ({"ref", "text", "summary", "link"}), asked for only once a form was read. None: not
        one of these, or no row, so the words are an ordinary Ask. Two rows or more: a line naming up to three, nothing done. A
        time that has passed, or is outside 7 AM to 11 PM or the next 7 days: a line, nothing done. Voice never undoes: said "undo"
        only points at the click. Never calls Claude, Google or Notion itself; logs words and counts only."""
        found = next_up_say.parse(text)
        if found is None:
            return None
        if found.kind == next_up_say.KIND_UNDO:
            return self._say_undo(spoken)
        try:
            listed = [row for row in rows() if isinstance(row, dict) and row.get("ref") and row.get("text")]
        except Exception as exc:  # noqa: BLE001 - no list: an ordinary Ask
            logger.debug("Next up: the rows were not read for typed words (%s)", type(exc).__name__)
            return None
        matched = next_up_say.match_rows(found.thing, listed)
        if not matched:
            return None
        if len(matched) > 1:
            names = [" ".join(str(row["text"]).split())[:60] for row in matched]
            shown = names[:3]
            more = f" and {len(names) - 3} more" if len(names) > 3 else ""
            joined = ", ".join(shown[:-1]) + f" or {shown[-1]}" if len(shown) > 1 else shown[0]
            logger.info("Next up: typed words named %d rows; none was acted on", len(matched))
            return Reply(f"Which one: {joined}{more}? Say more of its name.")
        row = matched[0]
        ref = str(row["ref"])
        title = " ".join(str(row["text"]).split())[:80]
        now = self._wall()
        schedule = found.kind == next_up_say.KIND_SCHEDULE
        when = next_up_say.resolve_when(found.when, now, need_time=schedule)
        if when.error:
            return Reply(f"{when.error}, so nothing was done for {title}.")
        if schedule:
            assert when.at is not None
            minutes = next_up_time.block_minutes(title, row.get("summary", ""))
            outcome = self._schedule(ref, title, str(row.get("link") or ""), when.at, minutes, offered=False, board=False)
            if not outcome.ok:
                return Reply(f"{outcome.text}, so nothing was added to your calendar for {title}.")
            card = (self.store.block_of(ref, now) or {}).get("card", "")
            self._last_say = ("card", ref, card, title, self._clock())
            said_when = f"{_say_day(when.at, now)} {next_up_time.clock_words(when.at, self._hour24())}"
            logger.info("Next up: typed words scheduled a row (%s)", "waits" if outcome.waits else "at once")
            if outcome.waits:
                return Reply(f"Okay: {title}, {said_when}, is waiting for your OK in Approvals.", outcome.text)
            hint = ("Undo is a click: press it on the card in Approvals." if spoken else "Type undo to take it back.")
            return Reply(f"Done: {title}, {said_when}, on your calendar. {hint}", outcome.text)
        outcome = self.later(ref, word=when.word) if when.word else self.later(ref, at=when.at)
        if not outcome.ok:
            return Reply(f"{outcome.text}, so {title} stays on your list.")
        choice = next_up_time.choice_for(when.word, now) if when.word else None
        until = choice.at if choice is not None else when.at
        self._last_say = ("later", ref, "", title, self._clock())
        logger.info("Next up: typed words put a row off to later")
        assert until is not None
        return Reply(f"Okay, {title} comes back {_say_day(until, now)} at {next_up_time.clock_words(until, self._hour24())}.",
                     outcome.text, outcome.undo)

    def _say_undo(self, spoken: bool) -> Reply | None:
        """"undo" right after a typed Later or Schedule (within next_up_say.UNDO_S): the same Undo the toast has. None when there is
        nothing recent (the word is an ordinary Ask)."""
        last = self._last_say
        if last is None or self._clock() - last[4] > next_up_say.UNDO_S:
            return None
        what, ref, card, title, _when = last
        if spoken:
            return Reply("Undo is a click, not voice: press Undo on the board's toast or on the card in Approvals.")
        app = self.app
        if what == "later":
            self._last_say = None
            released = self.store.release(ref)
            return Reply(f"Okay, {title} is back on your list." if released else f"{title} is back on your list already.")
        if card in app._undos:  # noqa: SLF001
            app.undo_action(card)
            if card in app._jobs:  # noqa: SLF001 - the card's own Undo started
                self._last_say = None
                return Reply(f"Okay, taking {title} off your calendar.")
            return Reply("I could not undo it just now: press Undo on the card in Approvals.")
        state = self.card_state(card)
        if state == next_up_time.STATE_ADDED:
            self._last_say = None
            return Reply("The 10 minutes for Undo are up: remove it in Google Calendar.")
        if state == next_up_time.STATE_WAITS and card in app._jobs:  # noqa: SLF001
            return Reply("It is still being added: type undo again in a moment.")
        self._last_say = None
        if state == next_up_time.STATE_WAITS:
            return Reply(f"{title} is still waiting in Approvals, so nothing was added. Refuse it there if you don't want it.")
        return Reply(f"There is nothing to undo for {title}.")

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
            released = [self.store.release(each) for each in key.split("\n")]      # (a carry of several rows: all come back)
            logger.info("Next up: %d row(s) put off were brought back (%d still put off)", len(released), len(released) - sum(released))
            return any(released)
        if what == "card":
            offer = self.app._undos.get(key)  # noqa: SLF001
            if offer is None:
                return False
            self.app.undo_action(key)
            return True
        return False

    # ---- a card's result ----

    def _ledger(self) -> Any:
        """The weekly review's ledger (week_ledger.py) the app holds; None when it has none."""
        return getattr(self.app, "week_ledger", None)

    def on_card_undone(self, card_id: str) -> None:
        """A calendar card's Undo went through (ui._on_undo_result): a block Schedule asked for is no longer one the review counts."""
        week_ledger.note(self._ledger(), "block_status", card_id, week_ledger.STATUS_UNDONE)

    def on_card_result(self, card_id: str, ok: bool) -> Outcome | None:
        """A calendar card's call is in. For a block Schedule asked for: ok - the toast says it, with the card's Undo; failed -
        the row's mark goes and the toast says so. None for any other card."""
        week_ledger.note(self._ledger(), "block_status", card_id, week_ledger.STATUS_ADDED if ok else week_ledger.STATUS_FAILED)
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


def _say_day(at: datetime, now: datetime) -> str:
    """"today", "tomorrow" or the weekday's name ("Saturday") for a time said back in words."""
    ahead = (at.date() - now.date()).days
    return "today" if ahead == 0 else "tomorrow" if ahead == 1 else at.strftime("%A")


__all__ = ["NextUp", "Outcome", "Reply"]
