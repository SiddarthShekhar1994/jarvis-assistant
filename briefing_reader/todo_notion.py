"""The owner's Notion to-do database as the To-dos frame's list (PLAN-todo part 2; no Qt, standard library only).

``[todo] notion_database`` (config.toml; "" = off, everything as before) names a Notion database the owner shared with
Jarvis's integration. While it is set:

READ     ``query_body()`` is the one POST databases/{id}/query (a read in Notion's API): rows whose Status is not Done,
         by Due date ascending, page after page. ``parse_results`` turns the rows into ``NotionTodo`` (a row with no
         ARCHIVE in its Year; its Type select, when the database has one, is ``kind``, and ``do_date_only`` says the
         date is the To Do Date, the row having no Due date: career.py reads both); ``visible`` keeps those due from
         PAST_DAYS ago to AHEAD_DAYS ahead (the due date, else the To Do Date) and the undated ones In progress, in
         ``today_first`` order (the owner's choice, 2026-11-30): today's, then the last week's overdue (newest first),
         then the coming ones by date, then the undated. A property that is missing or renamed only leaves its field
         out and is counted in one log line; a row never raises.
CACHE    the last good read is kept in ``todo_notion.json`` (``TodoNotionStore``); with Notion out of reach the frame
         shows it, and its "as of" is that read's time. Both files carry the database's id (normalized): a file of
         another database than ``[todo] notion_database`` now names is ignored whole (one log line, no id), so a change
         of database never writes to, or shows rows of, the old one.
TICK     ``TodoNotionStore.tick`` marks a row Done (or, an un-tick, back to the status it had) here at once and puts the
         change in the outbox (``todo_notion_outbox.json``). ``sync`` is what a worker thread runs: it sends the outbox,
         each as PATCH pages/{id} with ONLY ``{"properties": {"Status": {"status": {"name": ...}}}}``, then (when asked)
         reads the database. 401, 403, 404 and the validation errors 400 and 422 drop that change and the row goes
         back; offline, a timeout, 409, 429 and 5xx keep it, and the row stays done with the badge NOT SAVED until it is
         sent (at the next rescan, or at the app's start). Only a page id the last read or the cache of THIS database
         holds is ever written (an outbox entry for any other is dropped when loaded and refused by ``sync``), and
         nothing but its Status, and nothing without the owner's tick: ``sync`` never creates, deletes or archives a
         page and never writes another property. (Pages are created and archived elsewhere, never by this module's
         sync: todo_auto.py adds a row for a to-do Jarvis proposes, at once and with an Undo that archives it - under
         ``[autonomy] todos`` - and the live meeting helper adds one on the owner's click, meeting_cards.py. Both
         then tell the store with ``add_row`` / ``drop_row``, so the new row shows and ticks like any other.) A row
         with a change still in the outbox stays in the list (open, or done) even when a read no longer returns it
         (its Done write is on its way and the owner un-ticked), until the change is sent.
SOURCE   ``view_of(host)``: what the To-dos frame shows (board.frames.from_todos' ``notion``): the rows and a note code;
         ``replaces`` says the database stands in for the briefing page's and the calendar's deadlines in the FRAME (the
         DEADLINES panel, the day plan and Ask keep theirs). Not shared (401, 403 or 404 for the query): no rows, the
         note "share", the old sources show.

A row's key is ``nt-`` and its page id's 32 hex characters (35 characters; board.protocol.TODO_KEY_CAP is 40).

Logs: counts and kinds only; never a title, a page id, the database id or the token.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from collections.abc import Callable, Container, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import atomic
from .notion_client import NotionAuthError, NotionClient, NotionError

logger = logging.getLogger(__name__)

TODO_NOTION_FILE = "todo_notion.json"
OUTBOX_FILE = "todo_notion_outbox.json"
VERSION = 1
KEY_PREFIX = "nt-"

# The database's property names, in one place (the owner's To-do's database; a renamed one is fixed here).
PROPS = {
    "title": "Name",             # title
    "status": "Status",          # status
    "due": "Due date",           # date
    "do_date": "To Do Date",     # date: the day when there is no due date
    "course_code": "Course code",  # rich text
    "year": "Year",              # multi-select; a row with ARCHIVE in it is left out
}
# Read when present, never required (no "missing" warning without it): the row's Type select ("Career", "Homework", ...).
# career.py makes a Career row with a real Due date a career action the rundown keeps and the nudges remind of.
TYPE_PROP = "Type"
TYPE_CAP = 60
STATUS_DONE = "Done"
STATUS_NOT_STARTED = "Not started"
STATUS_IN_PROGRESS = "In progress"
ARCHIVE = "ARCHIVE"
PAST_DAYS, AHEAD_DAYS = 7, 14        # the window: due from this many days ago to this many days ahead
PAGE_SIZE = 100
KEEP_SLACK_DAYS = 7                  # the cache keeps rows this much beyond the window (a day or two offline)
MAX_ROWS = 600                       # rows kept (the cache and the frame's source); a longer database is cut
MAX_PENDING = 200                    # changes the outbox keeps
STATUS_CAP = 100                     # a status name's length
TITLE_CAP = 300
CODE_CAP = 60

NOTE_UNSAVED, NOTE_SHARE = "unsaved", "share"      # board.protocol.TODO_NOTES (the page holds the words)
OK, REFUSED, FAILED = "ok", "refused", "failed"    # what became of one write
ERROR_UNSHARED, ERROR_OFFLINE = "unshared", "offline"   # what became of the read

_HEX32 = re.compile(r"[0-9a-f]{32}")


# --------------------------------------------------------------------------
# Rows
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class NotionTodo:
    """One row of the database. ``status`` is what the frame shows (a tick changes it at once), ``server`` what Notion
    has as far as is known (the last read, or the last write it took), ``prior`` the status the row had before the owner
    ticked it (an un-tick sets it back). ``due`` is the due date, else the To Do Date."""

    page_id: str                  # 32 lowercase hex
    title: str
    status: str
    due: date | None
    course_code: str = ""
    server: str = ""
    prior: str = ""
    unsaved: bool = False         # done here, not in Notion yet (the badge says NOT SAVED); never kept in a file
    kind: str = ""                # the Type select's name ("Career", "Homework", ...); "" when it has none
    do_date_only: bool = False    # ``due`` is the To Do Date (the row has no Due date): a plan, not a deadline
    created: str = ""             # Notion's created_time (ISO, UTC): when the row was filed ("" unknown)
    looks_done: str = ""          # the day of a mail that shows it done (career_done; "" none): never nagged, never
                                  # marked Done by Jarvis (only the owner's tick does that)

    @property
    def key(self) -> str:
        return KEY_PREFIX + self.page_id

    @property
    def done(self) -> bool:
        return self.status == STATUS_DONE

    @property
    def origin(self) -> str:
        """The status before any tick of the owner's."""
        return self.prior if self.status == STATUS_DONE and self.prior else self.status


