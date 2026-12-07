"""The live meeting helper, part 3: the cards (no Qt, nothing wired into the app yet).

A call's checks find to-dos and calendar events (ask.meeting_check.LiveItem). Each becomes a MeetingCard that waits for
the owner's click - or, under ``[autonomy] meetings``, is kept at once (``keep_auto``, below); the follow-up emails come
at the end, from the summary, through the existing email approval card.

    to-do      Keep -> a new row in the owner's To-do's database (Name, Due date when there is one, Status "Not
               started": the property names are todo_notion.PROPS). Undo (10 minutes) archives the row.
    calendar   Keep -> an event on the owner's own calendar (gcal.create_event). Guests are added ONLY when the
               "Invite <guest> too" tick is on (off by default), and only guests of the invite, never the owner's own
               address; then Google sends the invitation (sendUpdates "all"). Without the tick nobody is told
               (sendUpdates "none"). Undo (10 minutes) deletes the event with the same policy the insert used.
    email      ``MeetingCards.email_cards`` records the existing follow-up cards (meeting_summary.followup_cards:
               guests of the invite only, 3 at most, never the owner's own address, NEW RECIPIENT until ticked) as
               kind "email". Nothing is sent here: sending stays the existing card's own click.

``cards.json`` (in the meeting's folder, written with meetings._write_json) holds every card: id, kind, status
(waiting, kept, not this, undone, failed), the call time, the fields, the id of the Google event or the Notion row it
made and when. "Not this" tells the live checker (add_found), so the next checks never propose that card again.

Nothing leaves the PC without the owner's click on that card: ``keep`` is that click, ``email_cards`` only prepares.
The one exception is ``keep_auto`` ("less friction" part 4, ``[autonomy] meetings``): a to-do and an own-calendar hold
touch only the owner's own things and can be undone, so the app keeps them as they are found - the same ``keep`` with
the "Invite too" tick OFF (no guest is ever invited, nobody is told) and the same 10-minute Undo. A card that cannot be
kept that way (Notion or Calendar not set up, refused, offline, a clash with a busy time, a start already past) stays
waiting for a click exactly as before, with nothing more said; it is tried once. An email card is never kept here.
Logs: "Meeting live <id>: card <card id> kind=<kind> status=<status>", and a failure by its exception type only.
Never a title, a name, an address, a date the owner said or a word of the transcript.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import actions, gcal, meetings, recipients, todo_notion
from .ask import meeting_check as mc
from .ask import meeting_summary as ms
from .notion_client import NotionAuthError, NotionCapabilityError, NotionError

logger = logging.getLogger(__name__)

KIND_TODO = "todo"
KIND_CALENDAR = "calendar"
KIND_EMAIL = "email"
KINDS = (KIND_TODO, KIND_CALENDAR, KIND_EMAIL)

STATUS_WAITING = "waiting"
STATUS_KEPT = "kept"
STATUS_NOT_THIS = "not this"
STATUS_UNDONE = "undone"
STATUS_FAILED = "failed"
STATUSES = (STATUS_WAITING, STATUS_KEPT, STATUS_NOT_THIS, STATUS_UNDONE, STATUS_FAILED)

CARDS_FILE = "cards.json"
VERSION = 1
MAX_CARDS = 200
UNDO_WINDOW_S = 600.0                      # Undo is open for 10 minutes after the card made something
EVENT_FOOTER = "Added by Jarvis from a meeting."

SEND_ALL = "all"                           # Google tells the invited guests
SEND_NONE = "none"                         # nobody is told

# What the card says (plain words; never a title, a name or an address).
NO_DATABASE = "Your To-do's database isn't set up in Jarvis yet (config.toml, [todo] notion_database)."
NOT_SHARED = ("Jarvis can't reach your To-do's database: share it with the briefing-reader integration in Notion "
              "(the ... menu, Connections).")
NOTION_UNSURE = "Notion didn't confirm the to-do. Check your To-do's database before trying again."
NO_NOTION = "Notion isn't connected, so the to-do wasn't added."
NO_CALENDAR = "Google Calendar isn't set up for this meeting's account, so the event wasn't added."
CALENDAR_UNSURE = "Google Calendar didn't confirm the event. Check your calendar before trying again."
SOMETHING_WRONG = "Jarvis couldn't add that. Nothing was changed that Jarvis knows of."
EMAIL_OWN_CARD = "A follow-up email is sent from its own card, not from here."
NOTHING_TO_UNDO = "There is nothing to undo here."
UNDO_TOO_LATE = ("Undo is open for 10 minutes after Jarvis adds something, and that time has passed. "
                 "Remove it yourself where it was added.")
UNDO_NOT_MINE = "That event was already on your calendar, so Jarvis didn't add it and won't remove it."
UNDO_CHANGED = "The event changed since Jarvis added it, so nothing was removed."
UNDO_FAILED = "Jarvis couldn't undo that. Nothing was changed that Jarvis knows of."


# --------------------------------------------------------------------------
# One card
# --------------------------------------------------------------------------

@dataclass
class MeetingCard:
    """One card of a call. ``fields`` are what the card shows (todo: title, due, based_on; calendar: title, start,
    end, guests (the invite's labels), invite (the tick), clash, based_on, invited (how many guests Google was told
    to invite); email: to, subject, body, new, action_id). ``made_id`` is the Google event id or the Notion page id
    it made, ``made_at`` when, ``message`` the plain words of the last problem (a failure or a refused Undo)."""

    id: str
    kind: str
    status: str = STATUS_WAITING
    call_at: float = 0.0
    fields: dict[str, Any] = field(default_factory=dict)
    made_id: str = ""
    made_at: datetime | None = None
    made_stamp: str = field(default="")        # Google's version of the event it made (Undo needs it)
    send_updates: str = ""                     # the insert's own sendUpdates policy (Undo uses the same)
    message: str = ""

    def __repr__(self) -> str:
        return f"MeetingCard({self.id}, {self.kind}, {self.status})"

    @property
    def title(self) -> str:
        return str(self.fields.get("title") or self.fields.get("subject") or "")

    @property
    def start(self) -> datetime | None:
        return _moment(self.fields.get("start"))

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "status": self.status, "call_at": round(float(self.call_at), 1),
                "fields": dict(self.fields), "made_id": self.made_id,
                "made_at": self.made_at.isoformat(timespec="seconds") if self.made_at is not None else "",
                "made_stamp": self.made_stamp, "send_updates": self.send_updates, "message": self.message}

    @classmethod
    def from_json(cls, raw: Any) -> MeetingCard | None:
        if not isinstance(raw, Mapping):
            return None
        card_id, kind, status = raw.get("id"), raw.get("kind"), raw.get("status")
        if not isinstance(card_id, str) or not card_id or kind not in KINDS or status not in STATUSES:
            return None
        fields = raw.get("fields")
        try:
            call_at = max(0.0, float(raw.get("call_at") or 0.0))
        except (TypeError, ValueError):
            call_at = 0.0
        made_at = _moment(raw.get("made_at"))
        return cls(card_id, kind, status, call_at, dict(fields) if isinstance(fields, Mapping) else {},
                   str(raw.get("made_id") or ""), made_at, str(raw.get("made_stamp") or ""),
                   str(raw.get("send_updates") or ""), str(raw.get("message") or ""))


def _moment(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _day(value: Any) -> date | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def card_id_for(meeting_id: str, kind: str, title: str, start: datetime | None) -> str:
    """A card's id, the same for the same card in one meeting: a hash of the meeting id, the kind, the title (case and
    spacing aside) and the start."""
    name = " ".join(str(title).casefold().split())
    first = start.isoformat(timespec="minutes") if start is not None else ""
    return hashlib.sha1(f"meeting-card\x1f{meeting_id}\x1f{kind}\x1f{name}\x1f{first}".encode("utf-8")).hexdigest()[:16]


def card_from_item(item: mc.LiveItem, meeting_id: str, *, invite: bool = False) -> MeetingCard | None:
    """The card a live item becomes: a to-do or a calendar event. An email_later item is no card (it is only
    remembered for the end summary): None."""
    if item.kind == mc.KIND_TODO:
        fields: dict[str, Any] = {"title": item.title, "due": item.due.isoformat() if item.due else "",
                                  "based_on": item.based_on}
        return MeetingCard(card_id_for(meeting_id, KIND_TODO, item.title, None), KIND_TODO, call_at=item.call_at,
                           fields=fields)
    if item.kind == mc.KIND_CALENDAR and item.start is not None:
        end = item.end
        fields = {"title": item.title, "start": item.start.isoformat(),
                  "end": end.isoformat() if end is not None else "",
                  "guests": list(item.guests), "invite": bool(invite), "clash": bool(item.clash),
                  "based_on": item.based_on, "invited": 0}
        return MeetingCard(card_id_for(meeting_id, KIND_CALENDAR, item.title, item.start), KIND_CALENDAR,
                           call_at=item.call_at, fields=fields)
    return None


# --------------------------------------------------------------------------
# cards.json
# --------------------------------------------------------------------------

def cards_path(folder: Path) -> Path:
    return Path(folder) / CARDS_FILE


def load_cards(folder: Path) -> list[MeetingCard]:
    """The cards saved in the meeting's folder; [] when the file is missing, damaged or of another version (never
    raises; a card that does not read is left out)."""
    try:
        raw = json.loads(cards_path(folder).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return []
    listed = raw.get("cards") if isinstance(raw, Mapping) and raw.get("version") == VERSION else None
    if not isinstance(listed, list):
        return []
    cards: list[MeetingCard] = []
    seen: set[str] = set()
    for entry in listed[:MAX_CARDS]:
        card = MeetingCard.from_json(entry)
        if card is not None and card.id not in seen:
            seen.add(card.id)
            cards.append(card)
    return cards


def save_cards(folder: Path, cards: Sequence[MeetingCard]) -> bool:
    """cards.json, whole or not at all (meetings._write_json). False when it could not be written (one log line)."""
    data = {"version": VERSION, "cards": [card.to_json() for card in cards]}
    try:
        meetings._write_json(cards_path(folder), data)
    except OSError as exc:
        logger.warning("Meeting live: cards.json could not be saved (%s)", type(exc).__name__)
        return False
    return True


# --------------------------------------------------------------------------
# The controller
# --------------------------------------------------------------------------

class MeetingCards:
    """One call's cards. ``checker``: the meeting_watch.LiveChecker (every card's status is told to its ``add_found``);
    ``notion``: a notion_client.NotionClient and ``todo_database`` the id of the To-do's database ([todo]
    notion_database); ``calendar``: the meeting's account's gcal.GoogleCalendar (or a stand-in with create_event and
    undo_create); ``own``: the owner's own addresses; ``labels``: the invite's guests (meeting_summary.guest_labels);
    ``history`` / ``trusted_domains``: what makes a recipient NEW (recipients.review). ``keep``, ``undo`` and the
    email cards block on the network: a worker thread runs them."""

    def __init__(self, meeting_id: str, folder: Path, *, checker: Any = None, notion: Any = None,
                 calendar: Any = None, todo_database: str = "", wall: Callable[[], datetime] = datetime.now,
                 own: Collection[str] = (), labels: Mapping[str, ms.MeetingGuest] | None = None,
                 history: recipients.RecipientHistory | None = None, trusted_domains: Sequence[str] = ()) -> None:
        self.meeting_id = meeting_id
        self.folder = Path(folder)
        self.checker = checker
        self.notion = notion
        self.calendar = calendar
        self.todo_database = todo_database
        self._wall = wall
        self.own = tuple(own)
        self.labels: Mapping[str, ms.MeetingGuest] = dict(labels or {})
        self.history = history
        self.trusted_domains = tuple(trusted_domains)
        self._lock = threading.RLock()
        self._busy: set[str] = set()
        self._cards: dict[str, MeetingCard] = {card.id: card for card in load_cards(self.folder)}
        self._actions: dict[str, Any] = {}
        self._reviews: dict[str, recipients.RecipientReview] = {}

    def __repr__(self) -> str:
        return f"MeetingCards({self.meeting_id}, {len(self._cards)} card(s))"

    # ---- what is there -------------------------------------------------------------------------

    def cards(self) -> list[MeetingCard]:
        with self._lock:
            return list(self._cards.values())

    def get(self, card_id: str) -> MeetingCard | None:
        with self._lock:
            return self._cards.get(card_id)

    def found(self) -> list[mc.FoundCard]:
        """The cards of the call as the final pass is given them (meeting_check.FoundCard: kind, title, status,
        start), in the order they were found."""
        with self._lock:
            return [mc.FoundCard(card.kind, card.title, card.status, card.start) for card in self._cards.values()]

    def email_action(self, card_id: str) -> Any:
        """The existing follow-up approval card (actions.ProposedAction) behind an email card, or None (it is only
        in memory: a card read back from cards.json has none)."""
        with self._lock:
            return self._actions.get(card_id)

    def email_review(self, card_id: str) -> recipients.RecipientReview | None:
        """Who an email card goes to and which of them are NEW (their tick is on the existing card)."""
        with self._lock:
            return self._reviews.get(card_id)

    # ---- found during the call -----------------------------------------------------------------

    def add(self, item: mc.LiveItem, *, invite: bool = False) -> MeetingCard | None:
        """A live item as a waiting card (the same card again: the one that is there). None for an email_later
        item: it is no card, the end summary has it."""
        made = card_from_item(item, self.meeting_id, invite=invite)
        if made is None:
            return None
        with self._lock:
            card = self._cards.get(made.id)
            if card is not None:
                return card
            if len(self._cards) >= MAX_CARDS:
                return None
            self._cards[made.id] = made
            self._save()
        self._tell(made)
        self._log(made)
        return made

    # ---- the owner's clicks --------------------------------------------------------------------

    def keep(self, card_id: str, *, invite: bool = False) -> MeetingCard | None:
        """The owner's click on a waiting (or failed) card: make what it says. ``invite`` is the calendar card's
        "Invite <guest> too" tick (off by default). Returns the card with its new status (kept, or failed with a plain
        ``message``); a card already kept is returned as it is (nothing is made twice); None for an unknown id."""
        with self._lock:
            card = self._cards.get(card_id)
            if card is None:
                return None
            if card.kind == KIND_EMAIL:
                card.message = EMAIL_OWN_CARD
                return card
            if card.status not in (STATUS_WAITING, STATUS_FAILED) or card_id in self._busy:
                return card
            self._busy.add(card_id)
        try:
            if card.kind == KIND_TODO:
                self._make_todo(card)
            else:
                self._make_event(card, invite)
        except Exception as exc:  # noqa: BLE001 - whatever goes wrong becomes the card's plain message
            card.status = STATUS_FAILED
            card.message = _plain_failure(exc)
            logger.warning("Meeting live %s: card %s kind=%s failed (%s)", self.meeting_id, card.id, card.kind,
                           type(exc).__name__)
        else:
            card.status = STATUS_KEPT
            card.message = ""
            self._log(card)
        finally:
            with self._lock:
                self._busy.discard(card_id)
                self._save()
        self._tell(card)
        return card

    def can_keep_auto(self, card: MeetingCard) -> bool:
        """The card may be kept on its own: a waiting to-do with Notion and its database set up, or an own-calendar hold
        (never one that clashes with a busy time, or that starts before now) with the calendar set up; not tried before."""
        if card.status != STATUS_WAITING or card.fields.get("auto") or card.id in self._busy:
            return False
        if card.kind == KIND_TODO:
            return self.notion is not None and bool(self.todo_database)
        if card.kind != KIND_CALENDAR or self.calendar is None or card.fields.get("clash") is True:
            return False
        start = card.start
        if start is None:
            return False
        try:
            return start.replace(tzinfo=None) >= self._wall().replace(tzinfo=None)
        except (OverflowError, TypeError, ValueError):
            return False

    def keep_auto(self, card_id: str) -> MeetingCard | None:
        """Keep a waiting to-do or hold on its own (``can_keep_auto``): ``keep`` with no invite. It is tried once
        (``fields["auto"]``). When it does not go, the card is waiting again with no message: the owner's click is
        as it was. Returns the card; None for an unknown id."""
        with self._lock:
            card = self._cards.get(card_id)
            if card is None or not self.can_keep_auto(card):
                return card
            card.fields["auto"] = "tried"
        self.keep(card_id, invite=False)
        with self._lock:
            if card.status == STATUS_FAILED:
                card.status = STATUS_WAITING
                card.message = ""
                self._save()
            elif card.status == STATUS_KEPT:
                card.fields["auto"] = "kept"
                self._save()
        self._tell(card)
        return card

    def undo(self, card_id: str) -> MeetingCard | None:
        """The owner's click on Undo of a kept card, within 10 minutes of what it made: the Notion row is archived,
        the Google event is deleted with the same sendUpdates its insert used. Later (or for something Jarvis did
        not make) it is refused: the status stays and ``message`` says why. Returns the card; None for an unknown
        id."""
        with self._lock:
            card = self._cards.get(card_id)
            if card is None:
                return None
            if card.status != STATUS_KEPT or not card.made_id or card_id in self._busy:
                card.message = NOTHING_TO_UNDO
                return card
            if card.fields.get("existed") is True:
                card.message = UNDO_NOT_MINE
                return card
            if not self._within_window(card):
                card.message = UNDO_TOO_LATE
                self._save()
                return card
            self._busy.add(card_id)
        try:
            if card.kind == KIND_TODO:
                self._unmake_todo(card)
            else:
                self._unmake_event(card)
        except Exception as exc:  # noqa: BLE001 - the card stays kept; the message says what happened
            card.message = _undo_failure(exc)
            logger.warning("Meeting live %s: card %s kind=%s undo failed (%s)", self.meeting_id, card.id, card.kind,
                           type(exc).__name__)
        else:
            card.status = STATUS_UNDONE
            card.message = ""
            self._log(card)
        finally:
            with self._lock:
                self._busy.discard(card_id)
                self._save()
        self._tell(card)
        return card

    def not_this(self, card_id: str) -> MeetingCard | None:
        """The owner's click on "Not this": the card is dismissed (a waiting or failed one) and the live checker is
        told, so the next checks never propose it again. Returns the card; None for an unknown id."""
        with self._lock:
            card = self._cards.get(card_id)
            if card is None:
                return None
            if card.status not in (STATUS_WAITING, STATUS_FAILED) or card_id in self._busy:
                return card
            card.status = STATUS_NOT_THIS
            card.message = ""
            self._save()
        self._tell(card)
        self._log(card)
        return card

    # ---- the end: the follow-up emails ---------------------------------------------------------

    def email_cards(self, summary: Any, *, alias: str, aliases: Collection[str], can_send: bool = True,
                    now: datetime, link_hosts: Sequence[str] = (), page_ids: Collection[str] = (),
                    call_at: float = 0.0) -> list[MeetingCard]:
        """The follow-up emails of the end summary as cards of kind "email" (waiting), through the existing
        meeting_summary.followup_cards: guests of the invite only (on the same invite as the owner: ``invited``, so no
        NEW RECIPIENT tick), 3 at most, never the owner's own address; ``email_review`` is what the card shows. A draft the
        checks refuse is no card. NOTHING IS SENT HERE: sending stays the existing card's click (``email_action``).
        The same summary again gives the same cards, not new ones."""
        made = ms.followup_cards(summary, self.labels, alias=alias, aliases=aliases, own=self.own, can_send=can_send,
                                 now=now, link_hosts=link_hosts, page_ids=page_ids, meeting_id=self.meeting_id)
        sender = self.own[0] if self.own else ""
        result: list[MeetingCard] = []
        refused = 0
        for action in made.cards:
            if action.error:
                refused += 1
                continue
            review = recipients.review(action.recipients(), action.cc(), own=sender, account=alias,
                                       trusted_domains=self.trusted_domains, history=self.history,
                                       unverified=action.unverified, invited=action.invited)
            with self._lock:
                card = self._cards.get(action.id)
                if card is None:
                    card = MeetingCard(action.id, KIND_EMAIL, call_at=call_at, fields={
                        "to": list(action.recipients()), "subject": action.field("subject"), "body": action.body,
                        "new": list(review.new), "action_id": action.id})
                    self._cards[card.id] = card
                    created = True
                else:
                    created = False
                    if card.status == STATUS_WAITING:
                        card.fields["new"] = list(review.new)      # what is NEW can change (a send since)
                self._actions[card.id] = action
                self._reviews[card.id] = review
            if created:
                self._log(card)
            result.append(card)
        with self._lock:
            self._save()
        if refused:
            logger.info("Meeting live %s: %d follow-up draft(s) refused by the checks", self.meeting_id, refused)
        return result

    # ---- making and unmaking -------------------------------------------------------------------

    def _make_todo(self, card: MeetingCard) -> None:
        if self.notion is None:
            raise _Plain(NO_NOTION)
        if not self.todo_database:
            raise _Plain(NO_DATABASE)
        page = self.notion.create_page(self.todo_database, todo_properties(card.fields))
        page_id = page.get("id") if isinstance(page, Mapping) else None
        if not isinstance(page_id, str) or not page_id:
            raise _Plain(NOTION_UNSURE)
        card.made_id = page_id
        card.made_at = self._wall()

    def _unmake_todo(self, card: MeetingCard) -> None:
        if self.notion is None:
            raise _Plain(NO_NOTION)
        self.notion.archive_page(card.made_id)

    def _invite_addresses(self, card: MeetingCard) -> list[str]:
        """The addresses of the invite's guests this card names (by label), each once, never one of the owner's own."""
        found: list[str] = []
        for label in card.fields.get("guests") or ():
            guest = self.labels.get(label)
            if guest is None or not guest.address:
                continue
            if any(recipients.same_mailbox(guest.address, mine) for mine in self.own):
                continue
            if not any(recipients.same_mailbox(guest.address, old) for old in found):
                found.append(guest.address)
        return found

    def _make_event(self, card: MeetingCard, invite: bool) -> None:
        if self.calendar is None:
            raise _Plain(NO_CALENDAR)
        start, end = _moment(card.fields.get("start")), _moment(card.fields.get("end"))
        if start is None:
            raise _Plain(SOMETHING_WRONG)
        title = str(card.fields.get("title") or "")
        action = actions.make_calendar(title, start=start, end=end, raw=f"Calendar: {title}")
        guests = self._invite_addresses(card) if invite else []
        updates = SEND_ALL if guests else SEND_NONE
        # The tick is the only way a guest is ever invited; without it the insert says "none" outright.
        created = self.calendar.create_event(action, interactive=False, footer=EVENT_FOOTER, attendees=guests,
                                             send_updates=updates)
        card.fields["invite"] = bool(invite)
        existed = bool(getattr(created, "existed", False))
        card.fields["existed"] = existed
        card.fields["invited"] = 0 if existed else len(guests)       # an event already there got no new guests
        card.send_updates = SEND_NONE if existed else updates
        card.made_id = str(getattr(created, "event_id", "") or "")
        card.made_stamp = str(getattr(created, "stamp", "") or "")
        card.made_at = self._wall()

    def _unmake_event(self, card: MeetingCard) -> None:
        if self.calendar is None:
            raise _Plain(NO_CALENDAR)
        # Same sendUpdates as the insert. With the tick on that is "all": deleting an event as its organizer with
        # sendUpdates "all" makes Google send each invited guest its cancellation notice (a "Cancelled" email, and the
        # event leaves the guest's calendar). With the tick off it is "none": nobody was invited, nobody is told.
        self.calendar.undo_create(card.made_id, stamp=card.made_stamp, send_updates=card.send_updates or SEND_NONE)

    def _within_window(self, card: MeetingCard) -> bool:
        if card.made_at is None:
            return False
        try:
            return 0.0 <= self._wall().timestamp() - card.made_at.timestamp() <= UNDO_WINDOW_S
        except (OverflowError, OSError, ValueError):
            return False

    # ---- bookkeeping ---------------------------------------------------------------------------

    def _save(self) -> None:
        save_cards(self.folder, list(self._cards.values()))

    def _tell(self, card: MeetingCard) -> None:
        """The live checker hears every status, so a card is never proposed again (email cards come after the
        call: the live checks do not know them)."""
        if self.checker is None or card.kind == KIND_EMAIL:
            return
        try:
            self.checker.add_found(card.kind, card.title, card.status, card.start)
        except Exception as exc:  # noqa: BLE001 - the card still stands
            logger.warning("Meeting live %s: the live checker could not be told (%s)", self.meeting_id,
                           type(exc).__name__)

    def _log(self, card: MeetingCard) -> None:
        logger.info("Meeting live %s: card %s kind=%s status=%s", self.meeting_id, card.id, card.kind, card.status)


# --------------------------------------------------------------------------
# What goes to Notion, and the plain words of a failure
# --------------------------------------------------------------------------

def todo_properties(fields: Mapping[str, Any]) -> dict[str, Any]:
    """The properties of a new row of the To-do's database: Name (the title), Due date (when there is one) and Status
    "Not started" (the property names are todo_notion.PROPS; nothing else is sent)."""
    props = todo_notion.PROPS
    properties: dict[str, Any] = {
        props["title"]: {"title": [{"text": {"content": str(fields.get("title") or "")[:todo_notion.TITLE_CAP]}}]},
        props["status"]: {"status": {"name": todo_notion.STATUS_NOT_STARTED}},
    }
    due = _day(fields.get("due"))
    if due is not None:
        properties[props["due"]] = {"date": {"start": due.isoformat()}}
    return properties


class _Plain(Exception):
    """A problem whose message is already plain words for the card."""


def _plain_failure(exc: BaseException) -> str:
    if isinstance(exc, _Plain):
        return str(exc)
    if isinstance(exc, NotionCapabilityError):
        return str(exc)
    if isinstance(exc, NotionAuthError):
        return NOT_SHARED
    if isinstance(exc, NotionError):
        return NOTION_UNSURE
    if isinstance(exc, gcal.CalendarUnknownOutcome):
        return CALENDAR_UNSURE
    if isinstance(exc, gcal.CalendarError):
        return str(exc) or SOMETHING_WRONG          # gcal's messages are safe to show: never a title or a guest
    return SOMETHING_WRONG


def _undo_failure(exc: BaseException) -> str:
    if isinstance(exc, _Plain):
        return str(exc)
    if isinstance(exc, NotionCapabilityError):
        return str(exc)
    if isinstance(exc, gcal.EventChanged):
        return UNDO_CHANGED
    if isinstance(exc, gcal.CalendarError) and not isinstance(exc, gcal.CalendarUnknownOutcome):
        return str(exc) or UNDO_FAILED
    return UNDO_FAILED


__all__ = ["CARDS_FILE", "EVENT_FOOTER", "KIND_CALENDAR", "KIND_EMAIL", "KIND_TODO", "MeetingCard", "MeetingCards",
           "STATUS_FAILED", "STATUS_KEPT", "STATUS_NOT_THIS", "STATUS_UNDONE", "STATUS_WAITING", "UNDO_WINDOW_S",
           "card_from_item", "card_id_for", "load_cards", "save_cards", "todo_properties"]
