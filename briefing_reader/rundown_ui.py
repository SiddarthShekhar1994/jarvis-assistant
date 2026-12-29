"""The short briefing in the app (PLAN-briefing parts 2-4): the rundown spoken, its board group and the owner's answers.

The owner (2026-11-29): only the few things that matter, with links to act on them, and a question when Jarvis is not
sure something matters. rundown.py picks them (one Claude run per page, or Jarvis's own ranking); this module wires it
into the app. ``[briefing] rundown = false`` keeps the whole-page reading exactly as it was: nothing here runs then.

Qt-free helpers (tested on their own):

    run_rundown(request, *, engine, usage, ask_enabled, timeout_s, cache, cancel) -> Rundown
        The rundown of one page on a worker thread (the ask thread: never beside an Ask). Cancelled already: Jarvis's
        own ranking, nothing checked or counted. A cached rundown costs no run and counts nothing. Otherwise the test
        guard (the real runner is refused while JARVIS_DESKTOP_TEST_GUARD=1),
        Ask off, no engine, Claude Code not ready, Ask paused (extra usage) or the briefing's own daily cap reached give
        Jarvis's own ranking at once (Ask's hourly / daily caps never refuse it: bug hunt E-B7); a run that starts
        counts in Ask's usage log (ask_usage.json) as one run of kind "rundown", finished with its time and outcome word.
    rundown_script(full, rundown, *, address) -> Script
        The script the reading screen plays: section 0 the rundown ("Four things today, sir." then what Jarvis says),
        then the whole page (models.Script.rundown: Play reads section 0 only, Read everything the whole page with its
        ignored sections; Skip and Sections are the whole page's).
    heading(count, address), kicker_text(run, count, seconds), say_seconds(text), item_acts(item, action)

``RundownController(app, maker=None)`` (Qt; made by ui.AppController): one rundown per page and day (page_key: its
"Updated" stamp, its content and the date). The cache is looked up on the GUI thread first (a cheap file read: a kept
rundown is in at once); else it is made on the ask thread (AskController.run_side) or, without Ask, on a thread of its
own (Jarvis's ranking only). ``readyChanged`` when one is in. The request can't be made: Jarvis's ranking of the page
alone (or an empty "nothing urgent" rundown) is in at once, so Play always works. A rundown that waits on the ask
thread (behind a long Ask) never holds the reading screen for ever: ``fallback_now`` (the announcement's wait has run
out, or Play is pressed past WAIT_GRACE_S) shows Jarvis's own ranking at once, and Claude's lands in its place when it
comes (at once while that reading has not started, else for the next Play). ``post_board()`` puts the board's
"Briefing" group up (desk_ui.DeskController.on_briefing): the top items with their buttons, the quick questions
(amber), the opportunities, the next 7 days (the page's own deadlines) and one line per newsletter.
``on_request(frame_id, row, act, token)`` is a button on it (nothing happens when ``token`` is not that row's now: a
double press, or a press that beat the frame's new drawing): Send / Edit / Review open that card
on Approvals (the existing card does the sending, with its hold and Undo: nothing here sends or approves), Open opens
the link through the checked opener, Plan tomorrow starts the day plan for tomorrow, Done / Not important / a
question's answer keep the owner's word (briefing_prefs) and apply it at once with no new run. The Settings panel
"Briefing answers" (``panel``) lists the answers with Forget per row and Clear all: either drops the shown page's
kept rundown and makes it again (one run; Jarvis's ranking shows meanwhile), since the run left answered items out.
A row with an Open shows the link's host (with actions.IDN_WARNING for an "xn--" host).

Logs: page keys never; counts, act words, verdict words, origins and reason words only - never an item's words.
"""

from __future__ import annotations

import dataclasses
import hashlib
import logging
import re
import threading
import time
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from . import blocks, go_links, holo, hud
from .ask.usage import KIND_RUNDOWN
from .actions import EMAIL, IDN_WARNING, OPEN, REPLY, ProposedAction, idn_host, link_host, web_link_allowed
from .briefing_prefs import (VERDICT_DONE, VERDICT_IMPORTANT, VERDICT_NOT_IMPORTANT, BriefingPrefs, PrefEntry,
                             prefs_path)
from .models import ITEM_INTRO, ITEM_NOTE, ITEM_TEXT, Briefing, Script, ScriptItem, Section
from .persona import count_words, sentences, with_address
from .rundown import (KIND_CAREER, KIND_JOB, BLIND_CALENDAR, BLIND_FOLLOWUPS, NO_FOLLOWUPS_PART, OFFLINE_REASON, ORIGIN_CLAUDE, Rundown, RundownCache, RundownItem, RundownRequest, apply_prefs,
                      build_request, cache_path, cached_rundown, calendar_entries, exam_soon, fallback_rundown, mentioned_day, make_rundown,
                      stamp_of, template_say)
from .standing.inbox import enabled as inbox_enabled, latest_inbox_counts
from .standing.store import StandingFiles
from .text_prep import to_spoken

logger = logging.getLogger(__name__)

RUNDOWN_KEY = "rundown"
RUNDOWN_TITLE = "Rundown"
WAIT_TEXT = "Putting your briefing together…"
WORDS_PER_MINUTE = 150
TOPIC = "Briefing"
DOT = " · "
# The board group's frames, in their order (each frame's source and key: a later post builds the same frame again).
SOURCE_ITEMS = "briefing:items"
SOURCE_QUESTIONS = "briefing:questions"
SOURCE_OPPORTUNITIES = "briefing:opportunities"
SOURCE_DAYS = "briefing:days"
SOURCE_NEWSLETTERS = "briefing:newsletters"
SOURCES = (SOURCE_ITEMS, SOURCE_QUESTIONS, SOURCE_OPPORTUNITIES, SOURCE_DAYS, SOURCE_NEWSLETTERS)
# The buttons (board.protocol.BRIEFING_ACTS; their words are the page's own).
ACT_SEND, ACT_EDIT, ACT_REVIEW, ACT_OPEN = "send", "edit", "review", "open"
ACT_PLAN_TOMORROW, ACT_DONE, ACT_NOT_IMPORTANT = "plan_tomorrow", "done", "not_important"
ACT_YES, ACT_ALREADY_DONE, ACT_OPEN_ALL = "yes", "already_done", "open_all"
# A question's answer -> the verdict kept (briefing_prefs).
QUESTION_ACTS = {VERDICT_IMPORTANT: ACT_YES, VERDICT_DONE: ACT_ALREADY_DONE, VERDICT_NOT_IMPORTANT: ACT_NOT_IMPORTANT}
ACT_VERDICTS = {ACT_DONE: VERDICT_DONE, ACT_NOT_IMPORTANT: VERDICT_NOT_IMPORTANT, ACT_YES: VERDICT_IMPORTANT,
                ACT_ALREADY_DONE: VERDICT_DONE}