@dataclass(frozen=True)
class Parsed:
    rows: tuple[NotionTodo, ...]
    missing: tuple[str, ...]       # the mapping's names (title, due ...) whose property no row had at all
    skipped: int                   # results that were not a readable row, archived (a page or by its Year) or Done
    outside: int = 0               # rows too far from today to ever show (the cache keeps no more than it can show)


def query_body() -> dict[str, Any]:
    """The query (without its start_cursor): Status is not Done, by Due date ascending."""
    return {
        "filter": {"property": PROPS["status"], "status": {"does_not_equal": STATUS_DONE}},
        "sorts": [{"property": PROPS["due"], "direction": "ascending"}],
        "page_size": PAGE_SIZE,
    }


def status_properties(name: str) -> dict[str, Any]:
    """The ONLY properties a write sends: this row's Status."""
    return {PROPS["status"]: {"status": {"name": name}}}


def key_of(page_id: str) -> str:
    return KEY_PREFIX + page_id


def page_id_of(key: object) -> str:
    """The page id inside a row key ("nt-" and 32 hex); "" for any other key."""
    if isinstance(key, str) and key.startswith(KEY_PREFIX) and _HEX32.fullmatch(key[len(KEY_PREFIX):]):
        return key[len(KEY_PREFIX):]
    return ""


