"""To-dos go onto the owner's Notion list at once (the "less friction" work, part 1; no Qt, standard library + Jarvis's
own modules).

The owner approved 22 of 22 to-do cards, and a to-do card added nothing anywhere ("Done" only marked the card). Under
the rule in autonomy.py (own stuff + undoable = done at once, said, with Undo) a to-do that Jarvis proposes - the
briefing's, Ask's, a capture's, a standing agent's or rule's - now becomes a row of the Notion to-do database
(``[todo] notion_database``) as soon as it is proposed:

    row      Name, Due date (when the to-do has one) and Status "Not started" (``meeting_cards.todo_properties``, the
             live meeting helper's row: property names are todo_notion.PROPS; nothing else is sent).
    line     where the card would have been the card shows "Added to your to-dos" with Undo (the ADDED state of an
             approval card). Undo archives the page (Notion's trash) and works for 24 hours (UNDO_WINDOW_S).
    twice    the briefing proposes the same list many times, so a to-do is added once: the ledger below keeps its source
             key (the card's id), and a to-do whose title (case, punctuation and a lead word like "DUE:" aside) is that of
             an open row of the cached Notion list, or of a row Jarvis added, is not added again and shows no card.
             The cache holds only the rows the To-dos frame can show (todo_notion.parse_results): an undated row that is
             not In progress is not in it, so only the ledger knows such a row of Jarvis's own.
    card     if Notion is not set up, refuses (401, 403, 404: "Insert content" is not on yet) or cannot be reached, the
             card stays exactly as before and one log line says the kind and the HTTP status.
    block    a to-do with a time block also gets its row; its card and "Add block" are left as they are (the calendar
             is a later part).
    web      a research to-do (``web``: it carries a source's link) keeps its card: the row would lose the link.

THE LEDGER ``todo_auto.json`` (the app's data folder): {"version": 1, "database": <id>, "entries": {source key: {"page":
page id, "at": ISO time, "title": normalised title, "undone": bool}}}. A file of another database than the one set is
ignored whole. An entry the owner undid stays (so the same to-do is never added again behind their back; its card ends
as a decline, stamped UNDONE: ui._ta_undone); entries older than KEEP_DAYS go.

Logs: ids, kinds, counts and HTTP statuses only; never a title, a page id, the database id or the token.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import actions, agenda, atomic, todo_notion
from .meeting_cards import todo_properties
from .notion_client import NotionAuthError, NotionClient, NotionError

logger = logging.getLogger(__name__)

LEDGER_FILE = "todo_auto.json"
VERSION = 1
UNDO_WINDOW_S = 24 * 3600.0          # Undo archives the row for this long after Jarvis added it
KEEP_DAYS = 90                       # a ledger entry is forgotten after this
MAX_ENTRIES = 1000
BATCH_MAX = 30                       # rows added by one worker run (the rest follows when it is done)
TODO_ADDED_TEXT = actions.TODO_ADDED_TEXT
TODO_UNDONE_TEXT = "Undone - removed from your to-dos."
TODO_UNDO_FAILED_TEXT = "Couldn't remove it from your to-dos ({reason})."

# What became of an attempt (``Result.outcome``).
CREATED, REFUSED, FAILED = "created", "refused", "failed"
ARCHIVED = "archived"

# What the app does with a to-do card (``decide``).
SHOW = "show"            # leave the card as it is (the old behaviour)
CREATE = "create"        # add the row now; the card stays hidden until it is done (or falls back)
CREATE_KEEP = "create+keep"   # add the row now; the card (it has a time block) stays as it is
WAIT = "wait"            # the row is being added: no card
HIDE = "hide"            # already on the list (an open row, or Jarvis's own, past its Undo): no card
ADDED = "added"          # Jarvis added it within the last 24 h: the card shows "Added to your to-dos" with Undo

_WORDS = re.compile(r"[\W_]+", re.UNICODE)


def title_key(title: object) -> str:
    """A title as it is compared: lead word ("DUE:") off, case, punctuation and spacing ignored. "" for no words."""
    return " ".join(_WORDS.sub(" ", agenda.strip_lead(str(title or "")).casefold()).split())


def _aware(moment: datetime) -> datetime:
    return moment if moment.utcoffset() is not None else moment.astimezone()


# --------------------------------------------------------------------------
# The ledger
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Entry:
    key: str                 # the card's id
    page_id: str             # the Notion page Jarvis added (32 hex)
    at: datetime             # when
    title: str               # title_key of the to-do
    undone: bool = False

    def live(self, now: datetime) -> bool:
        """Added by Jarvis, not undone, and still inside the Undo window."""
        return not self.undone and timedelta(0) <= _aware(now) - _aware(self.at) <= timedelta(seconds=UNDO_WINDOW_S)

    def remaining(self, now: datetime) -> float:
        """Seconds of Undo left (0 when none)."""
        if self.undone:
            return 0.0
        return max(0.0, UNDO_WINDOW_S - (_aware(now) - _aware(self.at)).total_seconds())


class Ledger:
    """Source key -> the row Jarvis added for it. Used on the app's thread only."""

    def __init__(self, directory: Path, database: str) -> None:
        self.path = Path(directory) / LEDGER_FILE
        self.database = todo_notion._page_id(database)   # noqa: SLF001 - the one normaliser of a database id
        self.entries: dict[str, Entry] = {}
        self._load()

    def get(self, key: str) -> Entry | None:
        return self.entries.get(key)

    def record(self, key: str, page_id: str, title: object, now: datetime) -> Entry:
        entry = Entry(key, page_id, _aware(now), title_key(title))
        self.entries[key] = entry
        self._trim(now)
        self._save()
        return entry

    def mark_undone(self, key: str) -> None:
        entry = self.entries.get(key)
        if entry is not None and not entry.undone:
            self.entries[key] = Entry(entry.key, entry.page_id, entry.at, entry.title, True)
            self._save()

    def titles(self) -> frozenset[str]:
        """The titles of the rows Jarvis added and the owner did not undo."""
        return frozenset(entry.title for entry in self.entries.values() if not entry.undone and entry.title)

    def _trim(self, now: datetime) -> None:
        cutoff = _aware(now) - timedelta(days=KEEP_DAYS)
        for key in [k for k, entry in self.entries.items() if entry.at < cutoff]:
            del self.entries[key]
        if len(self.entries) > MAX_ENTRIES:
            for entry in sorted(self.entries.values(), key=lambda e: e.at)[:len(self.entries) - MAX_ENTRIES]:
                del self.entries[entry.key]

    def _load(self) -> None:
        try:
            text = self.path.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            return
        except (OSError, UnicodeError) as exc:
            logger.warning("Could not read %s (%s); it is ignored", LEDGER_FILE, type(exc).__name__)
            return
        try:
            data = json.loads(text)
        except (ValueError, RecursionError, MemoryError):
            logger.warning("%s is not valid JSON; it is ignored", LEDGER_FILE)
            return
        if not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("entries"), dict):
            logger.warning("%s is not a file of this version; it is ignored", LEDGER_FILE)
            return
        if not self.database or todo_notion._page_id(data.get("database")) != self.database:   # noqa: SLF001
            logger.info("%s is of another to-do database than the one set; it is ignored", LEDGER_FILE)
            return
        for key, item in data["entries"].items():
            if not isinstance(key, str) or not isinstance(item, dict):
                continue
            page_id = todo_notion._page_id(item.get("page"))   # noqa: SLF001
            try:
                at = _aware(datetime.fromisoformat(item["at"]))
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
            title = item.get("title")
            if page_id:
                self.entries[key] = Entry(key, page_id, at, title if isinstance(title, str) else "",
                                          item.get("undone") is True)

    def _save(self) -> bool:
        body = {key: {"page": e.page_id, "at": e.at.isoformat(timespec="seconds"), "title": e.title, "undone": e.undone}
                for key, e in self.entries.items()}
        text = json.dumps({"version": VERSION, "database": self.database, "entries": body}, ensure_ascii=True, indent=1,
                          sort_keys=True) + "\n"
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
            logger.warning("Could not save %s (%s); it is kept for this run only", LEDGER_FILE,
                           exc.strerror or type(exc).__name__)
            return False
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass


