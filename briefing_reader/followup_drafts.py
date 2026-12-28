"""Follow-ups, less friction part C3: the oldest waiting follow-up is drafted before the owner opens it, and Hide is
three days with no question.

The owner's rule (2026-12-03): what is only a draft, on the owner's own screen, costs nothing to prepare - so the Send
card is already waiting when he opens it. Sending stays one click, on its card, with the NEW-recipient rules as ever;
nothing here sends, and nothing here speaks.

    enabled(cfg)             ``AUTO_DRAFTS`` and ``[autonomy] enabled`` (and ``[autonomy] followups`` once that key
                             exists: a config without it is the default, on)
    DraftLedger              followup_drafts.json: the follow-up keys drafted before (a hash each, never an id or a
                             word) and how many were made today; kept 30 days. A draft is made once per key: a new
                             message in the thread is a new key and so a new item
    pick(waiting, ...)       the item to draft now: the oldest WAITING one that was not drafted yet, and none while a
                             Reply card for an older one still waits (the second one waits until the first is handled)
    FollowupDrafts           the app's side (ui.AppController makes one with the productivity controller): each
                             minute and after each change of the list it drafts the next item through the very path
                             of the row's "Draft a reply" - ``AppController._start_nudge``, one Ask planner run, the
                             same caps and usage count - never in quiet hours, in a meeting, while a meeting records,
                             locked, with a Google sign-in open, while another run is busy or without room under the
                             Ask caps, and at most ``MAX_PER_DAY`` a day; it drops a still unedited draft whose thread
                             changed (a reply came, the thread left the list); it hides a row for 3 days at once with
                             an Undo line on the Follow-ups screen (followups_view.FollowupsStage.set_undo)

A background run makes no YOU entry, changes no tab and says nothing aloud (ui.py asks ``starting`` / ``take_outcome``).
Logs: counts and reason words only, never a subject, a name or an id.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .followups import HIDE_DAYS, WAITING, FollowupItem
from .followups_view import UNDO_LINK

logger = logging.getLogger(__name__)

AUTO_DRAFTS = True                    # the switch tests (and nothing else) turn off: tests/ui_fakes.py
MAX_PER_DAY = 3                       # background drafts a day (each one is an Ask planner run)
LEDGER_FILE = "followup_drafts.json"
KEEP_DAYS = 30
MAX_KEPT = 200
RETRY_AFTER = timedelta(minutes=15)   # an item whose draft could not start is tried again after this
CAPS_STALE_S = 300.0                  # a cached CapCheck older than this is asked for again ...
CAPS_REFRESH_EVERY = timedelta(minutes=1)   # ... at most this often
UNDO_SHOWN_MS = 30_000
HIDDEN_TEXT = "Hidden for 3 days"
UNDO_TEXT = "Undo"
_ACTIVE = frozenset({"visible", "minimized"})


def enabled(cfg: Any) -> bool:
    """Background drafts may run: the module switch, the master ``[autonomy] enabled`` and, once the config has it,
    ``[autonomy] followups``. A config without the table is the defaults (on)."""
    if not AUTO_DRAFTS:
        return False
    table = getattr(cfg, "autonomy", None)
    if table is None:
        return True
    return bool(getattr(table, "enabled", True)) and bool(getattr(table, "followups", True))


# --------------------------------------------------------------------------
# What was drafted (a hash each)
# --------------------------------------------------------------------------

class DraftLedger:
    """followup_drafts.json: ``{"version": 1, "day": "YYYY-MM-DD", "count": n, "made": {"<key>": "<iso time>"}}``.
    Keys are the follow-ups' hide keys (hashes). Memory only when ``path`` is None; a missing or unreadable file is
    empty (a draft may then be made again: harmless, it is only a draft)."""

    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path is not None else None
        self._day = ""
        self._count = 0
        self._made: dict[str, str] = {}
        self._load()

    def __repr__(self) -> str:
        return f"DraftLedger({len(self._made)} kept, {self._count} today)"

    def made_today(self, today: date) -> int:
        return self._count if self._day == today.isoformat() else 0

    def has(self, key: str) -> bool:
        return key in self._made

    def record(self, key: str, now: datetime) -> None:
        today = now.date().isoformat()
        if self._day != today:
            self._day, self._count = today, 0
        self._count += 1
        self._made[key] = now.isoformat(timespec="seconds")
        self._prune(now)
        self._save()

    def _prune(self, now: datetime) -> None:
        cutoff = now - timedelta(days=KEEP_DAYS)
        for key in list(self._made):
            try:
                at = datetime.fromisoformat(self._made[key])
                old = (at if at.tzinfo is not None else at.astimezone()) < (
                    cutoff if cutoff.tzinfo is not None else cutoff.astimezone())
            except (TypeError, ValueError):
                old = True
            if old:
                self._made.pop(key)
        while len(self._made) > MAX_KEPT:
            self._made.pop(min(self._made, key=lambda item: (self._made[item], item)))

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return
        except (OSError, UnicodeError, ValueError, RecursionError, MemoryError) as exc:
            logger.warning("Could not read %s (%s); no background draft is remembered", self.path.name,
                           type(exc).__name__)
            return
        if not isinstance(data, dict):
            return
        day, count, made = data.get("day"), data.get("count"), data.get("made")
        if isinstance(day, str) and isinstance(count, int) and not isinstance(count, bool) and count >= 0:
            self._day, self._count = day, min(count, 1000)
        if isinstance(made, dict):
            self._made = {key: at for key, at in made.items() if isinstance(key, str) and isinstance(at, str)}

    def _save(self) -> None:
        path = self.path
        if path is None:
            return
        data = json.dumps({"version": 1, "day": self._day, "count": self._count, "made": self._made},
                          ensure_ascii=True, indent=1, sort_keys=True) + "\n"
        part: str | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, part = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
            with os.fdopen(fd, "w", encoding="ascii", newline="\n") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(part, path)
            part = None
        except OSError as exc:
            logger.warning("Could not save %s (%s); kept for this run only", path.name, type(exc).__name__)
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass


# --------------------------------------------------------------------------
# Which item
# --------------------------------------------------------------------------

def pick(waiting: Sequence[FollowupItem], *, has_draft: Callable[[FollowupItem], bool], made: Callable[[str], bool],
         checking: Callable[[str], bool]) -> FollowupItem | None:
    """The item to draft now, from the WAITING ON YOU rows (oldest first, as the list has them): the first one not
    drafted before. None while an older one still has a draft that waits (a Reply card for its thread, whoever made
    it) or is being checked again - the next one waits until that one is handled."""
    for item in waiting:
        if item.kind != WAITING:
            continue
        if has_draft(item) or checking(item.row_id):
            return None
        if made(item.key):
            continue
        return item
    return None


@dataclass
class _Open:
    """A background draft whose card may still wait (memory only)."""

    key: str
    alias: str
    thread_id: str


# --------------------------------------------------------------------------
# The app's side
# --------------------------------------------------------------------------

class FollowupDrafts:
    """See the module docstring. ``app`` is the ui.AppController, ``controller`` its productivity controller."""

    def __init__(self, app: Any, controller: Any, ledger: DraftLedger, *, cap: int | None = None) -> None:
        self._app = app
        self._controller = controller
        self._ledger = ledger
        self._cap = cap
        self._open: dict[str, _Open] = {}              # row id -> its background draft
        self._retry: dict[str, datetime] = {}          # key -> not again before
        self._caps_asked: datetime | None = None
        self._starting = False
        self._pending = False                          # a background run is on its way (its outcome is not spoken)
        self._undo_row = ""
        self._timer: Any = None
        self._inside = False
        controller.followupsChanged.connect(self._on_changed)
        controller.ticked.connect(self.tick)
        app.window.reading.followups_stage.followupsLinkClicked.connect(self._on_link)
        ask = getattr(app, "ask", None)
        if ask is not None:
            ask.askCancelled.connect(self._on_cancelled)

    # ---- what ui.py asks ------------------------------------------------------------------------

    @property
    def starting(self) -> bool:
        """True only while a background draft is being handed to Ask (ui._on_ask_started: no YOU entry, no tab)."""
        return self._starting

    def take_outcome(self) -> bool:
        """The nudge outcome that just arrived: True (once) when it is a background draft's."""
        found, self._pending = self._pending, False
        return found

    def hide(self, row_id: str) -> bool:
        """The Hide button: the row for 3 days at once, no question, and an Undo line on the screen."""
        controller = self._controller
        if controller.item(row_id, today=True) is None or not controller.hide(row_id, days=HIDE_DAYS, today=True):
            return False
        self._undo_row = row_id
        self._app.window.reading.followups_stage.set_undo(HIDDEN_TEXT, UNDO_TEXT)
        self._restart_undo_timer()
        return True

    def clear_undo(self) -> None:
        self._undo_row = ""
        timer = self._timer
        if timer is not None:
            timer.stop()
        self._app.window.reading.followups_stage.set_undo("", "")

    # ---- Undo -----------------------------------------------------------------------------------

    def _restart_undo_timer(self) -> None:
        if self._timer is None:
            self._timer = self._app._make_timer(self.clear_undo, single_shot=True, interval_ms=UNDO_SHOWN_MS)
        self._timer.start()

    def _on_link(self, link_id: str) -> None:
        if link_id != UNDO_LINK:
            return
        row_id, self._undo_row = self._undo_row, ""
        if row_id:
            self._controller.unhide(row_id)
        self.clear_undo()

    def _on_cancelled(self, _seq: int) -> None:
        self._pending = False

    # ---- drafting -------------------------------------------------------------------------------

    def _on_changed(self, _view: Any = None) -> None:
        self.tick()

    def tick(self) -> None:
        """After a change of the list and every minute: drop a draft whose thread changed, then draft the next one when
        everything allows it. Never raises."""
        if self._inside:
            return
        self._inside = True
        try:
            self._tick()
        except Exception as exc:  # noqa: BLE001 - a background nicety never stops the app
            logger.warning("Follow-ups: the background draft check failed (%s)", type(exc).__name__)
        finally:
            self._inside = False

    def _tick(self) -> None:
        app, controller = self._app, self._controller
        if controller.closed or getattr(app, "_shut_down", False) or not enabled(app.config):
            return
        self._drop_changed()
        now = app._now()
        cap = max(1, int(MAX_PER_DAY if self._cap is None else self._cap))
        if self._ledger.made_today(now.date()) >= cap or not self._may_draft(now):
            return
        view = controller.followups()
        if view.off or view.scanning or view.scanned_at is None:
            return
        item = pick(view.waiting, has_draft=lambda one: app._pending_reply(one.alias, one.thread_id) is not None,
                    made=self._ledger.has, checking=controller.checking)
        if item is None or self._retry.get(item.key, now) > now:
            return
        if not self._caps_allow(now):
            return
        self._start(item, now)

    def _may_draft(self, now: datetime) -> bool:
        """Everything the owner's own click does not need: the window up, a quiet moment, Ask free."""
        from .ask.offers import in_quiet_hours

        app, controller = self._app, self._controller
        ask = getattr(app, "ask", None)
        if ask is None or ask.busy or getattr(app, "_nudge_dialog", None) is not None:
            return False
        if not controller.scan_on() or app._prod_activity() not in _ACTIVE:
            return False
        if app._locked_now() or getattr(app, "_connect_alias", None) is not None or app._meeting_recording():
            return False
        settings = app.config.productivity
        if in_quiet_hours(app._offer_wall(now), getattr(settings, "quiet_from", "22:00"),
                          getattr(settings, "quiet_until", "08:00")):
            return False
        return not controller.in_meeting(now)

    def _caps_allow(self, now: datetime) -> bool:
        """Claude Code is ready and the Ask caps leave room (the reserve the offers keep too); an old cached check
        is asked for again, at most once a minute."""
        ready, caps_ok, age = self._app._prod_ask_state()
        if not ready:
            return False
        if not caps_ok:
            asked = self._caps_asked
            if age > CAPS_STALE_S and (asked is None or now - asked >= CAPS_REFRESH_EVERY):
                self._caps_asked = now
                self._app._prod_refresh_caps()
            return False
        return True

    def _start(self, item: FollowupItem, now: datetime) -> None:
        from .ask.modes import ORIGIN_LIST

        app = self._app
        app._nudge_running = None            # Ask is free here: a run that never ended (a Cancel) left this behind
        self._starting = True
        try:
            app._start_nudge(app._target_of(item), ORIGIN_LIST, row_id=item.row_id, subject=item.subject)
        finally:
            self._starting = False
        if app._nudge_running is None:       # Ask refused it: tried again later
            self._retry[item.key] = now + RETRY_AFTER
            return
        self._pending = True
        self._ledger.record(item.key, now)
        self._open[item.row_id] = _Open(item.key, item.alias, item.thread_id)
        logger.info("Follow-ups: a draft started in the background (%d today)", self._ledger.made_today(now.date()))

    # ---- dropping a draft whose thread changed --------------------------------------------------

    def _drop_changed(self) -> None:
        """A background draft that still waits, unedited, for a thread that is not the one it answered any more (a
        newer message, or the thread left the list after a whole scan) is taken back."""
        app, controller = self._app, self._controller
        if not self._open:
            return
        view = controller.followups()
        whole = {report.alias for report in view.reports if report.scanned and not report.partial}
        ask = getattr(app, "ask", None)
        running = self._pending or (ask is not None and ask.busy)
        for row_id, made in list(self._open.items()):
            pending = app._pending_reply(made.alias, made.thread_id)
            if pending is None:
                if not running:
                    self._open.pop(row_id)       # sent, denied or never made: nothing to take back
                continue
            item = controller.item(row_id, today=True)        # the draft was made from today's list
            if controller.checking(row_id) or view.scanning:
                continue
            if item is not None:
                changed = item.key != made.key
            else:
                changed = made.alias in whole
            if not changed:
                continue
            self._open.pop(row_id)
            if app._is_edited(pending) or pending.id in app._jobs:
                continue                         # the owner worked on it: it stays his
            app._withdraw_task_cards([pending.id])
            logger.info("Follow-ups: a background draft was dropped (the thread changed)")