def _page_id(value: object) -> str:
    text = value.replace("-", "").lower() if isinstance(value, str) else ""
    return text if _HEX32.fullmatch(text) else ""


def _property(page: Mapping[str, Any], field: str) -> Mapping[str, Any] | None:
    props = page.get("properties")
    value = props.get(PROPS[field]) if isinstance(props, Mapping) else None
    return value if isinstance(value, Mapping) else None


def _plain(items: object) -> str:
    if not isinstance(items, list):
        return ""
    parts = [item.get("plain_text") for item in items if isinstance(item, Mapping)]
    return " ".join("".join(part for part in parts if isinstance(part, str)).split())


def _day(value: object) -> date | None:
    """The day of a Notion date's start ("2026-10-09" or "2026-10-09T15:00:00.000-07:00"): the day as it is written."""
    if not isinstance(value, Mapping):
        return None
    start = value.get("start")
    try:
        return date.fromisoformat(start[:10]) if isinstance(start, str) else None
    except ValueError:
        return None


def parse_results(results: Iterable[Any], today: date | None = None) -> Parsed:
    """The rows of a query's results (see the module doc). Defensive: a property that is missing or not the kind
    expected leaves its field empty; a result with no page id, an archived page, a row with ARCHIVE in its Year or one
    that is Done is skipped. ``missing`` names the fields no row had a property for. With ``today``, a row due more than
    KEEP_SLACK_DAYS outside the window (and a row undated and not In progress) is left out too: no day could show it."""
    rows: list[NotionTodo] = []
    seen: dict[str, int] = {}
    skipped = outside = 0
    if today is not None:
        low = today - timedelta(days=PAST_DAYS + KEEP_SLACK_DAYS)
        high = today + timedelta(days=AHEAD_DAYS + KEEP_SLACK_DAYS)
    for page in results or ():
        page_id = _page_id(page.get("id")) if isinstance(page, Mapping) else ""
        if not page_id or page.get("archived") is True or page.get("in_trash") is True:
            skipped += 1
            continue
        found: dict[str, Mapping[str, Any] | None] = {field: _property(page, field) for field in PROPS}
        for field, value in found.items():
            seen[field] = seen.get(field, 0) + (1 if value is not None else 0)
        year = found["year"].get("multi_select") if found["year"] else None
        names = [item.get("name") for item in year if isinstance(item, Mapping)] if isinstance(year, list) else []
        if any(isinstance(name, str) and name.strip().casefold() == ARCHIVE.casefold() for name in names):
            skipped += 1
            continue
        status = found["status"].get("status") if found["status"] else None
        name = status.get("name") if isinstance(status, Mapping) else None
        status_name = " ".join(name.split())[:STATUS_CAP] if isinstance(name, str) else ""
        if status_name == STATUS_DONE:
            skipped += 1
            continue
        due = _day(found["due"].get("date")) if found["due"] else None
        if due is None and found["do_date"]:
            due = _day(found["do_date"].get("date"))
        title = _plain(found["title"].get("title")) if found["title"] else ""
        code = _plain(found["course_code"].get("rich_text")) if found["course_code"] else ""
        has_due = found["due"] is not None and _day(found["due"].get("date")) is not None   # (not the To Do Date)
        props = page.get("properties")
        type_value = props.get(TYPE_PROP) if isinstance(props, Mapping) else None
        type_select = type_value.get("select") if isinstance(type_value, Mapping) else None
        type_name = type_select.get("name") if isinstance(type_select, Mapping) else None
        kind = " ".join(type_name.split())[:TYPE_CAP] if isinstance(type_name, str) else ""
        if today is not None and not (low <= due <= high if due is not None else status_name == STATUS_IN_PROGRESS):
            outside += 1
            continue
        created = page.get("created_time")
        rows.append(NotionTodo(page_id, title[:TITLE_CAP], status_name, due, code[:CODE_CAP], server=status_name,
                               kind=kind, do_date_only=due is not None and not has_due,
                               created=created[:40] if isinstance(created, str) else ""))
        if len(rows) >= MAX_ROWS:
            break
    count = len(rows) + skipped + outside
    missing = tuple(field for field in PROPS if count and not seen.get(field))
    return Parsed(tuple(rows), missing, skipped, outside)