# --------------------------------------------------------------------------
# Which cards, and what to do with each
# --------------------------------------------------------------------------

def eligible(action: Any) -> bool:
    """A to-do card Jarvis may add by itself: a decidable, error-free Todo that is not a web research card."""
    return (getattr(action, "kind", "") == actions.TODO and bool(getattr(action, "decidable", False))
            and not getattr(action, "error", "") and not getattr(action, "web", False))


def has_block(action: Any) -> bool:
    return getattr(action, "start", None) is not None and getattr(action, "end", None) is not None


def due_of(action: Any) -> date | None:
    """The to-do's due day (a date, or the day of a due with a time)."""
    try:
        value = action.due()
    except Exception:  # noqa: BLE001 - an odd line: no due
        return None
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


def decide(action: Any, *, ledger: Ledger, open_titles: Collection[str], now: datetime, in_flight: Collection[str],
           failed: Collection[str], decided: bool, edited: bool) -> str:
    """What to do with this to-do card (one of SHOW, CREATE, CREATE_KEEP, WAIT, HIDE, ADDED). The caller has asked
    ``autonomy.allowed`` and that Notion is set up. ``decided``: the owner already answered the card; ``edited``: its
    Edit dialog changed it; ``failed``: ids whose adding fell back to the card; ``in_flight``: ids being added now."""
    if not eligible(action):
        return SHOW
    key = action.id
    entry = ledger.get(key)
    block = has_block(action)
    if entry is not None:
        if entry.undone:
            return SHOW                                  # the owner took it back: its card (declined, UNDONE) as it is
        if block:
            return SHOW                                  # (its row is in; the card and Add block are as they were)
        if entry.live(now):
            return ADDED
        return HIDE                                      # past its Undo: on the list, nothing left to say
    if key in in_flight:
        return SHOW if block else WAIT
    if key in failed or decided or edited:
        return SHOW
    mine = title_key(action.title)
    if not mine:
        return SHOW
    if mine in open_titles or mine in ledger.titles():
        return SHOW if block else HIDE
    return CREATE_KEEP if block else CREATE


