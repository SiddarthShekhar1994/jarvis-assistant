"""The Hackathons frame's data and the app's side of its "Not for me" (the "Next up" plan, part 6; no Qt, no network).

The Hackathons radar (standing/radar.py, a preset) reads the owner's hackathon MAIL and lands one row per hackathon in a sheet named
"Hackathons" in his Documents (docs/store.py; nothing of it is a Google Sheet). Its columns are Hackathon, Organizer, Deadline, Link,
Status (New, Registered, Submitted, Skipped) and, since this part, Summary (one line, written by the same run from the mail) and Apply
(a separate registration link when the mail has one). A sheet made before this part has the first five only: its rows simply have no
Summary or Apply, and the two columns are appended to it by docs_ui.import_runs (never reordered, renamed or removed).

``cards_of(sheet, today)`` reads a sheet the way the Documents screen holds it (docs.store.DocsStore.read_sheet - no other file, no
new sign-in, no new scope) and gives the cards of the frame: rows with Status New and a Deadline of today or later (or none), the
soonest apply-by first, undated last. ``Hackathons`` is the controller the app holds as ``app.hackathons``:

    view(plan, today)     what the frame shows: the cards not put off to later (next_up_time.Plan, the same store as NEXT UP's
                          Later), at most CAP of them; cached, read again when the sheet changed (its change stamp, its rows), when
                          ``invalidate`` was called or after CACHE_S seconds
    skip(ref)             "Not for me" on the owner's click: that row's Status is set to Skipped through docs_ui.DocsController.set_cell
                          (the owner's own cell edit); an Outcome with the token of its Undo
    undo(token)           the toast's Undo: the old Status is put back - only while the cell still says Skipped

The page never sends a link or a place in the sheet: a card has a ``ref`` (a hash of the sheet's and the row's ids) and Python maps it to
the row. Logs: counts only, never a name or a link.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from . import go_links

logger = logging.getLogger(__name__)

SHEET_NAME = "Hackathons"            # the radar's sheet (standing.radar's Hackathons preset)
COL_NAME, COL_ORG, COL_DEADLINE, COL_LINK, COL_STATUS = "Hackathon", "Organizer", "Deadline", "Link", "Status"
COL_SUMMARY, COL_APPLY = "Summary", "Apply"
STATUS_NEW, STATUS_SKIPPED = "New", "Skipped"
CAP = 4                              # cards on the frame
CACHE_S = 20.0                       # a read is used this long when nothing says the sheet changed
UNDO_TOKENS = 8
UNDO_TOKEN_S = 300.0
SKIPPED = "Not for me"
GONE = "That hackathon is gone from your sheet"
NOT_SAVED = "Couldn't change your sheet"


@dataclass(frozen=True)
class Card:
    """One open hackathon row: what the frame shows of it and where it is in the sheet (never sent to the page: ``ref`` is its name)."""

    ref: str
    name: str
    organizer: str
    deadline: date | None
    summary: str
    link: str                        # the Link cell ("" none or not a public https link)
    apply: str                       # the Apply cell, same rule
    sheet_id: str
    row_id: str
    status_column: str               # the Status column's id

    @property
    def apply_link(self) -> str:
        """Where Apply goes: the Apply link when the mail had a separate one, else the Link."""
        return self.apply or self.link

    @property
    def details_link(self) -> str:
        """Where Details goes: the Link - hidden ("") when it is the same as Apply, or there is none."""
        return self.link if self.link and self.link != self.apply_link else ""


@dataclass(frozen=True)
class View:
    """What the frame shows now: ``cards`` (at most CAP, soonest apply-by first), ``total`` open ones not put off, ``later`` the open
    ones put off to later."""

    cards: tuple[Card, ...] = ()
    total: int = 0
    later: int = 0


@dataclass(frozen=True)
class Outcome:
    ok: bool
    text: str
    undo: str = ""


_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def by_words(day: date | None, today: date) -> str:
    """The apply-by day as words after "Apply by": "today", "tomorrow", else the weekday and date ("Fri Jan 9"); "" with no deadline.
    (The page's own "Apply by" goes before it.)"""
    if day is None:
        return ""
    ahead = (day - today).days
    if ahead == 0:
        return "today"
    if ahead == 1:
        return "tomorrow"
    return f"{_WEEKDAYS[day.weekday()]} {_MONTHS[day.month - 1]} {day.day}"


def _fold(text: Any) -> str:
    return " ".join(str(text or "").split()).casefold()


def ref_of(sheet_id: str, row_id: str) -> str:
    """The name of a card on the page: "hk-" and 20 hex of a hash of the sheet's and the row's ids (a card built again keeps it)."""
    return "hk-" + hashlib.sha256(f"{sheet_id}|{row_id}".encode("utf-8")).hexdigest()[:20]


def _text(value: Any, cap: int = 500) -> str:
    return " ".join(str(value).split())[:cap] if isinstance(value, str) else ""


def _link(value: Any) -> str:
    text = _text(value, 500)
    return text if go_links.public_https(text) else ""


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def cards_of(sheet: Any, today: date) -> list[Card]:
    """The cards of a Hackathons sheet (docs.store.SheetData): rows whose Status is New with a name, and a Deadline of ``today`` or
    later or none; the soonest deadline first (rows with none last, each group in the sheet's order). [] for a sheet that has no
    Hackathon or no Status column. Columns are found by their names, so an older sheet (no Summary, no Apply) works."""
    if sheet is None:
        return []
    by_name = {_fold(column.name): column for column in getattr(sheet, "columns", ())}
    name_col, status_col = by_name.get(_fold(COL_NAME)), by_name.get(_fold(COL_STATUS))
    if name_col is None or status_col is None:
        return []
    org, dead = by_name.get(_fold(COL_ORG)), by_name.get(_fold(COL_DEADLINE))
    link, summary, apply = by_name.get(_fold(COL_LINK)), by_name.get(_fold(COL_SUMMARY)), by_name.get(_fold(COL_APPLY))

    def cell(row: Any, column: Any) -> Any:
        return row.cells.get(column.id) if column is not None else None

    found: list[tuple[tuple[bool, date, int], Card]] = []
    for index, row in enumerate(sheet.rows):
        name = _text(cell(row, name_col), 120)
        if not name or _fold(cell(row, status_col)) != _fold(STATUS_NEW):
            continue
        deadline = _day(cell(row, dead))
        if deadline is not None and deadline < today:
            continue
        card = Card(ref_of(sheet.id, row.id), name, _text(cell(row, org), 120), deadline, _text(cell(row, summary), 300),
                    _link(cell(row, link)), _link(cell(row, apply)), sheet.id, row.id, status_col.id)
        found.append(((deadline is None, deadline or date.max, index), card))
    found.sort(key=lambda item: item[0])
    return [card for _order, card in found]


class Hackathons:
    """See the module doc. ``app``: the application (its Documents controller ``docs``, its clock)."""

    def __init__(self, app: Any, *, clock: Callable[[], float] | None = None) -> None:
        self.app = app
        self._clock = clock or time.monotonic
        self._key: tuple[Any, ...] | None = None
        self._at = 0.0
        self._cards: list[Card] = []
        self._tokens: OrderedDict[str, tuple[Card, Any, float]] = OrderedDict()   # token -> (card, the Status it had, when)
        self.counts: dict[str, int] = {}

    # ---- the sheet ----

    def _docs(self) -> Any:
        return getattr(self.app, "docs", None)

    def invalidate(self) -> None:
        """The sheet may have changed (a radar run, a press here): it is read again at the next ``view``."""
        self._key = None

    def _sheet_info(self) -> Any:
        docs = self._docs()
        if docs is None:
            return None
        try:
            return docs.store.find_by_name(SHEET_NAME, "sheet")
        except Exception as exc:  # noqa: BLE001 - no sheet then
            logger.debug("Hackathons: the sheet was not found (%s)", type(exc).__name__)
            return None

    def cards(self, today: date) -> list[Card]:
        """Every open card as of ``today`` (cached: see the module doc); [] when Documents are off or there is no such sheet."""
        info = self._sheet_info()
        if info is None or getattr(info, "trashed", ""):
            self._key, self._cards = None, []
            return []
        now = self._clock()
        key = (info.id, info.changed, info.rows, info.pending, today)
        if key == self._key and now - self._at < CACHE_S:
            return list(self._cards)
        try:
            sheet = self._docs().store.read_sheet(info.id)
            found = cards_of(sheet, today)
        except Exception as exc:  # noqa: BLE001 - the frame goes until the sheet can be read
            logger.debug("Hackathons: the sheet was not read (%s)", type(exc).__name__)
            found = []
        self._key, self._at, self._cards = key, now, found
        return list(found)

    def view(self, plan: Any, today: date) -> View:
        """What the frame shows: the open cards not put off to later (``plan``: next_up_time.Plan, whose store is NEXT UP's), the
        first CAP of them."""
        open_ = self.cards(today)
        kept = [card for card in open_ if plan is None or not plan.hidden(card.ref)]
        return View(tuple(kept[:CAP]), len(kept), len(open_) - len(kept))

    def card(self, ref: Any) -> Card | None:
        """The card named ``ref`` among those last read; None for any other name."""
        return next((card for card in self._cards if card.ref == ref), None)

    # ---- Not for me, and its Undo ----

    def skip(self, ref: Any, today: date) -> Outcome:
        """"Not for me" on the owner's click: the row's Status becomes Skipped (docs_ui.DocsController.set_cell). The row is looked up
        again in the sheet as it is now, so a card whose row has changed since is refused."""
        self.invalidate()
        self.cards(today)
        card = self.card(ref)
        docs = self._docs()
        if card is None or docs is None:
            self.counts["skip:refused"] = self.counts.get("skip:refused", 0) + 1
            return Outcome(False, GONE)
        ok, was = docs.set_cell(card.sheet_id, card.row_id, card.status_column, STATUS_SKIPPED)
        self.invalidate()
        if not ok:
            self.counts["skip:refused"] = self.counts.get("skip:refused", 0) + 1
            return Outcome(False, NOT_SAVED)
        self.counts["skip:taken"] = self.counts.get("skip:taken", 0) + 1
        token = "u" + secrets.token_hex(6)
        self._tokens[token] = (card, was, self._clock())
        while len(self._tokens) > UNDO_TOKENS:
            self._tokens.popitem(last=False)
        return Outcome(True, f"{SKIPPED}: {card.name}", token)

    def undo(self, token: Any) -> bool:
        """The toast's Undo of a skip: the old Status comes back - only while the cell still says Skipped (a Status he changed by hand
        since is left as it is). False for a token that is unknown, old or used."""
        item = self._tokens.pop(token, None) if isinstance(token, str) else None
        if item is None or self._clock() - item[2] > UNDO_TOKEN_S:
            return False
        card, was, _when = item
        docs = self._docs()
        if docs is None:
            return False
        try:
            sheet = docs.store.read_sheet(card.sheet_id)
            row = sheet.row(card.row_id) if sheet is not None else None
        except Exception:  # noqa: BLE001
            return False
        if row is None or _fold(row.cells.get(card.status_column)) != _fold(STATUS_SKIPPED):
            return False
        ok, _was = docs.set_cell(card.sheet_id, card.row_id, card.status_column, was)
        self.invalidate()
        self.counts["undo:taken" if ok else "undo:refused"] = self.counts.get("undo:taken" if ok else "undo:refused", 0) + 1
        return bool(ok)


__all__ = ["CAP", "Card", "Hackathons", "Outcome", "SHEET_NAME", "STATUS_NEW", "STATUS_SKIPPED", "View", "by_words", "cards_of", "ref_of"]