def today_first(day: date | None, today: date) -> tuple[int, int]:
    """A sort key for a to-do's day: today's first, then the overdue (the newest first), then the coming ones by date,
    then the undated (the owner's order, 2026-11-30)."""
    if day is None:
        return (3, 0)
    if day == today:
        return (0, 0)
    if day < today:
        return (1, -day.toordinal())
    return (2, day.toordinal())


def visible(rows: Iterable[NotionTodo], today: date) -> list[NotionTodo]:
    """The rows the frame shows: due from PAST_DAYS ago to AHEAD_DAYS ahead, or undated and In progress; in
    ``today_first`` order."""
    low, high = today - timedelta(days=PAST_DAYS), today + timedelta(days=AHEAD_DAYS)
    kept = [row for row in rows
            if (row.due is not None and low <= row.due <= high) or (row.due is None and row.origin == STATUS_IN_PROGRESS)]
    kept.sort(key=lambda row: (today_first(row.due, today), row.title.casefold(), row.page_id))
    return kept


# --------------------------------------------------------------------------
# The files
# --------------------------------------------------------------------------

def _aware(moment: datetime) -> datetime:
    return moment if moment.utcoffset() is not None else moment.astimezone()


def _local_now() -> datetime:
    return datetime.now().astimezone()


def _write_json(path: Path, data: Mapping[str, Any]) -> bool:
    """``data`` as ASCII JSON with LF line ends, saved whole or not at all (lock-free: temporary file, fsync,
    atomic.replace). False when it could not be written (one log line, no word of the data)."""
    text = json.dumps(data, ensure_ascii=True, indent=1, sort_keys=True) + "\n"
    part: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, part = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
        with os.fdopen(fd, "w", encoding="ascii", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        atomic.replace(part, path)
        part = None
        return True
    except OSError as exc:
        logger.warning("Could not save %s (%s); it is kept for this run only", path.name,
                       exc.strerror or type(exc).__name__)
        return False
    finally:
        if part is not None:
            try:
                os.unlink(part)
            except OSError:
                pass


def _read_json(path: Path) -> Mapping[str, Any] | None:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError) as exc:
        logger.warning("Could not read %s (%s); it is ignored", path.name, type(exc).__name__)
        return None
    try:
        data = json.loads(text)
    except (ValueError, RecursionError, MemoryError) as exc:
        logger.warning("%s is not valid JSON (%s); it is ignored", path.name, type(exc).__name__)
        return None
    if not isinstance(data, dict) or data.get("version") != VERSION:
        logger.warning("%s is not a file of this version; it is ignored", path.name)
        return None
    return data


def _status_name(value: object) -> str:
    return " ".join(value.split())[:STATUS_CAP] if isinstance(value, str) else ""


def _row_to_json(row: NotionTodo) -> dict[str, str]:
    return {"id": row.page_id, "title": row.title, "status": row.status, "server": row.server, "prior": row.prior,
            "due": row.due.isoformat() if row.due else "", "code": row.course_code, "type": row.kind,
            "do_date_only": row.do_date_only, "created": row.created, "looks_done": row.looks_done}