OPEN_ALL_MAX = 10
EXCERPT_CAP = 140
HOST_CAP = 60                   # the host shown on a row (cut from its start: its end says whose site it is)
WAIT_GRACE_S = 8.0              # Play while the rundown is made: past this, Jarvis's own ranking plays at once
CALENDAR_WAIT_S = 8.0           # a page's rundown waits at most this long for the window's first calendar read
OFFLINE_TRIES = 2               # a page made with no Claude to reach is tried again at most so often on a guess ...
OFFLINE_GAP_S = 120.0           # ... and never sooner than this after the last one
DAYS_AHEAD = 7
_OPENER_RE = re.compile(r"^here'?s your (?:morning |evening )?rundown\.?$", re.IGNORECASE)
_WEEKDAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")


# --------------------------------------------------------------------------
# Qt-free helpers
# --------------------------------------------------------------------------

def heading(count: int, address: str = "sir") -> str:
    """"Four things today, sir." / "One thing today, sir." / "Nothing urgent today, sir."."""
    if count <= 0:
        return with_address("Nothing urgent today, {sir}.", address)
    number = count_words(count)
    number = number[0].upper() + number[1:]
    return with_address(f"{number} {'thing' if count == 1 else 'things'} today, {{sir}}.", address)


def say_seconds(text: str) -> int:
    """About how long ``text`` takes to say, in seconds, to the next 5 (at least 5)."""
    words = len(str(text or "").split())
    seconds = words * 60 / WORDS_PER_MINUTE
    return max(5, int(-(-seconds // 5) * 5))


def run_words(run: str | None) -> str:
    return {"AM": "Morning briefing", "PM": "Evening briefing"}.get(run or "", "Briefing")


def kicker_text(run: str | None, count: int, seconds: int) -> str:
    """"Morning briefing · 4 things · about 45 s" (the stage shows it in capitals)."""
    things = "nothing urgent" if count <= 0 else f"{count} {'thing' if count == 1 else 'things'}"
    return f"{run_words(run)}{DOT}{things}{DOT}about {seconds} s"


def spoken_say(say: str) -> list[str]:
    """The rundown's sentences (a leading "Here's your morning rundown." is left out: the heading says it)."""
    found = sentences(say)
    if found and _OPENER_RE.match(found[0].strip()):
        found = found[1:]
    return found


def rundown_section(rundown: Rundown, *, address: str = "sir", note: str = "") -> Section:
    """Section 0 of a rundown script: the stale note (when the page is stale), the heading, then each sentence."""
    items: list[ScriptItem] = []
    if note:
        items.append(ScriptItem(ITEM_NOTE, note, note))
    head = heading(len(rundown.items), address)
    items.append(ScriptItem(ITEM_INTRO, head, head))
    for sentence in spoken_say(rundown.say):
        items.append(ScriptItem(ITEM_TEXT, to_spoken(sentence), sentence))
    return Section(key=RUNDOWN_KEY, title=RUNDOWN_TITLE, items=tuple(items))


def rundown_script(full: Script, rundown: Rundown, *, address: str = "sir") -> Script:
    """The rundown first, then the whole page (see the module docs)."""
    note = ""
    if full.stale and full.sections:
        note = next((item.spoken for item in full.sections[0].items if item.kind == ITEM_NOTE), "")
    return Script(sections=(rundown_section(rundown, address=address, note=note), *full.sections),
                  run_label=full.run_label, updated_label=full.updated_label, stale=full.stale, rundown=True)


def rundown_body(rundown: Rundown) -> str:
    """What the BRIEFING screen shows under the heading: what Jarvis says."""
    return " ".join(spoken_say(rundown.say))


def item_acts(item: RundownItem, action: ProposedAction | None, *, decided: bool = False) -> tuple[str, ...]:
    """An item's buttons: its action's (a drafted reply: Send and Edit; an Open card: Open; another card: Review), else
    Open for its link, Plan tomorrow for a packed day; then Done and (not for a day) Not important."""
    acts: list[str] = []
    if item.is_day:
        return (ACT_PLAN_TOMORROW, ACT_DONE)
    if item.is_group:
        return (ACT_DONE,)          # the overdue career to-dos' card: each is ticked off in the To-dos frame
    if action is not None and not decided:
        if action.kind in (REPLY, EMAIL) and action.body:
            acts += [ACT_SEND, ACT_EDIT]
        elif action.kind == OPEN and action.link:
            acts.append(ACT_OPEN)
        elif action.decidable:
            acts.append(ACT_REVIEW)
    elif item.link:
        acts.append(ACT_OPEN)
    return (*acts, ACT_DONE, ACT_NOT_IMPORTANT)


def run_rundown(request: RundownRequest, *, engine: Any = None, usage: Any = None, ask_enabled: bool = True,
                timeout_s: float = 90.0, cache: RundownCache | None = None,
                cancel: threading.Event | None = None, run_text: Callable[..., Any] | None = None) -> Rundown:
    """One page's rundown (see the module docs). Blocks: a worker thread only. Never raises for a failed run."""
    if cancel is not None and cancel.is_set():
        return fallback_rundown(request, reason="cancelled")       # nothing checked, nothing counted
    kept = cached_rundown(request, cache)
    if kept is not None:
        return kept
    if not ask_enabled or engine is None:
        return make_rundown(request, engine=None, ask_enabled=False)
    from .ask import cli
    from .desktop.backend import real_backend_blocked

    if isinstance(getattr(engine, "runner", None), cli.SubprocessRunner) and real_backend_blocked():
        logger.info("Rundown: no Claude run (the test guard is on)")
        return fallback_rundown(request, reason="test_guard")
    try:
        ready = engine.readiness()
    except Exception as exc:  # noqa: BLE001 - not ready: Jarvis's own ranking
        logger.info("Rundown: Claude Code was not checked (%s)", type(exc).__name__)
        ready = None
    if ready is None or not getattr(ready, "ok", False):
        return fallback_rundown(request, reason="not_ready")
    run_id = ""
    if usage is not None:
        try:
            caps = usage.check(rundown=True)          # Ask's caps never refuse the briefing (its own daily cap)
        except Exception as exc:  # noqa: BLE001
            logger.info("Rundown: Ask's caps were not read (%s)", type(exc).__name__)
            caps = None
        if caps is not None and not caps.allowed:
            logger.info("Rundown: %s; Jarvis's own ranking", "Ask is paused" if getattr(caps, "held", False)
                        else "the briefing's daily runs are used up")
            return fallback_rundown(request, reason="limit")
        try:
            run_id = usage.start(kind=KIND_RUNDOWN)
        except Exception as exc:  # noqa: BLE001 - the run still counts in memory where it can
            logger.info("Rundown: the run was not counted (%s)", type(exc).__name__)
    started = time.monotonic()
    outcome = "error"
    try:
        result = make_rundown(request, engine=engine, ask_enabled=True, timeout_s=timeout_s, cancel=cancel,
                              cache=cache, run_text=run_text)
        outcome = "ok" if result.origin == ORIGIN_CLAUDE else (result.reason or "fallback")
        return result
    finally:
        if usage is not None and run_id:
            try:
                usage.finish(run_id, outcome=outcome[:30], duration_ms=int((time.monotonic() - started) * 1000))
            except Exception as exc:  # noqa: BLE001
                logger.info("Rundown: the run's end was not counted (%s)", type(exc).__name__)


def page_key(briefing: Briefing, today: date | None = None) -> str:
    """The rundown's page: its "Updated" stamp, its content and (given) the day: a page rewritten under the same
    stamp, or the same page the next day, is a new rundown."""
    key = f"{stamp_of(briefing.header) or '-'}|{briefing.content_key}"
    return f"{key}|{today.isoformat()}" if today is not None else key


def row_token(what: str, key: str) -> str:
    """A board row's token (board.protocol BRIEFING_TOKEN_LEN hex): a short hash of what the row is about."""
    return hashlib.sha256(f"{what}\n{key}".encode("utf-8", "surrogatepass")).hexdigest()[:8]


def link_note(link: str | None) -> str:
    """What a row shows of its Open's link: its host (cut from its start), with the IDN warning for an "xn--" host;
    "" for none (board.frames.host_note, which a to-do row's Go uses too)."""
    from .board import frames as board_frames

    return board_frames.host_note(link or "", HOST_CAP)


def _day_lead(day: date, today: date) -> str:
    if day == today:
        return "TODAY"
    if day == today + timedelta(days=1):
        return "TMRW"
    return _WEEKDAYS[day.weekday()]


def _excerpt(text: str) -> str:
    flat = " ".join(str(text or "").split())
    if len(flat) > EXCERPT_CAP:
        flat = flat[:EXCERPT_CAP].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    return f"“{flat}”" if flat else ""


def _when_verdict(entry: PrefEntry, now: datetime) -> str:
    """"today 9:41 AM" / "Nov 28" (when an answer was given)."""
    try:
        moment = datetime.fromisoformat(entry.at)
    except (TypeError, ValueError):
        return ""
    wall = moment.astimezone().replace(tzinfo=None) if moment.tzinfo is not None else moment
    today = (now.astimezone().replace(tzinfo=None) if now.tzinfo is not None else now).date()
    if wall.date() == today:
        hour = wall.hour % 12 or 12
        return f"today {hour}:{wall.minute:02d} {'AM' if wall.hour < 12 else 'PM'}"
    return f"{wall:%b} {wall.day}"


VERDICT_WORDS = {VERDICT_IMPORTANT: "Important", VERDICT_NOT_IMPORTANT: "Not important", VERDICT_DONE: "Done"}


# --------------------------------------------------------------------------
# Settings > Briefing times: the owner's answers
# --------------------------------------------------------------------------

PANEL_TITLE = "Briefing answers"
PANEL_INTRO = ("What you told Jarvis about briefing items: Done and Not important ones are left out of the rundown, "
               "Important ones come first. Kept on this PC in briefing_prefs.json.")
PANEL_EMPTY = "No answers yet. Done, Not important and the quick questions on the board's Briefing group land here."
FORGET_TEXT = "Forget"
CLEAR_TEXT = "Clear all"
PANEL_ROWS = 40


def _label(text: str, px: int, color: str, *, wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    label.setFont(hud.body_font(px))
    hud.set_label_color(label, color)
    return label


class BriefingAnswersPanel(QWidget):
    """The list under Settings > Briefing times: label, verdict and when per row, Forget each, Clear all."""

    forgetAsked = Signal(str)
    clearAsked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(8)
        self.title = _label(PANEL_TITLE, 14, hud.TEXT_BRIGHT, wrap=False)
        self.title.setFont(hud.body_font(14, 600))
        layout.addWidget(self.title)
        self.intro = _label(PANEL_INTRO, 13, hud.TEXT_SOFT)
        layout.addWidget(self.intro)
        self.empty = _label(PANEL_EMPTY, 13, hud.TEXT_DIM)
        layout.addWidget(self.empty)
        self._rows_box = QVBoxLayout()
        self._rows_box.setContentsMargins(0, 0, 0, 0)
        self._rows_box.setSpacing(6)
        layout.addLayout(self._rows_box)
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 4, 0, 0)
        self.clear_button = holo.HoloButton(CLEAR_TEXT, holo.DANGER_GHOST, size=holo.SIZE_SM)
        self.clear_button.setAccessibleName("Clear every briefing answer")
        self.clear_button.clicked.connect(lambda _checked=False: self.clearAsked.emit())
        foot.addWidget(self.clear_button)
        foot.addStretch(1)
        layout.addLayout(foot)
        self.rows: list[tuple[str, QLabel, QLabel, Any]] = []      # (key, label, verdict + when, Forget)

    def show_entries(self, entries: Sequence[PrefEntry], now: datetime, *, read_only: bool = False) -> None:
        while self.rows:
            _key, label, meta, forget = self.rows.pop()
            for widget in (label, meta, forget):
                widget.hide()
                widget.deleteLater()
        while self._rows_box.count():
            item = self._rows_box.takeAt(0)
            if item.layout() is not None:
                item.layout().deleteLater()
        shown = list(entries)[:PANEL_ROWS]
        for entry in shown:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(10)
            label = _label(entry.label or entry.key, 13, hud.TEXT_BODY)
            when = _when_verdict(entry, now)
            meta = _label(VERDICT_WORDS.get(entry.verdict, entry.verdict) + (DOT + when if when else ""), 12,
                          hud.TEXT_DIM, wrap=False)
            forget = holo.HoloButton(FORGET_TEXT, holo.GHOST, size=holo.SIZE_SM)
            forget.setAccessibleName("Forget this briefing answer")
            forget.setEnabled(not read_only)
            forget.clicked.connect(lambda _checked=False, key=entry.key: self.forgetAsked.emit(key))
            row.addWidget(label, 1)
            row.addWidget(meta)
            row.addWidget(forget)
            self._rows_box.addLayout(row)
            self.rows.append((entry.key, label, meta, forget))
        self.empty.setVisible(not shown)
        self.clear_button.setEnabled(bool(shown) and not read_only)

    def row_texts(self) -> list[tuple[str, str]]:
        """(label, verdict and when) per row (tests)."""
        return [(label.text(), meta.text()) for _key, label, meta, _forget in self.rows]


# --------------------------------------------------------------------------
# The controller
# --------------------------------------------------------------------------

class _Bridge(QObject):
    done = Signal(int, object)          # seq, (page key, Rundown | None, RundownRequest) - from the worker thread


@dataclasses.dataclass
class _Made:
    request: RundownRequest | None      # None: the request could not be made (an empty rundown is shown)
    shown: Rundown                      # with the owner's answers applied (and Done days of this session left out)
    final: bool = True                  # False: Jarvis's own ranking shown while the run is still out


class RundownController(QObject):
    """See the module docs. ``maker(request, cancel) -> Rundown`` runs on the worker thread (None: run_rundown with
    Ask's engine, usage log and the cache)."""

    readyChanged = Signal(str)          # the page key whose rundown is in

    def __init__(self, app: Any, *, maker: Callable[[RundownRequest, threading.Event], Rundown] | None = None) -> None:
        super().__init__(app if isinstance(app, QObject) else None)
        self.app = app
        settings = getattr(app.config, "briefing", None)
        self.enabled = bool(getattr(settings, "rundown", False))
        self.max_items = int(getattr(settings, "max_items", 5))
        self.max_questions = int(getattr(settings, "max_questions", 1))
        self.timeout_s = float(getattr(settings, "timeout_s", 90))
        data_dir = app.config.data_dir
        self.prefs = BriefingPrefs(prefs_path(data_dir), clock=app._now)
        self.cache = RundownCache(cache_path(data_dir))
        self.maker = maker
        self._bridge = _Bridge(self)
        self._bridge.done.connect(self._on_done)
        self._seq = 0
        self._running = ""                              # the page whose rundown is being made ...
        self._running_request: RundownRequest | None = None   # ... its request ...
        self._started_at = 0.0                          # ... and when it started (clock)
        self._again: set[str] = set()                   # a Forget / Clear all while that page's run was out
        self.clock: Callable[[], float] = time.monotonic
        self._made: dict[str, _Made] = {}               # page key -> its rundown (two pages kept)
        self._hidden_days: set[str] = set()             # a packed day's Done (this session only: never kept)
        self._offline: tuple[str, int, float] = ("", 0, 0.0)     # the last page made with Claude unreachable: tries, when
        self._cancel = threading.Event()
        self._rows: dict[str, list[tuple[str, str, str]]] = {}   # board frame id -> per row (what, key, token)
        self._frames: dict[str, str] = {}               # board frame id -> its source
        self._block_rows: dict[str, list[tuple[str, str, str]]] = {}   # a briefing block's frame id -> its rows (as _rows)
        self._next_rows: dict[str, list[tuple[str, str, str]]] = {}    # the Now group's NEXT UP frame id -> its rows (as _rows)
        self.counts: dict[str, int] = {}
        self.panel: BriefingAnswersPanel | None = None
        self._holding = ""                              # the page whose rundown waits for the first calendar read ...
        self._hold_started = 0.0                        # ... since (clock)
        self._held: set[str] = set()                    # pages that waited once (never twice)

    # ---- the rundown of a page ----------------------------------------------------------------------------------

    def key_of(self, briefing: Briefing) -> str:
        """This page's key today (page_key with the app's date)."""
        now = self.app._now()
        return page_key(briefing, (now.replace(tzinfo=None) if now.tzinfo is not None else now).date())

    def current(self, briefing: Briefing | None) -> Rundown | None:
        """This page's rundown as shown (answers applied), or None (not made yet, or the rundown is off)."""
        if not self.enabled or briefing is None:
            return None
        made = self._made.get(self.key_of(briefing))
        return made.shown if made is not None else None

    def pending(self, briefing: Briefing | None) -> bool:
        """This page's rundown is being made now (or waits for the window's first calendar read) and nothing of it
        shows yet."""
        if not self.enabled or briefing is None:
            return False
        key = self.key_of(briefing)
        return (self._running == key or self._holding == key) and key not in self._made

    def waited_s(self, briefing: Briefing | None) -> float:
        """How long this page's rundown has been waited for (0 when it is not pending)."""
        return max(0.0, self.clock() - self._started_at) if self.pending(briefing) else 0.0

    def ensure(self, briefing: Briefing | None) -> Rundown | None:
        """This page's rundown when it is in (a kept one is read on this thread at once); else it is started (once
        per page) and None. A request that can't be made gives Jarvis's ranking of the page alone (or an empty
        rundown) at once: never a wait that can't end."""
        if not self.enabled or briefing is None:
            return None
        key = self.key_of(briefing)
        made = self._made.get(key)
        if made is not None:
            return made.shown
        if self._running == key:
            return None
        if self._hold(key):
            return None
        try:
            request = self._request(briefing)
        except Exception as exc:  # noqa: BLE001 - the request can't be made: Jarvis's ranking of the page alone
            logger.warning("Rundown: the request was not made (%s)", type(exc).__name__)
            shown = self._keep(key, *self._bare(briefing))
            self._ready_soon(key)
            return shown
        try:
            kept = cached_rundown(request, self.cache, answers=False)
        except Exception as exc:  # noqa: BLE001 - an unreadable cache is a cache miss
            logger.info("Rundown: the cache was not read (%s)", type(exc).__name__)
            kept = None
        if kept is not None:
            if kept.cache_key and kept.cache_key != request.cache_key:   # made earlier with the follow-ups read
                request = dataclasses.replace(request, cache_key=kept.cache_key)
            shown = self._keep(key, request, kept)
            self._ready_soon(key)
            return shown
        self._start(key, request)
        return None

    # ---- the reads the rundown needs (bug hunt T-B2 / E-B1) --------------------------------------------------------

    def _calendar_out(self, *, ask: bool) -> bool:
        """The window's first calendar read has not landed (``ask``: start it when nobody has). False without the
        app's hook (a test fake), with the calendar off, or when it cannot be read at all."""
        check = getattr(self.app, "rundown_calendar_pending", None)
        try:
            return bool(check(ask=ask)) if callable(check) else False
        except Exception as exc:  # noqa: BLE001 - never a wait because of a broken check
            logger.info("Rundown: the calendar's state was not read (%s)", type(exc).__name__)
            return False

    def _followups_read(self) -> bool:
        """The first follow-up scan has landed (or there is none to wait for: the bundle or the list is off)."""
        view = self.app._prod_call("followups")
        return view is None or bool(getattr(view, "off", False)) or getattr(view, "scanned_at", None) is not None

    def _hold(self, key: str) -> bool:
        """This page's rundown waits (at most CALENDAR_WAIT_S, once per page) for the window's first calendar read:
        True while it does. The follow-up scan (30-70 s at a window's start) is never waited for: the rundown is
        made again when it lands (inputs_landed)."""
        if self._holding == key:
            if self.clock() - self._hold_started < CALENDAR_WAIT_S and self._calendar_out(ask=False):
                return True
            self._holding = ""
            return False
        if key in self._held or not self._calendar_out(ask=True):
            return False
        self._held.add(key)
        self._holding, self._hold_started = key, self.clock()
        self._started_at = self._hold_started
        logger.info("Rundown: waits up to %.0f s for the calendar's first read", CALENDAR_WAIT_S)
        QTimer.singleShot(int(CALENDAR_WAIT_S * 1000) + 50, self, self.inputs_landed)
        return True

    def inputs_landed(self) -> bool:
        """The calendar read or a follow-up scan landed (the app calls this; the hold's timer too). A rundown that
        waits for the calendar is made now; a shown rundown made before a read landed is made again once (the cache
        first) when what it was made from has changed. True when a rundown was made or started."""
        briefing = getattr(self.app, "_briefing", None)
        if not self.enabled or briefing is None:
            return False
        key = self.key_of(briefing)
        if self._holding == key:
            if self.clock() - self._hold_started < CALENDAR_WAIT_S and self._calendar_out(ask=False):
                return False
            self._holding = ""
            waited = self.clock() - self._hold_started
            logger.info("Rundown: the wait for the calendar ended after %.1f s", waited)
            self.ensure(briefing)               # in at once (readyChanged soon) or started (readyChanged when done)
            return True
        made = self._made.get(key)
        if made is None or made.request is None or not made.final or self._running == key or not made.request.blind:
            return False
        still = set()
        if BLIND_CALENDAR in made.request.blind and self._calendar_out(ask=False):
            still.add(BLIND_CALENDAR)
        if BLIND_FOLLOWUPS in made.request.blind and not self._followups_read():
            still.add(BLIND_FOLLOWUPS)
        if still == set(made.request.blind):
            return False
        return self._remake(key, briefing, made, f"the {', '.join(sorted(set(made.request.blind) - still))} landed")

    def remake_if_changed(self, why: str) -> bool:
        """Something the rundown is made from changed (career_done: a career row a mail shows done): the shown page's
        rundown is made again when its request's key differs (the cache first). True when it was."""
        briefing = getattr(self.app, "_briefing", None)
        if not self.enabled or briefing is None:
            return False
        key = self.key_of(briefing)
        made = self._made.get(key)
        if made is None or made.request is None or not made.final or self._running == key:
            return False
        return self._remake(key, briefing, made, why)

    def _remake(self, key: str, briefing: Briefing, made: _Made, why: str) -> bool:
        try:
            request = self._request(briefing)
        except Exception as exc:  # noqa: BLE001 - the shown rundown stays
            logger.warning("Rundown: not made again (%s)", type(exc).__name__)
            return False
        shown_key = made.shown.cache_key or made.request.cache_key
        if request.cache_key in (shown_key, shown_key + NO_FOLLOWUPS_PART):   # nothing new (or nobody waits on one)
            made.request = request              # the same answer: nothing to make again
            logger.info("Rundown: %s; the rundown already has what it says", why)
            return False
        try:
            kept = cached_rundown(request, self.cache, answers=False)
        except Exception:  # noqa: BLE001
            kept = None
        if kept is not None:
            logger.info("Rundown: %s; a kept rundown made with it shows", why)
            self._keep(key, request, kept)
            self._ready_soon(key)
            return True
        logger.info("Rundown: %s; the rundown is made again", why)
        self._start(key, request)
        return True

    def _ready_soon(self, key: str) -> None:
        """readyChanged for a rundown that was in at once (the board's group, a waiting announcement), once the call
        that asked for it has returned: never inside it."""
        def emit() -> None:
            if key in self._made:
                self.readyChanged.emit(key)

        QTimer.singleShot(0, self, emit)

    def _bare(self, briefing: Briefing) -> tuple[RundownRequest | None, Rundown]:
        """The page alone (no deadlines, actions, calendar or answers) ranked by Jarvis, else an empty rundown."""
        try:
            request = build_request(briefing, now=self.app._now(), max_items=self.max_items,
                                    max_questions=self.max_questions)
            return request, fallback_rundown(request, reason="no_request")
        except Exception as exc:  # noqa: BLE001 - not even that: nothing urgent, and Play still works
            logger.warning("Rundown: Jarvis's ranking was not made either (%s)", type(exc).__name__)
            run = briefing.header.run or ""
            return None, Rundown(say=template_say((), (), (), run), page_stamp=stamp_of(briefing.header),
                                 reason="no_request")

    def _keep(self, key: str, request: RundownRequest | None, rundown: Rundown, *, final: bool = True) -> Rundown:
        """``rundown`` (before the answers) shown for this page: the answers and this session's Done days applied."""
        shown = self._session(apply_prefs(rundown, self.prefs.entries(), max_questions=self.max_questions))
        self._made[key] = _Made(request, shown, final)
        while len(self._made) > 2:
            self._made.pop(next(iter(self._made)))
        logger.info("Rundown: in (%s%s): %s", rundown.origin, f", {rundown.reason}" if rundown.reason else "",
                    shown.counts)
        return shown

    def _start(self, key: str, request: RundownRequest) -> None:
        """Make this page's rundown on the ask thread (else a thread of its own: Jarvis's ranking only)."""
        self._seq += 1
        seq, self._running = self._seq, key
        self._running_request = request
        self._started_at = self.clock()
        ask = getattr(self.app, "ask", None)
        where = "ask thread"
        if ask is None or not ask.run_side(self._job(seq, key, request, claude=True)):
            # No ask thread: Jarvis's own ranking on a thread of its own (a Claude run only ever runs on the ask
            # thread, so never beside an Ask).
            where = "own thread"
            threading.Thread(target=self._job(seq, key, request, claude=False), name="rundown", daemon=True).start()
        logger.info("Rundown: started on the %s", where)

    def remake_offline(self, *, sure: bool) -> bool:
        """The shown page's rundown is Jarvis's own ranking because Claude couldn't be reached, and that may be over: made
        again with Claude. ``sure``: Claude just answered an Ask (twice OFFLINE_TRIES at most, those on a guess counted:
        each costs a run). Else the calendar was only read again, so the network is back: tried OFFLINE_TRIES times at
        most, OFFLINE_GAP_S apart. True when a run started."""
        key, tries, at = self._offline
        if not key or tries >= OFFLINE_TRIES * (2 if sure else 1) or not sure and self.clock() - at < OFFLINE_GAP_S:
            return False
        if not self.remake_fallback(OFFLINE_REASON):
            return False
        self._offline = (key, tries + 1, at)
        return True

    def remake_fallback(self, reason: str = "not_ready") -> bool:
        """Claude Code is signed in again (signin_watch): the shown page's rundown, when it is Jarvis's own ranking made
        because Claude Code was not ready (``reason``), is made again with Claude (one run on the ask thread; the
        fallback shows meanwhile). True when a run started."""
        briefing = getattr(self.app, "_briefing", None)
        if not self.enabled or briefing is None:
            return False
        key = self.key_of(briefing)
        made = self._made.get(key)
        if (made is None or self._running == key or made.shown.origin == ORIGIN_CLAUDE
                or made.shown.reason != reason):
            return False
        try:
            request = self._request(briefing)
        except Exception as exc:  # noqa: BLE001 - the fallback stays
            logger.warning("Rundown: not made again (%s)", type(exc).__name__)
            return False
        logger.info("Rundown: Claude Code is back; the fallback rundown is made again")
        self._start(key, request)
        return True

    def fallback_now(self, briefing: Briefing | None) -> Rundown | None:
        """The rundown is still out (behind a long Ask): Jarvis's own ranking of this page shown at once, and Claude's
        in its place when it lands. None when nothing is pending for this page."""
        if not self.pending(briefing) or self._running_request is None:
            return None
        request = self._running_request
        try:
            rundown = fallback_rundown(request, reason="waiting")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Rundown: Jarvis's ranking was not made (%s)", type(exc).__name__)
            rundown = Rundown(say=template_say((), (), (), request.run), page_stamp=request.page_stamp,
                              reason="waiting")
        logger.info("Rundown: still out after %.0f s; Jarvis's own ranking meanwhile", self.waited_s(briefing))
        return self._keep(self._running, request, rundown, final=False)

    def _inbox_counts(self) -> Any:
        """What today's morning inbox run did (standing.inbox.InboxCounts), None when [autonomy] enabled and inbox are
        not both on, when it did not run today, or when its run files cannot be read."""
        app = self.app
        try:
            if not inbox_enabled(app.config):
                return None
            return latest_inbox_counts(StandingFiles(app.config.data_dir), app._now().date())
        except Exception as exc:  # noqa: BLE001 - the briefing is made without the sentence
            logger.info("Rundown: the inbox run's counts were not read (%s)", type(exc).__name__)
            return None

    def _request(self, briefing: Briefing) -> RundownRequest:
        app = self.app
        view = app._prod_call("followups")
        followups = (tuple(getattr(view, "waiting", ()) or ()) + tuple(getattr(view, "owed", ()) or ())
                     if view is not None else ())
        return build_request(
            briefing, deadlines=tuple(getattr(app, "_page_deadlines", ()) or ()),
            actions=tuple(app._pending_page_actions()),
            events=calendar_entries(getattr(app, "_agenda_events", None) or ()), followups=followups,
            notes=tuple(getattr(app, "_memory_all", ()) or ()), prefs=self.prefs, now=app._now(),
            max_items=self.max_items, max_questions=self.max_questions,
            ignore_names=tuple(app.config.sections.ignore), inbox=self._inbox_counts(), todos=self._todo_rows(),
            calendar_read=not self._calendar_out(ask=False), followups_read=self._followups_read(),
            followups_cut=bool(getattr(view, "cut_read", 0)))

    def _todo_rows(self) -> tuple[Any, ...]:
        """The Notion To-do's rows the store holds (todo_notion.TodoNotionStore.rows; () when the database is off or
        unread): the rundown keeps their career actions (rundown.ensure_career)."""
        store = getattr(self.app, "_tn", None)
        try:
            return tuple(getattr(store, "rows", ()) or ()) if store is not None and not store.unshared else ()
        except Exception:  # noqa: BLE001 - no rows then: the rundown is made from the page alone
            return ()

    def _job(self, seq: int, key: str, request: RundownRequest, *, claude: bool) -> Callable[[], None]:
        maker = self.maker
        cancel = self._cancel
        if maker is None:
            ask = getattr(self.app, "ask", None)
            planner = getattr(ask, "planner", None) if ask is not None else None
            engine = getattr(planner, "engine", None)
            usage = getattr(planner, "usage", None)
            ask_enabled = claude and ask is not None and bool(getattr(self.app.config.ask, "enabled", False))
            cache, timeout = self.cache, self.timeout_s
            run_text = getattr(planner, "run_text", None)        # it stops early when Claude can't be reached

            def maker(req: RundownRequest, stop: threading.Event) -> Rundown:
                return run_rundown(req, engine=engine, usage=usage, ask_enabled=ask_enabled, timeout_s=timeout,
                                   cache=cache, cancel=stop, run_text=run_text)

        bridge = self._bridge

        def call() -> None:
            result: Rundown | None = None
            try:
                result = maker(request, cancel)
            except Exception as exc:  # noqa: BLE001 - a failed maker: Jarvis's own ranking
                logger.warning("Rundown: the run failed (%s)", type(exc).__name__)
                try:
                    result = fallback_rundown(request, reason="error")
                except Exception:  # noqa: BLE001
                    result = None
            if cancel.is_set():
                return
            try:
                bridge.done.emit(seq, (key, result, request))
            except RuntimeError:
                pass        # Jarvis is closing: the bridge is gone

        return call

    def _on_done(self, seq: int, payload: Any) -> None:
        if seq != self._seq:
            return
        self._running = ""
        self._running_request = None
        key, rundown, request = payload
        if rundown is None:
            rundown = Rundown(say=template_say((), (), (), request.run), page_stamp=request.page_stamp,
                              reason="error")
        if rundown.reason == OFFLINE_REASON:
            self._offline = (key, self._offline[1] if self._offline[0] == key else 0, self.clock())
        self._made[key] = _Made(request, self._session(apply_prefs(rundown, self.prefs.entries(),
                                                                   max_questions=self.max_questions)))
        while len(self._made) > 2:
            self._made.pop(next(iter(self._made)))
        logger.info("Rundown: ready (%s%s): %s", rundown.origin, f", {rundown.reason}" if rundown.reason else "",
                    rundown.counts)
        if key in self._again:                  # a Forget / Clear all came while it was out: once more (not a loop)
            self._again.discard(key)
            self._run_again()
        self.readyChanged.emit(key)

    def _session(self, rundown: Rundown) -> Rundown:
        """Done days of this session left out (they are never kept)."""
        if not self._hidden_days:
            return rundown
        items = tuple(item for item in rundown.items if item.key not in self._hidden_days)
        if len(items) == len(rundown.items):
            return rundown
        return dataclasses.replace(rundown, items=tuple(dataclasses.replace(item, rank=number)
                                                        for number, item in enumerate(items, start=1)))

    def _raw(self, key: str) -> Rundown | None:
        """This page's rundown before the answers: the cached Claude one, else Jarvis's ranking made again."""
        made = self._made.get(key)
        if made is None or made.request is None:
            return None
        if made.shown.origin == ORIGIN_CLAUDE:
            kept = cached_rundown(made.request, self.cache, answers=False)
            if kept is not None:
                return kept
        try:
            return fallback_rundown(dataclasses.replace(made.request, prefs=()), reason=made.shown.reason)
        except Exception as exc:  # noqa: BLE001
            logger.info("Rundown: not made again (%s)", type(exc).__name__)
            return None

    def reapply(self, *, from_raw: bool = False) -> bool:
        """The owner's answers applied again to every kept rundown (no new run). ``from_raw``: start from the
        rundown before any answer (a Forget or Clear all can bring an item back). True when one changed."""
        changed = False
        entries = self.prefs.entries()
        for key, made in self._made.items():
            base = self._raw(key) if from_raw else made.shown
            if base is None:
                continue
            shown = self._session(apply_prefs(base, entries, max_questions=self.max_questions))
            if shown != made.shown:
                made.shown = shown
                changed = True
        return changed

    def shutdown(self) -> None:
        self._cancel.set()

    # ---- the board's Briefing group --------------------------------------------------------------------------------

    def _desk(self) -> Any:
        return getattr(getattr(self.app, "look", None), "desk", None)

    def post_board(self, briefing: Briefing | None) -> bool:
        """The Briefing group on the board (built again in place when it is there). False when there is no board or
        no rundown for this page."""
        rundown = self.current(briefing)
        desk = self._desk()
        if rundown is None or desk is None or not hasattr(desk, "on_briefing"):
            return False
        entries = self.board_entries(rundown)
        ids = desk.on_briefing(entries)
        self._frames = {frame_id: source for source, frame_id in ids.items()}
        self._rows = {frame_id: rows for frame_id, rows in self._rows.items() if frame_id in self._frames}
        self.counts["posted"] = self.counts.get("posted", 0) + 1
        logger.info("Rundown: the board's Briefing group went up (%d frame(s))", len(ids))
        return True

    def board_entries(self, rundown: Rundown) -> list[tuple[str, Callable[[str], Any]]]:
        """(source, build(frame_id) -> board.frames.Built) for each frame of the group that has something to show."""
        from .board import frames as board_frames

        app = self.app
        today = app._now().replace(tzinfo=None).date()
        entries: list[tuple[str, Callable[[str], Any]]] = []
        # What the Now group's NEXT UP frame lists is not drawn here again (the "Next up" plan, part 2): its titles are given
        # by the canvas while that frame is up (``app._next_up_keys``; None: the frame is not up, so nothing is left out).
        in_next_up = getattr(app, "_next_up_keys", None)
        in_next_up = in_next_up if isinstance(in_next_up, (set, frozenset)) else frozenset()
        top = [item for item in rundown.items
               if item.is_day or item.is_group or go_links.title_key(item.title) not in in_next_up]
        if top:
            rows, keys = [], []
            for item in top:
                action = app._action(item.action_ref) if item.action_ref else None
                decided = action is not None and app._store.is_decided(action.id)
                acts = item_acts(item, action, decided=decided)
                waits = action is not None and not decided and action.kind in (REPLY, EMAIL) and bool(action.body)
                text = _excerpt(action.body) if waits and action is not None else item.why
                opens = (action.link if action is not None and not decided and action.kind == OPEN else item.link)
                token = row_token("item", item.key)
                due = "" if not item.when or item.is_day else (
                    item.when.upper() if item.when.startswith("Overdue") else f"DUE {item.when.upper()}")
                rows.append(board_frames.BriefingRow(
                    chip=item.kind.upper(), due=due,
                    title=item.title, text=text, lines=item.lines, acts=acts, waits=waits, token=token,
                    host=link_note(opens) if ACT_OPEN in acts else ""))
                keys.append(("item", item.key, token))
            count = len(rows)
            entries.append((SOURCE_ITEMS, self._builder(
                keys, lambda frame_id, rows=rows, count=count: board_frames.from_briefing(
                    "items", rows, frame_id=frame_id, title=f"Top {count}{DOT}act on them here",
                    meta="Most important first"))))
        if rundown.questions:
            rows, keys = [], []
            for question in rundown.questions:
                acts = tuple(QUESTION_ACTS[choice] for choice in question.choices if choice in QUESTION_ACTS)
                token = row_token("question", question.key)
                rows.append(board_frames.BriefingRow(title=question.text, acts=acts or (ACT_YES, ACT_NOT_IMPORTANT),
                                                     token=token))
                keys.append(("question", question.key, token))
            count = len(rows)
            entries.append((SOURCE_QUESTIONS, self._builder(
                keys, lambda frame_id, rows=rows, count=count: board_frames.from_briefing(
                    "questions", rows, frame_id=frame_id,
                    title=f"{count_words(count).capitalize()} quick question{'' if count == 1 else 's'}"))))
        if rundown.opportunities:
            rows, keys = [], []
            for opportunity in rundown.opportunities:
                title = DOT.join(part for part in (opportunity.org, opportunity.role) if part) or opportunity.note
                text = DOT.join(part for part in (opportunity.place, opportunity.note if title != opportunity.note
                                                  else "") if part)
                token = row_token("opportunity", opportunity.key)
                rows.append(board_frames.BriefingRow(title=title, text=text,
                                                     acts=(ACT_OPEN,) if opportunity.link else (), token=token,
                                                     host=link_note(opportunity.link)))
                keys.append(("opportunity", opportunity.key, token))
            count = len(rows)
            foot = (ACT_OPEN_ALL,) if sum(1 for item in rundown.opportunities if item.link) > 1 else ()
            entries.append((SOURCE_OPPORTUNITIES, self._builder(
                keys, lambda frame_id, rows=rows, count=count, foot=foot: board_frames.from_briefing(
                    "opportunities", rows, frame_id=frame_id,
                    title=f"{count} {'opportunity' if count == 1 else 'opportunities'} worth a look", foot=foot))))
        days = [row for row in rundown.deadlines if today <= row.date <= today + timedelta(days=DAYS_AHEAD)
                and go_links.title_key(row.label) not in in_next_up]
        if days:
            listed = [(_day_lead(row.date, today), row.label,
                       f"{row.time} (moved from {row.moved_from})" if row.moved_from else row.time)
                      for row in days]
            entries.append((SOURCE_DAYS, lambda frame_id, listed=listed: board_frames.from_briefing_list(
                listed, frame_id=frame_id, title="Next 7 days", note="Full list in the Day view.")))
        if rundown.newsletters:
            # A briefing frame (no buttons): a summary is up to rundown.NEWSLETTER_CAP characters, more than a text
            # frame's row holds (protocol.TITLE_CAP), and a briefing row's text holds BRIEFING_TEXT_CAP.
            letters = [board_frames.BriefingRow(title=letter.source, text=letter.line)
                       for letter in rundown.newsletters]
            entries.append((SOURCE_NEWSLETTERS, lambda frame_id, letters=letters: board_frames.from_briefing(
                "opportunities", letters, frame_id=frame_id, title="Newsletters in one line")))
        return entries

    def next_up_items(self, rundown: Rundown) -> list[Any]:
        """The rundown's items as the Now group's NEXT UP list takes them (board.frames.NextUpItem), most important first:
        each task item - never a packed day or a shared card, which the Briefing group keeps - with its own buttons and the
        row token a press is checked by (the board's own: ``row_token``) and the link its Go opens."""
        from .board import frames as board_frames

        app = self.app
        now = app._now()
        today = now.replace(tzinfo=None).date()
        found: list[Any] = []
        for item in rundown.items:
            if item.is_day or item.is_group:
                continue
            overdue = item.when.startswith("Overdue")
            due = mentioned_day(item.when, today) if item.when and not overdue else None
            action = app._action(item.action_ref) if item.action_ref else None
            decided = action is not None and app._store.is_decided(action.id)
            opens = action.link if action is not None and not decided and action.kind == OPEN else item.link
            found.append(board_frames.NextUpItem(
                title=item.title, key=item.key, why=item.why, when=item.when, link=opens or "",
                acts=item_acts(item, action, decided=decided), token=row_token("item", item.key),
                action_id=action.id if action is not None else "", due=due, overdue=overdue,
                exam=exam_soon(item, now), career=item.kind in (KIND_CAREER, KIND_JOB)))
        return found

    def note_next_up(self, frame_id: str, items: list[Any], built: Any) -> None:
        """The NEXT UP frame ``frame_id`` was built from ``items``: each of its rows that carries a briefing token is that
        item's, so a press on it (the page's "briefing" request) finds its item the way the Briefing group's rows do."""
        by_token = {item.token: item for item in items}
        rows = ((getattr(built, "frame", None) or {}).get("body") or {}).get("rows") or []
        self._next_rows[frame_id] = [("item", by_token[row["act_token"]].key, row["act_token"])
                                     if isinstance(row, dict) and row.get("act_token") in by_token else ("", "", "")
                                     for row in rows]

    def block_parts(self, rundown: Rundown) -> list[blocks.BlockPart]:
        """The rundown as the BRIEFING screen's blocks (blocks.build_parts), with each block's rows kept for ``on_request``
        under the block's frame id ("blocks:items"): its buttons are the board's, with the same acts and row tokens."""
        app = self.app

        def item_view(item: RundownItem) -> tuple[tuple[str, ...], str, str]:
            action = app._action(item.action_ref) if item.action_ref else None
            decided = action is not None and app._store.is_decided(action.id)
            acts = item_acts(item, action, decided=decided)
            waits = action is not None and not decided and action.kind in (REPLY, EMAIL) and bool(action.body)
            text = _excerpt(action.body) if waits and action is not None else item.why
            opens = action.link if action is not None and not decided and action.kind == OPEN else item.link
            return acts, text, link_note(opens) if ACT_OPEN in acts else ""

        parts = blocks.build_parts(rundown, app._now().replace(tzinfo=None).date(), item_view=item_view,
                                   token=row_token, link_host=lambda link: link_note(link) if link else "")
        self._block_rows = {part.frame_id: [(row.what, row.key, row.token) for row in part.rows] for part in parts}
        return parts

    def _builder(self, keys: list[tuple[str, str, str]], build: Callable[[str], Any]) -> Callable[[str], Any]:
        def built(frame_id: str) -> Any:
            self._rows[frame_id] = list(keys)
            return build(frame_id)

        return built

    # ---- a button on the group -----------------------------------------------------------------------------------

    def on_request(self, frame_id: str, row: int, act: str, token: str = "") -> None:
        """A button on the Briefing group (board.protocol's "briefing" request: a frame the app sent, a row index, that
        row's token and a fixed word). A token that is not the row's now (a double press, a press before the frame
        was drawn again) does nothing. Nothing here sends, approves or adds anything: those stay the cards' own
        clicks."""
        self.counts[f"act:{act}"] = self.counts.get(f"act:{act}", 0) + 1
        rows = self._rows.get(frame_id)
        if rows is None:
            rows = self._block_rows.get(frame_id)      # a button of the BRIEFING screen's blocks: the same rows, acts, tokens
        if rows is None:
            rows = self._next_rows.get(frame_id)       # a button of the Now group's NEXT UP rows (the same words and tokens)
        if rows is None:
            logger.info("Rundown: a board button of a frame that is gone (%s)", act)
            return
        rundown = self.current(getattr(self.app, "_briefing", None))
        if rundown is None:
            return
        if not 0 <= row < len(rows):
            logger.info("Rundown: a board button of a row that is gone (%s)", act)
            return
        if not token or rows[row][2] != token:
            self.counts["stale"] = self.counts.get("stale", 0) + 1
            logger.info("Rundown: a board button of a row that changed (%s); nothing done", act)
            return
        if act == ACT_OPEN_ALL:
            self._open_all(rundown)
            return
        what, key, _token = rows[row]
        logger.info("Rundown: board button %s on a %s", act, what)
        if what == "item":
            item = next((item for item in rundown.items if item.key == key), None)
            if item is not None:
                self._item_act(item, act)
        elif what == "question":
            question = next((question for question in rundown.questions if question.key == key), None)
            if question is not None and act in ACT_VERDICTS:
                self._answer(question.key, question.text, ACT_VERDICTS[act])
        elif what == "opportunity":
            opportunity = next((item for item in rundown.opportunities if item.key == key), None)
            if opportunity is not None and act == ACT_OPEN and opportunity.link:
                self.open_link(opportunity.link)

    def _item_act(self, item: RundownItem, act: str) -> None:
        app = self.app
        action = app._action(item.action_ref) if item.action_ref else None
        if act in (ACT_SEND, ACT_REVIEW, ACT_EDIT):
            if action is None:
                return
            app.window.reading.open_card(action.id)       # Approvals at that card: its own Send, hold and Undo
            if act == ACT_EDIT:
                app.edit_action(action.id)                # the card's Edit dialog (it keeps changes; sends nothing)
        elif act == ACT_OPEN:
            if action is not None and action.kind == OPEN:
                app.open_action_source(action.id)
            elif item.link:
                self.open_link(item.link)
        elif act == ACT_PLAN_TOMORROW:
            app.plan_tomorrow_from_briefing()
        elif act == ACT_DONE and (item.is_day or item.is_group):
            self._hidden_days.add(item.key)
            self.reapply()
            app.on_rundown_answered()
        elif act in ACT_VERDICTS:
            self._answer(item.key, item.title, ACT_VERDICTS[act])

    def _answer(self, key: str, label: str, verdict: str) -> None:
        if self.prefs.answer(key, label, verdict) is None:
            return
        self.reapply()
        self.refresh_panel()
        self.app.on_rundown_answered()

    def _open_all(self, rundown: Rundown) -> None:
        opened = 0
        for opportunity in rundown.opportunities:
            if opportunity.link and opened < OPEN_ALL_MAX and self.open_link(opportunity.link):
                opened += 1
        logger.info("Rundown: Open all opened %d link(s)", opened)

    def open_link(self, link: str) -> bool:
        """A link from the page, in the browser: only a public https site (actions.web_link_allowed), checked again
        here. The link itself was taken only from the item's own bullet or proposed action (rundown._item_link) and
        its host shows on the row (with the IDN warning). True when it was opened."""
        url = QUrl(link, QUrl.ParsingMode.StrictMode)
        host = url.host(QUrl.ComponentFormattingOption.FullyEncoded).rstrip(".").casefold()
        if (not web_link_allowed(link) or not url.isValid() or url.scheme() != "https"
                or host != link_host(link)):
            logger.info("Rundown: not opening a link that is not a public https site")
            return False
        QDesktopServices.openUrl(url)
        return True

    # ---- Settings > Briefing times -------------------------------------------------------------------------------

    def make_panel(self) -> BriefingAnswersPanel:
        panel = BriefingAnswersPanel()
        panel.forgetAsked.connect(self._forget)
        panel.clearAsked.connect(self._clear)
        self.panel = panel
        self.refresh_panel()
        return panel

    def refresh_panel(self) -> None:
        if self.panel is not None:
            self.panel.show_entries(self.prefs.entries(), self.app._now(), read_only=self.prefs.read_only)

    def _forget(self, key: str) -> None:
        if self.prefs.forget(key):
            self._run_again()
            self.reapply(from_raw=True)
            self.app.on_rundown_answered()
        self.refresh_panel()

    def _clear(self) -> None:
        if self.prefs.clear():
            logger.info("Briefing answers: cleared")
            self._run_again()
            self.reapply(from_raw=True)
            self.app.on_rundown_answered()
        self.refresh_panel()

    def _run_again(self) -> None:
        """A Forget or Clear all: the run left answered items out of the shown page's rundown, so its kept rundown is
        dropped and it is made again (one run; Jarvis's ranking shows meanwhile). While its run is still out, once more
        after it. Only the owner's click starts this: a run that lands never starts another of itself."""
        briefing = getattr(self.app, "_briefing", None)
        if not self.enabled or briefing is None:
            return
        key = self.key_of(briefing)
        if self._running == key:
            self._again.add(key)
            return
        made = self._made.get(key)
        if made is None or made.request is None:
            return
        self.cache.drop(made.request.cache_key)
        try:
            request = self._request(briefing)
        except Exception as exc:  # noqa: BLE001 - not made again: the answers still apply to what shows
            logger.warning("Rundown: not made again (%s)", type(exc).__name__)
            return
        made.final = False
        self.counts["again"] = self.counts.get("again", 0) + 1
        logger.info("Rundown: made again after an answer was forgotten")
        self._start(key, request)


__all__ = ["ACT_DONE", "ACT_EDIT", "ACT_NOT_IMPORTANT", "ACT_OPEN", "ACT_OPEN_ALL", "ACT_PLAN_TOMORROW",
           "ACT_REVIEW", "ACT_SEND", "ACT_YES", "BriefingAnswersPanel", "RUNDOWN_KEY", "RundownController",
           "SOURCES", "TOPIC", "WAIT_GRACE_S", "WAIT_TEXT", "heading", "item_acts", "kicker_text", "link_note",
           "page_key", "row_token", "run_rundown",
           "rundown_body", "rundown_script", "say_seconds"]