def open_titles(rows: Iterable[todo_notion.NotionTodo]) -> frozenset[str]:
    """The titles of the open rows of the cached Notion list."""
    return frozenset(key for row in rows if not row.done for key in (title_key(row.title),) if key)


# --------------------------------------------------------------------------
# The worker's part (a thread of its own: no store, no Qt)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Result:
    outcome: str                  # CREATED, REFUSED, FAILED (adding) or ARCHIVED, REFUSED, FAILED (Undo)
    page_id: str = ""             # CREATED: the new row
    kind: str = ""                # what went wrong, an exception class name ("" when nothing did)
    status: int | None = None     # the HTTP status of the failure, when it had one
    due: date | None = None       # CREATED: the row's due day (for the To-dos frame)
    title: str = ""               # CREATED: the row's title as sent (memory only, never logged)


@dataclass(frozen=True)
class UndoRecord:
    """What an Undo of a to-do Jarvis added reverses: that Notion page (the ``record`` of ui._UndoOffer)."""

    page_id: str


def create(client: NotionClient, database: str, title: str, due: date | None) -> Result:
    """Add one row (POST pages: Name, Due date when there is one, Status "Not started"). Never raises.
    REFUSED: 401, 403 (no "Insert content"), 404 (not shared) or a missing token - trying again changes nothing until
    the owner fixes it; FAILED: offline, a timeout, 429, 5xx, an odd answer."""
    sent = str(title or "")[:todo_notion.TITLE_CAP]
    fields = {"title": sent, "due": due.isoformat() if due is not None else ""}
    try:
        page = client.create_page(database, todo_properties(fields))
    except NotionAuthError as exc:
        return Result(REFUSED, kind=type(exc).__name__, status=exc.status)
    except NotionError as exc:
        return Result(FAILED, kind=type(exc).__name__, status=exc.status)
    except Exception as exc:  # noqa: BLE001 - a write that can't be made is only reported
        return Result(FAILED, kind=type(exc).__name__)
    page_id = todo_notion._page_id(page.get("id") if isinstance(page, Mapping) else None)   # noqa: SLF001
    if not page_id:
        return Result(FAILED, kind="NoPageId")
    return Result(CREATED, page_id=page_id, due=due, title=sent)


def archive(client: NotionClient, page_id: str) -> Result:
    """The Undo of a row Jarvis added: PATCH archived. Never raises. A page Notion no longer has (404) or a refusal is
    REFUSED (nothing more to do; the card says so); offline and the like FAILED (the Undo reads Retry)."""
    try:
        client.archive_page(page_id)
    except NotionAuthError as exc:
        return Result(REFUSED, kind=type(exc).__name__, status=exc.status)
    except NotionError as exc:
        return Result(FAILED, kind=type(exc).__name__, status=exc.status)
    except Exception as exc:  # noqa: BLE001
        return Result(FAILED, kind=type(exc).__name__)
    return Result(ARCHIVED)


def log_fallback(result: Result) -> None:
    """The one line when a to-do could not be added and its card stays: the kind and the HTTP status only."""
    logger.info("To-do not added automatically; its card stays (%s, status %s)", result.kind or result.outcome,
                result.status if result.status is not None else "-")