def _row_from_json(value: object) -> NotionTodo | None:
    if not isinstance(value, dict):
        return None
    page_id = _page_id(value.get("id"))
    title, code = value.get("title"), value.get("code")
    if not page_id or not isinstance(title, str) or not isinstance(code, str):
        return None
    due_text = value.get("due")
    try:
        due = date.fromisoformat(due_text) if isinstance(due_text, str) and due_text else None
    except ValueError:
        return None
    status = _status_name(value.get("status"))
    kind = value.get("type")                      # (a file from before the Type was read: "", read again at once)
    return NotionTodo(page_id, title[:TITLE_CAP], status, due, code[:CODE_CAP],
                      server=_status_name(value.get("server")) or status, prior=_status_name(value.get("prior")),
                      kind=" ".join(kind.split())[:TYPE_CAP] if isinstance(kind, str) else "",
                      do_date_only=value.get("do_date_only") is True,
                      created=value["created"][:40] if isinstance(value.get("created"), str) else "",
                      looks_done=value["looks_done"][:10] if isinstance(value.get("looks_done"), str) else "")


def saved_titles(directory: Path) -> list[tuple[str, str]]:
    """The saved rows' (title, due day "YYYY-MM-DD" or "") of the last good read, done or not, of whichever database
    (read only; a standing agent's check that a to-do it would propose is already on the list). [] when none."""
    data = _read_json(Path(directory) / TODO_NOTION_FILE)
    rows = data.get("rows") if data is not None else None
    if not isinstance(rows, list):
        return []
    found = (_row_from_json(item) for item in rows[:MAX_ROWS])
    return [(row.title, row.due.isoformat() if row.due else "") for row in found if row is not None]


# --------------------------------------------------------------------------
# The store: the last good read, the owner's ticks, the outbox
# --------------------------------------------------------------------------

class TodoNotionStore:
    """The rows of the last good read (or the cache's), the unsent changes and which of them failed. Used on the app's
    thread only; a worker thread never touches it (``sync`` gets plain values and gives plain values back)."""

    def __init__(self, directory: Path, database: str, *, clock: Callable[[], datetime] | None = None) -> None:
        self.database = _page_id(database)            # the database these files and rows are of (32 hex)
        self.cache_path = Path(directory) / TODO_NOTION_FILE
        self.outbox_path = Path(directory) / OUTBOX_FILE
        self._clock = clock or _local_now
        self.rows: list[NotionTodo] = []
        self.read_at: datetime | None = None          # when the rows were read right (the cache's: that read's)
        self.pending: dict[str, str] = {}             # page id -> the status to write
        self._pending_at: dict[str, str] = {}
        self.failed: set[str] = set()                 # pending changes a write was tried for and could not make
        self.unshared = False                         # the last read: not shared with Jarvis (401, 403, 404)
        self.done_marks: dict[str, str] = {}          # page id -> the day of a mail that shows it done (career_done)
        self._load()
        self.done_marks = {row.page_id: row.looks_done for row in self.rows if row.looks_done}

    def apply_marks(self, marks: dict[str, str]) -> bool:
        """The rows a mail shows done (career_done.run_pass: page id -> day) say so (NotionTodo.looks_done); a read
        later keeps them. Memory and the cache file only: Notion is never written. True when a row changed."""
        self.done_marks = {key: str(value)[:10] for key, value in dict(marks).items() if isinstance(key, str)}
        changed = False
        rows = []
        for row in self.rows:
            mark = self.done_marks.get(row.page_id, "")
            if mark != row.looks_done:
                row, changed = replace(row, looks_done=mark), True
            rows.append(row)
        if changed:
            self.rows = rows
            self._save_cache()
        return changed

    # -- what is known ------------------------------------------------------

    @property
    def has_data(self) -> bool:
        """A read (or the cache) gave the list: the database is the source."""
        return self.read_at is not None

    def row(self, page_id: str) -> NotionTodo | None:
        return next((row for row in self.rows if row.page_id == page_id), None)

    def knows(self, page_id: str) -> bool:
        return self.row(page_id) is not None

    def view(self, today: date) -> "NotionView | None":
        """What the To-dos frame takes from the database (None: nothing of it: the old sources show alone)."""
        if self.unshared:
            return NotionView((), NOTE_SHARE, False)
        if not self.has_data:
            return None
        rows = tuple(replace(row, unsaved=row.done and row.page_id in self.failed) for row in visible(self.rows, today))
        note = NOTE_UNSAVED if any(row.unsaved for row in rows) else ""
        return NotionView(rows, note, True)

    # -- changes ------------------------------------------------------------

    def replace_rows(self, rows: Iterable[NotionTodo], read_at: datetime) -> None:
        """A good read: its rows are the list. A change not sent yet stays on its row (the read's status is what Notion has
        now; the owner's tick is what shows), and a row with such a change that the read did not return (its Done write
        went through and the owner un-ticked: the query leaves Done rows out) is kept as it is until it is sent."""
        kept: list[NotionTodo] = []
        for row in rows:
            target = self.pending.get(row.page_id)
            if target is not None and target != row.status:
                row = replace(row, status=target, prior=row.status if target == STATUS_DONE else row.prior)
            mark = self.done_marks.get(row.page_id, "")
            if mark != row.looks_done:
                row = replace(row, looks_done=mark)
            kept.append(row)
        returned = {row.page_id for row in kept}
        kept += [old for old in self.rows if old.page_id in self.pending and old.page_id not in returned]
        self.rows = kept
        self.read_at = _aware(read_at)
        self.unshared = False
        self.failed &= set(self.pending)
        self._save_cache()

    def add_row(self, row: NotionTodo) -> bool:
        """A row Jarvis just created in this database (todo_auto): it joins the list at once, so the To-dos frame shows it
        and its box ticks without waiting for the next rescan. Only once a read (or the cache) gave the list; False
        (nothing changes) before that, for a row already there, or for one that is not open."""
        if not self.has_data or self.knows(row.page_id) or row.done or len(self.rows) >= MAX_ROWS:
            return False
        self.rows.append(row)
        self._save_cache()
        return True

    def drop_row(self, page_id: str) -> bool:
        """A row Jarvis added and the owner undid (the page is archived): it leaves the list at once. True when it was
        there."""
        if not self.knows(page_id):
            return False
        self.rows = [row for row in self.rows if row.page_id != page_id]
        self._drop(page_id)
        self._save_cache()
        self._save_outbox()
        return True

    def tick(self, page_id: str, done: bool) -> str | None:
        """The owner's tick (``done``) or un-tick of a row: the row shows it now and the change joins the outbox. Returns the
        status to write; None when the row is not one of the last read's (or the cache's), or is as it is asked."""
        row = self.row(page_id)
        if row is None or row.done == bool(done):
            return None
        if done:
            target = STATUS_DONE
            changed = replace(row, status=target, prior=row.status)
        else:
            target = row.prior if row.prior and row.prior != STATUS_DONE else STATUS_NOT_STARTED
            changed = replace(row, status=target)
        if page_id not in self.pending and len(self.pending) >= MAX_PENDING:
            return None
        self._swap(changed)
        self.pending[page_id] = target
        self._pending_at[page_id] = self._clock().isoformat(timespec="seconds")
        self.failed.discard(page_id)
        self._save_cache()
        self._save_outbox()
        return target

    def sent(self, page_id: str, status: str) -> None:
        """A write was taken: it leaves the outbox (unless the owner changed the row again meanwhile) and Notion has it."""
        row = self.row(page_id)
        if row is not None:
            self._swap(replace(row, server=status))
        if self.pending.get(page_id) == status:
            self._drop(page_id)
        self._save_cache()
        self._save_outbox()

    def refused(self, page_id: str, status: str) -> None:
        """A write Notion will not take: it leaves the outbox and the row goes back to what Notion has."""
        row = self.row(page_id)
        if self.pending.get(page_id) == status:
            self._drop(page_id)
            if row is not None:
                back = row.server or row.status
                self._swap(replace(row, status=back, prior=row.prior if back == STATUS_DONE else ""))
        self._save_cache()
        self._save_outbox()

    def failed_write(self, page_id: str, status: str) -> None:
        """A write that could not be made (offline, 429, 5xx, timeout): the change stays in the outbox, flagged."""
        if self.pending.get(page_id) == status:
            self.failed.add(page_id)

    def _swap(self, row: NotionTodo) -> None:
        self.rows = [row if item.page_id == row.page_id else item for item in self.rows]

    def _drop(self, page_id: str) -> None:
        self.pending.pop(page_id, None)
        self._pending_at.pop(page_id, None)
        self.failed.discard(page_id)

    # -- the files ----------------------------------------------------------

    def _mine(self, data: Mapping[str, Any] | None, name: str) -> Mapping[str, Any] | None:
        """``data`` (a file's content) when it is of this store's database; else None, with one line in the log."""
        if data is None:
            return None
        if not self.database or _page_id(data.get("database")) != self.database:
            logger.info("%s is of another to-do database than the one set; it is ignored", name)
            return None
        return data

    def _load(self) -> None:
        data = self._mine(_read_json(self.cache_path), TODO_NOTION_FILE)
        if data is not None:
            try:
                read_at = _aware(datetime.fromisoformat(data["read_at"]))
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                read_at = None
            rows = [_row_from_json(item) for item in data.get("rows", [])] if isinstance(data.get("rows"), list) else []
            if read_at is not None:
                self.rows = [row for row in rows if row is not None][:MAX_ROWS]
                self.read_at = read_at
        data = self._mine(_read_json(self.outbox_path), OUTBOX_FILE)
        entries = data.get("pending") if data is not None else None
        known = {row.page_id for row in self.rows}
        strangers = 0
        for page_id, entry in (entries.items() if isinstance(entries, dict) else ()):
            status = _status_name(entry.get("status")) if isinstance(entry, dict) else ""
            if _page_id(page_id) != page_id or not status or len(self.pending) >= MAX_PENDING:
                continue
            if page_id not in known:                  # not a page of this database's last read (or the cache): never written
                strangers += 1
                continue
            self.pending[page_id] = status
            at = entry.get("at")
            self._pending_at[page_id] = at if isinstance(at, str) else ""
        if strangers:
            logger.info("%d change(s) in the to-do outbox are for pages this database's list does not hold; dropped", strangers)
            self._save_outbox()
        self.failed = set(self.pending)               # an earlier run could not send them: they say NOT SAVED

    def _save_cache(self) -> bool:
        if self.read_at is None:
            return True
        return _write_json(self.cache_path, {"version": VERSION, "database": self.database,
                                             "read_at": self.read_at.isoformat(timespec="seconds"),
                                             "rows": [_row_to_json(row) for row in self.rows]})

    def _save_outbox(self) -> bool:
        body = {page_id: {"status": status, "at": self._pending_at.get(page_id, "")}
                for page_id, status in self.pending.items()}
        return _write_json(self.outbox_path, {"version": VERSION, "database": self.database, "pending": body})


@dataclass(frozen=True)
class NotionView:
    """What the To-dos frame takes from the database (``view_of``): ``rows``; ``note`` a code of board.protocol.TODO_NOTES;
    ``replaces``: the frame leaves out the briefing page's and the calendar's deadlines (the database is its list)."""

    rows: tuple[NotionTodo, ...]
    note: str
    replaces: bool


def view_of(host: object) -> NotionView | None:
    """``host``'s view (its ``todo_notion_view``); None when the database is off, has not answered yet, or the host
    cannot say."""
    make = getattr(host, "todo_notion_view", None)
    try:
        return make() if callable(make) else None
    except Exception:  # noqa: BLE001 - no database rows then: the frame shows the old sources
        logger.debug("The Notion to-do view could not be made")
        return None


# --------------------------------------------------------------------------
# The worker's part (a thread of its own: no store, no Qt)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class SyncResult:
    sent: tuple[tuple[str, str, str], ...]        # (page id, status, OK / REFUSED / FAILED), in the order tried
    parsed: Parsed | None                         # the read's rows; None: not read
    error: str                                    # "" read right, ERROR_UNSHARED, ERROR_OFFLINE, or "" when not asked
    queried: bool                                 # a read was asked for
    status: int | None = None                     # the HTTP status of the read's failure, when it had one


REFUSED_STATUSES = frozenset({400, 422})      # validation errors: the write itself is wrong, trying again changes nothing


def _refusal(exc: NotionError) -> bool:
    """A write the page's state or the owner's setup will never allow, so it is dropped, not kept to be tried again:
    401, 403, 404 (NotionAuthError) and the validation errors 400 and 422. A 409 (conflict_error: a moment's clash),
    429, 5xx, a timeout or no network are kept in the outbox."""
    return isinstance(exc, NotionAuthError) or exc.status in REFUSED_STATUSES


def sync(client: NotionClient, database_id: str, pending: Mapping[str, str], *, query: bool,
         known: Container[str], today: date | None = None) -> SyncResult:
    """What a worker thread does: send the outbox (``pending``: page id -> status; one PATCH each, Status only), then
    - when ``query`` - read the database. Never raises. ``known`` holds the page ids of this database's last read (or
    cache): an entry for any other page is refused and never written. The first write that cannot be made for want of
    Notion (offline, 409, 429, 5xx) ends the sending and skips the read (it would wait as long again for nothing)."""
    sent: list[tuple[str, str, str]] = []
    unreachable = False
    for page_id, status in pending.items():
        if not _HEX32.fullmatch(page_id) or not status or page_id not in known:
            sent.append((page_id, status, REFUSED))       # (never written: it is dropped, not kept for ever)
            continue
        try:
            client.update_page(page_id, status_properties(status))
            sent.append((page_id, status, OK))
        except NotionError as exc:
            if _refusal(exc):
                sent.append((page_id, status, REFUSED))
                continue
            sent.append((page_id, status, FAILED))
            unreachable = True
            break
        except Exception:  # noqa: BLE001 - a write that can't be made is kept for the next time
            sent.append((page_id, status, FAILED))
            unreachable = True
            break
    if not query:
        return SyncResult(tuple(sent), None, "", False)
    if unreachable:
        return SyncResult(tuple(sent), None, ERROR_OFFLINE, True)
    try:
        results = client.query_database(database_id, query_body())
        return SyncResult(tuple(sent), parse_results(results, today), "", True)
    except NotionAuthError as exc:
        return SyncResult(tuple(sent), None, ERROR_UNSHARED, True, exc.status)
    except Exception as exc:  # noqa: BLE001 - offline, a 5xx, 429 or an odd answer: the cache stays
        return SyncResult(tuple(sent), None, ERROR_OFFLINE, True, getattr(exc, "status", None))


__all__ = ["ARCHIVE", "FAILED", "KEY_PREFIX", "NOTE_SHARE", "NOTE_UNSAVED", "NotionTodo", "NotionView", "OK", "OUTBOX_FILE",
           "PROPS", "Parsed", "REFUSED", "STATUS_DONE", "SyncResult", "TODO_NOTION_FILE", "TodoNotionStore", "key_of", "saved_titles",
           "page_id_of", "parse_results", "query_body", "status_properties", "sync", "view_of", "visible"]
